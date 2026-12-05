# SPDX-License-Identifier: MIT
"""Where a source's tables and columns come from: SQLite foreign keys plus the database
lineage builder. No row of any source is read here (SQLite: ``sqlite_master`` and ``PRAGMA
table_info``/``foreign_key_list`` only; Postgres: catalog queries only).

Lineage shape (stored with the source's profile, see ``ontology/source_profiles.py``)::

    {"tables": {<table>: {"origin": {"kind": "file"|"sheet"|"sqlite"|"table"|"view",
                                     "file"?, "sheet"?, "derived_from"?: [tables]},
                          "columns": {<col>: {"original"?, "type"?,
                                              "references"?: {"table", "column"}}}}},
     "unavailable"?: "<reason>"}

Every reader tolerates what it cannot read (an unreadable file gives nothing); none raises.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def sqlite_table_references(path: Path, table: str) -> dict[str, dict[str, str]]:
    """``{column: {"table", "column"}}`` for the foreign keys of *table* (its name in the
    SQLite file, original case) in *path*, from ``PRAGMA foreign_key_list`` (read-only; schema
    only). A reference without a target column points at the target's single primary-key
    column. Any error gives ``{}``."""
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
            out: dict[str, dict[str, str]] = {}
            for row in conn.execute(f"PRAGMA foreign_key_list({_quote(table)})"):
                target, column, target_column = row[2], row[3], row[4]
                if not target_column:
                    keys = [
                        r[1] for r in conn.execute(f"PRAGMA table_info({_quote(target)})") if r[5]
                    ]
                    target_column = keys[0] if len(keys) == 1 else ""
                out.setdefault(column, {"table": target, "column": target_column})
            return out
    except Exception as exc:  # noqa: BLE001 - lineage is best effort
        logger.warning("  no SQLite references for %s (%s)", table, type(exc).__name__)
        return {}


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def database_lineage(
    columns: Iterable[Sequence[str]],
    fks: Iterable[Sequence[str]],
    views: Iterable[Sequence[Any]],
) -> dict[str, Any]:
    """Lineage of a Postgres database from catalog rows only.

    *columns*: ``(schema, table, column, type)`` in column order; *fks*: the ``fk`` rows of
    ``pipeline._pg_foreign_keys`` (``"fk", constraint schema, name, schema, table, column,
    referenced schema, table, column, position``); *views*: ``(view schema, view name, dependency schema | None, dependency
    name | None)`` rows from the ``pg_rewrite``/``pg_depend`` catalog query (a view with no
    dependency has one row with ``None`` values).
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
    for schema, name, dep_schema, dep_name in views:
        entry = tables.setdefault(f"{schema}.{name}", {"origin": {}, "columns": {}})
        origin = entry["origin"]
        if origin.get("kind") != "view":
            origin.clear()
            origin.update(kind="view", derived_from=[])
        dep = f"{dep_schema}.{dep_name}" if dep_name else None
        if dep and dep != f"{schema}.{name}" and dep not in origin["derived_from"]:
            origin["derived_from"].append(dep)
    return {"tables": tables}


def unavailable(reason: str) -> dict[str, Any]:
    return {"tables": {}, "unavailable": reason}
