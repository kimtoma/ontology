# SPDX-License-Identifier: MIT
"""How complete a snapshot is (``GET /api/ontology/quality``): what to fill in next.

Four checks over the concepts of a :class:`~ontology.ontology.model.MergedOntology`
(its classes and individuals), each a count of concepts that pass out of those it
applies to, with the first concepts that do not:

* ``connected`` -- the concept takes part in a relation: an object property, an accepted
  axiom or a fold into a Term. A column concept (kind ``attribute``) passes when a
  property points at it. A list of unrelated terms is a glossary, not an ontology.
* ``defined`` -- it has a definition that says something: not empty, not upstream's
  fallback description, and more than the importer's own sentence about where the item
  sits ("Column x of dataset y.", "Node type X").
* ``evidenced`` -- a document concept with at least one verified quote.
* ``grounded`` -- only with structured sources: a document concept (columns aside) joined
  to a Term of the data, by a fold (the concept is then part of the Term and counted
  here only) or an accepted alignment axiom.

Nothing is stored and no model is called: the numbers are a pure function of the
snapshot, so they are comparable across revisions.
"""

from __future__ import annotations

import re
from typing import Any

from ontology.ontology.model import MergedOntology

CHECKS: tuple[str, ...] = ("connected", "defined", "evidenced", "grounded")
MAX_ITEMS = 50
#: a definition with fewer characters of its own than this says nothing yet
MIN_DEFINITION_CHARS = 12
#: sentences the importer (``unstructured/ossie_import.py``) writes about where an item
#: sits; they locate it and define nothing
_GENERATED = re.compile(
    r"Column \S+ of (?:dataset|table) [^.]*(?:, datatype [^.]*)?\."
    r"|Node type [\w ]+?:"
    r"|(?:Dataset|Metric|Concept|Glossary term|Table|Edge type) [^.]*\.$"
    r"|Source: \S+\."
    r"|Primary key: [^.]*\."
    r"|Typical values: [^.]*\."
)


def substance(definition: str) -> str:
    """*definition* without the importer's locating sentences."""
    return " ".join(_GENERATED.sub(" ", definition or "").split())


def _check(
    name: str, passed: list[bool], nodes: list[dict[str, Any]], limit: int | None
) -> dict[str, Any]:
    missing = [n for ok, n in zip(passed, nodes, strict=True) if not ok]
    total = len(nodes)
    return {
        "id": name,
        "passed": total - len(missing),
        "total": total,
        "share": round((total - len(missing)) / total, 4) if total else None,
        "missing": len(missing),
        "items": missing[:limit],
    }


def quality(model: MergedOntology, *, limit: int | None = MAX_ITEMS) -> dict[str, Any]:
    """The checks of *model*; each lists its first *limit* failing concepts (None: all)."""
    related: set[str] = set()
    pointed: set[str] = set()
    for p in model.properties.values():
        if p.source == "vocabulary":
            continue
        if p.value_concept:
            pointed.add(p.value_concept)
        if p.kind == "object":
            related.update(x for x in (p.domain, p.range, p.subject_node, p.object_node) if x)
    for a in model.axioms:
        if a.accepted or a.source == "document":
            related.update((a.subject, a.object))
    grounded = model.aligned_terms()
    folded: set[str] = set()
    for m in model.merges:
        related.update((m.concept_local, m.term_local))
        folded.add(m.concept_local)
    for a in model.axioms:
        if a.source == "alignment" and a.accepted:
            folded.update((a.subject, a.object))
    fallback = set(model.fallback_terms)

    nodes: list[dict[str, Any]] = []
    flags: dict[str, list[bool | None]] = {c: [] for c in CHECKS}

    def add(local, label, kind, source, text, evidence, *, document: bool) -> None:
        nodes.append({"id": local, "label": label, "kind": kind, "source": source})
        attribute = kind == "attribute"
        flags["connected"].append(local in (pointed | related if attribute else related))
        generated = not document and label in fallback
        flags["defined"].append(not generated and len(substance(text)) >= MIN_DEFINITION_CHARS)
        verified = any(e in model.evidence and model.evidence[e].verified for e in evidence)
        flags["evidenced"].append(verified if document else None)
        flags["grounded"].append(
            (local in folded or local in grounded) if document and not attribute else None
        )

    for c in model.classes.values():
        document = c.source != "structured"
        add(
            c.local,
            c.label,
            c.kind or ("term" if not document else ""),
            c.structured_source or c.documents_source,
            c.definitions[0] if c.definitions else c.comment,
            c.derived_from,
            document=document,
        )
    for i in model.individuals.values():
        add(i.local, i.label, i.kind, i.documents_source, i.comment, i.derived_from, document=True)

    # a folded concept is no node of its own any more: it counts as grounded
    known = {n["id"] for n in nodes}
    merged = [
        {
            "id": m.term_local,
            "label": m.concept_name,
            "kind": m.concept_kind,
            "source": m.documents_source,
        }
        for m in model.merges
        if m.concept_local not in known and m.concept_kind != "attribute"
    ]
    checks = []
    for name in CHECKS:
        if name == "grounded" and not model.structured_sources:
            continue
        applies = [(f, n) for f, n in zip(flags[name], nodes, strict=True) if f is not None]
        if name == "grounded":
            applies += [(True, n) for n in merged]
        checks.append(_check(name, [bool(f) for f, _ in applies], [n for _, n in applies], limit))
    return {"concepts": len(nodes), "checks": checks}
