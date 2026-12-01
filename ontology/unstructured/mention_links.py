# SPDX-License-Identifier: MIT
"""Links between imported concepts that name each other.

An imported glossary is one file per term, so a term's definition can name another term
("bid rate = bid amount / estimated price") without the import stating any relation: each
term arrives as a concept of its own, connected to nothing. :func:`link_mentions` reads
the definitions of the imported concepts after consolidation and adds a relation wherever
one names another concept verbatim:

* ``depends_on`` when the name stands in the ``Formula:`` part of the definition,
* ``related_to`` otherwise.

Nothing is sent to a model and nothing is guessed: a link is added only when the quote
already stored as the subject's evidence holds the name, and that quote becomes the
relation's evidence. Names match whole (a Latin name on word boundaries, a Hangul name
not inside a longer word on its left; particles may follow), ignoring case and spacing
("입찰보증금" names "입찰 보증금"); the longest name wins where names overlap; a name two
concepts share links to neither, and a name under three characters links nothing. Attribute concepts (columns) are never linked: their
names are too generic ("status", "amount") and they already hang on their table.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence

from ontology.store.documents import ConceptRecord, EvidenceRecord, RelationRecord

#: Bump when the matching rules change: part of a consolidation's cache identity.
VERSION = "1"
FORMULA_MARK = "Formula:"
#: shorter names are everyday words ("회사", "사업", "항목") more often than terms
MIN_NAME_CHARS = 3
#: a definition naming more concepts than this is a listing, not a statement about them
MAX_LINKS_PER_CONCEPT = 12
_WORD = r"0-9A-Za-z_"
_HANGUL = r"가-힣"


def _pattern(name: str) -> re.Pattern[str] | None:
    tokens = name.split()
    if not tokens:
        return None
    compact = "".join(tokens)
    if len(compact) < MIN_NAME_CHARS or compact.isdigit():
        return None
    body = r"\s*".join(re.escape(t) for t in tokens)
    left = rf"(?<![{_WORD}{_HANGUL}])"
    right = rf"(?![{_WORD}])" if re.match(rf"[{_WORD}]", compact[-1]) else ""
    return re.compile(left + body + right, re.IGNORECASE)


def _imported(concept: ConceptRecord, chunks: Collection[str]) -> bool:
    return bool(concept.evidence) and all(e.chunk_id in chunks for e in concept.evidence)


def _quote(concept: ConceptRecord, pattern: re.Pattern[str]) -> EvidenceRecord | None:
    return next((e for e in concept.evidence if e.verified and pattern.search(e.quote)), None)


def link_mentions(
    concepts: Sequence[ConceptRecord],
    relations: Sequence[RelationRecord],
    imported_chunks: Collection[str],
) -> list[RelationRecord]:
    """The relations to add to *relations*: one per pair of concepts where an imported
    concept's definition names the other (see the module docstring). Pairs *relations*
    already connect, in either direction, are left alone."""
    targets = [c for c in concepts if c.kind != "attribute"]
    owners: dict[str, list[ConceptRecord]] = {}
    for c in targets:
        for name in {n.casefold(): n for n in (c.name, *c.synonyms)}.values():
            owners.setdefault("".join(name.split()).casefold(), []).append(c)
    names: list[tuple[re.Pattern[str], ConceptRecord, int]] = []
    for key, found in owners.items():
        if len({c.name for c in found}) != 1:
            continue  # ambiguous: two concepts answer to this name
        shown = next(
            n for n in (found[0].name, *found[0].synonyms) if "".join(n.split()).casefold() == key
        )
        if (pattern := _pattern(shown)) is not None:
            names.append((pattern, found[0], len(key)))
    names.sort(key=lambda n: (-n[2], n[1].name))

    connected = {frozenset((r.subject, r.object)) for r in relations}
    found_links: list[tuple[int, str, str, RelationRecord]] = []
    for subject in targets:
        if not subject.definition or not _imported(subject, imported_chunks):
            continue
        formula_at = subject.definition.find(FORMULA_MARK)
        # the marker is the importer's wording, not the glossary's
        text = subject.definition.replace(FORMULA_MARK, " " * len(FORMULA_MARK))
        taken: list[tuple[int, int]] = []
        mine: dict[str, RelationRecord] = {}
        for pattern, target, _ in names:
            for match in pattern.finditer(text):
                span = match.span()
                if any(span[0] < end and start < span[1] for start, end in taken):
                    continue
                taken.append(span)
                if target.name == subject.name or target.name in mine:
                    continue
                evidence = _quote(subject, pattern)
                if evidence is None:
                    continue
                in_formula = formula_at >= 0 and span[0] > formula_at
                mine[target.name] = RelationRecord(
                    subject=subject.name,
                    predicate="depends_on" if in_formula else "related_to",
                    object=target.name,
                    label=f"mentions: {' '.join(match.group(0).split())}",
                    evidence=[evidence],
                )
        if len(mine) > MAX_LINKS_PER_CONCEPT:
            continue
        for rel in mine.values():
            rank = 0 if rel.predicate == "depends_on" else 1
            found_links.append((rank, rel.subject, rel.object, rel))
    out: list[RelationRecord] = []
    for _, _, _, rel in sorted(found_links, key=lambda f: f[:3]):
        pair = frozenset((rel.subject, rel.object))
        if pair not in connected:
            connected.add(pair)
            out.append(rel)
    return out
