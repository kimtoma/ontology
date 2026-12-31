# SPDX-License-Identifier: MIT
"""The claim check over a project (``ontology/ontology/verify.py``): the entry point shared
by the agent tool ``verify_claim`` and the console route ``POST /api/projects/<slug>/verify``.

The model call goes through the service's own chat router (``playground/llm.py``): the
configured provider, its deadlines and the LLM response cache apply as for every other
judgment. Nothing is written.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ontology.ontology import trust
from ontology.ontology import verify as core
from ontology.ontology.verify import JudgeError, VerifyError
from ontology.playground.llm import LLMError, llm_for

logger = logging.getLogger("ontology.verify")

RATE_ENV = "ONTOLOGY_VERIFY_RATE_PER_MIN"
DEFAULT_RATE_PER_MIN = 10
RATE_WINDOW_S = 60.0


def rate_per_min() -> int:
    """Claim checks a user may run per minute from the console (``ONTOLOGY_VERIFY_RATE_PER_MIN``)."""
    raw = os.environ.get(RATE_ENV, "").strip()
    try:
        value = int(raw) if raw else DEFAULT_RATE_PER_MIN
    except ValueError:
        value = DEFAULT_RATE_PER_MIN
    return max(1, value)


class VerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statement: str = Field(min_length=1, max_length=500)
    concept_ids: list[str] = Field(default_factory=list, max_length=50)


def make_judge(llm: Any) -> core.Judge:
    """A blocking judge over *llm* (``structured(messages, schema, name)``, async). Call it
    from a worker thread, never from the event loop."""

    def judge(messages: list[dict[str, str]], schema: dict[str, Any], name: str) -> Any:
        try:
            return asyncio.run(llm.structured(messages, schema, name))
        except LLMError as exc:
            # a 422 is an answer that did not fit the schema: asking again may help
            raise JudgeError(exc.code, retryable=exc.status == 422) from exc

    return judge


def llm_of(api: Any, project: Any = None, revision: int | None = None) -> Any:
    """The chat client for a claim check (tests set ``api.verify_llm_factory``). With
    routing on it declares the data grade of *project* (a view) for the snapshot *revision*
    (default: the latest), see :func:`ontology.model_route.data_grade`; without a project the
    call stays undeclared, which the router treats as Restricted."""
    factory = getattr(api, "verify_llm_factory", None)
    if factory is not None:
        return factory()
    grade = None
    if project is not None and api.settings.model_routing:
        from ontology import model_route

        grade = model_route.data_grade(api._view(project), api.settings, revision=revision)
    return llm_for(api.settings, grade=grade)


def verify_claim(
    api: Any,
    project: Any,
    statement: str,
    concept_ids: Sequence[str] | None = None,
    revision: int | None = None,
    *,
    basis: Callable[[int | None], dict[str, Any]] | None = None,
    judge: core.Judge | None = None,
) -> dict[str, Any]:
    """The verdict on *statement* in *project* (a project view) at *revision* (default: its
    latest). Blocking. ``basis(revision)`` supplies the evidence envelope (the agent tools
    reuse their cached one); *judge* replaces the provider (tests, the eval script).
    Raises :class:`~ontology.ontology.verify.VerifyError` for a refused request and the
    API's own errors (``no_snapshot``, ``unknown_revision``)."""
    from ontology.web.agent_api import compute_basis

    text = core.clean_statement(statement)
    ids = core.clean_concept_ids(concept_ids)
    head, model, index = api.concepts(revision, project=project)
    confirmed = trust.load_confirmed(api._view(project), head.revision)
    envelope = (
        basis(head.revision)
        if basis is not None
        else compute_basis(api, api._view(project), head.revision)
    )
    from ontology.playground.service import verified_boost
    from ontology.web import verified_api

    state = verified_api.state_for(api, api._view(project), model, head.revision)
    return core.check_claim(
        model,
        index,
        confirmed,
        envelope,
        text,
        ids,
        judge or make_judge(llm_of(api, project, head.revision)),
        revision=head.revision,
        marks=lambda local: verified_api.compact(state.of_local(local)),
        quote_marks=lambda evidence: verified_api.compact(state.of_quote(evidence)),
        # ONTOLOGY_VERIFIED_BOOST=0 turns the weighting off everywhere
        weigh=verified_boost() > 0,
    )


class UserRate:
    """Per-user sliding-window limit of console claim checks (each one may cost a model
    call)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def retry_after(self, key: str) -> int | None:
        """None when *key* may run a check now (it is counted), else the seconds to wait."""
        limit, now = rate_per_min(), time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= RATE_WINDOW_S:
                hits.popleft()
            if len(hits) >= limit:
                return max(1, int(hits[0] + RATE_WINDOW_S - now) + 1)
            hits.append(now)
            if len(self._hits) > 4096:  # forget idle keys
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= 60]:
                    self._hits.pop(k, None)
        return None


def add_verify_routes(router: Any, api: Any, ctx_dep: Any) -> None:
    from fastapi import Depends

    from ontology.web.api import ApiError, _validation_text
    from ontology.web.projects import ProjectContext, allowed_when_archived

    Ctx = Depends(ctx_dep)  # noqa: N806 - a dependency marker shared by the handlers
    # one limiter for the service: the router is built once per route prefix (the
    # default project's /api aliases and /api/projects/<slug>), and the limit is per user
    rate = getattr(api, "_verify_rate", None)
    if rate is None:
        rate = api._verify_rate = UserRate()

    @router.post("/verify")
    @allowed_when_archived
    def verify(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """Check one claim against the project's evidence (read-only; sync: threadpool)."""
        ctx.require("project.read")
        try:
            req = VerifyIn.model_validate(body)
        except ValidationError as exc:
            raise ApiError(400, "invalid_request", _validation_text(exc)) from exc
        wait = rate.retry_after(str(ctx.user_id or ctx.actor))  # per user, not per project
        if wait is not None:
            raise ApiError(
                429,
                "rate_limited",
                f"at most {rate_per_min()} claim checks a minute",
                retry_after=wait,
            )
        try:
            found = verify_claim(api, ctx.store, req.statement, req.concept_ids)
        except VerifyError as exc:
            raise ApiError(exc.status, exc.code, exc.message) from exc
        if found.get("reason") == "model_not_allowed":  # grade routing refused the model call
            from ontology import model_route

            grade = model_route.data_grade(ctx.store, api.settings, revision=found.get("revision"))
            ctx.audit_refusal(api.settings, grade, "model_not_allowed", "verify")
        ctx.audit(
            "claim.verify",
            detail={"verdict": found["verdict"], "model_called": found["model_called"]},
        )
        return found
