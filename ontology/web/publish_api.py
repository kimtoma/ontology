# SPDX-License-Identifier: MIT
"""Publish approval routes: the state the UI shows, publish the newest candidate, restore a
revision that was published before. The rules live in :mod:`ontology.publishing`; this
module maps them onto HTTP and the audit log."""

from __future__ import annotations

from typing import Any

from ontology import publishing
from ontology.publishing import Actor, PublishRefused

#: HTTP status of a refusal code (everything else is a 409)
REFUSAL_STATUS = {"own_candidate": 403}


def refusal_error(exc: PublishRefused) -> Any:
    from ontology.web.api import ApiError

    return ApiError(REFUSAL_STATUS.get(exc.code, 409), exc.code, str(exc))


def _headline(run: dict[str, Any]) -> dict[str, Any]:
    m = run.get("metrics") or {}
    return {
        "run_id": run["id"],
        "finished_at": run["finished_at"],
        "total": m.get("total"),
        "correct": m.get("correct"),
        "accuracy": m.get("accuracy"),
        "supported_precision": m.get("supported_precision"),
        "fabricated_citations": m.get("fabricated_citations"),
        "passed": m.get("passed"),
    }


def _score(store: Any, revision: int | None) -> dict[str, Any] | None:
    """The latest succeeded evaluation run of *revision* (its headline metrics) and the one
    running now; None when there is neither."""
    if revision is None:
        return None
    done = store.latest_run(revision, "succeeded")
    live = store.latest_run(revision, "running")
    if done is None and live is None:
        return None
    return {
        "succeeded": _headline(done) if done else None,
        "running": {"run_id": live["id"], "done": live["done"], "total": live["total"]}
        if live
        else None,
    }


def web_blocked(api: Any, ctx: Any, approval: bool) -> bool:
    """Approval is on but accounts are off, and the caller is not the CLI (the machine
    administrator): nobody can be told apart, so the web may not publish, restore or switch
    approval off. Consumers keep reading the published revision."""
    return approval and not api.settings.accounts_enabled and not ctx.internal


def require_accounts(api: Any, ctx: Any) -> None:
    """Refuse (409 ``accounts_off``) a web request :func:`web_blocked` blocks."""
    if web_blocked(api, ctx, ctx.store.get_publish_state()[0]):
        raise refusal_error(
            PublishRefused(
                publishing.Refusal(
                    "accounts_off",
                    "sign-in accounts are off: publishing, restoring and switching approval "
                    "off are only possible from the terminal (`onto ontology publish`, "
                    "`onto project approval`) until accounts are switched on again",
                )
            )
        )


