# SPDX-License-Identifier: MIT
"""The worker loop of queue mode (``onto worker``): claim queued runs and run them.

Queue mode (``ONTOLOGY_RUN_MODE=queue``, ``ONTOLOGY_STORE=postgres``) means the service
only *queues* a build, export or apply (a ``queued`` row of ``runs``); this process runs it.

Per cycle: when a run waits, take the installation-wide build gate (the ``*engine*`` lease
that every build, export and apply holds) FIRST, then claim the oldest queued run with
``FOR UPDATE SKIP LOCKED`` (owner, heartbeat, ``running``) and hand it to
:func:`ontology.engine.runner.execute` together with the gate it already holds, so no other
worker can claim a run it could not start. A busy gate means: nothing is claimed, sleep,
retry. The engine's own limit (one build per installation) is unchanged.

A worker that dies leaves its run ``running`` with a heartbeat that stops; the shared-mode
stale rule (:func:`ontology.engine.jobs.stale_reason`) fails it, nothing restarts it, and
the user resumes it (``onto build --resume``, which queues again). ``SIGTERM`` finishes the
current step, marks the run ``failed`` (``worker_stopped``: resumable) and exits 0.
"""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Callable
from contextlib import ExitStack
from typing import Any

from ontology.config import Settings
from ontology.engine import runner
from ontology.engine.jobs import ENGINE_LEASE, reap_stale_runs, setup_job_logging, short_error
from ontology.store.db import SourceBusy, Store

logger = logging.getLogger("ontology.engine.worker")

#: Seconds between the "a worker is alive" beats (``onto doctor`` warns after two minutes).
BEAT_S = 30.0


#: Consecutive failed cycles after which the worker gives up (a transient store error is
#: retried, an error that never goes away is not hidden behind an endless quiet loop).
MAX_CYCLE_FAILURES = 5


class WorkerError(RuntimeError):
    """The worker cannot run with these settings."""


class WorkerFailed(WorkerError):
    """:data:`MAX_CYCLE_FAILURES` cycles in a row raised: the last error is the cause."""


def check_settings(settings: Settings) -> None:
    """A worker needs the shared store and queue mode (:class:`WorkerError` otherwise)."""
    if settings.store_backend != "postgres" or settings.run_mode != "queue":
        raise WorkerError(
            "onto worker needs ONTOLOGY_STORE=postgres and ONTOLOGY_RUN_MODE=queue "
            f"(now ONTOLOGY_STORE={settings.store_backend}, ONTOLOGY_RUN_MODE={settings.run_mode})"
        )


def _make_api(settings: Settings) -> Any:
    """The service state the after-run hooks need (audit, automatic evaluation)."""
    from ontology.web.api import Api

    api = Api(settings)
    try:
        from ontology.web.providers.router import Registry

        api.providers = Registry(settings)
    except Exception:  # noqa: BLE001 - an evaluation then reports the provider as not ready
        logger.warning("worker: the chat provider registry could not be built", exc_info=True)
    return api


