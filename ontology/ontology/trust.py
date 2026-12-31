# SPDX-License-Identifier: MIT
"""How far a concept can be trusted, derived from what the snapshot already holds.

One status per concept:

* ``table`` -- the concept is a Term class: it comes from a structured source (a table or
  column), not from a model reading text. A person's merge decision into a Term confirms
  the document concept, not the table, so a Term is always ``table``;
* ``confirmed`` -- a person's decision about a document concept (accept its alignment,
  acknowledge it unaligned, accept its definition) was applied to a revision no later than
  the one being served;
* ``model_verified`` -- document-extracted, with at least one evidence quote, and every
  quote verified verbatim against its chunk;
* ``model_unverified`` -- anything else document-extracted (no evidence, or a quote that
  did not verify).

No new tables: the snapshot model plus the ``review_decisions`` rows.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ontology.ontology.model import MergedOntology, slug

CONFIRMED = "confirmed"
TABLE = "table"
MODEL_VERIFIED = "model_verified"
MODEL_UNVERIFIED = "model_unverified"
STATUSES: tuple[str, ...] = (CONFIRMED, TABLE, MODEL_VERIFIED, MODEL_UNVERIFIED)

#: (decision kind, decision) pairs that confirm the concept named by ``subject_key``
_CONFIRMING = frozenset(
    {("alignment", "accept"), ("concept", "acknowledge"), ("definition", "accept")}
)


def confirmed_locals(decisions: Iterable[Any], revision: int | None) -> frozenset[str]:
    """The model locals (``concept-<id>``) a person confirmed as of *revision*: decisions
    that confirm, applied (``applied_revision``) to a revision <= *revision*. A decision
    still pending, or applied later, confirms nothing yet."""
    if revision is None:
        return frozenset()
    return frozenset(
        f"concept-{slug(d.subject_key)}"
        for d in decisions
        if (d.kind, d.decision) in _CONFIRMING
        and d.applied_revision is not None
        and d.applied_revision <= revision
    )


def load_confirmed(project: Any, revision: int | None) -> frozenset[str]:
    """:func:`confirmed_locals` over the stored decisions of *project* (a project view),
    less the concepts whose confirmation a reviewer took back since (answer feedback:
    :meth:`ontology.ontology.verified.VerifiedState.withdrawn`)."""
    decisions = project.decisions()
    rows = [d for kind in ("alignment", "concept", "definition") for d in decisions.list(kind)]
    found = confirmed_locals(rows, revision)
    history = getattr(project, "confirmations", None)
    if not found or history is None:
        return found
    from ontology.ontology import verified

    taken_back = [r for r in history().all() if r.origin == "feedback" or r.subject_key in found]
    if not any(r.origin == "feedback" for r in taken_back):
        return found
    state = verified.VerifiedState(None, decisions=rows, revision=revision, rows=taken_back)  # type: ignore[arg-type]
    return found - state.withdrawn()


def grounds(model: MergedOntology, local: str) -> list[str]:
    """The evidence locals behind concept *local* (class, individual or folded concept)."""
    cls = model.classes.get(local)
    if cls is not None:
        return list(cls.derived_from)
    ind = model.individuals.get(local)
    if ind is not None:
        return list(ind.derived_from)
    merge = next((m for m in model.merges if m.concept_local == local), None)
    return list(merge.derived_from) if merge is not None else []


def evidence_entries(model: MergedOntology, local: str) -> list[dict[str, Any]]:
    """The evidence of *local*: quote, verified, page, and the document's title, path and
    ``sha256`` (the hash of the file the quote was read from)."""
    out = []
    for ev in dict.fromkeys(grounds(model, local)):
        row = model.evidence.get(ev)
        if row is None:
            continue
        doc = model.documents.get(row.document)
        out.append(
            {
                "quote": row.quote,
                "verified": row.verified,
                "page": row.page,
                "document": doc.title if doc else "",
                "path": doc.path if doc else "",
                "sha256": doc.sha256 if doc else "",
            }
        )
    return out


def concept_status(
    model: MergedOntology, local: str, confirmed: frozenset[str] = frozenset()
) -> str:
    """The trust status of concept *local* of *model* (see the module docstring);
    *confirmed* is :func:`confirmed_locals` of the served revision."""
    cls = model.classes.get(local)
    if cls is not None and cls.source == "structured":
        return TABLE
    if local in confirmed:
        return CONFIRMED
    rows = [model.evidence.get(ev) for ev in dict.fromkeys(grounds(model, local))]
    rows = [r for r in rows if r is not None]
    if rows and all(r.verified for r in rows):
        return MODEL_VERIFIED
    return MODEL_UNVERIFIED
