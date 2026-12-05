# SPDX-License-Identifier: MIT
"""Source lineage: SQLite foreign keys, file and database lineage
as the build records it, the per-source profiling budget. No row is ever read from a database
source."""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
from pathlib import Path

import duckdb
import pytest

from ontology import source_lineage as sl
from ontology import source_profiles
from ontology.structured import loaders, pipeline
from tests.test_jobs import (
    _db_source_env,
    _service_reachable,  # noqa: F401 - autouse fixture
)

HANBIT = Path(__file__).resolve().parent.parent / "samples" / "hanbit" / "structured"


# --- SQLite foreign keys ---------------------------------------------------------------


def test_sqlite_table_references_from_the_hanbit_file():
    path = HANBIT / "employees.sqlite"
    assert sl.sqlite_table_references(path, "employees") == {
        "부서코드": {"table": "departments", "column": "부서코드"}
    }
    assert sl.sqlite_table_references(path, "departments") == {
        "상위부서코드": {"table": "departments", "column": "부서코드"}
    }
    assert sl.sqlite_table_references(path, "nope") == {}
    assert sl.sqlite_table_references(path.parent / "missing.sqlite", "x") == {}


def test_sqlite_missing_target_column_is_the_primary_key(tmp_path):
    path = tmp_path / "x.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE p (pid INTEGER PRIMARY KEY)")
        conn.execute("CREATE TABLE c (id INT, pid INT REFERENCES p)")
    assert sl.sqlite_table_references(path, "c") == {"pid": {"table": "p", "column": "pid"}}


def test_sqlite_table_level_and_composite_references(tmp_path):
    path = tmp_path / "x.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE p (x INT, y INT, PRIMARY KEY (x, y))")
        conn.execute("CREATE TABLE t (a INT, b INT, FOREIGN KEY (a, b) REFERENCES p (x, y))")
    assert sl.sqlite_table_references(path, "t") == {
        "a": {"table": "p", "column": "x"},
        "b": {"table": "p", "column": "y"},
    }


def test_sqlite_references_survive_mixed_case_tables_and_normalised_headers(tmp_path):
    path = tmp_path / "shop.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute('CREATE TABLE "Customers" ("Customer ID" INTEGER PRIMARY KEY, name TEXT)')
        conn.execute(
            'CREATE TABLE "Order Items" (id INTEGER, "Cust ID" INTEGER '
            'REFERENCES customers("customer id"))'
        )
        conn.execute("INSERT INTO Customers VALUES (1, 'a')")
        conn.execute('INSERT INTO "Order Items" VALUES (1, 1)')
    plans, duck = _plans(path)
    try:
        _, lineage = source_profiles.profile_tables(plans, duck)
    finally:
        duck.close()
    names = {p.name: p for p in plans}
    items = next(p for p in plans if p.sheet == "Order Items")
    customers = next(p for p in plans if p.sheet == "Customers")
    assert items.name != "Order Items"  # the loader normalised the table name
    col = next(c for c in items.columns if c.original == "Cust ID")
    assert col.name != "Cust ID"
    ref = lineage["tables"][items.name]["columns"][col.name]["references"]
    assert ref["table"] == customers.name and names[ref["table"]] is customers
    assert ref["column"] == next(c.name for c in customers.columns if c.original == "Customer ID")


# --- views -----------------------------------------------------------------------------


