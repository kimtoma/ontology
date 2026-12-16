# SPDX-License-Identifier: MIT
"""The Postgres schema (v24 baseline plus its migrations) equals the SQLite schema (up to the documented type map and
:data:`PG_ONLY_COLUMNS` / :data:`PG_ONLY_INDEXES`), and every ``ON CONFLICT`` target in the
store SQL has an exactly matching unique index or primary key."""

from __future__ import annotations

import copy
import re
import sqlite3
from typing import Any

import pytest
from conftest import PG_UP, make_pg_backend

from ontology.store.db import Store
from ontology.store.pg_schema import (
    PG_BASELINE_V24,
    PG_ONLY_COLUMNS,
    PG_ONLY_INDEXES,
    PG_TABLE_ORDER,
)

TYPE_MAP = {"INTEGER": "bigint", "TEXT": "text", "REAL": "double precision", "BLOB": "bytea"}
_CAST = re.compile(r"::[a-z_ ]+(\[\])?")


def _norm_expr(text: str) -> str:
    text = _CAST.sub("", text.lower().replace("!=", "<>"))
    return re.sub(r"[\s()]", "", text)


def _norm_default(text: str | None) -> str | None:
    if text is None:
        return None
    return _norm_expr(text)


def _check_texts(sql: str) -> list[str]:
    """The bodies of every ``CHECK (...)`` in a CREATE TABLE text (balanced parentheses)."""
    out = []
    for m in re.finditer(r"CHECK\s*\(", sql, re.IGNORECASE):
        depth, i = 1, m.end()
        while depth and i < len(sql):
            depth += {"(": 1, ")": -1}.get(sql[i], 0)
            i += 1
        out.append(sql[m.end() : i - 1])
    return out


def _check_key(table_cols: set[str], body: str) -> tuple[Any, ...]:
    literals = tuple(sorted(set(re.findall(r"'((?:[^']|'')*)'", body))))
    words = {w.lower() for w in re.findall(r"[A-Za-z_]\w*", re.sub(r"'(?:[^']|'')*'", "", body))}
    return (tuple(sorted(words & table_cols)), literals)


def _predicate(sql: str | None) -> str | None:
    if not sql:
        return None
    m = re.search(r"\bWHERE\b(.*)$", sql, re.IGNORECASE | re.DOTALL)
    return _norm_expr(m.group(1)) if m else None


def sqlite_schema(path) -> dict[str, Any]:
    conn = sqlite3.connect(path)
    tables: dict[str, Any] = {}
    names = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    for t in names:
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0]
        cols: dict[str, Any] = {}
        pk: list[tuple[int, str]] = []
        for _cid, name, typ, notnull, dflt, pkpos in conn.execute(f"PRAGMA table_info({t})"):
            cols[name] = {
                "type": TYPE_MAP[typ.upper()],
                "notnull": bool(notnull or pkpos),
                "default": _norm_default(dflt),
            }
            if pkpos:
                pk.append((pkpos, name))
        fks = sorted(
            (
                (r[3],),
                r[2],
                (r[4],),
                r[6].upper(),
            )
            for r in conn.execute(f"PRAGMA foreign_key_list({t})")
        )
        indexes = set()
        for r in conn.execute(f"PRAGMA index_list({t})"):
            name, unique, origin = r[1], bool(r[2]), r[3]
            cols_ = tuple(
                c[2] for c in sorted(conn.execute(f"PRAGMA index_info({name})"), key=lambda c: c[0])
            )
            if None in cols_:  # an expression index: the expression is in its CREATE INDEX
                text = conn.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,))
                expr = re.search(r"\bON\s+\w+\s*\((.*)\)", text.fetchone()[0], re.DOTALL)
                cols_ = tuple(c.strip() for c in expr.group(1).split(","))  # type: ignore[union-attr]
            if origin == "pk":
                continue
            isql = conn.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()[0]
            if t == "users" and cols_ == ("email",):
                cols_ = ("lower(email)",)  # UNIQUE COLLATE NOCASE <-> unique index on lower()
            indexes.add((unique, cols_, _predicate(isql)))
        tables[t] = {
            "columns": cols,
            "pk": tuple(c for _, c in sorted(pk)),
            "fks": fks,
            "indexes": indexes,
            "checks": sorted(_check_key(set(cols), b) for b in _check_texts(sql)),
        }
    return tables


