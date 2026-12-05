# SPDX-License-Identifier: MIT
"""Where a source's tables and columns come from: pure parsers plus the database lineage
builder. No row of any source is read here (SQLite: ``sqlite_master`` and ``PRAGMA
table_info`` only; Postgres: catalog queries only).

Lineage shape (stored with the source's profile, see ``ontology/source_profiles.py``)::

    {"tables": {<table>: {"origin": {"kind": "file"|"sheet"|"sqlite"|"table"|"view",
                                     "file"?, "sheet"?, "derived_from"?: [tables]},
                          "columns": {<col>: {"original"?, "type"?,
                                              "references"?: {"table", "column"}}}}},
     "unavailable"?: "<reason>"}

Every parser tolerates what it cannot read (unparsable definitions give nothing); none raises.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

logger = logging.getLogger(__name__)


def _ref_target(ref: exp.Expression) -> tuple[str, list[str]] | None:
    """``(table, [columns])`` of a ``REFERENCES`` clause (columns may be empty)."""
    node = ref.this
    columns: list[str] = []
    if isinstance(node, exp.Schema):
        columns = [i.name for i in node.expressions]
        node = node.this
    if not isinstance(node, exp.Table) or not node.name:
        return None
    return node.name, columns


def sqlite_references(ddl: str) -> dict[str, dict[str, str]]:
    """``{column: {"table", "column"}}`` for the ``REFERENCES`` of one ``CREATE TABLE``
    statement, inline or table-level. A reference without a target column has ``"column":
    ""`` (the target's primary key). Unparsable DDL gives ``{}``."""
    try:
        tree = sqlglot.parse_one(ddl, read="sqlite")
    except Exception:  # noqa: BLE001 - a broken definition has no lineage
        return {}
    if tree is None:
        return {}
    out: dict[str, dict[str, str]] = {}
    for definition in tree.find_all(exp.ColumnDef):
        for constraint in definition.args.get("constraints") or []:
            kind = constraint.args.get("kind")
            target = _ref_target(kind) if isinstance(kind, exp.Reference) else None
            if target:
                table, cols = target
                out.setdefault(definition.name, {"table": table, "column": cols[0] if cols else ""})
    for fk in tree.find_all(exp.ForeignKey):
        ref = fk.args.get("reference")
        target = _ref_target(ref) if isinstance(ref, exp.Reference) else None
        if not target:
            continue
        table, cols = target
        for i, column in enumerate(i.name for i in fk.expressions):
            out.setdefault(column, {"table": table, "column": cols[i] if i < len(cols) else ""})
    return out


def sqlite_table_references(path: Path, table: str) -> dict[str, dict[str, str]]:
    """The references of *table* in the SQLite file *path* (read-only; schema only). A
    missing target column is filled with the target's single primary-key column. Any error
    gives ``{}``."""
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name = ?", (table,)
            ).fetchone()
            refs = sqlite_references(row[0]) if row and row[0] else {}
            for ref in refs.values():
                if ref["column"]:
                    continue
                keys = [
                    r[1]
                    for r in conn.execute(
                        f'PRAGMA table_info("{ref["table"].replace(chr(34), "")}")'
                    )
                    if r[5]
                ]
                if len(keys) == 1:
                    ref["column"] = keys[0]
            return refs
    except Exception as exc:  # noqa: BLE001 - lineage is best effort
        logger.warning("  no SQLite references for %s (%s)", table, type(exc).__name__)
        return {}


def view_sources(definition: str, *, schema: str) -> list[str]:
    """The ``schema.table`` names a Postgres view definition reads, first appearance first:
    CTE names are excluded, unqualified names get the view's *schema*. Unparsable gives
    ``[]``."""
    try:
        tree = sqlglot.parse_one(definition, read="postgres")
    except Exception:  # noqa: BLE001
        return []
    if tree is None:
        return []
    ctes = {c.alias for c in tree.find_all(exp.CTE)}
    out: list[str] = []
    for table in tree.find_all(exp.Table):
        if not table.name or (not table.db and table.name in ctes):
            continue
        name = f"{table.db or schema}.{table.name}"
        if name not in out:
            out.append(name)
    return out


def database_lineage(
    columns: Iterable[Sequence[str]],
    fks: Iterable[Sequence[str]],
    views: Iterable[Sequence[Any]],
) -> dict[str, Any]:
    """Lineage of a Postgres database from catalog rows only.

    *columns*: ``(schema, table, column, type)`` in column order; *fks*: the ``fk`` rows of
    ``pipeline._pg_foreign_keys`` (``"fk", constraint schema, name, schema, table, column,
    referenced schema, table, column, position``); *views*: ``(schema, name, definition)``.
    Tables are keyed ``schema.table``; every column stores its pg type."""
    tables: dict[str, Any] = {}
    for schema, table, column, pg_type in columns:
        entry = tables.setdefault(f"{schema}.{table}", {"origin": {"kind": "table"}, "columns": {}})
        entry["columns"][column] = {"type": pg_type}
    for row in fks:
        _, _, _, schema, table, column, ref_schema, ref_table, ref_column, *_ = row
        col = tables.get(f"{schema}.{table}", {}).get("columns", {}).get(column)
        if col is not None and "references" not in col:
            col["references"] = {"table": f"{ref_schema}.{ref_table}", "column": ref_column}
    for schema, name, definition in views:
        entry = tables.setdefault(f"{schema}.{name}", {"origin": {}, "columns": {}})
        entry["origin"] = {
            "kind": "view",
            "derived_from": view_sources(definition or "", schema=schema),
        }
    return {"tables": tables}


def unavailable(reason: str) -> dict[str, Any]:
    return {"tables": {}, "unavailable": reason}
