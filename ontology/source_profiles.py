# SPDX-License-Identifier: MIT
"""Profile the files of a source while a build loads them: counts, types and, for the columns
that pass the storage filter, a few values; plus the lineage known at load time.

Where a cell value may live (and nowhere else: not in step details, logs, snapshots, exports,
agent answers or error bodies):

* the stored profile, after the **storage filter** (:func:`profile_tables`): a column graded
  above ``O`` by :func:`ontology.grades.column_grade` gets no value at all (``masked: "rule"``),
  ``min``/``max`` exist only for numeric and date/time columns that are not identifier-like
  (integers whose values are nearly all different), ``top`` only for scalar columns (text,
  numeric, boolean, date/time; never nested or JSON) with at most :data:`TOP_MAX_DISTINCT`
  distinct values that are at most half the rows, every value cut to :data:`VALUE_MAX_CHARS`;
  a column any of whose candidate values embeds a resident number, phone or email (substring
  search) is masked ``"rule"`` and keeps no value at all. A value that fails the filter is never even queried;
* the API answer, after the **response-time rule** (:func:`visible`): values only for a source
  whose grade is confirmed and is ``O`` or ``S``.

Profiling can never fail or noticeably block a build: :func:`profile_tables` records
``{"skipped": "timeout" | "failed"}`` for a table that overran its budget or raised, and
:func:`record` swallows every error. Logs name the exception class only (DuckDB messages can
contain cell values).
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ontology import formats, grades, source_lineage
from ontology.structured.loaders import quote_ident

if TYPE_CHECKING:
    import duckdb

    from ontology.structured.loaders import TablePlan

logger = logging.getLogger(__name__)

#: seconds one table may take; a single DuckDB statement is cut off with ``interrupt()`` from a
#: timer thread (cancelled when the table is done), and the budget is also checked between the
#: queries of a table
TABLE_BUDGET_SECONDS = 10.0
#: seconds a whole source may take; once spent, the remaining tables are recorded
#: ``{"skipped": "timeout"}`` without running a query
SOURCE_BUDGET_SECONDS = 60.0
SAMPLE_ROWS = 1000
TOP_LIMIT = 5
TOP_MAX_DISTINCT = 20
VALUE_MAX_CHARS = 40
_JSON_SAFE_INT = 2**53

_NUMERIC = {
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "BIGINT",
    "HUGEINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
    "UHUGEINT",
    "FLOAT",
    "DOUBLE",
    "DECIMAL",
}
_INTEGER = {
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "BIGINT",
    "HUGEINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
    "UHUGEINT",
}
_TEMPORAL = {"DATE", "TIME", "TIME WITH TIME ZONE"}
_TEXTUAL = {"VARCHAR", "TEXT", "CHAR", "BPCHAR", "STRING"}
#: tables up to this many rows get an exact ``count(DISTINCT)``; larger ones an approximation
EXACT_DISTINCT_ROWS = 100_000
#: above :data:`EXACT_DISTINCT_ROWS` the approximate distinct count must stay this low for ``top``
APPROX_TOP_MAX_DISTINCT = 16
#: an integer column whose distinct values are at least this share of its non-null rows reads as
#: an identifier (subscriber number, customer id): its min/max could be one person's value
IDENTIFIER_RATIO = 0.9


class _Timeout(Exception):
    pass


def _base_type(duck_type: str) -> str:
    return duck_type.split("(")[0].strip().upper()


def orderable(duck_type: str) -> bool:
    """True for the types ``min``/``max`` may be stored for: numeric and date/time only
    (never text, BLOB, interval, boolean or nested types)."""
    base = _base_type(duck_type)
    return base in _NUMERIC or base in _TEMPORAL or base.startswith("TIMESTAMP")


def scalar_type(duck_type: str, pg_type: str = "") -> bool:
    """True for the types ``top`` may be stored for: text, numeric, boolean, date/time. Never
    nested (STRUCT/LIST/MAP/UNION), JSON/jsonb or BLOB columns."""
    if pg_type.lower() in ("jsonb", "json"):
        return False
    base = _base_type(duck_type)
    return orderable(duck_type) or base in _TEXTUAL or base == "BOOLEAN"


def identifier_like(duck_type: str, nulls_free: int, distinct: int) -> bool:
    """An integer column whose values are (nearly) all different: no min/max for it."""
    return (
        _base_type(duck_type) in _INTEGER
        and nulls_free > 0
        and distinct >= IDENTIFIER_RATIO * nulls_free
    )


def _cut(value: object) -> str:
    return str(value)[:VALUE_MAX_CHARS]


def _scalar(value: object) -> Any:
    """A JSON-safe form of a min/max: small ints and finite floats stay numbers, everything
    else (HUGEINT, DECIMAL, dates, timestamps) becomes a string."""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int) and abs(value) <= _JSON_SAFE_INT:
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return _cut(value)


def aggregate_sql(plan: TablePlan, allowed: Sequence[bool], *, exact: bool = False) -> str:
    """One pass over the table: ``count(*)`` and, per column ``i`` (aliased ``c<i>``),
    ``count``, ``count(DISTINCT)`` (*exact*) or ``approx_count_distinct`` and, where *allowed* (not rule-masked) and the type is
    orderable, ``min`` and ``max``. A masked column is never aggregated into a value."""
    parts = ["count(*)"]
    for i, col in enumerate(plan.columns):
        ref = quote_ident(f"c{i}")
        distinct = f"count(DISTINCT {ref})" if exact else f"approx_count_distinct({ref})"
        parts += [f"count({ref})", distinct]
        if allowed[i] and orderable(col.duck_type):
            parts += [f"min({ref})", f"max({ref})"]
    return f"SELECT {', '.join(parts)} FROM {_source(plan)}"


def top_sql(plan: TablePlan, index: int) -> str:
    """The bounded top-:data:`TOP_LIMIT` values of column *index* (as text, with counts)."""
    ref = quote_ident(f"c{index}")
    return (
        f"SELECT CAST({ref} AS VARCHAR) AS v, count(*) AS n FROM {_source(plan)} "
        f"WHERE {ref} IS NOT NULL GROUP BY v ORDER BY n DESC, v LIMIT {TOP_LIMIT}"
    )


def _source(plan: TablePlan) -> str:
    aliases = ", ".join(quote_ident(f"c{i}") for i in range(len(plan.columns)))
    return f"({plan.select_sql}) AS t({aliases})"


def storage_rule(original: str, name: str, values: Sequence[object]) -> tuple[str, str] | None:
    """``(grade, rule)`` when the column is graded above ``O`` (header first, then the loaded
    name, like :func:`ontology.source_grading.grade_columns`), else ``None``."""
    grade, rule = "O", ""
    if original and original != name:
        grade, rule = grades.column_grade(original, values)
    if grade == "O":
        grade, rule = grades.column_grade(name, values)
    return None if grade == "O" else (grade, rule)


def _profile_table(
    plan: TablePlan,
    duck: duckdb.DuckDBPyConnection,
    sample: tuple[Sequence[str], Sequence[Sequence[object]]] | None,
    deadline: float,
) -> dict[str, Any]:
    def check() -> None:
        if time.monotonic() > deadline:
            raise _Timeout

    n = len(plan.columns)
    if sample is not None and len(sample[0]) == n:
        rows = sample[1]
    else:
        rows = duck.execute(f"SELECT * FROM {_source(plan)} LIMIT {SAMPLE_ROWS}").fetchall()
    check()
    rules = [
        storage_rule(col.original, col.name, [r[i] for r in rows])
        for i, col in enumerate(plan.columns)
    ]
    del rows
    allowed = [r is None for r in rules]
    check()
    total = int(duck.execute(f"SELECT count(*) FROM {_source(plan)}").fetchone()[0])
    check()
    exact = total <= EXACT_DISTINCT_ROWS
    agg = duck.execute(aggregate_sql(plan, allowed, exact=exact)).fetchone()
    check()
    out: dict[str, Any] = {}
    pos = 1
    for i, col in enumerate(plan.columns):
        non_null = int(agg[pos])
        entry: dict[str, Any] = {
            "type": col.pg_type,
            "nulls": total - non_null,
            "distinct": min(int(agg[pos + 1]), non_null),
        }
        pos += 2
        if not allowed[i]:
            grade, rule = rules[i]  # type: ignore[misc]
            entry.update(masked="rule", rule=rule, grade=grade)
        elif orderable(col.duck_type):
            low, high = agg[pos], agg[pos + 1]
            pos += 2
            if low is not None and not identifier_like(col.duck_type, non_null, entry["distinct"]):
                entry["min"], entry["max"] = _scalar(low), _scalar(high)
        out[col.name] = entry
    top_cap = min(TOP_MAX_DISTINCT, total / 2, *([] if exact else [APPROX_TOP_MAX_DISTINCT]))
    for i, col in enumerate(plan.columns):
        entry = out[col.name]
        if (
            "masked" not in entry
            and scalar_type(col.duck_type, col.pg_type)
            and 0 < entry["distinct"] <= top_cap
        ):
            check()
            found = duck.execute(top_sql(plan, i)).fetchall()
            entry["top"] = [{"value": _cut(v), "count": int(c)} for v, c in found]
            candidates = [str(v) for v, _ in found]
        else:
            candidates = []
        if "masked" not in entry:
            candidates += [str(entry[k]) for k in ("min", "max") if k in entry]
            hit = next((h for h in map(grades.text_hit, candidates) if h), None)
            if hit is not None:  # defence in depth: a stored value that embeds personal data
                for key in ("min", "max", "top"):
                    entry.pop(key, None)
                entry.update(masked="rule", rule=hit[1], grade=hit[0])
    return {"rows": total, "columns": out}


def profile_tables(
    plans: Sequence[TablePlan],
    duck: duckdb.DuckDBPyConnection,
    *,
    samples: Mapping[str, tuple[Sequence[str], Sequence[Sequence[object]]]] | None = None,
    budget: float = TABLE_BUDGET_SECONDS,
    total_budget: float = SOURCE_BUDGET_SECONDS,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(profile, lineage)`` of the loaded tables. *samples* are the rows the grade step
    already took (``{table: (column names, rows)}``); a table without one is sampled here.

    Never raises for a table: an overrun gives ``{"skipped": "timeout"}``, any other error
    ``{"skipped": "failed"}`` (one log line, exception class only). Once *total_budget* seconds
    are spent on the source, every remaining table is ``{"skipped": "timeout"}`` unqueried."""
    tables: dict[str, Any] = {}
    lineage: dict[str, Any] = {}
    by_name = {plan.name: plan for plan in plans}
    stop = time.monotonic() + total_budget
    for plan in plans:
        lineage[plan.name] = _lineage_table(plan, by_name)
        if time.monotonic() >= stop:
            tables[plan.name] = {"skipped": "timeout"}
            continue
        timer = None
        fired = threading.Event()
        try:
            own = min(budget, max(stop - time.monotonic(), 0.001))
            timer = threading.Timer(own, lambda: (fired.set(), duck.interrupt()))
            timer.daemon = True
            timer.start()
            deadline = time.monotonic() + own
            tables[plan.name] = _profile_table(plan, duck, (samples or {}).get(plan.name), deadline)
        except _Timeout:
            tables[plan.name] = {"skipped": "timeout"}
            logger.warning("  profile of %s skipped (timeout)", plan.name)
        except Exception as exc:  # noqa: BLE001 - profiling must never fail a build
            reason = "timeout" if fired.is_set() else "failed"
            tables[plan.name] = {"skipped": reason}
            logger.warning("  profile of %s skipped (%s)", plan.name, type(exc).__name__)
        finally:
            if timer is not None:
                timer.cancel()
    return {"tables": tables}, {"tables": lineage}


