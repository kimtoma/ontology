# SPDX-License-Identifier: MIT
"""Background run manager for the web API (``POST /api/runs``).

Each run executes one of the CLI job functions (``build.run_build``,
``export_job.run_export``, ``apply.run_apply``) in its own
thread, so runs started from the UI persist exactly
like CLI runs (``runs``/``steps`` rows, ``<home>/logs/jobs.log``).

- One active run per project: an in-process lock on the project's key (``(project id,
  WORKSPACE)``; a source operation on ``(project id, source)``), on top of the jobs' own
  store lease (``Store.lease`` via ``jobs.hold_sources``, atomic across processes, so it
  also sees CLI runs and ``source rm``).
- The v1 global build gate: one build, export or apply at a time across all projects
  (the installation has one engine backend). A run of another project while one runs is
  refused (409), never queued; the jobs hold the same gate across processes
  (``jobs.hold_engine``).
- :meth:`RunManager.claim_idle` (a restart, a sample load) is installation-wide: it
  needs nothing at all active and holds every project until
  :meth:`RunManager.release_idle`.
- The run id is known only once the job has created (or resumed) its run row, so the job
  gets a :class:`TrackingStore` that reports it; :meth:`RunManager.start` waits for that
  (or for the job failing its pre-checks, which is returned as an error).
- Per-run log: a root logging handler that keeps the records emitted by the run's thread
  (and the extraction pool threads it starts) and writes them to
  ``<home>/logs/runs/<run_id>.log``, which the SSE endpoint tails (shared mode: rows of
  ``run_logs`` in the store instead, any node can read them; :mod:`ontology.web.runlog`).
- Cancel is best effort: a flag checked when the next top-level step starts.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ontology.config import Settings
from ontology.engine import runner
from ontology.engine.build import WORKSPACE_LEASE
from ontology.engine.jobs import ENGINE_LEASE
from ontology.engine.runner import (  # noqa: F401 - re-exported: the names tests and callers know
    TOP_STEPS,
    RunCancelled,
    TrackingStore,
    default_jobs,
    is_top_step,
)
from ontology.engine.runner import RunLogHandler as _RunLogHandler  # noqa: F401
from ontology.store.db import DEFAULT_PROJECT_ID, Store

logger = logging.getLogger("ontology.web.runs")

RUN_KINDS: tuple[str, ...] = runner.RUN_KINDS
#: The run manager's key for project-wide runs (build, export, apply), per project.
WORKSPACE = "*workspace*"
#: The "project" of an installation-wide :meth:`RunManager.claim_idle`.
ALL_PROJECTS = "*"
#: The run kinds behind the global build gate (every run kind of the manager).
GATED_KINDS: frozenset[str] = frozenset(RUN_KINDS)
RUN_ID_RE = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")
#: How long ``start`` waits for the job to create its run row.
START_TIMEOUT_S = 60.0


class RunStartError(RuntimeError):
    def __init__(self, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def run_log_path(settings: Settings, run_id: str) -> Path:
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError(f"invalid run id {run_id!r}")
    return settings.logs_dir / "runs" / f"{run_id}.log"


@dataclass
class _Active:
    source: str
    kind: str
    thread_name: str
    project: str = DEFAULT_PROJECT_ID
    run_id: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    started: threading.Event = field(default_factory=threading.Event)
    error: str | None = None
    error_status: int = 400


JobFn = runner.JobFn


class RunManager:
    def __init__(
        self,
        settings: Settings,
        jobs: Callable[[], dict[str, JobFn]] = default_jobs,
        *,
        default_project: str = DEFAULT_PROJECT_ID,
        owner_id: str | None = None,
    ) -> None:
        from ontology.store import db as store_db

        self.settings = settings
        #: who holds this manager's runs and claims in the store (shared mode):
        #: ``<host>:<pid>:<process start uuid>``
        self.owner_id = owner_id or store_db.PROCESS_OWNER
        self._jobs = jobs
        #: the project a call without ``project=`` means
        self.default_project = default_project
        self._lock = threading.Lock()
        #: ``(project id, source or WORKSPACE)`` -> the run or claim holding it
        self._by_source: dict[tuple[str, str], _Active] = {}
        self._by_run: dict[str, _Active] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._seq = 0
        self._shared_store: Store | None = None
        self._claims = _SharedClaims(self)

    @property
    def queued_mode(self) -> bool:
        """Do runs go to a worker (``ONTOLOGY_RUN_MODE=queue``) instead of a thread?"""
        return self.settings.run_mode == "queue"

    @property
    def shared(self) -> bool:
        """Is the store shared with other service processes (``ONTOLOGY_STORE=postgres``)?"""
        return self.settings.store_backend == "postgres"

    def claim_store(self) -> Store:
        """The store claims and leases of this manager live in (shared mode)."""
        if self._shared_store is None:
            self._shared_store = Store.for_settings(self.settings)
            self._shared_store.owner_id = self.owner_id
        return self._shared_store

    def _pid(self, project: str | None) -> str:
        return project or self.default_project

    def _global_claim(self) -> _Active | None:
        """An installation-wide :meth:`claim_idle` (caller holds the lock)."""
        return next((a for (p, _), a in self._by_source.items() if p == ALL_PROJECTS), None)

    def _holder(self, project: str, source: str) -> _Active | None:
        """What blocks *source* of *project* (caller holds the lock): its own entry, the
        project-wide one, or an installation-wide claim."""
        return (
            self._by_source.get((project, source))
            or self._by_source.get((project, WORKSPACE))
            or self._global_claim()
        )

    def _gate(self, project: str) -> _Active | None:
        """A run behind the global build gate in another project (caller holds the lock)."""
        return next(
            (
                a
                for a in self._by_source.values()
                if a.thread_name and a.kind in GATED_KINDS and a.project != project
            ),
            None,
        )

    # --- queries ----------------------------------------------------------------

    def active_source(self, source: str, *, project: str | None = None) -> _Active | None:
        """The run holding *source* of *project* (None = the default project): its own,
        or a project-wide build/export/apply, or an installation-wide claim."""
        with self._lock:
            held = self._holder(self._pid(project), source)
        if held is None and self.shared:
            held = self._claims.holder_of(self._pid(project), source)
        return held

    def busy(self, *, project: str | None = None) -> _Active | None:
        """Any run or claim this service holds (None when idle); with *project*, only
        that project's (and installation-wide claims). In shared mode also what another
        process holds (the store's lease rows)."""
        with self._lock:
            if project is None:
                found = next(iter(self._by_source.values()), None)
            else:
                found = next(
                    (a for (p, _), a in self._by_source.items() if p in (project, ALL_PROJECTS)),
                    None,
                )
        if found is None and self.shared:
            found = self._claims.busy(project)
        return found

    def is_managed(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._by_run

    def join(self, run_id: str, timeout: float | None = None) -> None:
        thread = self._threads.get(run_id)
        if thread is not None:
            thread.join(timeout)

    # --- start / cancel ---------------------------------------------------------

    def start(
        self,
        kind: str,
        source: str,
        call: Callable[[JobFn, Store], Any] | None = None,
        *,
        timeout: float = START_TIMEOUT_S,
        project: str | None = None,
        after: Callable[[str], None] | None = None,
        request: dict[str, Any] | None = None,
    ) -> str:
        """Start *call(job_fn, store)* for *source* of *project* (None = the default
        project) in a thread; return the run id. *after(run_id)* runs in the thread once the
        run is over (whatever its outcome), e.g. to audit how it ended. *store* is the whole (tracking) store:
        the call picks the project (``store.project(id)``). A run of another project
        behind the global build gate is a 409.

        *request* (:func:`ontology.engine.runner.request_of`) describes the job as data:
        *call* defaults to the call it rebuilds, and in queue mode (``ONTOLOGY_RUN_MODE=queue``)
        the run is queued for a worker instead of started here (:meth:`enqueue`); the
        returned id is then that of the ``queued`` row."""
        if kind not in RUN_KINDS:
            raise RunStartError(f"unknown run kind {kind!r}")
        pid = self._pid(project)
        if self.queued_mode and request is not None:
            return self.enqueue(kind, source, request, project=pid)
        if call is None:
            if request is None:
                raise RunStartError("a run needs a call or a request")
            call = runner.call_for(kind, request, self.settings, pid)
        key = (pid, source)
        if self.shared:  # what another node holds (the job's own leases are the final word)
            remote = self._claims.holder_of(pid, source)
            if remote is not None:
                raise RunStartError(
                    f"source {source!r} already has an active {remote.kind} run"
                    + (f" {remote.run_id}" if remote.run_id else ""),
                    status=409,
                )
        with self._lock:
            busy = self._by_source.get(key) or self._global_claim()
            if busy is not None:
                raise RunStartError(
                    f"source {source!r} already has an active {busy.kind} run"
                    + (f" {busy.run_id}" if busy.run_id else ""),
                    status=409,
                )
            gate = self._gate(pid) if kind in GATED_KINDS else None
            if gate is not None:
                raise RunStartError(
                    f"the engine already has an active {gate.kind} run"
                    + (f" {gate.run_id}" if gate.run_id else "")
                    + " of another project; one build, export or apply runs at a time",
                    status=409,
                )
            self._seq += 1
            active = _Active(
                source=source,
                kind=kind,
                thread_name=f"ontology-run-{self._seq}-{kind}",
                project=pid,
            )
            self._by_source[key] = active

        def on_run(run_id: str) -> None:
            with self._lock:
                active.run_id = run_id
                self._by_run[run_id] = active
                self._threads[run_id] = threading.current_thread()
            active.started.set()

        job = runner.JobRun(
            self.settings,
            kind,
            source,
            thread_name=active.thread_name,
            project=pid,
            owner_id=self.owner_id,
            jobs=self._jobs,
            on_run=on_run,
            cancel=active.cancel,
        )

        def body() -> None:
            try:
                job.run(call, after)
            finally:
                active.error, active.error_status = job.error, job.error_status
                active.started.set()
                with self._lock:
                    self._by_source.pop(key, None)
                    if active.run_id:
                        self._by_run.pop(active.run_id, None)

        thread = threading.Thread(target=body, name=active.thread_name, daemon=True)
        thread.start()
        if not active.started.wait(timeout):
            raise RunStartError(
                f"{kind} run for {source!r} did not start within {timeout:.0f}s", status=504
            )
        if active.run_id is None:
            raise RunStartError(
                active.error or f"{kind} run for {source!r} did not start",
                status=active.error_status,
            )
        return active.run_id

    def enqueue(
        self, kind: str, source: str, request: dict[str, Any], *, project: str | None = None
    ) -> str:
        """Queue the run *request* describes for a worker (queue mode); return the id of the
        ``queued`` row. Refused (409) while an upload, rename, delete or restart holds the
        project, and when the project already has a queued run (one waits per project)."""
        from ontology.store.shared import QueueBusy

        pid = self._pid(project)
        with self._lock:
            busy = self._holder(pid, source)
        if busy is None:
            busy = self._claims.claim_holder(pid)
        if busy is not None:
            raise RunStartError(
                f"source {source!r} already has an active {busy.kind} run"
                + (f" {busy.run_id}" if busy.run_id else ""),
                status=409,
            )
        from ontology.store.db import SourceBusy

        try:
            row = runner.enqueue(self.claim_store(), kind, request, project=pid)
        except SourceBusy as exc:  # a claim won the race
            raise RunStartError(
                f"source {source!r} already has an active "
                f"{exc.operation.removeprefix('claim:')} run",
                status=409,
            ) from exc
        except QueueBusy as exc:
            raise RunStartError(
                f"source {source!r} already has an active {exc.kind} run {exc.run_id}", status=409
            ) from exc
        return row.id

    def claim(self, source: str, kind: str, *, project: str | None = None) -> None:
        """Hold *source* of *project* for a non-run operation (an upload): runs and other
        claims get 409 until :meth:`release`."""
        pid = self._pid(project)
        with self._lock:
            busy = self._holder(pid, source)
            if busy is not None:
                raise RunStartError(f"source {source!r} is busy ({busy.kind})", status=409)
            self._by_source[(pid, source)] = _Active(
                source=source, kind=kind, thread_name="", project=pid
            )
        if self.shared:
            try:
                self._claims.claim(pid, source, kind)
            except BaseException:
                self._drop_local((pid, source))
                raise

    def _drop_local(self, key: tuple[str, str]) -> None:
        with self._lock:
            self._by_source.pop(key, None)

    def claim_idle(self, source: str, kind: str) -> None:
        """Like :meth:`claim`, but only when nothing at all (no run, no other claim, in
        any project) is active: the whole installation is held until :meth:`release_idle`."""
        with self._lock:
            busy = next(iter(self._by_source.values()), None)
            if busy is not None:
                raise RunStartError(f"the workspace is busy ({busy.kind})", status=409)
            self._by_source[(ALL_PROJECTS, source)] = _Active(
                source=source, kind=kind, thread_name="", project=ALL_PROJECTS
            )
        if self.shared:
            try:
                self._claims.claim_idle(source, kind)
            except BaseException:
                self._drop_local((ALL_PROJECTS, source))
                raise

    def _release_key(self, key: tuple[str, str]) -> None:
        with self._lock:
            active = self._by_source.get(key)
            released = active is not None and active.run_id is None and not active.thread_name
            if released:
                self._by_source.pop(key, None)
        if released and self.shared:
            self._claims.release(key)

    def release(self, source: str, *, project: str | None = None) -> None:
        """Release a :meth:`claim` on *source* of *project* (None = the default project).
        Never touches an installation-wide claim (:meth:`release_idle`)."""
        self._release_key((self._pid(project), source))

    def release_idle(self, source: str) -> None:
        """Release the installation-wide claim of that name (:meth:`claim_idle`) only: a
        project's claim of the same name (a rename) stays held."""
        self._release_key((ALL_PROJECTS, source))

    def cancel(self, run_id: str, *, project: str | None = None) -> bool:
        """Cancel a run: flag a run this service manages; in shared mode any other active
        run of *project* gets its ``cancel_requested`` set in the store (its owner stops at
        the next step, exactly like an in-memory cancel). False when there is no such run."""
        with self._lock:
            active = self._by_run.get(run_id)
        if active is not None:
            if project is not None and active.project != project:
                return False  # a run of another project is not this project's to cancel
            active.cancel.set()
            return True
        if self.shared:
            store = self.claim_store()
            if store.cancel_queued_run(run_id, project_id=project):
                return True  # waiting for a worker: it never runs
            return store.request_run_cancel(run_id, project_id=project)
        return False


#: The lease name behind a project-wide :meth:`RunManager.claim` (shared mode).
CLAIM_WORKSPACE_LEASE = "*claim:workspace*"
#: Seconds between the heartbeats of the claims this process holds (a third of the TTL).
CLAIM_BEAT_S = 40.0


class _SharedClaims:
    """:meth:`RunManager.claim` / ``claim_idle`` in shared mode: lease rows (owner, expiry by
    the database clock, a heartbeat while held), so another process sees them. The
    in-process dictionary stays the first check; this adds the cross-process one."""

    def __init__(self, manager: RunManager) -> None:
        self.m = manager
        self._tokens: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- what others hold -----------------------------------------------------------

    def holder_of(self, project: str, source: str) -> _Active | None:
        store = self.m.claim_store()
        for name in (source, WORKSPACE_LEASE, CLAIM_WORKSPACE_LEASE):
            row = store.lease_holder(name, project_id=project)
            if row is not None:
                return self._active(row, project, source)
        return self.busy(None, idle_only=True) or self._queued(project)

    def _queued(self, project: str | None) -> _Active | None:
        """A run waiting for a worker holds its project like a running one."""
        for run in self.m.claim_store().queued_runs(project):
            return _Active(
                source=WORKSPACE,
                kind=run.kind,
                thread_name="queued",
                project=run.project_id,
                run_id=run.id,
            )
        return None

    def claim_holder(self, project: str) -> _Active | None:
        """What stops a run being queued for *project*: a claim (upload, rename, delete,
        restart) of this or another node. A run (running or queued) does not."""
        store = self.m.claim_store()
        for row in store.live_leases():
            if not str(row["operation"]).startswith("claim:"):
                continue
            if row["project_id"] in (project, ALL_PROJECTS) or row["source_name"] == ENGINE_LEASE:
                return self._active(row, row["project_id"], row["source_name"])
        return None

    def busy(self, project: str | None, *, idle_only: bool = False) -> _Active | None:
        for row in self.m.claim_store().live_leases():
            is_claim = str(row["operation"]).startswith("claim:")
            if row["source_name"] == ENGINE_LEASE and not idle_only:
                # the engine gate is held under the default project's id whoever builds, so
                # it says nothing about *project*; an installation-wide claim does
                if project is None or is_claim:
                    return self._active(row, row["project_id"], row["source_name"])
                continue
            if idle_only:
                if row["source_name"] == ENGINE_LEASE and str(row["operation"]).startswith(
                    "claim:"
                ):
                    return self._active(row, row["project_id"], row["source_name"])
                continue
            if project is None or row["project_id"] in (project, ALL_PROJECTS):
                return self._active(row, row["project_id"], row["source_name"])
        return None if idle_only else self._queued(project)

    def _active(self, row: Any, project: str, source: str) -> _Active:
        kind = str(row["operation"]).removeprefix("claim:").split(" ")[0]
        run_id = None
        for run in self.m.claim_store().active_runs(project_id=project):
            run_id = run.id
            break
        return _Active(
            source=source, kind=kind, thread_name="remote", project=project, run_id=run_id
        )

    # --- taking and giving back -------------------------------------------------------

    def claim(self, project: str, source: str, kind: str) -> None:
        """Hold *source* of *project*. Refused while a run holds the workspace lease. A
        project-wide claim (rename, delete, unarchive) is a lease of its own name: those
        operations take ``*workspace*`` themselves afterwards."""
        from ontology.store.db import SourceBusy

        store = self.m.claim_store()
        # every check (an installation-wide claim, the workspace and project-wide leases,
        # source leases, active or queued runs) is the store's one decision, taken under its
        # write lock together with the insert: nothing is pre-checked out here
        name = CLAIM_WORKSPACE_LEASE if source == WORKSPACE else source
        try:
            token = store.acquire_leases([name], f"claim:{kind}", project_id=project)
        except SourceBusy as exc:
            raise RunStartError(
                f"source {source!r} is busy ({exc.operation.removeprefix('claim:')})", status=409
            ) from exc
        self._hold((project, source), token)

    def claim_idle(self, source: str, kind: str) -> None:
        from ontology.store.db import SourceBusy

        try:
            token = self.m.claim_store().claim_idle_lease(f"claim:{kind}")
        except SourceBusy as exc:
            raise RunStartError(
                f"the workspace is busy ({exc.operation.removeprefix('claim:')})", status=409
            ) from exc
        self._hold((ALL_PROJECTS, source), token)

    def release(self, key: tuple[str, str]) -> None:
        with self._lock:
            token = self._tokens.pop(key, None)
        if token is not None:
            try:
                self.m.claim_store().release_lease(token)
            except Exception:  # noqa: BLE001 - the lease expires by itself
                logger.warning("releasing the claim lease of %s failed", key, exc_info=True)

    def _hold(self, key: tuple[str, str], token: str) -> None:
        with self._lock:
            self._tokens[key] = token
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(
                    target=self._beat, name="ontology-claim-beat", daemon=True
                )
                self._thread.start()

    def _beat(self) -> None:
        failures = 0
        while not self._stop.wait(CLAIM_BEAT_S):
            with self._lock:
                held = dict(self._tokens)
                if not held:
                    self._thread = None
                    return
            try:
                store = self.m.claim_store()
                for key, token in held.items():
                    if not store.heartbeat_lease(token):
                        logger.error("the claim lease of %s was lost", key)
                failures = 0
            except Exception as exc:  # noqa: BLE001 - logged, retried at the next beat
                failures += 1
                logger.warning("claim heartbeat failed (%d in a row): %s", failures, exc)