def test_database_lineage_from_catalog_rows():
    columns = [
        ("public", "customers", "id", "bigint"),
        ("public", "customers", "name", "text"),
        ("public", "orders", "id", "bigint"),
        ("public", "orders", "customer_id", "bigint"),
        ("public", "order_view", "id", "bigint"),
    ]
    fks = [
        (
            "fk",
            "public",
            "orders_fk",
            "public",
            "orders",
            "customer_id",
            "public",
            "customers",
            "id",
            "1",
        ),
        ("fk", "public", "ghost", "public", "nope", "x", "public", "customers", "id", "1"),
    ]
    views = [
        ("public", "order_view", "public", "orders"),
        ("public", "order_view", "public", "customers"),
        ("public", "order_view", "public", "orders"),  # duplicates collapse
        ("reports", "empty_view", None, None),
    ]
    assert sl.database_lineage(columns, fks, views) == {
        "tables": {
            "public.customers": {
                "origin": {"kind": "table"},
                "columns": {"id": {"type": "bigint"}, "name": {"type": "text"}},
            },
            "public.orders": {
                "origin": {"kind": "table"},
                "columns": {
                    "id": {"type": "bigint"},
                    "customer_id": {
                        "type": "bigint",
                        "references": {"table": "public.customers", "column": "id"},
                    },
                },
            },
            "public.order_view": {
                "origin": {
                    "kind": "view",
                    "derived_from": ["public.orders", "public.customers"],
                },
                "columns": {"id": {"type": "bigint"}},
            },
            "reports.empty_view": {
                "origin": {"kind": "view", "derived_from": []},
                "columns": {},
            },
        }
    }


# --- files: SQLite lineage through the loader plans ---------------------------------------


def _plans(path):
    duck = duckdb.connect()
    return loaders.read_tables([path], duck, []), duck


def test_sqlite_file_lineage_has_references_and_a_sqlite_origin():
    plans, duck = _plans(HANBIT / "employees.sqlite")
    try:
        _, lineage = source_profiles.profile_tables(plans, duck)
    finally:
        duck.close()
    emp = lineage["tables"]["employees"]
    assert emp["origin"] == {"kind": "sqlite", "file": "employees.sqlite"}
    assert emp["columns"]["부서코드"] == {
        "references": {"table": "departments", "column": "부서코드"}
    }
    dep = lineage["tables"]["departments"]
    assert dep["columns"]["상위부서코드"]["references"] == {
        "table": "departments",
        "column": "부서코드",
    }
    assert "/" not in json.dumps(lineage)  # file names only


def test_a_broken_sqlite_file_never_fails_profiling(tmp_path, caplog):
    path = tmp_path / "x.sqlite"
    shutil.copy(HANBIT / "employees.sqlite", path)
    plans, duck = _plans(path)
    path.write_bytes(b"not a database")  # unreadable by the time lineage reads the DDL
    caplog.set_level(logging.INFO)
    try:
        _, lineage = source_profiles.profile_tables(plans, duck)
    finally:
        duck.close()
    assert lineage["tables"]["employees"]["columns"]["부서코드"] == {}


# --- the per-source budget -------------------------------------------------------------------


def test_source_budget_skips_the_remaining_tables_without_querying(tmp_path):
    for name in ("a", "b", "c"):
        (tmp_path / f"{name}.csv").write_text("x,y\n1,2\n3,4\n")
    duck = duckdb.connect()
    plans = loaders.read_tables(sorted(tmp_path.glob("*.csv")), duck, [])
    queries: list[str] = []

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def execute(self, sql, *a):
            queries.append(sql)
            return self.inner.execute(sql, *a)

        def interrupt(self):
            self.inner.interrupt()

    try:
        profile, lineage = source_profiles.profile_tables(plans, Spy(duck), total_budget=0)
    finally:
        duck.close()
    assert profile["tables"] == {n: {"skipped": "timeout"} for n in "abc"}
    assert queries == []
    assert set(lineage["tables"]) == {"a", "b", "c"}  # lineage is still recorded


def test_source_budget_is_60_seconds_by_default():
    assert source_profiles.SOURCE_BUDGET_SECONDS == 60.0


def test_a_spent_budget_part_way_skips_only_the_rest(tmp_path, monkeypatch):
    for name in ("a", "b"):
        (tmp_path / f"{name}.csv").write_text("x\n1\n2\n")
    duck = duckdb.connect()
    plans = loaders.read_tables(sorted(tmp_path.glob("*.csv")), duck, [])
    clock = iter([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 99.0] + [99.0] * 50)
    real = source_profiles.time.monotonic
    monkeypatch.setattr(source_profiles.time, "monotonic", lambda: next(clock, 99.0))
    try:
        profile, _ = source_profiles.profile_tables(plans, duck, total_budget=1.0)
    finally:
        monkeypatch.setattr(source_profiles.time, "monotonic", real)
        duck.close()
    assert profile["tables"]["b"] == {"skipped": "timeout"}