def _lineage_table(plan: TablePlan, by_name: Mapping[str, TablePlan]) -> dict[str, Any]:
    path = Path(plan.source_file)
    sqlite = path.suffix.lower() in formats.SQLITE_SUFFIXES
    origin: dict[str, Any] = {
        "kind": "sqlite" if sqlite else "sheet" if plan.sheet else "file",
        "file": path.name,
    }
    if plan.sheet and not sqlite:
        origin["sheet"] = plan.sheet
    refs = source_lineage.sqlite_table_references(path, plan.sheet or plan.name) if sqlite else {}
    columns: dict[str, Any] = {}
    for col in plan.columns:
        entry: dict[str, Any] = {"original": col.original} if col.original != col.name else {}
        ref = refs.get(col.original) or refs.get(col.name)
        if ref:
            # SQLite folds case: match the referenced table, then its column, the same way
            # to the loaded plan of the same file
            target = next(
                (
                    p
                    for p in by_name.values()
                    if p.source_file == plan.source_file
                    and (p.sheet or p.name).lower() == ref["table"].lower()
                ),
                None,
            )
            target_col = ref["column"]
            if target is not None:
                target_col = next(
                    (c.name for c in target.columns if c.original.lower() == target_col.lower()),
                    target_col,
                )
            entry["references"] = {
                "table": target.name if target is not None else ref["table"],
                "column": target_col,
            }
        columns[col.name] = entry
    return {"origin": origin, "columns": columns}


