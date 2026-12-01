# SPDX-License-Identifier: MIT
"""Agent proposals: what an outside agent may suggest, and how a suggestion is checked.

``propose_claim`` (a synonym or a definition) and ``report_conflict`` store a row in
``agent_proposals`` (:mod:`ontology.store.agent_proposals`) and nothing else. The ontology
changes only when a person accepts it in the review inbox, and no tool reads a proposal as
evidence (``get_concept`` shows counts only).

Fail-closed checks, in this order:

* the concept resolves to one concept of the project's latest snapshot or documents: a
  synonym needs a Term (it becomes an alias of the Term), a definition a document concept,
  a conflict either;
* text is normalised (whitespace collapsed) and refused when over its cap or when it holds
  control or invisible format characters (a reviewer cannot see them);
* every evidence item is ``{sha256, quote}``: the sha256 must be a stored document of the
  project and the quote -- whitespace-normalised, at most :data:`QUOTE_MAX_CHARS` --
  must appear verbatim in one stored chunk of that document, else ``unverifiable_evidence``;
  a quote under :data:`QUOTE_MIN_CHARS` is ``quote_too_short``, and a synonym must itself
  appear in a cited quote (``value_not_in_evidence``);
* a suggestion a person already rejected is ``already_rejected`` (409).
  Text inside a valid quote is data: it is stored and shown, never interpreted.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any

from ontology.ontology.model import slug
from ontology.store.agent_proposals import Proposal, fingerprint
from ontology.store.db import now_iso, scoped
from ontology.store.documents import DocumentStore

SYNONYM_MAX_CHARS = 80
DEFINITION_MIN_CHARS, DEFINITION_MAX_CHARS = 12, 600
STATEMENT_MAX_CHARS = 500
NOTE_MAX_CHARS = 500
QUOTE_MAX_CHARS = 400
#: a quote shorter than this (after whitespace normalisation) proves nothing
QUOTE_MIN_CHARS = 12
EVIDENCE_MAX_ITEMS = 5
#: pending proposals one token may hold
PENDING_PER_TOKEN = 50


class ProposalError(ValueError):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def normalise(text: str) -> str:
    """*text* with every run of whitespace collapsed to one space."""
    return " ".join(str(text).split())


def clean_text(value: str, label: str, *, max_chars: int, min_chars: int = 1) -> str:
    """The normalised *value*, or :class:`ProposalError` (400 ``invalid_value``): empty,
    too short or long, or holding control / invisible format characters."""
    text = normalise(value)
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co") for ch in text):
        raise ProposalError(400, "invalid_value", f"{label} holds control or invisible characters")
    if not min_chars <= len(text) <= max_chars:
        raise ProposalError(
            400, "invalid_value", f"{label} takes {min_chars} to {max_chars} characters"
        )
    return text


def verify_evidence(
    view: Any, items: Any, *, must_contain: str | None = None
) -> list[dict[str, Any]]:
    """The evidence *items* (``{sha256, quote}``) checked against the stored documents and
    chunks of *view*, as stored with the proposal: ``{sha256, quote, document, path}``.
    :class:`ProposalError` (400 ``unverifiable_evidence``) when any item does not hold,
    ``quote_too_short`` for a quote under :data:`QUOTE_MIN_CHARS` characters, and
    ``value_not_in_evidence`` when *must_contain* (a synonym) is in none of the quotes."""
    if not isinstance(items, list) or not items or len(items) > EVIDENCE_MAX_ITEMS:
        raise ProposalError(
            400, "unverifiable_evidence", f"give 1 to {EVIDENCE_MAX_ITEMS} evidence items"
        )
    view = scoped(view)
    docs = DocumentStore(view)
    stored = [
        d
        for source in view.list_sources()
        if source.kind == "documents"
        for d in docs.list_documents(source.id)
    ]
    out: list[dict[str, Any]] = []
    for n, item in enumerate(items, 1):
        if (
            not isinstance(item, dict)
            or set(item) != {"sha256", "quote"}
            or not isinstance(item["sha256"], str)
            or not isinstance(item["quote"], str)
            or len(item["quote"]) > 10 * QUOTE_MAX_CHARS
        ):
            raise ProposalError(
                400,
                "unverifiable_evidence",
                f"evidence {n}: each item is exactly {{sha256, quote}} (strings)",
            )
        sha = item["sha256"].strip().lower()
        quote = normalise(item["quote"])
        if not quote or len(quote) > QUOTE_MAX_CHARS:
            raise ProposalError(
                400,
                "unverifiable_evidence",
                f"evidence {n}: the quote takes 1 to {QUOTE_MAX_CHARS} characters",
            )
        if len(quote) < QUOTE_MIN_CHARS:
            raise ProposalError(
                400,
                "quote_too_short",
                f"evidence {n}: the quote takes at least {QUOTE_MIN_CHARS} characters",
            )
        matches = [d for d in stored if d.sha256 == sha]
        if not matches:
            raise ProposalError(
                400,
                "unverifiable_evidence",
                f"evidence {n}: no stored document of this project has that sha256",
            )
        hit = next(
            (
                d
                for d in matches
                if any(quote in normalise(c.text) for c in docs.chunks_for_document(d.id))
            ),
            None,
        )
        if hit is None:
            raise ProposalError(
                400,
                "unverifiable_evidence",
                f"evidence {n}: the quote is not verbatim in a stored chunk of that document",
            )
        out.append({"sha256": sha, "quote": quote, "document": hit.title, "path": hit.path})
    if must_contain is not None and not any(
        must_contain.casefold() in e["quote"].casefold() for e in out
    ):
        raise ProposalError(
            400, "value_not_in_evidence", "the proposed value appears in none of the cited quotes"
        )
    return out


@dataclass(frozen=True)
class Target:
    """The concept a proposal is about: its model local (``term-...`` / ``concept-...``, the
    id agents see), its name, and the raw id a decision needs."""

    local: str
    name: str
    term_id: str = ""
    doc_concept_id: str = ""
    kind: str = ""


def resolve_concept(view: Any, model: Any, ref: str) -> Target:
    """The concept *ref* names -- its id (``term-...``, ``concept-...``) or exact name --
    among the Terms of *model* and the document concepts of *view*; 404 ``unknown_concept``,
    409 ``ambiguous_concept`` (two concepts share the name: use the id)."""
    needle = normalise(ref)
    found: list[Target] = []
    for local, cls in model.classes.items():
        if cls.term_id:
            found.append(Target(local, cls.label, term_id=cls.term_id, kind="term"))
    view = scoped(view)
    docs = DocumentStore(view)
    for source in view.list_sources():
        if source.kind != "documents":
            continue
        for c in docs.list_concepts(source.id):
            found.append(Target(f"concept-{slug(c.id)}", c.name, doc_concept_id=c.id, kind=c.kind))
    by_id = [t for t in found if t.local == needle]
    if by_id:
        return by_id[0]
    by_name = [t for t in found if t.name.casefold() == needle.casefold()]
    if len(by_name) > 1:
        raise ProposalError(
            409, "ambiguous_concept", f"more than one concept is named {needle[:80]!r}: use its id"
        )
    if not by_name:
        raise ProposalError(404, "unknown_concept", f"no concept {needle[:80]!r}")
    return by_name[0]


def create(
    view: Any,
    model: Any,
    *,
    kind: str,
    concept: str,
    value: str,
    evidence: Any,
    note: str | None,
    token_id: str,
    requested_for: str,
    revision: int | None,
) -> tuple[Proposal, str]:
    """Check and store one proposal; ``(proposal, outcome)``, outcome ``created`` or
    ``duplicate``. :class:`ProposalError` for every refusal (``proposal_quota`` is 429)."""
    view = scoped(view)
    target = resolve_concept(view, model, concept)
    key = {"synonym": "value", "definition": "value", "conflict": "statement"}[kind]
    if kind == "synonym":
        if not target.term_id:
            raise ProposalError(
                400, "unsupported_target", "a synonym goes on a Term (a structured concept)"
            )
        text = clean_text(value, "synonym", max_chars=SYNONYM_MAX_CHARS)
        cls = model.classes[target.local]
        if text.casefold() in {x.casefold() for x in (cls.label, *cls.alt_labels)}:
            raise ProposalError(409, "already_present", f"{text!r} is already a name of the Term")
    elif kind == "definition":
        if not target.doc_concept_id:
            raise ProposalError(
                400, "unsupported_target", "a definition goes on a document concept"
            )
        text = clean_text(
            value,
            "definition",
            max_chars=DEFINITION_MAX_CHARS,
            min_chars=DEFINITION_MIN_CHARS,
        )
    else:
        text = clean_text(value, "statement", max_chars=STATEMENT_MAX_CHARS)
    agent_note = clean_text(note, "note", max_chars=NOTE_MAX_CHARS) if note else ""
    checked = verify_evidence(view, evidence, must_contain=text if kind == "synonym" else None)
    payload: dict[str, Any] = {key: text, "concept_name": target.name}
    if target.term_id:
        payload["term_id"] = target.term_id
    if target.doc_concept_id:
        payload["doc_concept_id"] = target.doc_concept_id
    fp = fingerprint(kind, target.local, {key: text})
    if agent_note:
        payload["agent_note"] = agent_note
    row, outcome = view.agent_proposals().add(
        Proposal(
            kind=kind,
            concept_id=target.local,
            payload=payload,
            evidence=checked,
            token_id=token_id,
            requested_for=requested_for,
            created_at=now_iso(),
            revision=revision,
            fingerprint=fp,
        ),
        quota=PENDING_PER_TOKEN,
    )
    if outcome == "rejected":
        raise ProposalError(
            409, "already_rejected", "a person already rejected this suggestion"
        )
    if outcome == "quota":
        raise ProposalError(
            429,
            "proposal_quota",
            f"this token already has {PENDING_PER_TOKEN} pending proposals: wait for a decision",
        )
    return row, outcome


def public(p: Proposal) -> dict[str, Any]:
    """A proposal as the agent that made it sees it."""
    value = p.payload.get("statement" if p.kind == "conflict" else "value", "")
    return {
        "id": p.id,
        "kind": p.kind,
        "concept": p.concept_id,
        "concept_name": p.payload.get("concept_name", ""),
        "value": value,
        "status": p.status,
        "evidence": [
            {"sha256": e.get("sha256"), "quote": e.get("quote"), "document": e.get("document")}
            for e in p.evidence
        ],
        "revision": p.revision,
        "created_at": p.created_at,
        "note": p.payload.get("agent_note", ""),
    }