# --- database lineage through the ingest step ------------------------------------------------

LINEAGE = {
    "tables": {
        "public.customers": {
            "origin": {"kind": "table"},
            "columns": {"id": {"type": "bigint"}},
        },
        "public.orders": {
            "origin": {"kind": "table"},
            "columns": {
                "id": {"type": "bigint"},
                "customer_id": {
                    "type": "bigint",
                    "references": {"table": "public.customers", "column": "id"},
                },
            },
        },
    }
}


def test_database_lineage_is_recorded_by_the_ingest_step(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1")
    store, state, resets, run = _db_source_env(isolated_env, monkeypatch)
    monkeypatch.setattr(pipeline, "database_lineage", lambda source: LINEAGE)
    result = run()
    row = store.get_source_profile(store.get_source("crm").id)
    assert row["profile"] is None and row["lineage"] == LINEAGE
    assert not {"lineage", "profile", "columns"} & set(result.details["ingest"])
    assert "customer_id" not in json.dumps(result.details)  # no new step-detail content


def test_database_lineage_off_records_nothing(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "0")
    store, _, _, run = _db_source_env(isolated_env, monkeypatch)
    called = []
    monkeypatch.setattr(pipeline, "database_lineage", lambda source: called.append(1))
    run()
    assert called == [] and store.get_source_profile(store.get_source("crm").id) is None


def test_database_lineage_failure_is_unavailable_and_never_fails_the_build(
    isolated_env, monkeypatch, caplog
):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1")
    store, _, _, run = _db_source_env(isolated_env, monkeypatch)

    def boom(source):
        raise RuntimeError("connection to postgres://u:hunter2@h/db refused")

    monkeypatch.setattr(pipeline, "database_lineage", boom)
    caplog.set_level(logging.INFO)
    assert run().status == "succeeded"
    row = store.get_source_profile(store.get_source("crm").id)
    assert row["lineage"] == {"tables": {}, "unavailable": "unreachable"}
    assert "hunter2" not in caplog.text and "RuntimeError" in caplog.text


@pytest.mark.parametrize(
    "url", ["mysql://u:p@h/db", "snowflake://u:p@acct?warehouse=w&database=db"]
)
def test_mysql_and_snowflake_have_no_introspector(url):
    source = type("S", (), {"locator": url})()
    assert pipeline.database_lineage(source) == {
        "tables": {},
        "unavailable": "no_introspector",
    }


def test_the_postgres_introspector_reads_only_the_catalog(monkeypatch):
    """Every statement the lineage introspector sends names a catalog view; none selects from a
    user table (a fake psycopg connection records the SQL)."""
    sent: list[str] = []

    class Cursor:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class Conn:
        def execute(self, sql, args=None):
            sent.append(sql)
            if "information_schema.columns" in sql:
                return Cursor([("public", "t", "id", "bigint")])
            if "pg_rewrite" in sql:
                return Cursor([("public", "v", "public", "t")])
            return Cursor([])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    import psycopg

    monkeypatch.setattr(psycopg, "connect", lambda **kw: Conn())
    lineage = pipeline.database_lineage(
        type("S", (), {"locator": "postgres://u:p@h:5432/db?schema=public"})()
    )
    assert lineage["tables"]["public.v"]["origin"] == {
        "kind": "view",
        "derived_from": ["public.t"],
    }
    assert lineage["tables"]["public.t"]["columns"] == {"id": {"type": "bigint"}}
    assert sent and all(("information_schema" in s) or ("pg_" in s) for s in sent)
    assert not any("FROM public." in s for s in sent)
