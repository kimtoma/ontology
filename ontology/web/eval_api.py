# SPDX-License-Identifier: MIT
"""Batch evaluation of the claim check: a project's evaluation set (labelled claims) and
runs of the whole set against the latest revision.

A run is a person's action (it counts against no agent token). It runs in a background
thread of the service: the items one after the other through
:func:`ontology.web.verify_api.verify_claim` (each makes at most one model call; the LLM
response cache applies), ``done`` counting up per item. One run per project at a time. A
``running`` row left by a restarted service is closed as failed (``interrupted``) the
next time the project's runs are read or started. Scoring: :mod:`ontology.ontology.evaluation`.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from ontology import publishing
from ontology.ontology import evaluation as core
from ontology.store.evaluation import MAX_ITEMS, DuplicateClaim, RunInProgress, SetFull, new_run_id

logger = logging.getLogger("ontology.eval")

MAX_IMPORT = 500
#: A run stops as failed after this many items in a row whose check could not run at all
#: (a provider that is down would otherwise burn through the whole set).
MAX_CONSECUTIVE_ERRORS = 5


class _Jobs:
    """The runs this process works on: ``run id -> (cancel event, thread)``."""

    def __init__(self) -> None:
        self.lock = threading.RLock()  # a finishing run keeps it while it starts its follow-up
        self.live: dict[str, tuple[threading.Event, threading.Thread | None]] = {}

    def ids(self) -> set[str]:
        with self.lock:
            return set(self.live)


#: How often a run of the shared store refreshes its heartbeat (the TTL is 120 s).
EVAL_BEAT_S = 30.0


def _beat(view: Any, stop: threading.Event) -> None:
    """Refresh the heartbeat of this process's running evaluation runs until *stop*; a
    failure is logged, never swallowed silently."""
    failures = 0
    while not stop.wait(EVAL_BEAT_S):
        try:
            view.heartbeat_runs()
            failures = 0
        except Exception as exc:  # noqa: BLE001 - the store may be unreachable for a moment
            failures += 1
            logger.warning("evaluation heartbeat failed (%d in a row): %s", failures, exc)


def jobs_of(api: Any) -> _Jobs:
    found = getattr(api, "_eval_jobs", None)
    if found is None:
        found = api._eval_jobs = _Jobs()
    return found


def wait_runs(api: Any, timeout: float = 30.0) -> bool:
    """Wait until no evaluation run of *api* is working (tests, the CLI in-process)."""
    jobs, end = jobs_of(api), time.monotonic() + timeout
    while jobs.ids():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


#: How long a worker that is leaving waits for the automatic evaluation that follows its
#: run (a build or apply) before it cancels it.
EVAL_DRAIN_S = 600.0


def drain(
    api: Any, root: Any, stop: threading.Event | None = None, timeout: float | None = None
) -> list[str]:
    """Let the evaluation runs this process works on finish (at most *timeout*, default
    :data:`EVAL_DRAIN_S`); a stop request (SIGTERM) or the timeout cancels them instead,
    each with a reason on its row (``worker_stopped`` / ``evaluation_timeout``), so none is
    left ``running`` for the stale sweep. *root*: the shared store. The ids not finished."""
    jobs = jobs_of(api)
    end = time.monotonic() + (EVAL_DRAIN_S if timeout is None else timeout)
    while jobs.ids():
        if (stop is not None and stop.is_set()) or time.monotonic() > end:
            break
        time.sleep(0.05)
    left = sorted(jobs.ids())
    if not left:
        return []
    reason = (
        "worker_stopped: the worker was stopped before the evaluation finished"
        if stop is not None and stop.is_set()
        else "evaluation_timeout: the worker did not wait any longer for the evaluation"
    )
    with jobs.lock:
        for run_id in left:
            entry = jobs.live.get(run_id)
            if entry is not None:
                entry[0].set()
    wait_runs(api, 15.0)  # a cancelled run ends itself at its next item
    root.end_own_eval_runs(left, reason)
    return left


def _row(item: dict[str, Any], found: dict[str, Any] | None, model: Any, ms: int) -> dict[str, Any]:
    base = {"item_id": item["id"], "claim": item["claim"], "expected": item["expected"], "ms": ms}
    if found is None:
        return {
            **base,
            "verdict": "error",
            "reason": "check_failed",
            "citations": [],
            "fabricated": 0,
        }
    cites = found.get("citations") or []
    bad = core.fabricated(cites, model) if model is not None else []
    return {
        **base,
        "verdict": found["verdict"],
        "reason": (found.get("reason") or "")[:60],
        "citations": cites,
        "fabricated": len(bad),
        "model_called": found.get("model_called", False),
    }


def refused_audit(api: Any, ctx: Any, revision: int) -> Callable[[], None]:
    """What a run calls once when grade routing refuses its model (one audit row)."""

    def record() -> None:
        from ontology import model_route

        # the grade of the revision the run scored (the published one with approval on)
        grade = model_route.data_grade(ctx.store, api.settings, revision=revision)
        ctx.audit_refusal(api.settings, grade, "model_not_allowed", "eval")

    return record


def begin(api: Any, ctx: Any, revision: int, *, follow: tuple[int, ...] = ()) -> dict[str, Any]:
    """Register and start an evaluation run of *revision* for the project of *ctx*: 400
    ``no_items``, 409 ``run_in_progress`` (ApiError). When it ends without being cancelled
    the runs of *follow* (revisions) are started one after the other. Returns the run row."""
    from ontology.web.api import ApiError

    jobs = jobs_of(api)
    store = ctx.store.evaluation()
    with jobs.lock:  # a run being started registers under this lock before it commits
        store.sweep(set(jobs.live))
    total = len(store.list_items())
    if total == 0:
        raise ApiError(400, "no_items", "the evaluation set is empty")
    run_id = new_run_id()
    cancel = threading.Event()
    # Register before the row is committed: a concurrent sweep must see the run as live.
    with jobs.lock:
        jobs.live[run_id] = (cancel, None)
        try:
            run = store.start_run(revision, total, ctx.actor, run_id=run_id)
        except RunInProgress as exc:
            jobs.live.pop(run_id, None)
            raise ApiError(
                409,
                "run_in_progress",
                "an evaluation run is already running",
                run_id=exc.run_id,
            ) from exc
        except BaseException:
            jobs.live.pop(run_id, None)
            raise

        def chain() -> None:
            if not follow or cancel.is_set():
                return
            try:
                begin(api, ctx, follow[0], follow=follow[1:])
            except Exception as exc:  # noqa: BLE001 - a follow-up never fails the finished run
                logger.info("follow-up evaluation of r%s not started (%s)", follow[0], exc)

        thread = threading.Thread(
            target=execute,
            args=(api, ctx.store, run_id, revision, cancel, refused_audit(api, ctx, revision)),
            kwargs={"then": chain},
            name=f"eval-{run_id}",
            daemon=True,
        )
        jobs.live[run_id] = (cancel, thread)
    thread.start()
    ctx.audit("eval.run.start", target=run["id"], detail={"revision": revision, "total": total})
    return run


def auto_evaluate(api: Any, ctx: Any, run_id: str) -> None:
    """After a build or apply run of a project with publish approval on: when it made a
    candidate and the project has evaluation items, evaluate the candidate (then the
    published revision when it has no succeeded run yet). Never raises, never waits."""
    from ontology.web.api import ApiError

    try:
        st = publishing.state(ctx.store)
        if not st.approval or st.candidate is None:
            return
        snap = ctx.store.get_snapshot(st.candidate, with_model=False)
        if snap is None or snap.run_id != run_id:
            return
        store = ctx.store.evaluation()
        if not store.list_items():
            return
        follow: tuple[int, ...] = ()
        if st.published is not None and store.latest_run(st.published, "succeeded") is None:
            follow = (st.published,)
        try:
            begin(api, ctx, st.candidate, follow=follow)
        except ApiError as exc:
            logger.info("automatic evaluation of r%s skipped (%s)", st.candidate, exc.error)
    except Exception:  # noqa: BLE001 - a follow-up must never fail the build or apply
        logger.warning("automatic evaluation failed to start", exc_info=True)


def execute(
    api: Any,
    view: Any,
    run_id: str,
    revision: int,
    cancel: threading.Event,
    on_refused: Callable[[], None] | None = None,
    then: Callable[[], None] | None = None,
) -> None:
    """The body of a run (blocking). Never raises: the run ends succeeded, failed or
    cancelled. *on_refused* is called once, when grade routing refuses the model."""
    from ontology.web.verify_api import llm_of, make_judge, verify_claim

    store = view.evaluation()
    jobs = jobs_of(api)
    rows: list[dict[str, Any]] = []
    held = False
    shared = bool(view.shared)  # several processes: heartbeat, and a cancel set elsewhere
    stop_beat = threading.Event()
    if shared:
        threading.Thread(
            target=_beat, args=(view, stop_beat), name=f"eval-beat-{run_id}", daemon=True
        ).start()

    def finish(*args: Any, **kwargs: Any) -> None:
        # From the moment the row ends until the follow-up run is registered, the jobs lock
        # is held: a manual start cannot take the one-run slot in that gap, and a waiter
        # (wait_runs) cannot see an idle project between a run and its follow-up.
        nonlocal held
        if not held:
            jobs.lock.acquire()
            held = True
        store.finish_run(*args, **kwargs)

    try:
        items = store.list_items()
        try:
            _, model = api.snapshot(revision, project=view)
        except Exception:  # fabricated-citation check unavailable: the run still scores
            model = None
        judge = make_judge(llm_of(api, view, revision))
        streak = 0
        refused = False
        for item in items:
            if cancel.is_set() or (shared and store.cancel_requested(run_id)):
                finish(run_id, "cancelled", metrics=core.score(rows))
                return
            started = time.monotonic()
            found: dict[str, Any] | None
            try:
                found = verify_claim(api, view, item["claim"], revision=revision, judge=judge)
                # a provider failure comes back as a not_found with this reason
                reason = found.get("reason")
                streak = streak + 1 if reason in ("model_error", "model_not_allowed") else 0
                if reason == "model_not_allowed" and not refused:
                    refused = True  # one audit row per run, not per item
                    if on_refused is not None:
                        try:
                            on_refused()
                        except Exception:  # noqa: BLE001 - the audit must not end the run
                            logger.warning("model refusal audit failed", exc_info=True)
            except Exception as exc:  # the check could not run: scored as an error
                logger.warning("evaluation item failed (%s)", type(exc).__name__)
                found, streak = None, streak + 1
            row = _row(item, found, model, int((time.monotonic() - started) * 1000))
            rows.append(row)
            store.record_result(run_id, row)
            if streak >= MAX_CONSECUTIVE_ERRORS:
                finish(
                    run_id,
                    "failed",
                    metrics=core.score(rows),
                    error=f"{streak} claim checks in a row could not run",
                )
                return
        metrics = core.score(rows)
        metrics["passed"] = core.passed(metrics)
        finish(run_id, "succeeded", metrics=metrics)
    except Exception as exc:  # pragma: no cover - defensive: never leave a run 'running'
        logger.exception("evaluation run failed")
        finish(run_id, "failed", metrics=core.score(rows), error=type(exc).__name__)
    finally:
        stop_beat.set()
        try:
            if not held:
                jobs.lock.acquire()
                held = True
            if then is not None:
                then()  # registers the follow-up run (re-entrant lock) before this one leaves
            jobs.live.pop(run_id, None)
        finally:
            if held:
                jobs.lock.release()


def sample_eval_sets(api: Any, ctx: Any, requested: Any = None) -> list[str]:
    """The sample sets whose claims to import: *requested* (400 ``unknown_sample_set`` when it
    has no evaluation set), else every registered sample set that has one, else ``hanbit``."""
    from ontology import onboarding
    from ontology.web.api import ApiError

    if requested is not None:
        if not isinstance(requested, str) or requested not in core.SAMPLE_EVAL_SETS:
            raise ApiError(
                400,
                "unknown_sample_set",
                f"no evaluation set for {str(requested)[:40]!r} "
                f"(choose one of: {', '.join(core.SAMPLE_EVAL_SETS)})",
            )
        return [requested]
    registered = [
        s["set"]
        for s in onboarding.list_sample_sets(api.settings, ctx.store)
        if s["registered"] and s["set"] in core.SAMPLE_EVAL_SETS
    ]
    return registered or ["hanbit"]


def add_eval_routes(router: Any, api: Any, ctx_dep: Any) -> None:
    from fastapi import Body, Depends

    from ontology.web.api import ApiError
    from ontology.web.projects import ProjectContext

    Ctx = Depends(ctx_dep)  # noqa: N806 - a dependency marker shared by the handlers
    jobs = jobs_of(api)

    def store_of(ctx: ProjectContext) -> Any:
        return ctx.store.evaluation()

    def swept(ctx: ProjectContext) -> Any:
        """The project's eval store after closing runs no job of this process works on."""
        store = store_of(ctx)
        with jobs.lock:  # a run being started registers under this lock before it commits
            store.sweep(set(jobs.live))
        return store

    def import_into(ctx: ProjectContext, raw: list[Any]) -> dict[str, Any]:
        good: list[dict[str, str]] = []
        origin: list[int] = []
        invalid: list[dict[str, Any]] = []
        for i, entry in enumerate(raw):
            try:
                good.append(core.clean_item(entry))
                origin.append(i)
            except ValueError as exc:
                invalid.append({"index": i, "detail": str(exc)})
        store = store_of(ctx)
        made = store.import_items(good, ctx.actor)
        for pos in made["overflow"]:
            invalid.append(
                {
                    "index": origin[pos],
                    "code": "set_full",
                    "detail": f"the evaluation set is full ({MAX_ITEMS} items)",
                }
            )
        invalid.sort(key=lambda e: e["index"])
        return {
            "added": made["added"],
            "skipped": made["skipped"],
            "invalid": invalid,
            "count": len(store.list_items()),
        }

    @router.get("/eval/items")
    def list_items(ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("playground.ask")
        items = store_of(ctx).list_items()
        return {"items": items, "count": len(items)}

    @router.post("/eval/items", status_code=201)
    def add_item(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("playground.manage")
        try:
            item = core.clean_item(body)
        except ValueError as exc:
            raise ApiError(400, "invalid_item", str(exc)) from exc
        try:
            made = store_of(ctx).add_item(item["claim"], item["expected"], item["note"], ctx.actor)
        except DuplicateClaim as exc:
            raise ApiError(409, "duplicate_claim", "this claim is already in the set") from exc
        except SetFull as exc:
            raise ApiError(
                409, "set_full", f"the evaluation set is full ({MAX_ITEMS} items)"
            ) from exc
        # the id and the verdict enum only: the claim and the note are project content
        ctx.audit("eval.item.add", target=made["id"], detail={"expected": made["expected"]})
        return made

    @router.post("/eval/items/import")
    def import_items(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("playground.manage")
        raw = body.get("items")
        if not isinstance(raw, list):
            raise ApiError(400, "invalid_request", "items must be a list")
        if len(raw) > MAX_IMPORT:
            raise ApiError(400, "too_many_items", f"at most {MAX_IMPORT} items per call")
        out = import_into(ctx, raw)
        ctx.audit(
            "eval.item.import",
            detail={
                "added": out["added"],
                "skipped": out["skipped"],
                "invalid": len(out["invalid"]),
            },
        )
        return out

    @router.delete("/eval/items/{item_id}")
    def delete_item(item_id: str, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("playground.manage")
        if not store_of(ctx).delete_item(item_id):
            raise ApiError(404, "unknown_item", f"no item {item_id[:80]!r}")
        ctx.audit("eval.item.delete", target=item_id[:80])
        return {"deleted": item_id}

    @router.post("/eval/sample")
    def load_sample(
        body: dict[str, Any] | None = Body(default=None), ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        """The labelled claims of a sample set (duplicates skipped): the body's ``set``, else
        the registered sample sets', else hanbit's 40 claims."""
        ctx.require("playground.manage")
        names = sample_eval_sets(api, ctx, (body or {}).get("set"))
        raw: list[Any] = []
        for name in names:
            raw += core.load_claims(core.sample_path(name))
        out = import_into(ctx, raw)
        ctx.audit(
            "eval.item.import", detail={"source": "sample", "sets": names, "added": out["added"]}
        )
        return out

    @router.post("/eval/runs", status_code=202)
    def start_run(
        body: dict[str, Any] | None = Body(default=None), ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        """Score a revision: the one consumers read (the latest, or the published one with
        approval on). With approval on the body's ``revision`` may also name the newest
        candidate (to compare it with the published one by hand)."""
        ctx.require("playground.manage")
        swept(ctx)
        # the revision consumers read: the latest, or the published one with approval on
        head = publishing.served_head(ctx.store)
        revision = head.revision if head is not None else None
        asked = (body or {}).get("revision")
        st = publishing.state(ctx.store) if asked is not None else None
        if st is not None and st.approval:  # with approval off the field is ignored, as ever
            allowed = {st.published, st.candidate} - {None}
            if isinstance(asked, bool) or asked not in allowed:
                raise ApiError(
                    400,
                    "invalid_revision",
                    "revision must be the published revision or the newest candidate "
                    "(publish approval on)",
                )
            revision = asked
        if revision is None:
            raise ApiError(400, "not_built", "build the project first: there is no revision")
        return {"run": begin(api, ctx, revision)}

    @router.get("/eval/runs")
    def list_runs(ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("playground.ask")
        return {"runs": swept(ctx).list_runs()}

    @router.get("/eval/runs/{run_id}")
    def get_run(run_id: str, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("playground.ask")
        store = swept(ctx)
        run = store.get_run(run_id)
        if run is None:
            raise ApiError(404, "unknown_run", f"no run {run_id[:80]!r}")
        results = store.results(run_id)
        prev = store.previous_succeeded(run)
        before = {r["item_id"]: r["verdict"] for r in store.results(prev["id"])} if prev else {}
        changed = 0
        for r in results:
            r["correct"] = r["verdict"] == r["expected"]
            r["previous_verdict"] = before.get(r["item_id"])
            r["changed"] = (
                r["previous_verdict"] is not None and r["previous_verdict"] != r["verdict"]
            )
            changed += r["changed"]
        return {
            "run": run,
            "results": results,
            "previous_run_id": prev["id"] if prev else None,
            "previous_metrics": prev["metrics"] if prev else None,
            "changed": changed,
        }

    @router.post("/eval/runs/{run_id}/cancel")
    def cancel_run(run_id: str, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("playground.manage")
        store = swept(ctx)
        run = store.get_run(run_id)
        if run is None:
            raise ApiError(404, "unknown_run", f"no run {run_id[:80]!r}")
        if run["status"] != "running":
            raise ApiError(409, "not_running", f"the run is {run['status']}")
        with jobs.lock:
            live = jobs.live.get(run_id)
        if live is not None:
            live[0].set()
        elif ctx.store.shared:  # another process works on it: it sees the flag at its next item
            store.request_cancel(run_id)
        ctx.audit("eval.run.cancel", target=run_id)
        return {"run": store.get_run(run_id)}
