# SPDX-License-Identifier: MIT
"""One runner for every run of the service, inline or queued.

A run is described by data, not by a closure: a *kind* (``build``, ``export``, ``apply``;
a sample try is a ``build`` with ``replay``) and a JSON *request* (sources, resume, who
asked, the project...). :func:`request_of` builds it, :func:`call_for` rebuilds the call
from it, and :class:`JobRun` is everything that surrounds one job: the run row (created by
the job, or *adopted* when a worker claimed a queued row), the per-run log capture, the
cancel checks, the final status when the job raised, and the after-run hooks.

- Inline mode (``ONTOLOGY_RUN_MODE=inline``, the default): :class:`~ontology.web.runs.RunManager`
  runs :meth:`JobRun.run` in a service thread, as it always did.
- Queue mode (``queue``, needs ``ONTOLOGY_STORE=postgres``): the API inserts a ``queued``
  row (:func:`enqueue`); ``onto worker`` claims it (:func:`ontology.engine.worker.work`)
  and :func:`execute` runs the same :class:`JobRun` over the row's ``params["request"]``.

Owner heartbeats and the fencing checks of a step live in the store and the jobs
(:meth:`~ontology.store.db.Store.lease`, :func:`ontology.engine.jobs._fence`); a runner
inherits them by running the job.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ontology.config import Settings
from ontology.store.backend import Backend, backend_for
from ontology.store.db import DEFAULT_PROJECT_ID, Run, Store, home_db_path

#: The statuses that end a run.
TERMINAL: tuple[str, ...] = ("succeeded", "failed", "cancelled")

logger = logging.getLogger("ontology.engine.runner")

RUN_KINDS: tuple[str, ...] = ("build", "export", "apply")
JobFn = Callable[..., Any]
Call = Callable[[JobFn, Store], Any]


class RunCancelled(BaseException):  # noqa: N818 - BaseException so jobs never swallow it
    """Raised inside the run's thread when a cancelled run reaches its next step."""


def default_jobs() -> dict[str, JobFn]:
    """The job entry points by run kind, looked up at call time (tests monkeypatch them)."""
    from ontology.engine import apply, build, export_job

    return {
        "build": build.run_build,
        "export": export_job.run_export,
        "apply": apply.run_apply,
    }


#: Fixed top-level steps per kind (a build's steps depend on its sources).
TOP_STEPS: dict[str, tuple[str, ...]] = {
    "build": (),
    "export": ("collect", "serialize", "upstream", "ossie", "okf", "report"),
    "apply": ("decisions", "merge", "snapshot"),
}


def is_top_step(name: str) -> bool:
    """A step the runner can cancel before (not a per-chunk/per-concept row)."""
    from ontology.engine.build import is_top_step as top

    return top(name)


# --- the request: a job as data -----------------------------------------------------