def work(
    settings: Settings,
    *,
    once: bool = False,
    poll: float = 2.0,
    stop: threading.Event | None = None,
    jobs: Callable[[], dict[str, Any]] = runner.default_jobs,
    api: Any = None,
    echo: Callable[[str], None] = lambda _m: None,
) -> int:
    """Run queued runs until *stop* is set. With *once*: at most one run, and return when
    the queue is empty or the engine busy. Returns how many runs this call executed."""
    check_settings(settings)
    stop = stop or threading.Event()
    setup_job_logging(settings)
    store = Store.for_settings(settings)
    api = api if api is not None else _make_api(settings)
    beat_stop = threading.Event()
    store.worker_beat()

    def beat() -> None:
        while not beat_stop.wait(BEAT_S):
            try:
                store.worker_beat()
            except Exception:  # noqa: BLE001 - the next beat retries
                logger.warning("worker beat failed", exc_info=True)

    threading.Thread(target=beat, name="ontology-worker-beat", daemon=True).start()
    executed = 0
    try:
        failures = 0
        while not stop.is_set():
            try:
                try:
                    reap_stale_runs(store, None)  # a dead worker's run ends failed, never restarts
                except Exception:  # noqa: BLE001 - a sweep must never stop the worker
                    logger.warning("worker: stale run sweep failed", exc_info=True)
                close_orphans(store, echo)  # at the start of the loop and after each job
                claimed = _cycle(store, settings, executed, stop, jobs, api, echo)
            except Exception as exc:  # noqa: BLE001 - a transient store error is retried
                failures += 1
                logger.error(
                    "worker: cycle failed (%d of %d in a row): %s",
                    failures,
                    MAX_CYCLE_FAILURES,
                    short_error(exc),
                    exc_info=exc,
                )
                if failures >= MAX_CYCLE_FAILURES:
                    raise WorkerFailed(
                        f"the worker stopped after {failures} failed cycles in a row; "
                        f"last error: {short_error(exc)}"
                    ) from exc
                stop.wait(poll)  # the orphan sweep of the next cycle closes a claimed row
                continue
            failures = 0
            if claimed == "ran":
                executed += 1
                if once:
                    break
                continue
            if once:
                break  # nothing queued, or the engine is busy: nothing was claimed
            stop.wait(poll)
    finally:
        beat_stop.set()
        # the automatic evaluation after a run lives in this process: wait for it (bounded),
        # or cancel it with a reason -- never leave it for the stale sweep
        try:
            from ontology.web import eval_api

            left = eval_api.drain(api, store, stop)
            if left:
                logger.warning("worker: evaluation run(s) %s did not finish: cancelled", left)
        except Exception:  # noqa: BLE001 - leaving must not raise
            logger.warning("worker: draining the evaluation runs failed", exc_info=True)
    return executed


def close_orphans(store: Store, echo: Callable[[str], None] = lambda _m: None) -> list[str]:
    """Fail the ``running`` rows this worker's own owner id holds that no job of it is
    running (the sweep above never judges its own owner, so one would block the engine for
    good): ``worker_orphan``. Called only between jobs, when none is current."""
    try:
        ids = store.close_own_orphans("worker_orphan")
    except Exception:  # noqa: BLE001 - housekeeping must never stop the worker
        logger.warning("worker: orphan sweep failed", exc_info=True)
        return []
    for run_id in ids:
        logger.warning("worker: closed run %s left running by this worker (worker_orphan)", run_id)
        echo(f"closed orphaned run {run_id}")
    return ids


def _cycle(
    store: Store,
    settings: Settings,
    executed: int,
    stop: threading.Event,
    jobs: Callable[[], dict[str, Any]],
    api: Any,
    echo: Callable[[str], None],
) -> str:
    """One look at the queue: ``"ran"`` (a run was claimed and executed), ``"idle"``
    (nothing queued), ``"busy"`` (the engine gate is held elsewhere: nothing claimed)."""
    if stop.is_set() or not store.queued_runs():
        return "idle"
    with ExitStack() as stack:
        try:
            lease = stack.enter_context(
                store.lease([ENGINE_LEASE], "worker", project_id=store.default_project_id)
            )
        except SourceBusy:
            return "busy"
        if stop.is_set():  # SIGTERM between the loop check and the claim: claim nothing
            return "idle"
        run = store.claim_queued_run()
        if run is None:
            return "idle"
        echo(f"claimed {run.kind} run {run.id} of project {run.project_id}")
        logger.info("worker claimed %s run %s", run.kind, run.id)
        ended = runner.execute(
            store,
            settings,
            run,
            jobs=jobs,
            api=api,
            stop=stop,
            engine_lease=lease,
            seq=executed + 1,
        )
        echo(f"{run.kind} run {run.id}: {ended.status if ended else 'unknown'}")
        return "ran"


def install_signal_handlers(stop: threading.Event) -> None:
    """``SIGTERM`` / ``SIGINT`` set *stop*: the current run stops at its next step."""

    def handler(_signo: int, _frame: Any) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGINT, handler)
