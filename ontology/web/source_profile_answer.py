# SPDX-License-Identifier: MIT
"""The body of ``GET /sources/{name}/profile``: the stored profile (response-time rule applied
by :func:`ontology.source_profiles.visible`), the stored lineage, and the concepts each column
feeds, merged per column name.

Concepts come from the *served* snapshot (the published revision while publish approval is
on): a Term whose column attribute has ``source_column == "<schema>.<table>.<column>"`` (files
sources use schema ``public``; database table keys already carry their schema), plus the
document concepts folded into that Term and those aligned with it. Foreign keys the engine
inferred (``semantic_fk`` properties) are merged as ``references`` with ``inferred: true``
unless a declared one exists for the column. Only file names reach the answer (never a path).

The grade findings (``grade.findings.columns``) are merged into the column rows for every source
kind; findings with no row come back as ``flagged_elsewhere``. A profile taken from an earlier
load than the source's latest successful one answers ``tables: [], unavailable: "stale"``."""

from __future__ import annotations

from typing import Any

from ontology import source_profiles
from ontology.ontology.model import MergedOntology

FILES_SCHEMA = "public"


def _columns_of(
    visible: dict[str, Any], lineage: dict[str, Any], table: str
) -> list[dict[str, Any]]:
    """The column rows of *table*: the profile's (counts, types, values) when it has them,
    else the names (and pg types) the lineage stored."""
    shown = (visible.get(table) or {}).get("columns") or []
    if shown:
        return [dict(c) for c in shown]
    stored = (lineage.get(table) or {}).get("columns") or {}
    return [
        {"name": name, **({"type": c["type"]} if "type" in c else {})} for name, c in stored.items()
    ]


def _merge_finding(col: dict[str, Any], table: str, findings: list[dict[str, Any]]) -> None:
    """Give *col* the grade and rule the source's grade findings recorded for it (a rule mask
    the profile already carries wins) and remove the finding from *findings*. A database
    finding may name the table with or without its schema."""
    short = table.rsplit(".", 1)[-1]
    for i, f in enumerate(findings):
        if f.get("column") == col["name"] and f.get("table") in (table, short):
            if col.get("masked") != "rule":
                col["grade"], col["rule"] = f["grade"], f["rule"]
            del findings[i]
            return


def _concept(local: str, label: str, kind: str) -> dict[str, str]:
    return {"id": local, "label": label, "kind": kind}


def _term_concepts(model: MergedOntology, term_local: str) -> list[dict[str, str]]:
    term = model.classes.get(term_local)
    if term is None:
        return []
    out = [_concept(term.local, term.label, "term")]
    seen = {term.local}

    def add(local: str, label: str, kind: str) -> None:
        if local not in seen:
            seen.add(local)
            out.append(_concept(local, label, kind))

    for m in model.merges:
        if m.term_local == term_local:
            add(m.concept_local, m.concept_name, m.concept_kind)
    for a in model.axioms:
        if a.source != "alignment" or not a.accepted:
            continue
        if term_local not in (a.subject, a.object):
            continue
        other = model.classes.get(a.object if a.subject == term_local else a.subject)
        if other is not None and other.source != "structured":
            add(other.local, other.label, other.kind)
    return out


def _snapshot_model(api: Any, view: Any) -> MergedOntology | None:
    from ontology.web.api import ApiError

    try:
        return api.snapshot(project=view)[1]
    except ApiError:
        return None


def _inferred(
    model: MergedOntology, source: str, resolve: dict[str, tuple[str, str]]
) -> dict[tuple[str, str], dict[str, Any]]:
    """``{(table, column): reference}`` of the engine-inferred foreign keys of *source*."""
    attrs = {p.local: p for p in model.properties.values() if p.owner == source}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for p in model.properties.values():
        if p.source != "semantic_fk" or p.owner != source:
            continue
        origin = resolve.get(p.source_column)
        # ``fk-<target attribute id>-<n>``: the engine names the FK after the attribute it
        # points at; the attribute must live in the property's range Term.
        target_attr = attrs.get("attr-" + p.local[3:].rsplit("-", 1)[0])
        if target_attr is not None and target_attr.domain != p.range:
            target_attr = None
        target = resolve.get(target_attr.source_column) if target_attr else None
        if origin and target:
            out.setdefault(origin, {"table": target[0], "column": target[1], "inferred": True})
    return out