def postgres_schema(conn, schema: str) -> dict[str, Any]:
    tables: dict[str, Any] = {}
    for (t,) in conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = %s", (schema,)
    ).fetchall():
        cols: dict[str, Any] = {}
        for name, typ, nullable, dflt, ident in conn.execute(
            "SELECT column_name, data_type, is_nullable, column_default, is_identity "
            "FROM information_schema.columns WHERE table_schema = %s AND table_name = %s",
            (schema, t),
        ).fetchall():
            if (t, name) in PG_ONLY_COLUMNS:
                continue
            cols[name] = {
                "type": typ,
                "notnull": nullable == "NO",
                "default": _norm_default(dflt),
            }
        tables[t] = {"columns": cols, "fks": [], "indexes": set(), "checks": []}
        names = {n for n in cols}
        # primary key
        pk = conn.execute(
            "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
            "AND a.attnum = ANY (i.indkey) WHERE i.indrelid = %s::regclass AND i.indisprimary "
            "ORDER BY array_position(i.indkey::int[], a.attnum::int)",
            (f"{schema}.{t}",),
        ).fetchall()
        tables[t]["pk"] = tuple(r[0] for r in pk)
        for contype, condef, cols_, refcols, reftable, ondel in conn.execute(
            "SELECT c.contype, pg_get_constraintdef(c.oid), "
            "(SELECT array_agg(a.attname ORDER BY k.ord) FROM unnest(c.conkey) WITH ORDINALITY "
            " k(attnum, ord) JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum), "
            "(SELECT array_agg(a.attname ORDER BY k.ord) FROM unnest(c.confkey) WITH ORDINALITY "
            " k(attnum, ord) JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.attnum), "
            "c.confrelid::regclass::text, c.confdeltype "
            "FROM pg_constraint c WHERE c.conrelid = %s::regclass",
            (f"{schema}.{t}",),
        ).fetchall():
            if contype == "f":
                tables[t]["fks"].append(
                    (
                        tuple(cols_),
                        reftable.split(".")[-1],
                        tuple(refcols),
                        {"a": "NO ACTION", "c": "CASCADE", "r": "RESTRICT", "n": "SET NULL"}[ondel],
                    )
                )
            elif contype == "c":
                body = condef[len("CHECK ") :]
                tables[t]["checks"].append(_check_key(names, body))
            elif contype == "u":
                tables[t]["indexes"].add((True, tuple(cols_), None))
        tables[t]["fks"].sort()
        tables[t]["checks"].sort()
        for iname, unique, defn, pred in conn.execute(
            "SELECT ic.relname, i.indisunique, pg_get_indexdef(i.indexrelid), "
            "pg_get_expr(i.indpred, i.indrelid) FROM pg_index i JOIN pg_class ic "
            "ON ic.oid = i.indexrelid WHERE i.indrelid = %s::regclass AND NOT i.indisprimary",
            (f"{schema}.{t}",),
        ).fetchall():
            if iname in PG_ONLY_INDEXES:
                continue
            inner = re.search(r"USING \w+ \((.*?)\)(?: WHERE|$)", defn).group(1)  # type: ignore[union-attr]
            cols_t = tuple(c.strip() for c in inner.split(","))
            tables[t]["indexes"].add(
                (bool(unique), cols_t, _predicate("WHERE " + pred) if pred else None)
            )
        # a unique constraint also appears as a unique index: one entry (a set)
    return tables


