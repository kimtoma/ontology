# SPDX-License-Identifier: MIT
"""The review inbox (``/api/review``): what a person should look at, and their decisions.

Categories, in this order:

* ``proposals`` (``al:<concept id>``): a ``same`` verdict the identity policy refused
  (stored as ``related`` with the refused verdict in ``proposal``);
* ``axioms`` (``ax:<concept id>``): a ``related``/``narrower``/``broader`` verdict the
  judge gave with confidence >= :data:`AXIOM_MIN_CONFIDENCE` -- never accepted by the
  judge alone;
* ``unaligned`` (``un:<concept id>``): document classes of the latest snapshot joined to
  no Term (concepts new since the previous revision first);
* ``aliases`` (``alias:<term id>|<alias>``): names of folded concepts the alias policy
  kept off a Term (instance-like names, column names);
* ``objects`` (``ob:<class local>``): object types inferred from the latest snapshot (a
  class backed by one table, its key and title columns, :mod:`ontology.objects`);
  accepting verifies the key on the source and makes the type active at once (no apply
  run), rejecting retires it;
* ``logic`` (``lg:<candidate id>``): function / action / workflow definitions a ``logic``
  run proposed from the documents (:mod:`ontology.logic.candidates`); accepting saves
  the spec (or an edited one, ``spec``) as a draft definition at once, rejecting hides it;
* ``stale_sources`` (``src:<source name>``): sources whose inputs changed since the last
  build (``web/freshness.py``); the action is a build, not a decision.
* ``definitions`` (``df:<concept id>``), listed only when asked for
  (``category=definitions``): document concepts whose definition says nothing yet (the
  ``defined`` check of :mod:`ontology.ontology.quality`); accepting takes the text a
  person wrote or edited (``text``; ``POST /api/review/<id>/draft`` asks the chat model
  for a first version) and the next apply puts it in front of the concept's definitions;
* ``agent`` (``ag:<proposal id>``): a synonym, a definition or a conflict an outside agent
  proposed (:mod:`ontology.ontology.proposals`), with the quotes it cites. Accepting a
  synonym records an alias decision on the Term (the next apply puts it among the Term's
  labels), a definition the same definition decision the ``df:`` items take, a conflict
  only marks it acknowledged (an open conflict on the concept); nothing changes the
  ontology until a person accepts, and a proposal is never evidence. Rejecting records the
  refusal.
* ``folds`` (``fold:<concept id>``), listed only when asked for (``category=folds``): the
  concepts the judge folded into a Term (accepted ``same``), so a wrong merge can be
  rejected -- the next apply unfolds it and takes its synonyms off the Term.

Accepting ``broader`` means concept ⊑ Term (the concept is narrower than the Term),
``narrower`` Term ⊑ concept, ``related`` skos:related.

Item ids are stable across calls. A decided item keeps its id; once the decision is
applied and the item is no longer current (an accepted alias left ``rejected_aliases``),
it is rebuilt from the copy the decision stored (``payload.item``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from ontology.store.alignments import AlignmentRecord, AlignmentStore
from ontology.store.db import Store, now_iso, scoped
from ontology.store.decisions import (
    ACCEPT_RELATIONS,
    DEFINITION_MAX_CHARS,
    DEFINITION_MIN_CHARS,
    Decision,
    DecisionStore,
    alias_key,
)
from ontology.store.documents import DocumentStore

logger = logging.getLogger(__name__)

CATEGORIES: tuple[str, ...] = (
    "proposals",
    "axioms",
    "unaligned",
    "aliases",
    "objects",
    "logic",
    "stale_sources",
    "definitions",
    "folds",
    "agent",
)
#: listed (and counted in ``total``) only when asked for: every automatic fold, and the
#: definitions still to write (work to pick up, not a verdict waiting for a person)
ON_REQUEST: tuple[str, ...] = ("definitions", "folds")
PREFIX_OF: dict[str, str] = {
    "folds": "fold",
    "proposals": "al",
    "axioms": "ax",
    "unaligned": "un",
    "aliases": "alias",
    "objects": "ob",
    "logic": "lg",
    "stale_sources": "src",
    "definitions": "df",
    "agent": "ag",
}
CATEGORY_OF: dict[str, str] = {v: k for k, v in PREFIX_OF.items()}
#: decision kind of each category (stale sources take no decision)
KIND_OF: dict[str, str] = {
    "folds": "alignment",
    "proposals": "alignment",
    "axioms": "alignment",
    "unaligned": "concept",
    "aliases": "alias",
    "objects": "object",
    "logic": "logic",
    "definitions": "definition",
}
AXIOM_RELATIONS: tuple[str, ...] = ("related", "narrower", "broader")
AXIOM_MIN_CONFIDENCE = 0.6
EVIDENCE_PER_ITEM = 3
STATUSES: tuple[str, ...] = ("pending", "decided", "all")


class ReviewError(ValueError):
    def __init__(self, status: int, error: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status, self.error, self.detail = status, error, detail
        #: additional top-level fields of the error body (``errors`` of an invalid spec)
        self.extra = extra


def parse_item_id(item_id: str) -> tuple[str, str]:
    """``(category, subject)`` of an item id; :class:`ReviewError` when malformed."""
    prefix, sep, subject = item_id.partition(":")
    if not sep or prefix not in CATEGORY_OF or not subject or len(item_id) > 600:
        raise ReviewError(400, "invalid_item_id", f"invalid review item id {item_id[:80]!r}")
    if prefix == "alias" and "|" not in subject:
        raise ReviewError(400, "invalid_item_id", "an alias item id is alias:<term id>|<alias>")
    return CATEGORY_OF[prefix], subject


def _node(prefix: str, value: str) -> str:
    from ontology.ontology.model import slug

    return f"{prefix}-{slug(value)}"


def _state(row: AlignmentRecord) -> dict[str, Any]:
    """The judge's verdict of *row* (the one a decision replaced, when decided)."""
    if row.judged and "relation" in row.judged:
        j = row.judged
        return {
            "relation": j.get("relation"),
            "term_id": j.get("term_id") or "",
            "term_name": j.get("term_name") or "",
            "confidence": j.get("confidence"),
            "rationale": j.get("rationale") or "",
            "accepted": bool(j.get("accepted")),
            "proposal": j.get("proposal") or {},
            "candidates": row.candidates,
        }
    return {
        "relation": row.relation,
        "term_id": row.term_id,
        "term_name": row.term_name,
        "confidence": row.confidence,
        "rationale": row.rationale,
        "accepted": row.accepted,
        "proposal": row.proposal or {},
        "candidates": row.candidates,
    }