def record(
    store: Any,
    source_id: str,
    profile: dict[str, Any],
    lineage: dict[str, Any],
    *,
    what: str,
) -> bool:
    """Store the profile and lineage of a source; any failure is logged (class name only)
    and ignored. Returns whether it was stored."""
    try:
        store.set_source_profile(source_id, profile, lineage)
    except Exception as exc:  # noqa: BLE001 - never fail a build
        logger.warning("  profile of %s not recorded (%s)", what, type(exc).__name__)
        return False
    return True


def stamp(store: Any, source_id: str, load_key: str | None, *, what: str) -> None:
    """Mark the stored profile as coming from the load identified by *load_key* (the
    manifest stamp of that load). Best effort."""
    try:
        store.stamp_source_profile(source_id, load_key)
    except Exception as exc:  # noqa: BLE001 - never fail a build
        logger.warning("  profile of %s not stamped (%s)", what, type(exc).__name__)


def is_stale(stored: Mapping[str, Any], current_load: str | None) -> bool:
    """True when the stored profile was taken from an earlier load than the source's latest
    successful one (*current_load*: its manifest stamp): the files changed while data grades
    were off, or a later load did not store a profile."""
    return ((stored.get("lineage") or {}).get("load_key")) != current_load


def visible(
    profile: Mapping[str, Any] | None, grade_row: Mapping[str, Any] | None
) -> dict[str, Any]:
    """The response-time rule: ``{table: {"rows", "columns": [...]}}`` (or ``{"skipped"}``).

    Values (``min``/``max``/``top``) are returned only when the source's grade is confirmed and
    is ``O`` or ``S``; an unconfirmed source masks every column ``"unconfirmed"``, a confirmed
    ``C``/``R`` source ``"grade"`` (with the grade). A column the storage filter masked stays
    ``"rule"``. Counts and types are always returned."""
    confirmed = (grade_row or {}).get("confirmed")
    if not grades.valid(confirmed):
        source_mask: tuple[str, str | None] | None = ("unconfirmed", None)
    elif grades.rank(confirmed) > grades.rank("S"):
        source_mask = ("grade", confirmed)
    else:
        source_mask = None
    out: dict[str, Any] = {}
    for table, body in ((profile or {}).get("tables") or {}).items():
        if "skipped" in body:
            out[table] = {"rows": None, "columns": [], "skipped": body["skipped"]}
            continue
        columns = []
        for name, stored in body["columns"].items():
            col: dict[str, Any] = {"name": name}
            col.update({k: stored[k] for k in ("type", "nulls", "distinct")})
            if "masked" in stored:  # rule-flagged: no values were stored
                col.update({k: stored[k] for k in ("masked", "rule", "grade")})
            elif source_mask is not None:
                col["masked"] = source_mask[0]
                if source_mask[1]:
                    col["grade"] = source_mask[1]
            else:
                col.update({k: stored[k] for k in ("min", "max", "top") if k in stored})
            columns.append(col)
        out[table] = {"rows": body["rows"], "columns": columns}
    return out


__all__ = [
    "SAMPLE_ROWS",
    "SOURCE_BUDGET_SECONDS",
    "TABLE_BUDGET_SECONDS",
    "aggregate_sql",
    "identifier_like",
    "orderable",
    "is_stale",
    "profile_tables",
    "scalar_type",
    "stamp",
    "record",
    "storage_rule",
    "top_sql",
    "visible",
]
