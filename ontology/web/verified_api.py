# SPDX-License-Identifier: MIT
"""Routes for what people confirmed (``ontology/ontology/verified.py``):

* ``POST /ontology/confirmations`` / ``DELETE`` / ``GET`` -- confirm a concept, a Term or a
  relation, take the confirmation back, read its history;
* ``GET /contributors`` -- who confirmed how much, per area (source), and the experts;
* ``PUT /contributors/experts`` / ``PUT /contributors/threshold`` -- an owner designates
  the expert of an area, and sets how many standing confirmations make a person eligible;
* ``POST /playground/feedback`` -- a reader's verdict on a Workbench answer they can read.
  The question, the answer and what it cited are read from the stored conversation, never
  taken from the request.

People are returned by an opaque id (:func:`ontology.ontology.verified.person_key`) and a
display name; the sign-in address only goes to who may read the member list
(``members.manage``).

Also the helpers the other routes use to put ``human_verified`` on what they return.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ontology.ontology import verified
from ontology.store.confirmations import (
    FEEDBACK_LIMIT,
    FEEDBACK_WINDOW_S,
    Confirmation,
    Feedback,
)
from ontology.store.db import now_iso

if TYPE_CHECKING:  # pragma: no cover
    from ontology.web.api import Api
    from ontology.web.projects import ProjectContext

HISTORY_LIMIT = 50
#: how much of an answer a feedback row keeps (the UI and the store agree on it)
ANSWER_LIMIT = 8000


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["concept", "term", "relation"]
    id: str = Field(min_length=1, max_length=600)
    note: str = Field(default="", max_length=1000)
    #: the revision the person was looking at: refused when the subject changed since
    revision: int | None = Field(default=None, ge=1)


class ExpertIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    area: str = Field(min_length=1, max_length=200)
    actor: str = Field(min_length=1, max_length=320)
    expert: bool


class ThresholdIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: int = Field(ge=1, le=10000)


class EvidencePick(BaseModel):
    """One element the answer cited, by its id (``citations[...].id``)."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=600)


class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["right", "wrong"]
    conversation_id: str = Field(min_length=1, max_length=200)
    message_id: str = Field(min_length=1, max_length=200)
    evidence: list[EvidencePick] = Field(default_factory=list, max_length=20)
    note: str = Field(default="", max_length=1000)


def state_for(api: Api, view: Any, model: Any, revision: int | None) -> verified.VerifiedState:
    """The marks of *revision*. With accounts off nobody is named (the actor is ``local``
    or a tailnet login, not an account)."""
    state = verified.load_state(view, model, revision)
    if not api.settings.accounts_enabled:
        state.names = {}
        state.experts = frozenset()
        state.anonymous = True
    return state