def publish_state(api: Any, ctx: Any) -> dict[str, Any]:
    """The body of ``GET .../ontology/publish``."""
    view = ctx.store
    st = publishing.state(view)
    actor = Actor(ctx.actor, ctx.user_id)
    can_publish, publish_refusal = False, None
    blocked = web_blocked(api, ctx, st.approval)
    if not ctx.can("revisions.publish"):
        publish_refusal = "forbidden"
    elif blocked:
        publish_refusal = "accounts_off"
    else:
        refusal = publishing.check_publish(view, actor, st)
        can_publish, publish_refusal = refusal is None, refusal.code if refusal else None
    can_disable, disable_refusal = False, None
    if st.approval:
        if not ctx.can("project.manage"):
            disable_refusal = "forbidden"
        elif blocked:
            disable_refusal = "accounts_off"
        else:
            found = publishing.check_disable(view, actor, st)
            can_disable, disable_refusal = found is None, found.code if found else None
    if st.approval:
        enable_refusal = "already_on"
    else:
        found = publishing.can_enable(view.store, view, api.settings)
        enable_refusal = found.code if found else None
    candidate = None
    if st.candidate is not None:
        snap = view.get_snapshot(st.candidate, with_model=False)
        candidate = {
            "revision": st.candidate,
            "created_by": st.creator,
            "created_at": snap.created_at if snap else None,
            "base_revision": st.base,
        }
    restorable = []
    if st.approval:
        latest = view.latest_revision() or 0
        restorable = [
            {
                "revision": s.revision,
                "created_at": s.created_at,
                "published_at": s.published_at,
                "published_by": s.published_by,
            }
            for s in view.list_snapshots(max(latest, 1))
            if s.published_at and s.revision != st.published
        ]
    warnings = []
    if (
        st.approval
        and api.settings.accounts_enabled
        and len(publishing.owners(view.store, view)) < 2
    ):
        warnings.append(
            {
                "code": "needs_two_owners",
                "message": "fewer than two people own this project: nobody else may be able "
                "to publish what an owner started",
            }
        )
    if st.approval and not api.settings.accounts_enabled:
        warnings.append(
            {
                "code": "accounts_off",
                "message": "sign-in accounts are off while publish approval is on: consumers "
                "keep reading the published revision; publish, restore and switching approval "
                "off are only possible from the terminal",
            }
        )
    if (
        st.approval
        and st.candidate is not None
        and api.settings.accounts_enabled
        and not publishing.has_eligible_publisher(view, st)
    ):
        warnings.append(
            {
                "code": "no_eligible_publisher",
                "message": "no owner of this project may publish the candidate: every owner "
                "started the run of one of its revisions. Add another owner, or the machine "
                "administrator publishes from the terminal (`onto ontology publish`)",
            }
        )
    evals = view.evaluation()
    return {
        "approval": st.approval,
        "published_revision": st.published,
        "latest_revision": st.latest,
        "candidate": candidate,
        "creators": [{"revision": c.revision, "name": c.name} for c in st.creators],
        "can_publish": can_publish,
        "publish_refusal": publish_refusal,
        "can_enable": enable_refusal is None,
        "enable_refusal": enable_refusal,
        "can_disable": can_disable,
        "disable_refusal": disable_refusal,
        "restorable": restorable,
        "evaluation": {
            "no_items": not evals.list_items(),
            "candidate": _score(evals, st.candidate),
            "published": _score(evals, st.published),
        },
        "warnings": warnings,
    }


def add_publish_routes(router: Any, api: Any, ctx_dep: Any) -> None:
    from fastapi import Depends

    from ontology.web.api import ApiError
    from ontology.web.projects import ProjectContext

    Ctx = Depends(ctx_dep)  # noqa: N806 - a dependency marker shared by the handlers

    @router.get("/ontology/publish")
    def get_publish(ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("project.read")
        return publish_state(api, ctx)

    @router.post("/ontology/publish")
    def post_publish(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("revisions.publish")
        require_accounts(api, ctx)
        published, candidate = body.get("expected_published"), body.get("expected_candidate")
        ints = (published is None or _int(published)) and _int(candidate)
        if not ints or set(body) - {"expected_published", "expected_candidate"}:
            raise ApiError(
                400,
                "invalid_request",
                "expected_published (integer or null) and expected_candidate (integer) are required",
            )
        try:
            revision = publishing.publish(
                ctx.store,
                Actor(ctx.actor, ctx.user_id),
                expected_published=published,
                expected_candidate=candidate,
                audit=ctx.audit,
            )
        except PublishRefused as exc:
            raise refusal_error(exc) from exc
        return {"published_revision": revision}

    @router.post("/ontology/restore")
    def post_restore(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("revisions.publish")
        require_accounts(api, ctx)
        revision = body.get("revision")
        if not _int(revision) or set(body) - {"revision"}:
            raise ApiError(400, "invalid_request", "revision (integer) is required")
        try:
            done = publishing.restore(
                ctx.store, revision, Actor(ctx.actor, ctx.user_id), audit=ctx.audit
            )
        except PublishRefused as exc:
            raise refusal_error(exc) from exc
        return {"published_revision": done}


def _int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