def request_of(
    kind: str,
    *,
    sources: list[str] | None = None,
    resume: bool = False,
    force: bool = False,
    revision: int | None = None,
    format: str | None = None,  # noqa: A002 - the API's field name
    created_by: str | None = None,
    created_by_user_id: str | None = None,
    replay: str | None = None,
    requester: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The JSON a run is rebuilt from (stored as ``params["request"]`` of a queued row).
    *requester* (``actor``, ``user_id``, ``via``, ``ip``) is who asked: the after-run hooks
    audit as them."""
    if kind not in RUN_KINDS:
        raise ValueError(f"unknown run kind {kind!r}")
    out: dict[str, Any] = {
        "kind": kind,
        "sources": sources,
        "resume": resume,
        "force": force,
        "revision": revision,
        "format": format,
        "replay": replay,
        "requester": requester or {},
    }
    if created_by is not None:  # who made the snapshot (both keys, or the job gets neither)
        out["created_by"] = created_by
        out["created_by_user_id"] = created_by_user_id
    return out


def call_for(kind: str, request: dict[str, Any], settings: Settings, project: str) -> Call:
    """``call(job_fn, store)`` for *request*: the job gets project *project* over the
    (tracking) store."""
    who = {k: request[k] for k in ("created_by", "created_by_user_id") if k in request}
    pid = project

    def inner(fn: JobFn, store: Store) -> Any:
        if kind == "build":
            return fn(
                store.project(pid),
                settings,
                sources=request.get("sources"),
                resume=bool(request.get("resume")),
                **who,
            )
        if kind == "apply":
            return fn(store.project(pid), settings, force=bool(request.get("force")), **who)
        return fn(
            store.project(pid),
            settings,
            revision=request.get("revision"),
            format=request.get("format") or "all",
        )

    replay = request.get("replay")
    if not replay:
        return inner
    from ontology.web.providers.replay import replay_scope

    home = settings.home

    def replayed(fn: JobFn, store: Store) -> Any:
        with replay_scope(home, replay):
            return inner(fn, store)

    return replayed


# --- the tracking store and the per-run log ------------------------------------------


class TrackingStore(Store):
    """A :class:`Store` that reports the run id the job creates or resumes, and raises
    :class:`RunCancelled` at the next top-level step once the run is cancelled. With
    *adopt* (a worker's claimed row) the first ``create_run`` of the job hands out that row
    instead of inserting one, so a queued run keeps the id the caller already follows."""

    def __init__(
        self,
        path: Path,
        on_run: Callable[[str], None],
        cancelled: Callable[[], bool],
        is_top: Callable[[str], bool],
        *,
        backend: Backend | None = None,
        owner_id: str | None = None,
        adopt: str | None = None,
    ) -> None:
        super().__init__(path, backend=backend)
        if owner_id:
            self.owner_id = owner_id
        self._on_run = on_run
        self._cancelled = cancelled
        self._is_top = is_top
        self.run_id: str | None = None
        #: shared mode: a terminal write of this process was applied / refused (the run was
        #: reaped or taken over)
        self.ended = False
        self.lost = False
        #: the claimed row the job runs as (None: inline, the job creates its own)
        self.adopted: str | None = adopt
        self._adopt_pending = adopt

    def _seen(self, run_id: str) -> None:
        if self.run_id is None:
            self.run_id = run_id
            self._on_run(run_id)

    def adopt_now(self) -> None:
        """Report the adopted row as this run's (before the job starts: its log starts at
        once and a refusal before any ``create_run`` still lands on the row)."""
        if self.adopted:
            self._seen(self.adopted)

    def create_run(self, **kw: Any) -> Run:
        if self._adopt_pending:
            run_id, self._adopt_pending = self._adopt_pending, None
            row = self.get_run(run_id)
            if row is not None:
                self.set_run_params(run_id, {**row.params, **(kw.get("params") or {})})
                self._seen(run_id)
                self.track_run(run_id)
                return self.get_run(run_id)  # type: ignore[return-value]
        run = super().create_run(**kw)
        self._seen(run.id)
        return run

    def update_run(self, run_id: str, **kw: Any) -> bool:
        applied = super().update_run(run_id, **kw)
        if self.shared and run_id == self.run_id and kw.get("status") in TERMINAL:
            self.ended, self.lost = (True, self.lost) if applied else (self.ended, True)
        if kw.get("status") == "running":  # --resume reuses an earlier run row
            if self._adopt_pending == run_id:
                self._adopt_pending = None
            self._seen(run_id)
        return applied

    def finish_step(self, run_id: str, name: str, **kw: Any) -> bool:
        written = super().finish_step(run_id, name, **kw)
        if self.shared and not written and kw.get("fenced", True) and run_id == self.run_id:
            self.lost = True
        return written

    def start_step(self, run_id: str, name: str) -> None:
        if self._is_top(name) and self._cancelled():
            raise RunCancelled(name)
        super().start_step(run_id, name)


class RunLogHandler(logging.Handler):
    """Root handler keeping the records of one run's threads, buffered until the run id
    (and so the file name) is known."""

    def __init__(self, thread_name: str) -> None:
        super().__init__(logging.INFO)
        self.thread_name = thread_name
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
        self._buffer: list[str] = []
        self._sink: Any = None

    def owns(self, record: logging.LogRecord) -> bool:
        name = record.threadName or ""
        # extraction pool threads are "<run thread>:extract_<n>" (extractor.pool_thread_prefix)
        return name == self.thread_name or name.startswith(self.thread_name + ":")

    def emit(self, record: logging.LogRecord) -> None:
        if not self.owns(record):
            return
        try:
            line = self.format(record).replace("\r", "")
            if record.exc_info:  # tracebacks stay in jobs.log
                line = line.split("\n", 1)[0]
            self.acquire()
            try:
                if self._sink is None:
                    self._buffer.append(line)
                else:
                    self._sink.write(line)
            finally:
                self.release()
        except Exception:  # noqa: BLE001 - logging must never break the job
            self.handleError(record)

    def open(self, sink: Any) -> None:
        """Send the lines kept so far, and every later one, to *sink* (a run-log writer:
        a file or the store, see :mod:`ontology.web.runlog`)."""
        self.acquire()
        try:
            self._sink = sink
            for line in self._buffer:
                sink.write(line)
            self._buffer.clear()
        finally:
            self.release()

    def close(self, *, discard: bool = False) -> None:
        """Close the sink, flushing what is still batched; with *discard* (the run was
        reaped or taken over) the unflushed lines are dropped instead."""
        self.acquire()
        try:
            sink, self._sink = self._sink, None
            if discard:
                self._buffer.clear()
        finally:
            self.release()
        if sink is not None:
            if discard and hasattr(sink, "discard"):
                sink.discard()
            else:
                sink.close()
        super().close()


# --- one job, with everything around it ---------------------------------------------


class JobRun:
    """Everything that surrounds one job. Create it, then call :meth:`run` on the thread
    named *thread_name* (the log handler keeps that thread's records)."""

    def __init__(
        self,
        settings: Settings,
        kind: str,
        source: str,
        *,
        thread_name: str,
        project: str,
        owner_id: str,
        jobs: Callable[[], dict[str, JobFn]] = default_jobs,
        on_run: Callable[[str], None] | None = None,
        adopt: str | None = None,
        cancel: threading.Event | None = None,
    ) -> None:
        self.settings = settings
        self.kind = kind
        self.source = source
        self.project = project
        self.thread_name = thread_name
        self._jobs = jobs
        self._on_run = on_run
        self.cancel = cancel or threading.Event()
        #: set to stop the run for another reason than a user's cancel (``worker_stopped``):
        #: the run then ends ``failed`` with this text, resumable, instead of ``cancelled``
        self.stop_reason: str | None = None
        #: the error of a run that never got a row (its pre-checks failed), and its HTTP status
        self.error: str | None = None
        self.error_status = 400
        self.handler = RunLogHandler(thread_name)
        self.store = TrackingStore(
            home_db_path(settings.home),
            self._opened,
            self._cancelled,
            is_top_step,
            backend=backend_for(settings, home_db_path(settings.home)),
            owner_id=owner_id,
            adopt=adopt,
        )
        self._shared = settings.store_backend == "postgres"
        logging.getLogger().addHandler(self.handler)

    @property
    def run_id(self) -> str | None:
        return self.store.run_id

    def _opened(self, run_id: str) -> None:
        from ontology.web import runlog

        self.handler.open(runlog.open_writer(self.settings, self.store, run_id, self.project))
        if self._on_run is not None:
            self._on_run(run_id)

    def _cancelled(self) -> bool:
        if self.cancel.is_set():
            return True
        # shared mode: the cancel may have been requested by another process
        store = self.store
        return bool(self._shared and store.run_id and store.run_cancel_requested(store.run_id))

    def run(self, call: Call, after: Callable[[str], None] | None = None) -> None:
        """Run *call(job_fn, store)* to its end (whatever it is), record how it ended on the
        run row, then run *after(run_id)* (e.g. to audit the outcome). Never raises."""
        from ontology.engine.client import BackendError
        from ontology.engine.jobs import JobError, setup_job_logging, short_error

        kind, source, store = self.kind, self.source, self.store
        setup_job_logging(self.settings)
        try:
            store.adopt_now()
            result = call(self._jobs()[kind], store)
            logger.info(
                "%s run %s for %s: %s",
                kind,
                store.run_id,
                source,
                getattr(result, "status", "done"),
            )
        except RunCancelled as exc:
            if store.run_id:
                if self.stop_reason and self._shared and not store.get_steps(store.run_id):
                    # stopped before its first step ever started: back to the queue
                    store.requeue_claimed_run(store.run_id)
                elif self.stop_reason:
                    store.update_run(
                        store.run_id,
                        status="failed",
                        error=f"{self.stop_reason}: stopped before step {exc}",
                    )
                else:
                    store.update_run(
                        store.run_id, status="cancelled", error=f"cancelled before step {exc}"
                    )
            logger.info(
                "%s run %s for %s: %s before step %s",
                kind,
                store.run_id,
                source,
                "stopped" if self.stop_reason else "cancelled",
                exc,
            )
        except JobError as exc:
            if store.run_id is None:  # failed its pre-checks: no run row
                self.error = str(exc)
                self.error_status = 409 if "already has an active" in str(exc) else 400
            elif store.adopted:
                self._close_adopted(str(exc))
            logger.error("%s run %s for %s failed: %s", kind, store.run_id, source, exc)
        except Exception as exc:  # noqa: BLE001 - the run row (if any) holds the error
            if store.run_id is None:
                self.error = short_error(exc)
                self.error_status = 503 if isinstance(exc, BackendError) else 500
            else:
                self._close_adopted(short_error(exc))
            logger.error(
                "%s run %s for %s failed: %s",
                kind,
                store.run_id,
                source,
                short_error(exc),
                exc_info=exc,
            )
        finally:
            lost = self._lost()
            if lost:
                logger.warning(
                    "run %s no longer belongs to this process: no after-hook", store.run_id
                )
            if after is not None and store.run_id and not lost:
                try:
                    after(store.run_id)
                except Exception:  # noqa: BLE001 - a follow-up must never mask the run
                    logger.warning("after-run hook failed", exc_info=True)
            store.stop_run_heartbeat()  # the job ended, however: its runs stop beating
            logging.getLogger().removeHandler(self.handler)
            self.handler.close(discard=lost)

    def _lost(self) -> bool:
        """Shared mode: was the run reaped or taken over (a write of ours was refused, or it
        is no longer active and ours without our own end)? Fails closed on a store error."""
        store = self.store
        if not self._shared or not store.run_id:
            return False
        if store.lost:
            return True
        if store.ended:
            return False
        try:
            return not store.run_still_mine(store.run_id)
        except Exception:  # noqa: BLE001 - cannot prove the run is ours: write nothing
            return True

    def _close_adopted(self, error: str) -> None:
        """A run the job left ``running`` after raising ends ``failed`` with *error*."""
        store = self.store
        try:
            run = store.get_run(store.run_id) if store.run_id else None
            if run is not None and run.status == "running":
                if store.shared and not store.run_still_mine(run.id):
                    return  # reaped or taken over: not ours to write
                store.update_run(run.id, status="failed", error=error[:600])
        except Exception:  # noqa: BLE001 - the stale rule reaps the row instead
            logger.warning("could not record the end of run %s", store.run_id, exc_info=True)


# --- after-run hooks and the request's context ---------------------------------------


def after_run(api: Any, ctx: Any, kind: str, run_id: str) -> None:
    """Follow-ups of a finished build/export/apply run: the routing-refusal audit row and
    the automatic evaluation of a candidate made under publish approval. Never raises out
    of :meth:`JobRun.run`."""
    from ontology import model_route

    # grade routing refused a model call of the build: one audit row per run
    if api.settings.model_routing:
        found = model_route.build_refusal(ctx.store, api.settings, run_id)
        if found is not None and kind == "build":
            ctx.audit_refusal(api.settings, found[1], found[0], "build")
    if kind in ("build", "apply"):
        from ontology.web.eval_api import auto_evaluate

        auto_evaluate(api, ctx, run_id)


def requester_of(ctx: Any) -> dict[str, Any]:
    """Who asked, as the JSON a queued run keeps."""
    return {
        "actor": ctx.actor,
        "user_id": ctx.user_id,
        "via": ctx.via,
        "ip": ctx.ip,
        "role": ctx.role,
        "is_admin": ctx.is_admin,
        "internal": ctx.internal,
        "clearance": ctx.clearance,
        "clearance_active": ctx.clearance_active,
    }


def context_for(store: Store, project_id: str, requester: dict[str, Any]) -> Any:
    """The :class:`~ontology.web.projects.ProjectContext` a queued run's requester had."""
    from ontology.web.projects import ProjectContext

    known = {
        k: requester[k]
        for k in (
            "actor",
            "user_id",
            "via",
            "ip",
            "role",
            "is_admin",
            "internal",
            "clearance",
            "clearance_active",
        )
        if k in requester
    }
    return ProjectContext(store=store.project(project_id), **known)


# --- queue mode ------------------------------------------------------------------------


def enqueue(
    store: Store,
    kind: str,
    request: dict[str, Any],
    *,
    project: str,
) -> Run:
    """Insert *request* as a ``queued`` run of *project* (one waits per project:
    :class:`~ontology.store.shared.QueueBusy`) and return the row."""
    return store.enqueue_run(
        kind=kind, project_id=project, params=request, resume=bool(request.get("resume"))
    )


def execute(
    store: Store,
    settings: Settings,
    run: Run,
    *,
    jobs: Callable[[], dict[str, JobFn]] = default_jobs,
    api: Any = None,
    stop: threading.Event | None = None,
    engine_lease: Any = None,
    seq: int = 1,
) -> Run | None:
    """Run the claimed row *run* (``status running``, owner = this process) to its end and
    return the row as it ended. The call is rebuilt from ``run.params["request"]``; the
    run executes in a thread of its own named for the log capture, while this thread
    watches *stop* (a stop request ends the run ``failed``, ``worker_stopped``, at its next
    step: resumable). *engine_lease* is the global build gate the worker already holds."""
    request = dict(run.params.get("request") or {})
    kind = run.kind
    if kind not in RUN_KINDS:
        store.update_run(run.id, status="failed", error=f"unknown run kind {kind!r}")
        return store.get_run(run.id)
    project = run.project_id
    if stop is not None and stop.is_set():
        # SIGTERM came between the claim and the first step: nothing ran, so the row goes
        # back to the queue (owner cleared) instead of ending failed
        if store.requeue_claimed_run(run.id):
            logger.info("worker stopping: run %s put back to the queue", run.id)
        return store.get_run(run.id)
    job = JobRun(
        settings,
        kind,
        run.id,
        thread_name=f"ontology-run-{seq}-{kind}",
        project=project,
        owner_id=store.owner_id,
        jobs=jobs,
        adopt=run.id,
    )
    call = call_for(kind, request, settings, project)
    after: Callable[[str], None] | None = None
    if api is not None and not request.get("replay"):  # a sample try has no hooks inline
        ctx = context_for(store, project, request.get("requester") or {})
        after = lambda run_id: after_run(api, ctx, kind, run_id)  # noqa: E731

    def body() -> None:
        from ontology.engine import jobs as engine_jobs

        token = engine_jobs.preheld_engine.set(engine_lease)
        try:
            job.run(call, after)
        finally:
            engine_jobs.preheld_engine.reset(token)

    thread = threading.Thread(target=body, name=job.thread_name, daemon=True)
    thread.start()
    while thread.is_alive():
        thread.join(0.2)
        if stop is not None and stop.is_set() and not job.cancel.is_set():
            job.stop_reason = "worker_stopped"
            job.cancel.set()
    return store.get_run(run.id)


__all__ = [
    "DEFAULT_PROJECT_ID",
    "RUN_KINDS",
    "JobRun",
    "RunCancelled",
    "RunLogHandler",
    "TrackingStore",
    "after_run",
    "call_for",
    "context_for",
    "default_jobs",
    "enqueue",
    "execute",
    "is_top_step",
    "request_of",
    "requester_of",
]