def mark_nodes(state: verified.VerifiedState, nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """*nodes* of a graph view with ``human_verified`` on the marked ones (new dicts: the
    view may be cached)."""
    out = []
    for n in nodes:
        mark = state.of_local(str(n.get("id") or "")) if n.get("type") != "document" else None
        out.append({**n, "human_verified": compact(mark)} if mark else n)
    return out


def mark_tree(state: verified.VerifiedState, node: dict[str, Any]) -> dict[str, Any]:
    """A mind map tree with ``human_verified`` on the leaves that stand for a marked
    concept (``ref``)."""
    out = dict(node)
    ref = str(node.get("ref") or "")
    if ref:
        mark = state.of_local(ref)
        if mark:
            out["human_verified"] = compact(mark)
    if node.get("children"):
        out["children"] = [mark_tree(state, c) for c in node["children"]]
    return out


def compact(mark: dict[str, Any] | None) -> dict[str, Any] | None:
    """The mark as lists and graphs carry it (no area, no origin)."""
    if mark is None:
        return None
    return {
        "by": mark["by"],
        "by_name": mark["by_name"],
        "at": mark["at"],
        "expert": mark["expert"],
        "stale": mark["stale"],
        "agent_assisted": mark["agent_assisted"],
    }


def _validated(model_cls: Any, body: dict[str, Any]) -> Any:
    from ontology.web.api import ApiError, _validation_text

    try:
        return model_cls.model_validate(body)
    except ValidationError as exc:
        raise ApiError(400, "invalid_request", _validation_text(exc)) from exc


def _latest(api: Api, ctx: ProjectContext) -> tuple[Any, Any]:
    """``(head, model)`` of the project's newest revision: what a reviewer works on."""
    from ontology.web.api import ApiError

    head = ctx.store.latest_snapshot(with_model=False)
    if head is None:
        raise ApiError(404, "no_snapshot", "no ontology yet: run a build (`onto build`)")
    return api.snapshot(head.revision, project=ctx.store)


def resolve_pick(
    model: Any, state: verified.VerifiedState, chip: dict[str, Any]
) -> dict[str, Any] | None:
    """What a cited element (*chip* of a stored answer) stands for in *model*, in the
    server's words: the subject whose confirmation it puts in question (``concept_id``:
    a concept, a Term or a relation), its label, and for an evidence row the quote, the
    document and whether the quote was found in it. None when the model no longer has it."""
    eid = str(chip.get("id") or "")
    row = model.evidence.get(eid)
    if row is not None:
        doc = model.documents.get(row.document)
        owners = state.quote_owners(eid)
        related = state.quote_relations(eid)
        owner = owners[0] if owners else related[0] if related else ""
        kind = "concept" if owners else "relation"
        info = verified.describe(model, kind, owner, state.rels) if owner else None
        return {
            "id": eid,
            "type": "evidence",
            "concept_id": owner,
            "concept": info["label"] if info else "",
            "quote": " ".join(row.quote.split())[:2000],
            "document": doc.title if doc else "",
            "page": row.page,
            "verified": bool(row.verified),
        }
    kind = verified.kind_of(model, eid) or ("relation" if eid in state.rels else None)
    info = verified.describe(model, kind, eid, state.rels) if kind else None
    if info is None:
        return None
    return {
        "id": eid,
        "type": kind,
        "concept_id": eid,
        "concept": info["label"],
        "quote": "",
        "document": "",
        "page": None,
        "verified": False,
    }


def _own_answer(ctx: ProjectContext, conversation_id: str, message_id: str) -> tuple[str, dict]:
    """``(question, answer message)`` of a stored Workbench answer the caller can read:
    their own conversation, one shared with the project, or one without an owner. Anything
    else reads as unknown (404)."""
    from ontology.playground.store import PlaygroundStore
    from ontology.web.api import ApiError

    store = PlaygroundStore(ctx.store)
    conv = store.get_conversation(conversation_id)
    mine = conv is not None and (
        ctx.user_id is None or conv["owner_id"] is None or conv["owner_id"] == ctx.user_id
    )
    if conv is None or not (mine or conv["visibility"] == "project"):
        raise ApiError(404, "unknown_answer", "no such answer in a conversation you can read")
    question = ""
    for message in store.messages(conversation_id):
        if message["role"] == "user":
            question = str(message["content"] or "")
        elif str(message["id"]) == message_id and not message["incomplete"]:
            return question, message
    raise ApiError(404, "unknown_answer", "no such answer in a conversation you can read")


def contributor_body(
    api: Api, ctx: ProjectContext, *, emails: bool | None = None
) -> dict[str, Any]:
    """``GET /contributors``. *emails*: with the sign-in names (default: for who may read
    the member list)."""
    view = ctx.store
    verified.backfill(view)
    conf = view.confirmations()
    head = view.latest_snapshot(with_model=False)
    model = api.snapshot(head.revision, project=view)[1] if head is not None else None
    rels = verified.relations(model) if model is not None else {}

    def area_of(kind: str, key: str) -> str:
        if model is None:
            return ""
        info = verified.describe(model, kind, key, rels)
        return info["area"] if info else ""

    accounts = api.settings.accounts_enabled
    manages = accounts and ctx.can("members.manage")
    names, ids = verified.users(view) if accounts else ({}, {})
    body = verified.contributors(
        conf.all(),
        experts=conf.expert_pairs() if accounts else frozenset(),
        threshold=conf.expert_threshold(),
        area_of=area_of,
        names=names,
        ids=ids,
        with_overturned=manages,
        with_names=accounts,
        with_emails=manages if emails is None else emails,
    )
    known = {a["area"] for a in body["areas"]}
    for source in view.list_sources():  # every source is an area, confirmed or not
        if source.name not in known:
            body["areas"].append({"area": source.name, "confirmed": 0, "experts": [], "people": []})
    body["areas"].sort(key=lambda a: a["area"])
    # how much of each area a person confirmed, as the concept list shows it now
    tally: dict[str, dict[str, int]] = {}
    if model is not None and head is not None:
        state = state_for(api, view, model, head.revision)
        locals_ = [*model.classes, *model.individuals, *(m.concept_local for m in model.merges)]
        for local in dict.fromkeys(locals_):
            if verified.kind_of(model, local) is None:
                continue
            row = tally.setdefault(verified._source(model, local), {"s": 0, "v": 0, "t": 0})
            row["s"] += 1
            mark = state.of_local(local)
            if mark is not None:
                row["t" if mark["stale"] else "v"] += 1
    for a in body["areas"]:
        row = tally.get(a["area"], {"s": 0, "v": 0, "t": 0})
        a["subjects"], a["verified"], a["stale"] = row["s"], row["v"], row["t"]
    return {
        **body,
        "accounts": accounts,
        "can_manage": manages,
    }


def add_routes(router: APIRouter, api: Api, Ctx: Any) -> None:  # noqa: N803 - a Depends
    from ontology.web.api import ApiError

    @router.get("/ontology/confirmations")
    def confirmation_history(
        kind: str = Query(..., max_length=20),
        id: str = Query(..., min_length=1, max_length=600),  # noqa: A002 - the API's name
        ctx: ProjectContext = Ctx,
    ) -> dict[str, Any]:
        """The history of one subject, newest first, and its current mark."""
        if kind not in ("concept", "term", "relation"):
            raise ApiError(400, "invalid_kind", "kind must be concept, term or relation")
        named = api.settings.accounts_enabled
        manages = named and ctx.can("members.manage")
        try:
            head, model = api.snapshot(project=ctx.store)
        except ApiError:  # before the first build: a history, no mark
            head = model = None
        state = state_for(api, ctx.store, model, head.revision) if model is not None else None
        names, ids = (
            (state.names, state.ids)
            if state is not None
            else verified.users(ctx.store)
            if named
            else ({}, {})
        )
        rows = ctx.store.confirmations().history(kind, id)[-HISTORY_LIMIT:]

        def shown(r: Confirmation) -> dict[str, Any]:
            # who took a confirmation back is the owners' to read, like the overturned count
            person = (
                named
                and r.actor.lower() not in verified.NOBODY
                and (r.action == "confirm" or manages)
            )
            out = {
                **r.to_dict(),
                "by": verified.person_key(r.actor, ids) if person else None,
                "by_name": verified.display_name(r.actor, names) if person else None,
            }
            if person and manages:
                out["email"] = r.actor
            return out

        return {
            "kind": kind,
            "id": id,
            "human_verified": state.of(kind, id) if state is not None else None,
            "history": [shown(r) for r in reversed(rows)],
        }

    @router.post("/ontology/confirmations", status_code=201)
    def confirm(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """A person confirms a concept, a Term or a relation of the newest revision."""
        ctx.require("review.decide")
        req = _validated(ConfirmIn, body)
        head, model = _latest(api, ctx)
        info = verified.describe(model, req.kind, req.id)
        if info is None:
            raise ApiError(404, "unknown_subject", f"no {req.kind} {req.id[:80]!r}")
        if req.revision is not None and req.revision != head.revision:
            # confirmed from a page that shows an older revision: only what the person
            # read may be confirmed
            try:
                seen_model = api.snapshot(req.revision, project=ctx.store)[1]
            except ApiError:
                seen_model = None
            seen = verified.describe(seen_model, req.kind, req.id) if seen_model else None
            if seen is None or seen["fingerprint"] != info["fingerprint"]:
                raise ApiError(
                    409,
                    "changed_since_viewed",
                    f"this changed in revision {head.revision}: read it again, then confirm",
                    revision=head.revision,
                )
        state = state_for(api, ctx.store, model, head.revision)
        held = state.of(req.kind, req.id)
        if held is not None and not held["stale"]:
            raise ApiError(409, "already_confirmed", "this is already confirmed")
        ctx.store.confirmations().record(
            Confirmation(
                req.kind,
                req.id,
                actor=ctx.actor,
                user_id=ctx.user_id,
                revision=head.revision,
                fingerprint=info["fingerprint"],
                area=info["area"],
                label=info["label"],
                note=req.note.strip(),
            )
        )
        ctx.audit(
            "confirmation.confirm",
            target=f"{req.kind}:{req.id}"[:300],
            detail={"label": info["label"][:200], "again": held is not None},
        )
        fresh = state_for(api, ctx.store, model, head.revision)
        return {"kind": req.kind, "id": req.id, "human_verified": fresh.of(req.kind, req.id)}

    @router.delete("/ontology/confirmations")
    def unconfirm(
        kind: str = Query(..., max_length=20),
        id: str = Query(..., min_length=1, max_length=600),  # noqa: A002 - the API's name
        ctx: ProjectContext = Ctx,
    ) -> dict[str, Any]:
        """Take an explicit confirmation back (the history keeps both rows). What a review
        decision confirms is undone in the review inbox instead: a decision's mark stays,
        and is what the answer returns when one stands."""
        ctx.require("review.decide")
        if kind not in ("concept", "term", "relation"):
            raise ApiError(400, "invalid_kind", "kind must be concept, term or relation")
        head, model = _latest(api, ctx)
        state = state_for(api, ctx.store, model, head.revision)
        conf = ctx.store.confirmations()
        track = state.tracks.get((kind, id))
        last = track.explicit_confirm if track is not None else None
        if last is None:
            mark = state.of(kind, id)
            if mark is not None and mark["origin"] == "decision":
                raise ApiError(
                    409, "decided_in_review", "a review decision confirms this: undo it in Review"
                )
            raise ApiError(404, "not_confirmed", "nothing to take back")
        conf.record(
            Confirmation(
                kind,
                id,
                action="revoke",
                actor=ctx.actor,
                user_id=ctx.user_id,
                revision=head.revision,
                area=last.area,
                label=last.label,
            )
        )
        ctx.audit("confirmation.revoke", target=f"{kind}:{id}"[:300])
        fresh = state_for(api, ctx.store, model, head.revision)
        return {"kind": kind, "id": id, "human_verified": fresh.of(kind, id)}

    @router.get("/contributors")
    def contributors(ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """Who confirmed how much, per area, and the designated experts. The figure of a
        person's overturned confirmations goes to owners only; with accounts off nobody is
        named."""
        return contributor_body(api, ctx)

    @router.put("/contributors/experts")
    def set_expert(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """Designate (or stop designating) a person as the expert of an area. Designating
        needs the person to be eligible: the threshold of standing confirmations there."""
        ctx.require("members.manage")
        if not api.settings.accounts_enabled:
            raise ApiError(409, "accounts_off", "experts need accounts (ONTOLOGY_AUTH=accounts)")
        req = _validated(ExpertIn, body)
        wanted = req.actor.strip().lower()
        conf = ctx.store.confirmations()
        stats = contributor_body(api, ctx, emails=True)
        # by the id the API returns people under, or by sign-in name
        person = next(
            (p for p in stats["people"] if wanted in (p["actor"].lower(), p["email"])), None
        )
        actor = person["email"] if person else wanted
        if req.expert:
            area = next((a for a in (person or {}).get("areas", []) if a["area"] == req.area), None)
            if area is None or not area["eligible"]:
                raise ApiError(
                    409,
                    "not_eligible",
                    f"an expert needs {stats['threshold']} standing confirmations in the area",
                    threshold=stats["threshold"],
                    count=area["count"] if area else 0,
                )
            changed = conf.designate(req.area, actor, by=ctx.actor)
        else:
            changed = conf.undesignate(req.area, actor)
        if changed:
            ctx.audit(
                "expert.designate" if req.expert else "expert.remove",
                target=actor[:300],
                detail={"area": req.area},
            )
        return contributor_body(api, ctx)

    @router.put("/contributors/threshold")
    def set_threshold(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("members.manage")
        req = _validated(ThresholdIn, body)
        value = ctx.store.confirmations().set_expert_threshold(req.value)
        ctx.audit("expert.threshold", detail={"value": value})
        return contributor_body(api, ctx)

    @router.post("/playground/feedback", status_code=201)
    def answer_feedback(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """A reader's verdict on a stored Workbench answer they can read. ``wrong`` waits
        in the review inbox (``fb:<id>``) with the cited elements the reader picked;
        ``right`` is kept as a signal and marks nothing. The question, the answer and the
        picked elements are read from the conversation and the model: the request only
        names them. One verdict per person and answer (a repeat returns the first), at most
        :data:`~ontology.store.confirmations.FEEDBACK_LIMIT` an hour per person."""
        ctx.require("playground.ask")
        req = _validated(FeedbackIn, body)
        question, message = _own_answer(ctx, req.conversation_id, req.message_id)
        conf = ctx.store.confirmations()
        who = {"created_by": ctx.actor, "user_id": ctx.user_id}
        earlier = conf.find_feedback(
            **who, conversation_id=req.conversation_id, message_id=req.message_id
        )
        if earlier is not None and earlier.verdict == req.verdict:
            return _feedback_body(earlier, duplicate=True)
        since = datetime.fromisoformat(now_iso()) - timedelta(seconds=FEEDBACK_WINDOW_S)
        if (
            conf.count_feedback_since(**who, since=since.isoformat(timespec="milliseconds"))
            >= FEEDBACK_LIMIT
        ):
            raise ApiError(
                429, "rate_limited", f"at most {FEEDBACK_LIMIT} answer verdicts an hour per person"
            )
        cited = {
            str(chip.get("id") or ""): chip
            for chip in (message.get("citations") or {}).values()
            if isinstance(chip, dict)
        }
        picks: list[dict[str, Any]] = []
        head = ctx.store.latest_snapshot(with_model=False)
        if req.evidence:
            unknown = [e.id for e in req.evidence if e.id not in cited]
            if unknown:
                raise ApiError(400, "not_cited", f"the answer did not cite {unknown[0][:80]!r}")
            model = api.snapshot(head.revision, project=ctx.store)[1] if head else None
            if model is not None:
                state = state_for(api, ctx.store, model, head.revision)
                for e in dict.fromkeys(e.id for e in req.evidence):
                    pick = resolve_pick(model, state, cited[e])
                    if pick is not None:
                        picks.append(pick)
        saved = conf.add_feedback(
            Feedback(
                verdict=req.verdict,
                question=question.strip()[:2000],
                answer=str(message["content"] or "").strip()[:ANSWER_LIMIT],
                conversation_id=req.conversation_id,
                message_id=req.message_id,
                evidence=picks,
                note=req.note.strip(),
                created_by=ctx.actor,
                user_id=ctx.user_id,
                revision=head.revision if head else None,
            )
        )
        ctx.audit(
            "playground.feedback",
            target=saved.id,
            detail={"verdict": req.verdict, "evidence": len(picks)},
        )
        return _feedback_body(saved)


def _feedback_body(fb: Feedback, *, duplicate: bool = False) -> dict[str, Any]:
    return {
        "id": fb.id,
        "verdict": fb.verdict,
        "status": fb.status,
        "review_item": f"fb:{fb.id}" if fb.verdict == "wrong" else None,
        "duplicate": duplicate,
    }