def diff(sqlite: dict[str, Any], pg: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    for t in sorted(set(sqlite) | set(pg)):
        if t not in pg:
            problems.append(f"{t}: missing on postgres")
            continue
        if t not in sqlite:
            problems.append(f"{t}: only on postgres")
            continue
        a, b = sqlite[t], pg[t]
        for c in sorted(set(a["columns"]) | set(b["columns"])):
            if a["columns"].get(c) != b["columns"].get(c):
                problems.append(
                    f"{t}.{c}: sqlite {a['columns'].get(c)} != postgres {b['columns'].get(c)}"
                )
        for key in ("pk", "fks", "indexes", "checks"):
            if a[key] != b[key]:
                problems.append(f"{t}.{key}: sqlite {a[key]} != postgres {b[key]}")
    return problems


@pytest.fixture
def schemas(tmp_path):
    if not PG_UP:
        pytest.skip("no Postgres")
    Store(tmp_path / "s.db")
    backend = make_pg_backend()
    try:
        Store(tmp_path / "unused.db", backend=backend)
        with backend.pool.connection() as conn:
            pg = postgres_schema(conn, backend.schema)
        yield sqlite_schema(tmp_path / "s.db"), pg
    finally:
        backend.drop_schema()
        backend.close()


def test_every_table_and_column_matches(schemas):
    sq, pg = schemas
    assert diff(sq, pg) == []
    assert set(sq) == set(PG_TABLE_ORDER) and len(PG_TABLE_ORDER) == len(set(PG_TABLE_ORDER))


def test_baseline_has_the_documented_extras(schemas):
    _, pg = schemas
    # the rowid shim and the owner column are present where documented
    with_extras = {t for t, c in PG_ONLY_COLUMNS}
    assert with_extras == {"projects", "runs", "playground_conversations", "source_leases"}


def test_diff_detects_a_missing_column_index_fk_check_and_default(schemas):
    sq, pg = schemas
    broken = copy.deepcopy(pg)
    del broken["sources"]["columns"]["pg_database"]
    assert any("sources.pg_database" in p for p in diff(sq, broken))
    broken = copy.deepcopy(pg)
    broken["alignments"]["indexes"] = {i for i in broken["alignments"]["indexes"] if i[2] is None}
    assert any("alignments.indexes" in p for p in diff(sq, broken))
    broken = copy.deepcopy(pg)
    broken["concepts"]["fks"] = []
    assert any("concepts.fks" in p for p in diff(sq, broken))
    broken = copy.deepcopy(pg)
    broken["runs"]["checks"] = []
    assert any("runs.checks" in p for p in diff(sq, broken))
    broken = copy.deepcopy(pg)
    broken["users"]["columns"]["clearance"]["default"] = None
    assert any("users.clearance" in p for p in diff(sq, broken))
    broken = copy.deepcopy(pg)
    del broken["users"]
    assert any("users: missing" in p for p in diff(sq, broken))


def test_the_checks_and_partial_indexes_are_really_compared(schemas):
    sq, pg = schemas
    partial = {(t, i) for t, v in sq.items() for i in v["indexes"] if i[2]}
    assert (
        len(partial) == 4
    )  # alignments_review_idx, agent_proposals_pending_uidx, users_sso_idx, runs_queued_project_uidx
    assert sum(len(v["checks"]) for v in sq.values()) > 25


# --- ON CONFLICT targets -----------------------------------------------------------


def _unique_targets(pg: dict[str, Any]) -> dict[str, set[tuple[str, ...]]]:
    out: dict[str, set[tuple[str, ...]]] = {}
    for t, v in pg.items():
        s = {v["pk"]} if v["pk"] else set()
        s |= {cols for unique, cols, pred in v["indexes"] if unique and pred is None}
        out[t] = s
    return out


def test_every_on_conflict_target_has_a_matching_unique_index(schemas):
    from test_store_backends import collect_sql

    _, pg = schemas
    targets = _unique_targets(pg)
    checked = 0
    for item in collect_sql():
        text = item["sql"].replace("\x00", " ")
        for m in re.finditer(
            r"INSERT\s+INTO\s+(\w+).*?ON\s+CONFLICT\s*\(([^)]*)\)", text, re.IGNORECASE | re.DOTALL
        ):
            table = m.group(1).lower()
            cols = tuple(c.strip().lower() for c in m.group(2).split(","))
            assert cols in targets[table], f"{item['file']}:{item['line']} {table}{cols}"
            checked += 1
    assert checked >= 15


def test_baseline_statements_are_plain_strings():
    assert all(isinstance(s, str) and s.startswith("CREATE") for s in PG_BASELINE_V24)