def profile_answer(
    api: Any,
    view: Any,
    source: Any,
    *,
    grade: dict[str, Any] | None,
    grade_row: Any,
    fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The answer for one source of *view*. *fallback* (data grades off only) stands in when
    the store has no current profile: ``{"unavailable": reason}`` or an unstored
    ``{"profile", "lineage"}`` derived from the served snapshot."""
    head: dict[str, Any] = {"source": source.name, "kind": source.kind}
    if grade is not None:
        head["grade"] = grade
    if source.kind == "documents":
        return {**head, "tables": []}
    stored = view.get_source_profile(source.id)
    if fallback is not None and (
        stored is None or source_profiles.is_stale(stored, view.get_file_manifest_stamp(source.id))
    ):
        if fallback.get("unavailable"):
            return {**head, "tables": [], "unavailable": fallback["unavailable"]}
        stored = fallback
    elif stored is None:
        return {**head, "tables": [], "unavailable": "not_built"}
    elif source_profiles.is_stale(stored, view.get_file_manifest_stamp(source.id)):
        return {**head, "tables": [], "unavailable": "stale"}
    lineage = (stored.get("lineage") or {}).get("tables") or {}
    visible = source_profiles.visible(stored.get("profile"), grade_row)
    names = [*visible, *(t for t in lineage if t not in visible)]
    is_files = source.kind != "database"
    prefix = f"{FILES_SCHEMA}." if is_files else ""
    resolve = {
        f"{prefix}{table}.{col}": (table, col)
        for table in names
        for col in {c["name"] for c in _columns_of(visible, lineage, table)}
    }
    model = _snapshot_model(api, view)
    by_column: dict[str, list[dict[str, str]]] = {}
    inferred: dict[tuple[str, str], dict[str, Any]] = {}
    owners: dict[str, str] = {}  # table key -> the Term its columns belong to
    if model is not None:
        # Foreign-key columns are not attributes in the real model (only ``fk-`` properties
        # carry their ``source_column``), so they feed the Term that owns the key; an
        # attribute on the same column wins. A key column no property names (one that points
        # back at its own table has no ``fk-`` property) still belongs to its table's Term.
        for kind in ("semantic_fk", "structured"):
            for p in model.properties.values():
                if p.source == kind and p.owner == source.name and p.source_column:
                    by_column[p.source_column] = _term_concepts(model, p.domain)
                    owners.setdefault(p.source_column.rsplit(".", 1)[0], p.domain)
        inferred = _inferred(model, source.name, resolve)
    findings = [dict(f) for f in ((grade or {}).get("findings") or {}).get("columns") or []]
    tables = []
    for table in names:
        entry = lineage.get(table) or {}
        origin = dict(entry.get("origin") or {})
        derived = origin.pop("derived_from", [])
        stored_cols = entry.get("columns") or {}
        columns = []
        for col in _columns_of(visible, lineage, table):
            name = col["name"]
            info = stored_cols.get(name) or {}
            if info.get("original"):
                col["original"] = info["original"]
            ref = info.get("references") or inferred.get((table, name))
            if ref:
                col["references"] = ref
            col["concepts"] = by_column.get(f"{prefix}{table}.{name}") or (
                _term_concepts(model, owners[f"{prefix}{table}"])
                if ref and model is not None and f"{prefix}{table}" in owners
                else []
            )
            _merge_finding(col, table, findings)
            columns.append(col)
        shown = visible.get(table) or {}
        row: dict[str, Any] = {
            "name": table,
            "rows": shown.get("rows"),
            "origin": origin,
            "derived_from": derived,
            "columns": columns,
        }
        if "skipped" in shown:
            row["skipped"] = shown["skipped"]
        tables.append(row)
    out = {**head, "tables": tables}
    if findings:  # flagged columns the answer has no row for keep the old flagged table
        out["flagged_elsewhere"] = findings
    if (stored.get("lineage") or {}).get("unavailable"):
        out["unavailable"] = stored["lineage"]["unavailable"]
    return out