class Inbox:
    """Every review item of the workspace now (one instance per request)."""

    def __init__(
        self,
        store: Store,
        model: Any | None,
        previous: Any | None = None,
        freshness: list[dict[str, Any]] | None = None,
    ) -> None:
        self.store = store
        self.model = model
        self.previous = previous
        self.freshness = freshness or []
        self.decisions = DecisionStore(store)
        self.items: dict[str, dict[str, Any]] = {}
        self._decided: dict[tuple[str, str], Decision] = {
            (d.kind, d.subject_key): d for d in self.decisions.list(actionable=True)
        }
        self._collect()

    # --- collection ------------------------------------------------------------------

    def _collect(self) -> None:
        docs, aligns = DocumentStore(self.store), AlignmentStore(self.store)
        self.concepts: dict[str, dict[str, Any]] = {}
        self.by_name: dict[tuple[str, str], str] = {}
        self.rows: dict[str, AlignmentRecord] = {}
        evidence: dict[str, list[dict[str, Any]]] = {}
        for source in self.store.list_sources():
            if source.kind != "documents":
                continue
            titles = {d.id: (d.title, d.path) for d in docs.list_documents(source.id)}
            for c in docs.list_concepts(source.id):
                self.concepts[c.id] = {
                    "id": c.id,
                    "node": _node("concept", c.id),
                    "name": c.name,
                    "kind": c.kind,
                    "source": source.name,
                    "definition": c.definition,
                }
                self.by_name[(source.name, c.name)] = c.id
            rows = sorted(
                (r for r in docs.evidence_rows(source.id) if r.get("concept_id")),
                key=lambda r: (not r["verified"], r["id"]),
            )
            for r in rows:
                bucket = evidence.setdefault(r["concept_id"], [])
                if len(bucket) < EVIDENCE_PER_ITEM:
                    from ontology.unstructured.report import display_path

                    title, path = titles.get(r["doc_id"], ("", ""))
                    bucket.append(
                        {
                            "quote": r["quote"],
                            "document": title or display_path(path),
                            "path": display_path(path),
                            "page": r.get("page"),
                            "verified": bool(r["verified"]),
                        }
                    )
            for row in aligns.list(source.id):
                self.rows[row.concept_id] = row
        self.evidence = evidence
        for cid, row in self.rows.items():
            if cid not in self.concepts:
                continue
            state = _state(row)
            proposal = state["proposal"]
            if proposal.get("relation") == "same" and proposal.get("term_id"):
                self._add(
                    "proposals",
                    cid,
                    term=(proposal["term_id"], proposal.get("term_name") or ""),
                    relation="same",
                    confidence=proposal.get("confidence"),
                    rationale=state["rationale"],
                    reason=proposal.get("reason") or "",
                    suggested="accept",
                )
            elif state["relation"] == "same" and state["accepted"] and state["term_id"]:
                self._add(
                    "folds",
                    cid,
                    term=(state["term_id"], state["term_name"]),
                    relation="same",
                    confidence=state["confidence"],
                    rationale=state["rationale"],
                    suggested="accept",
                )
            elif (
                state["relation"] in AXIOM_RELATIONS
                and not state["accepted"]
                and (state["confidence"] or 0.0) >= AXIOM_MIN_CONFIDENCE
                and state["term_id"]
            ):
                self._add(
                    "axioms",
                    cid,
                    term=(state["term_id"], state["term_name"]),
                    relation=state["relation"],
                    confidence=state["confidence"],
                    rationale=state["rationale"],
                    suggested="accept",
                )
        if self.model is not None:
            known = (
                set(self.previous.classes) | set(self.previous.individuals)
                if self.previous is not None
                else None
            )
            for entry in self.model.unaligned:
                cid = self.by_name.get((entry.get("source"), entry.get("name")))
                if cid is None or ("alignment", cid) in self._decided:
                    continue
                if entry.get("relation") == "skipped":  # a kind that is never aligned
                    continue
                if any(f"{p}:{cid}" in self.items for p in ("al", "ax", "fold")):
                    continue
                row = self.rows.get(cid)
                self._add(
                    "unaligned",
                    cid,
                    term=(row.term_id, row.term_name) if row and row.term_id else None,
                    relation=entry.get("relation") or "unaligned",
                    confidence=row.confidence if row else None,
                    rationale=row.rationale if row else "",
                    suggested="acknowledge",
                    new=known is not None and self.concepts[cid]["node"] not in known,
                )
            for cls in self.model.classes.values():
                for r in cls.rejected_aliases:
                    alias = r.get("alias") or ""
                    if not alias or not cls.term_id:
                        continue
                    cid = self.by_name.get((cls.documents_source, r.get("concept") or ""))
                    self._add(
                        "aliases",
                        alias_key(cls.term_id, alias),
                        concept_id=cid,
                        term=(cls.term_id, cls.label),
                        relation="same",
                        reason=r.get("reason") or "",
                        alias=alias,
                        suggested="reject",
                    )
            # an alias decision the latest snapshot reflects but that was removed since: a
            # pending item again (the next apply puts the alias back among the rejected)
            for entry in self.model.decisions:
                if entry.get("kind") != "alias" or ("alias", entry["subject"]) in self._decided:
                    continue
                term_id, _, alias = str(entry["subject"]).partition("|")
                cls = next((c for c in self.model.classes.values() if c.term_id == term_id), None)
                if cls is None or f"alias:{entry['subject']}" in self.items:
                    continue
                self._add(
                    "aliases",
                    entry["subject"],
                    term=(term_id, cls.label),
                    relation="same",
                    alias=alias,
                    suggested="reject",
                )
        if self.model is not None:
            from ontology.ontology.quality import quality

            checks = {c["id"]: c for c in quality(self.model, limit=None)["checks"]}
            for node in checks["defined"]["items"]:
                cid = str(node["id"]).removeprefix("concept-")
                if cid in self.concepts and ("definition", cid) not in self._decided:
                    self._add("definitions", cid, term=None, relation=None, suggested="accept")
        for otype in scoped(self.store).object_types().list("proposed"):
            self._add_object(otype)
        self._add_logic()
        self._add_agent()
        for f in self.freshness:
            if f.get("stale"):
                self.items[f"src:{f['name']}"] = {
                    "id": f"src:{f['name']}",
                    "category": "stale_sources",
                    "concept": None,
                    "term": None,
                    "relation": None,
                    "confidence": None,
                    "rationale": "",
                    "evidence": [],
                    "suggested_action": "build",
                    "source": f,
                    "decision": None,
                }
        # decided items no longer current: from the copy their decision stored
        for (kind, subject), d in self._decided.items():
            item = d.payload.get("item")
            if not isinstance(item, dict) or not item.get("id") or item["id"] in self.items:
                continue
            if kind == "alignment" and any(
                f"{p}:{subject}" in self.items for p in ("al", "ax", "fold")
            ):
                continue
            self.items[item["id"]] = {**item, "decision": d.to_dict()}

    def _add_object(self, otype: Any) -> None:
        item_id = f"ob:{otype.class_local}"
        decision = self._decided.get(("object", otype.class_local))
        self.items[item_id] = {
            "id": item_id,
            "category": "objects",
            "concept": None,
            "term": None,
            "relation": None,
            "confidence": None,
            "rationale": "",
            "evidence": [],
            "suggested_action": "accept" if otype.key else "reject",
            "object_type": otype.to_dict(),
            "decision": decision.to_dict() if decision else None,
        }

    def _add_agent(self) -> None:
        """One item per agent proposal (pending, or decided with the decision shown)."""
        view = scoped(self.store)
        tokens = {t.id: t.name for t in view.agent_tokens().list_tokens()}
        term_ids = (
            {c.term_id for c in self.model.classes.values() if c.term_id}
            if self.model is not None
            else set()
        )
        for p in view.agent_proposals().list():
            payload = p.payload
            term_id = str(payload.get("term_id") or "")
            doc_id = str(payload.get("doc_concept_id") or "")
            name = str(payload.get("concept_name") or "")
            if term_id:
                concept = {
                    "id": term_id,
                    "node": p.concept_id,
                    "name": name,
                    "kind": "term",
                    "source": "",
                    "definition": "",
                }
                gone = term_id not in term_ids
            else:
                concept = self.concepts.get(doc_id) or {
                    "id": doc_id,
                    "node": p.concept_id,
                    "name": name,
                    "kind": "",
                    "source": "",
                    "definition": "",
                }
                gone = doc_id not in self.concepts
            decision = None
            if p.status != "pending":
                decision = {
                    "id": None,
                    "kind": "agent",
                    "subject_key": p.id,
                    "decision": "accept" if p.status == "accepted" else "reject",
                    "relation": None,
                    "payload": {"category": "agent"},
                    "note": p.note,
                    "decided_by": p.decided_by or "",
                    "decided_at": p.decided_at or "",
                    "applied_revision": None,
                }
            item_id = f"ag:{p.id}"
            self.items[item_id] = {
                "id": item_id,
                "category": "agent",
                "concept": concept,
                "term": {
                    "id": term_id,
                    "node": _node("term", term_id),
                    "name": name,
                }
                if term_id
                else None,
                "relation": None,
                "confidence": None,
                "rationale": str(payload.get("agent_note") or ""),
                "evidence": [
                    {
                        "quote": e.get("quote") or "",
                        "document": e.get("document") or "",
                        "path": e.get("path") or "",
                        "page": None,
                        "verified": True,
                    }
                    for e in p.evidence
                ],
                "suggested_action": "accept" if p.kind != "conflict" else "acknowledge",
                "proposal": {
                    "id": p.id,
                    "kind": p.kind,
                    "value": payload.get("statement" if p.kind == "conflict" else "value", ""),
                    "token": {"id": p.token_id, "name": tokens.get(p.token_id, "")},
                    "revision": p.revision,
                    "created_at": p.created_at,
                    "requested_for": p.requested_for,
                    "stale": gone,
                },
                "decision": decision,
            }

    def _decide_agent(
        self,
        item: dict[str, Any],
        decision: str,
        relation: str | None,
        term_id: str | None,
        note: str,
        decided_by: str,
        text: str | None,
    ) -> Decision:
        """Decide an ``ag:`` item. Accepting writes the existing decision the proposal
        stands for (an alias on the Term, a definition) -- the next apply reflects it --
        or, for a conflict, only records it. Nothing is applied here."""
        if relation or term_id:
            raise ReviewError(400, "invalid_request", "relation/term_id are for alignment items")
        if decision not in ("accept", "reject"):
            raise ReviewError(400, "invalid_decision", "an agent item takes accept or reject")
        proposal = item["proposal"]
        kind, pid = proposal["kind"], proposal["id"]
        if text is not None and not (kind == "definition" and decision == "accept"):
            raise ReviewError(400, "invalid_request", "text is for accepting a definition")
        if item["decision"] is not None:
            raise ReviewError(409, "already_decided", "undo the decision first")
        row = scoped(self.store).agent_proposals().get(pid)
        if row is None or row.status != "pending":
            raise ReviewError(409, "already_decided", "the proposal was decided meanwhile")
        concept = item["concept"] or {}
        downstream: Decision | None = None
        if decision == "accept":
            if proposal["stale"] and kind != "conflict":
                raise ReviewError(
                    409, "concept_gone", "the concept is not in the ontology any more"
                )
            tag = {"category": "agent", "agent_proposal": pid}
            if kind == "synonym":
                alias = " ".join(str(proposal["value"]).split())
                tid = str(row.payload.get("term_id") or "")
                downstream = Decision(
                    "alias",
                    alias_key(tid, alias),
                    "accept",
                    {**tag, "term_id": tid, "alias": alias, "concept_name": concept.get("name")},
                    note=note,
                    decided_by=decided_by,
                )
            elif kind == "definition":
                written = " ".join((text if text is not None else proposal["value"]).split())
                if not DEFINITION_MIN_CHARS <= len(written) <= DEFINITION_MAX_CHARS:
                    raise ReviewError(
                        400,
                        "invalid_definition",
                        f"a definition takes {DEFINITION_MIN_CHARS} to "
                        f"{DEFINITION_MAX_CHARS} characters",
                    )
                downstream = Decision(
                    "definition",
                    str(row.payload.get("doc_concept_id") or ""),
                    "accept",
                    {**tag, "text": written, "drafted": False, "concept_name": concept.get("name")},
                    note=note,
                    decided_by=decided_by,
                )
        status = "accepted" if decision == "accept" else "rejected"
        if (
            not scoped(self.store)
            .agent_proposals()
            .decide(pid, status, decided_by=decided_by, note=note)
        ):
            raise ReviewError(409, "already_decided", "the proposal was decided meanwhile")
        if downstream is not None:
            # accepting overwrites a decision already held under the same key (a person's
            # definition, an earlier proposal's): keep it so that undoing restores it
            prior = self.decisions.get(downstream.kind, downstream.subject_key)
            if prior is not None:
                downstream.payload["replaced"] = prior.to_dict()
            try:
                self.decisions.put(downstream)
            except ValueError as exc:
                scoped(self.store).agent_proposals().reopen(pid)
                raise ReviewError(400, "invalid_request", str(exc)) from exc
        recorded = Decision(
            "agent",
            pid,
            decision,
            {"category": "agent"},
            note=note,
            decided_by=decided_by,
            decided_at=now_iso(),
        )
        item["decision"] = recorded.to_dict()
        return recorded

    def _undo_agent(self, pid: str) -> bool:
        view = scoped(self.store)
        row = view.agent_proposals().get(pid)
        if row is None or row.status == "pending":
            return False
        if not view.agent_proposals().reopen(pid):
            raise ReviewError(
                409, "duplicate_pending", "an identical proposal is pending: decide that one"
            )
        for kind, key in (
            (
                "alias",
                alias_key(
                    str(row.payload.get("term_id") or ""), str(row.payload.get("value") or "")
                ),
            ),
            ("definition", str(row.payload.get("doc_concept_id") or "")),
        ):
            held = self.decisions.get(kind, key) if key else None
            if held is not None and held.payload.get("agent_proposal") == pid:
                self.decisions.delete(kind, key)
                self._restore_replaced(held)
        return True

    def _restore_replaced(self, held: Decision) -> None:
        """Put back the decision *held* (an accepted proposal's) overwrote, unless it was
        itself an accepted proposal's that has been undone since."""
        old = held.payload.get("replaced")
        if not isinstance(old, dict):
            return
        other = (old.get("payload") or {}).get("agent_proposal")
        if other:
            row = scoped(self.store).agent_proposals().get(str(other))
            if row is None or row.status != "accepted":
                return
        try:
            self.decisions.put(
                Decision(
                    str(old["kind"]),
                    str(old["subject_key"]),
                    str(old["decision"]),
                    dict(old.get("payload") or {}),
                    note=str(old.get("note") or ""),
                    decided_by=str(old.get("decided_by") or "local"),
                    decided_at=str(old.get("decided_at") or ""),
                )
            )
        except (KeyError, ValueError):  # a malformed or no longer valid record: leave it out
            logger.warning("review: could not restore a replaced decision")

    def _add_logic(self) -> None:
        from ontology.logic import candidates

        view = scoped(self.store)
        defs = {(d.kind, d.name): d for d in view.logic_defs().list()}
        for c in view.logic_candidates().list():
            self.items[f"lg:{c.id}"] = candidates.item(
                c, self._decided.get(("logic", c.id)), defs.get((c.kind, c.name))
            )

    def _add(
        self,
        category: str,
        subject: str,
        *,
        concept_id: str | None = None,
        term: tuple[str, str] | None,
        relation: str | None,
        confidence: float | None = None,
        rationale: str = "",
        reason: str = "",
        suggested: str,
        alias: str = "",
        new: bool | None = None,
    ) -> None:
        cid = subject if category != "aliases" else concept_id
        item: dict[str, Any] = {
            "id": f"{PREFIX_OF[category]}:{subject}",
            "category": category,
            "concept": self.concepts.get(cid) if cid else None,
            "term": {"id": term[0], "node": _node("term", term[0]), "name": term[1]}
            if term
            else None,
            "relation": relation,
            "confidence": confidence,
            "rationale": rationale,
            "evidence": self.evidence.get(cid, []) if cid else [],
            "suggested_action": suggested,
        }
        if reason:
            item["reason"] = reason
        if alias:
            item["alias"] = alias
        if new is not None:
            item["new"] = new
        if category in ("proposals", "axioms"):
            row = self.rows.get(subject)
            item["candidates"] = [
                {
                    "id": c.get("term_id"),
                    "name": c.get("term_name"),
                    "similarity": c.get("similarity"),
                }
                for c in (row.candidates if row else [])
            ]
        kind = KIND_OF[category]
        decision = self._decided.get((kind, subject))
        item["decision"] = decision.to_dict() if decision else None
        self.items[item["id"]] = item

    # --- queries ---------------------------------------------------------------------

    def listing(self, *, category: str | None, status: str, page: int, size: int) -> dict[str, Any]:
        items = list(self.items.values())
        pending = [i for i in items if i["decision"] is None]
        counts = {c: sum(i["category"] == c for i in pending) for c in CATEGORIES}
        if category not in ON_REQUEST:  # automatic folds only when asked for
            items = [i for i in items if i["category"] not in ON_REQUEST or i["decision"]]
            pending = [i for i in pending if i["category"] not in ON_REQUEST]
        if status == "pending":
            chosen = pending
        elif status == "decided":
            chosen = [i for i in items if i["decision"] is not None]
        else:
            chosen = items
        if category:
            chosen = [i for i in chosen if i["category"] == category]
        order = {c: n for n, c in enumerate(CATEGORIES)}
        chosen.sort(
            key=lambda i: (
                order[i["category"]],
                not i.get("new", False),
                -(i["confidence"] or 0.0),
                (i["concept"] or {}).get("name") or i.get("alias") or i["id"],
                i["id"],
            )
        )
        total = len(chosen)
        start = (page - 1) * size
        return {
            # the badge: what waits for a person (automatic folds are not waiting)
            "counts": {
                **counts,
                "total": sum(counts[c] for c in CATEGORIES if c not in ON_REQUEST),
            },
            "unapplied": self.unapplied(),
            "status": status,
            "category": category,
            "page": page,
            "size": size,
            "total": total,
            "pages": max(1, -(-total // size)),
            "items": chosen[start : start + size],
        }

    def unapplied(self) -> int:
        """What the next apply would change (:func:`ontology.engine.apply.pending_work`):
        decisions no snapshot reflects yet, plus removed ones."""
        from ontology.engine.apply import pending_work

        return pending_work(self.store, self.model)["total"]

    def item(self, item_id: str) -> dict[str, Any]:
        parse_item_id(item_id)
        item = self.items.get(item_id)
        if item is None:
            raise ReviewError(404, "unknown_item", f"no review item {item_id[:80]!r}")
        return item

    # --- decisions -------------------------------------------------------------------

    def decide(
        self,
        item_id: str,
        *,
        decision: str,
        relation: str | None,
        term_id: str | None,
        note: str,
        decided_by: str,
        spec: Any = None,
        text: str | None = None,
        drafted: bool = False,
    ) -> Decision:
        """Record a decision on *item_id*. A ``logic`` item takes effect at once (accept:
        a draft definition from the candidate's spec, or from *spec* when given). A
        ``definitions`` item takes *text* (*drafted*: a model wrote its first version)."""
        category, subject = parse_item_id(item_id)
        if category == "stale_sources":
            raise ReviewError(
                400,
                "not_decidable",
                "a stale source is rebuilt, not decided: POST /api/runs "
                '{"kind": "build", "resume": true, "sources": [...]}',
            )
        item = self.item(item_id)
        if category == "agent":
            return self._decide_agent(item, decision, relation, term_id, note, decided_by, text)
        kind = KIND_OF[category]
        if kind == "logic":
            return self._decide_logic(
                item, subject, decision, relation, term_id, note, decided_by, spec
            )
        if spec is not None:
            raise ReviewError(400, "invalid_request", "spec is for logic items")
        allowed = {
            "alignment": ("accept", "reject"),
            "alias": ("accept", "reject"),
            "object": ("accept", "reject"),
            "definition": ("accept",),
        }.get(kind, ("acknowledge",))
        if (text is not None) != (kind == "definition"):
            raise ReviewError(400, "invalid_request", "text is for (and needed by) df: items")
        if decision not in allowed:
            raise ReviewError(
                400, "invalid_decision", f"a {category} item takes {' or '.join(allowed)}"
            )
        snapshot = {k: v for k, v in item.items() if k != "decision"}
        category = item["category"]
        payload: dict[str, Any] = {"category": category, "item": snapshot}
        if kind == "alignment":
            row = self.rows.get(subject)
            payload["source_id"] = row.source_id if row else ""
            payload["concept_name"] = (item["concept"] or {}).get("name", "")
            if decision == "accept":
                rel = relation or item["relation"] or "same"
                if rel not in ACCEPT_RELATIONS:
                    raise ReviewError(
                        400,
                        "invalid_relation",
                        f"relation must be one of {', '.join(ACCEPT_RELATIONS)}",
                    )
                term = item["term"] or {}
                allowed_terms = {term.get("id"): term.get("name") or ""}
                for c in item.get("candidates") or []:
                    allowed_terms.setdefault(c.get("id"), c.get("name") or "")
                tid = term_id or term.get("id")
                if not tid or tid not in allowed_terms:
                    raise ReviewError(
                        400, "invalid_term", "term_id must be the item's Term or a candidate"
                    )
                payload.update(
                    relation=rel,
                    term_id=tid,
                    term_name=allowed_terms[tid],
                    structured_source=row.structured_source if row and row.term_id == tid else "",
                    confidence=item["confidence"] if tid == term.get("id") else None,
                )
        elif relation or term_id:
            raise ReviewError(400, "invalid_request", "relation/term_id are for alignment items")
        if kind == "alias":
            payload.update(term_id=subject.partition("|")[0], alias=item.get("alias", ""))
        if kind == "concept":
            payload["concept_name"] = (item["concept"] or {}).get("name", "")
        if kind == "object":
            payload["class"] = subject
        if kind == "definition":
            written = " ".join((text or "").split())
            if not DEFINITION_MIN_CHARS <= len(written) <= DEFINITION_MAX_CHARS:
                raise ReviewError(
                    400,
                    "invalid_definition",
                    f"a definition takes {DEFINITION_MIN_CHARS} to {DEFINITION_MAX_CHARS} "
                    "characters",
                )
            payload.update(
                text=written,
                drafted=bool(drafted),
                concept_name=(item["concept"] or {}).get("name", ""),
            )
        return self.decisions.put(
            Decision(kind, subject, decision, payload, note=note, decided_by=decided_by)
        )

    def _decide_logic(
        self,
        item: dict[str, Any],
        subject: str,
        decision: str,
        relation: str | None,
        term_id: str | None,
        note: str,
        decided_by: str,
        spec: Any,
    ) -> Decision:
        from ontology.logic import candidates
        from ontology.objects.reader import ObjectError

        if relation or term_id:
            raise ReviewError(400, "invalid_request", "relation/term_id are for alignment items")
        if decision not in ("accept", "reject"):
            raise ReviewError(400, "invalid_decision", "a logic item takes accept or reject")
        snapshot = {k: v for k, v in item.items() if k != "decision"}
        try:
            recorded, _ = candidates.decide(
                scoped(self.store),
                subject,
                decision,
                actor=decided_by,
                spec=spec,
                note=note,
                payload={"item": snapshot},
            )
        except ObjectError as exc:
            raise ReviewError(exc.status, exc.code, exc.message, **exc.extra) from exc
        self._decided[("logic", subject)] = recorded
        return recorded

    def undo(self, item_id: str, *, actor: str = "local") -> bool:
        category, subject = parse_item_id(item_id)
        if category == "stale_sources":
            raise ReviewError(400, "not_decidable", "a stale source takes no decision")
        if category == "agent":
            return self._undo_agent(subject)
        if category == "logic":
            from ontology.logic import candidates

            return candidates.undo(scoped(self.store), subject, actor=actor)
        return self.decisions.delete(KIND_OF[category], subject)


#: Records an audit entry: ``audit(action, target=..., detail=...)`` (the web route's
#: ``ProjectContext.audit``, the CLI's entry by ``cli`` / ``--as``).
Audit = Callable[..., None]


def decide_item(
    inbox: Inbox,
    settings: Any,
    item_id: str,
    *,
    decision: str,
    audit: Audit,
    relation: str | None = None,
    term_id: str | None = None,
    note: str = "",
    decided_by: str = "local",
    spec: Any = None,
    text: str | None = None,
    drafted: bool = False,
) -> Decision:
    """Decide *item_id* the same way from the web API and the CLI, and audit it once
    (``logic.accept|reject`` for an ``lg:`` item, else ``review.decide``). An ``ob:`` item
    takes effect at once (accept: the type is verified against its source and bound;
    reject: retired) and is recorded only when that succeeds; an ``lg:`` item saves its
    draft definition (see :meth:`Inbox.decide`)."""
    if item_id.startswith("ob:"):
        from ontology.objects import service as objects
        from ontology.objects.reader import ObjectError

        inbox.item(item_id)
        if decision not in ("accept", "reject"):
            raise ReviewError(400, "invalid_decision", "an objects item takes accept or reject")
        if relation or term_id:
            raise ReviewError(400, "invalid_request", "relation/term_id are for alignment items")
        try:
            otype = objects.decide(settings, scoped(inbox.store), item_id[3:], decision, decided_by)
        except ObjectError as exc:
            raise ReviewError(exc.status, exc.code, exc.message, **exc.extra) from exc
        inbox.items[item_id]["object_type"] = otype.to_dict()
    recorded = inbox.decide(
        item_id,
        decision=decision,
        relation=relation,
        term_id=term_id,
        note=note,
        decided_by=decided_by,
        spec=spec,
        text=text,
        drafted=drafted,
    )
    if item_id.startswith("lg:"):
        payload = recorded.payload
        name = payload.get("def_name") or payload.get("name")
        audit(
            f"logic.{decision}",
            target=f"{payload.get('kind')}:{name}"[:300],
            detail={
                "candidate": item_id[3:],
                **(
                    {"version": payload.get("version"), "edited": payload.get("edited")}
                    if decision == "accept"
                    else {}
                ),
            },
        )
    else:
        audit(
            "review.decide",
            target=item_id[:300],
            detail={"decision": decision, **({"relation": relation} if relation else {})},
        )
    return recorded


def undo_item(inbox: Inbox, item_id: str, *, audit: Audit, actor: str = "local") -> bool:
    """Remove the decision on *item_id* (web API and CLI) and audit ``review.undo``; an
    ``ob:`` item's type is a proposal again. False (nothing audited) when there was no
    decision."""
    if not inbox.undo(item_id, actor=actor):
        return False
    if item_id.startswith("ob:"):
        from ontology.objects import service as objects

        objects.undo(scoped(inbox.store), item_id[3:])
    audit("review.undo", target=item_id[:300])
    return True
