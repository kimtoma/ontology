# SPDX-License-Identifier: MIT
"""The store's run/step/lease slice on both backends (SQLite and Postgres), one SQL text.

Postgres runs against a throwaway server (``127.0.0.1:55440``; ``ONTOLOGY_TEST_PG_PORT``
overrides the port) in a private ``onto_store_test_*`` schema per test, and is skipped when
nothing listens there. Also: the dialect scanner over every SQL string in the store
(``python tests/test_store_backends.py`` prints its inventory)."""

from __future__ import annotations

import ast
import re
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

import psycopg
import pytest
from conftest import BACKENDS, PG_HOST, PG_PORT, PG_UP, make_pg_backend  # noqa: F401

from ontology.store.backend import (
    PostgresBackend,
    Row,
    savepoint,
    translate_sql,
)
from ontology.store.db import SourceBusy, Store


def _pg_backend(schema: str | None = None) -> PostgresBackend:
    return make_pg_backend(schema)


def _insert_run(store, run_id, *, started_at, status="running", source_id=None):
    with store._conn() as conn:
        conn.execute(
            "INSERT INTO runs (id, kind, source_id, status, started_at, params_json, "
            "project_id) VALUES (?, 'build', ?, ?, ?, '{}', ?)",
            (run_id, source_id, status, started_at, store.default_project_id),
        )


# --- runs and steps ---------------------------------------------------------------


def test_run_lifecycle(store):
    run = store.create_run(kind="build", source_id=None, params={"a": 1})
    assert run.status == "running" and run.params == {"a": 1} and run.finished_at is None
    assert run.project_id == store.default_project_id
    assert [r.id for r in store.active_runs()] == [run.id]
    store.update_run(run.id, status="succeeded", params={"a": 2})
    done = store.get_run(run.id)
    assert done.status == "succeeded" and done.params == {"a": 2} and done.finished_at
    assert store.active_runs() == []
    second = store.create_run(kind="build", source_id=None)
    store.update_run(second.id, status="failed", error="boom")  # an end of a run that was active
    assert store.get_run(second.id).error == "boom"
    if store.shared:  # shared mode: a finished run is not ended a second time
        assert store.update_run(run.id, status="failed", error="late") is False
        assert store.get_run(run.id).status == "succeeded"
    assert store.get_run("nope") is None


def test_runs_come_back_newest_first_with_insertion_tie_break(store):
    ids = [store.create_run(kind="build", source_id=None).id for _ in range(5)]
    assert [r.id for r in store.list_runs()] == ids[::-1]
    assert store.latest_project_run("build").id == ids[-1]
    assert store.latest_project_run("export") is None
    assert [r.id for r in store.list_runs(limit=2)] == ids[::-1][:2]
    assert [r.id for r in store.list_runs(project_id=store.default_project_id)] == ids[::-1]


def test_null_started_at_sorts_like_sqlite(store):
    """SQLite sorts NULL smallest, Postgres largest: the store spells it out."""
    a = store.create_run(kind="build", source_id=None)
    _insert_run(store, "null-run", started_at=None)
    assert [r.id for r in store.list_runs()] == [a.id, "null-run"]  # DESC: NULL last
    assert [r.id for r in store.active_runs()] == ["null-run", a.id]  # ASC: NULL first
    assert store.latest_project_run("build").id == a.id


def test_run_source_filter_and_latest_run(store):
    _insert_run(store, "r1", started_at="2026-01-01T00:00:00.000+00:00", source_id="src1")
    _insert_run(store, "r2", started_at="2026-01-02T00:00:00.000+00:00", source_id="src1")
    _insert_run(store, "r3", started_at="2026-01-03T00:00:00.000+00:00", source_id="src2")
    assert [r.id for r in store.active_runs("src1")] == ["r1", "r2"]
    assert [r.id for r in store.list_runs("src1")] == ["r2", "r1"]
    assert store.latest_run("src1").id == "r2"
    assert store.latest_run("src1", "export") is None


def test_steps(store):
    run = store.create_run(kind="build", source_id=None)
    store.start_step(run.id, "load")
    store.finish_step(run.id, "load", status="succeeded", detail={"rows": 3, "k": "é"})
    store.start_step(run.id, "align")
    steps = store.get_steps(run.id)
    assert [s.name for s in steps] == ["load", "align"]
    assert steps[0].status == "succeeded" and steps[0].detail == {"rows": 3, "k": "é"}
    assert steps[1].status == "running" and steps[1].finished_at is None
    assert store.succeeded_steps(run.id) == {"load"}
    store.start_step(run.id, "load")  # upsert: back to running, detail cleared
    assert store.get_steps(run.id)[0].status == "running"
    assert store.get_steps(run.id)[0].detail == {}
    store.finish_step(run.id, "align", status="failed")
    store.reset_steps(run.id, ["align", "load"])
    assert {s.status for s in store.get_steps(run.id)} == {"pending"}
    assert store.get_steps("other") == []


# --- meta and projects ---------------------------------------------------------------


def test_store_meta_and_default_project(store):
    assert store.get_meta("k") is None
    store.set_meta("k", "v1")
    store.set_meta("k", "v2")
    assert store.get_meta("k") == "v2"
    assert store.schema_version() == 26
    project = store.default_project()
    assert project.id == store.default_project_id and project.slug == "default"
    assert store.get_project("default").id == project.id  # ORDER BY id = ? DESC


def test_default_slug_settles_once(store):
    again = Store(store.path, default_project_slug="My Workspace", backend=store._backend)
    assert again.default_project().slug == "my-workspace"
    assert again.default_project().name == "My Workspace"
    Store(store.path, default_project_slug="Other", backend=store._backend)
    assert store.default_project().slug == "my-workspace"  # settled once


# --- leases ------------------------------------------------------------------------


def test_lease_acquire_contend_release(store):
    token = store.acquire_leases(["a", "b"], "build")
    with pytest.raises(SourceBusy) as busy:
        store.acquire_leases(["b", "c"], "export")
    assert busy.value.name == "b" and busy.value.operation == "build"
    assert store.lease_holder("a")["token"] == token
    assert store.lease_holder("c") is None  # all or nothing: c was not taken
    assert store.heartbeat_lease(token)
    store.release_lease(token)
    assert store.lease_holder("a") is None
    assert not store.heartbeat_lease(token)
    assert store.acquire_leases(["b", "c"], "export")


def test_lease_context_manager(store):
    with store.lease(["a"], "build") as held:
        assert held.owned()
        held.check()
        with pytest.raises(SourceBusy):
            store.acquire_leases(["a"], "export")
    assert store.lease_holder("a") is None


# --- transactions ---------------------------------------------------------------------


def test_immediate_has_no_lost_update(store):
    store.set_meta("counter", "0")
    errors = []

    def bump():
        try:
            for _ in range(15):
                with store._immediate() as conn:
                    value = int(
                        conn.execute(
                            "SELECT value FROM store_meta WHERE key = ?", ("counter",)
                        ).fetchone()[0]
                    )
                    conn.execute(
                        "UPDATE store_meta SET value = ? WHERE key = ?", (str(value + 1), "counter")
                    )
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=bump) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert store.get_meta("counter") == "60"


def test_store_is_usable_after_an_error_in_a_transaction(store):
    dup = store.create_run(kind="build", source_id=None)
    with pytest.raises(Exception) as err:
        with store._immediate() as conn:
            conn.execute("UPDATE store_meta SET value = 'x' WHERE key = 'default_project_id'")
            conn.execute(  # primary key violation
                "INSERT INTO runs (id, kind, status, params_json, project_id) "
                "VALUES (?, 'build', 'running', '{}', ?)",
                (dup.id, store.default_project_id),
            )
    assert "unique" in str(err.value).lower() or "UNIQUE" in str(err.value)
    # the failed transaction rolled back as a whole, and the next calls work
    assert store.get_meta("default_project_id") == store.default_project_id
    assert store.get_run(dup.id) is not None
    with store._immediate() as conn:
        assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
    store.set_meta("after", "ok")


def test_caught_error_inside_a_transaction_needs_a_savepoint(store):
    """Postgres aborts the whole transaction on any error; SQLite carries on. A caught
    error inside one transaction therefore goes inside ``savepoint(conn)`` on both."""
    run = store.create_run(kind="build", source_id=None)
    with store._immediate() as conn:
        with pytest.raises(Exception):
            with savepoint(conn):
                conn.execute(
                    "INSERT INTO runs (id, kind, status, params_json, project_id) "
                    "VALUES (?, 'build', 'running', '{}', ?)",
                    (run.id, store.default_project_id),
                )
        conn.execute("UPDATE store_meta SET value = 'kept' WHERE key = 'default_project_id'")
    assert store.get_meta("default_project_id") == "kept"


def test_caught_error_without_savepoint_poisons_postgres_only(store):
    run = store.create_run(kind="build", source_id=None)
    postgres = store._backend.dialect == "postgres"
    with store._immediate() as conn:
        with pytest.raises(Exception):
            conn.execute(
                "INSERT INTO runs (id, kind, status, params_json, project_id) "
                "VALUES (?, 'build', 'running', '{}', ?)",
                (run.id, store.default_project_id),
            )
        if postgres:
            with pytest.raises(psycopg.errors.InFailedSqlTransaction):
                conn.execute("SELECT 1")
        else:
            assert conn.execute("SELECT 1").fetchone()[0] == 1


# --- SQL text and rows ----------------------------------------------------------------


def test_like_with_literal_percent_and_a_parameter(store):
    store.create_run(kind="build", source_id=None)
    store.create_run(kind="export", source_id=None)
    with store._conn() as conn:
        n = conn.execute("SELECT count(*) FROM runs WHERE kind LIKE '%ui%'").fetchone()[0]
        assert n == 1
        n = conn.execute(
            "SELECT count(*) FROM runs WHERE kind LIKE '%x%' AND status = ?", ("running",)
        ).fetchone()[0]
        assert n == 1
        n = conn.execute("SELECT count(*) FROM runs WHERE kind LIKE ?", ("%port",)).fetchone()[0]
        assert n == 1
        # a ``?`` inside a string literal is not a placeholder
        n = conn.execute(
            "SELECT count(*) FROM runs WHERE kind <> 'a?b' AND status = ?", ("running",)
        ).fetchone()[0]
        assert n == 2


def test_rows_by_index_and_name(store):
    run = store.create_run(kind="build", source_id=None, params={"x": 1})
    with store._conn() as conn:
        row = conn.execute(
            "SELECT id, kind, params_json FROM runs WHERE id = ?", (run.id,)
        ).fetchone()
        assert row[0] == row["id"] == run.id
        assert row["KIND"] == "build"  # sqlite3.Row names are case-insensitive
        assert row.keys() == ["id", "kind", "params_json"]
        assert dict(row) == {"id": run.id, "kind": "build", "params_json": '{"x": 1}'}
        assert len(row) == 3 and list(row) == [run.id, "build", '{"x": 1}']
        a, b, c = row
        assert (a, b) == (run.id, "build")
        assert row[-1] == c
        with pytest.raises(IndexError):
            row["nope"]
        assert conn.execute("SELECT * FROM runs WHERE id = 'zz'").fetchone() is None
        assert conn.execute("SELECT * FROM runs WHERE id = ?", (run.id,)).rowcount in (-1, 1)
        cur = conn.execute("UPDATE runs SET error = ? WHERE id = ?", ("e", run.id))
        assert cur.rowcount == 1


def test_translate_sql():
    assert translate_sql("a = ? AND b LIKE '%x%'") == "a = %s AND b LIKE '%%x%%'"
    assert translate_sql("x = 'it''s ?' AND y = ?") == "x = 'it''s ?' AND y = %s"
    assert translate_sql("") == ""


def test_row_type_outside_a_database():
    row = Row(("a", "b"), {"a": 0, "b": 1}, (1, 2))
    assert row["a"] == 1 and row[1] == 2 and dict(row) == {"a": 1, "b": 2}


# --- Postgres only ---------------------------------------------------------------------


def test_postgres_baseline_is_created_once_by_concurrent_starters(tmp_path):
    if not PG_UP:
        pytest.skip(f"no Postgres on :{PG_PORT}")
    schema = f"onto_store_test_{uuid.uuid4().hex[:10]}"
    backends = [_pg_backend(schema) for _ in range(1)]  # one pool per (conninfo, schema)
    errors, stores = [], []

    def start():
        try:
            stores.append(Store(tmp_path / "x.db", backend=backends[0]))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=start) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    try:
        assert not errors, errors
        assert len(stores) == 6 and {s.schema_version() for s in stores} == {26}
        assert len({s.default_project_id for s in stores}) == 1
        with stores[0]._conn() as conn:
            # the baseline (v24) and each migration, once however many starters raced
            assert conn.execute("SELECT count(*) FROM schema_version").fetchone()[0] == 3
            assert conn.execute("SELECT count(*) FROM projects").fetchone()[0] == 1
    finally:
        backends[0].drop_schema()
        backends[0].close()


def test_postgres_refuses_foreign_schema_names():
    for bad in ("public", "onto_store;drop", "ONTO_STORE", "other_onto_store"):
        with pytest.raises(ValueError):
            PostgresBackend(
                host=PG_HOST, port=PG_PORT, user="u", password="", database="d", schema=bad
            )


def test_postgres_write_lock_timeout_is_store_locked(pg_store, monkeypatch):
    from ontology.store.db import StoreLocked

    store, _ = pg_store
    monkeypatch.setenv("ONTOLOGY_STORE_LOCK_TIMEOUT_S", "0.5")
    entered, release = threading.Event(), threading.Event()

    def hold():
        with store._immediate():
            entered.set()
            release.wait(10)

    t = threading.Thread(target=hold)
    t.start()
    entered.wait(5)
    started = time.monotonic()
    try:
        with pytest.raises(StoreLocked, match="store is locked .*write transaction"):
            store.acquire_leases(["demo"], "build")
    finally:
        release.set()
        t.join()
    assert time.monotonic() - started < 5
    assert store.acquire_leases(["demo"], "build")


def test_config_store_setting(monkeypatch, tmp_path):
    from ontology.config import Settings

    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path))
    assert Settings.from_env(tmp_path / "none.env").store_backend == "sqlite"
    monkeypatch.setenv("ONTOLOGY_STORE", "Postgres")
    assert Settings.from_env(tmp_path / "none.env").store_backend == "postgres"
    monkeypatch.setenv("ONTOLOGY_STORE", "mysql")
    with pytest.raises(ValueError, match="ONTOLOGY_STORE must be one of sqlite, postgres"):
        Settings.from_env(tmp_path / "none.env")


# --- fencing (spike 3) -------------------------------------------------------------------


def test_lease_takeover_only_after_database_clock_expiry(pg_store, tmp_path):
    first, backend = pg_store
    second = Store(tmp_path / "unused2.db", backend=backend)
    first.owner_id = "hostA:111:aaaa"
    second.owner_id = "hostB:222:bbbb"

    token1 = first.acquire_leases(["src"], "build", ttl=1.5)
    from ontology.store.db import Lease

    held1 = Lease(first, token1, ["src"], "build", threading.Event())
    assert first.still_mine(held1)
    time.sleep(1.0)
    assert first.heartbeat_lease(token1, ttl=1.5)  # extends: now valid ~1.5s from here
    time.sleep(1.0)  # 2.0s after acquire, 1.0s after the heartbeat: still live
    with pytest.raises(SourceBusy):
        second.acquire_leases(["src"], "export", ttl=1.5)
    assert first.still_mine(held1)
    assert first.lease_holder("src") is not None

    # the holder is "paused": no more heartbeats; past expiry the other owner takes over
    time.sleep(1.0)
    assert first.lease_holder("src") is None  # expired, judged by the database clock
    token2 = second.acquire_leases(["src"], "export", ttl=30)
    assert token2 != token1
    held2 = Lease(second, token2, ["src"], "export", threading.Event())

    # the paused holder wakes up: its heartbeat fails and the fencing check says no
    assert not first.heartbeat_lease(token1, ttl=30)
    assert not first.still_mine(held1) and held1.lost.is_set()
    assert not held1.owned()
    assert second.still_mine(held2)
    # and the new owner is not displaced by the old one's release of its stale token
    first.release_lease(token1)
    assert second.still_mine(held2)
    assert first.lease_holder("src")["owner"] == "hostB:222:bbbb"


def test_lease_expiry_ignores_the_host_clock(pg_store, monkeypatch):
    store, _ = pg_store
    token = store.acquire_leases(["src"], "build", ttl=60)
    monkeypatch.setattr(time, "time", lambda: time.monotonic() + 10**9)  # host clock jumps
    assert store.lease_holder("src")["token"] == token
    with pytest.raises(SourceBusy):
        store.acquire_leases(["src"], "export")


# --- SQL inventory (spike 1.6) ---------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
SQL_FILES = [
    *sorted(p for p in (ROOT / "ontology" / "store").glob("*.py") if p.name != "backend.py"),
    ROOT / "ontology" / "playground" / "store.py",
    ROOT / "ontology" / "playground" / "checks.py",
]
_EXEC = {"execute", "executemany", "executescript"}

#: construct -> regex over the (literal parts of the) SQL text
CONSTRUCTS: dict[str, str] = {
    "INSERT OR (IGNORE/REPLACE)": r"\bINSERT\s+OR\s+",
    "REPLACE INTO": r"\bREPLACE\s+INTO\b",
    "rowid": r"\browid\b",
    "AUTOINCREMENT": r"\bAUTOINCREMENT\b",
    "PRAGMA": r"\bPRAGMA\b",
    "json_*": r"\bjson_\w+\s*\(|\bjson_each\b|->>",
    "datetime(/strftime(/date(": r"\b(?:datetime|strftime|julianday|date)\s*\(",
    "COLLATE NOCASE": r"\bCOLLATE\s+NOCASE\b",
    "LIKE": r"\bLIKE\b",
    "GLOB": r"\bGLOB\b",
    "|| concatenation": r"\|\|",
    "IS [NOT] <param/value> (not NULL)": (
        r"\bIS\s+(?!(?:NOT\s+)?(?:NULL|DISTINCT|TRUE|FALSE)\b)(?:NOT\s+)?[?:\w']"
    ),
    "LIMIT -1": r"\bLIMIT\s+-1\b",
    "sqlite_master": r"\bsqlite_(?:master|schema|sequence)\b",
    "comparison selected as a value (bool in PG, 0/1 in SQLite)": (
        r"\bIS\s+(?:NOT\s+)?NULL\s+AS\b|\bORDER\s+BY\s+\w+\s*=\s*\?"
    ),
    "? inside a string literal": r"(?!)",  # computed by _literal_marks
    "% inside SQL": r"%",
    "INSERT .. SELECT / upsert (ON CONFLICT)": r"\bON\s+CONFLICT\b",
    "IFNULL/ifnull": r"\bifnull\s*\(",
    "substr(": r"\bsubstr\s*\(",
    "group_concat": r"\bgroup_concat\s*\(",
    "total(/typeof(/instr(": r"\b(?:total|typeof|instr|printf)\s*\(",
    "CAST ... AS INTEGER": r"\bCAST\s*\(",
    "INTEGER PRIMARY KEY / DDL": r"\bCREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX)\b",
    "ALTER TABLE": r"\bALTER\s+TABLE\b",
    "RETURNING": r"\bRETURNING\b",
    "DEFAULT VALUES / NOCASE index": r"\bDEFAULT\s+VALUES\b",
    "GROUP BY (bare columns allowed in SQLite)": r"\bGROUP\s+BY\b",
    "sum(/avg( (Postgres: numeric/Decimal)": r"\b(?:sum|avg)\s*\(",
    "two-argument max(/min( (Postgres: GREATEST/LEAST)": r"\b(?:max|min)\s*\([^()]*,[^()]*\)",
    "DISTINCT": r"\bDISTINCT\b",
    "LIMIT/OFFSET with a parameter": r"\b(?:LIMIT|OFFSET)\s+\?",
    "double-quoted identifier/string": r'"[A-Za-z_]\w*"',
    "random()/changes()": r"\b(?:random|changes|last_insert_rowid)\s*\(",
}


def _string_parts(node: ast.AST) -> tuple[str, bool]:
    """The literal text of an SQL argument and whether it was built dynamically."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, False
    if isinstance(node, ast.JoinedStr):
        parts = [v.value for v in node.values if isinstance(v, ast.Constant)]
        return "\x00".join(str(p) for p in parts), True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        left, dl = _string_parts(node.left)
        right, dr = _string_parts(node.right)
        return left + "\x00" + right, True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        if node.func.attr in ("format", "join"):
            base, _ = _string_parts(node.func.value)
            return base, True
    return "", True  # a variable: its text is collected where it is assigned


def collect_sql() -> list[dict]:
    """Every SQL string passed to ``.execute(``/``executemany(`` in the scanned files. When
    the argument is a variable, the literal parts of every assignment to it in the same
    function are scanned (and the statement counts as dynamic)."""
    out: list[dict] = []
    for path in SQL_FILES:
        tree = ast.parse(path.read_text())
        for func in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            assigned: dict[str, list[str]] = {}
            for node in ast.walk(func):
                if isinstance(node, ast.Assign):
                    targets, value = node.targets, node.value
                elif isinstance(node, ast.AugAssign):
                    targets, value = [node.target], node.value
                else:
                    continue
                for t in targets:
                    if isinstance(t, ast.Name):
                        text, _ = _string_parts(value)
                        if text:
                            assigned.setdefault(t.id, []).append(text)
            for node in ast.walk(func):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in _EXEC
                    and node.args
                ):
                    continue
                arg = node.args[0]
                text, dynamic = _string_parts(arg)
                if isinstance(arg, ast.Name):
                    text, dynamic = " ".join(assigned.get(arg.id, [])), True
                out.append(
                    {
                        "file": path.relative_to(ROOT).as_posix(),
                        "line": node.lineno,
                        "sql": text,
                        "dynamic": dynamic or "\x00" in text,
                        "many": node.func.attr == "executemany",
                        "unresolved": not text.strip(),
                    }
                )
    seen: set[tuple[str, int]] = set()
    unique = []
    for item in out:  # a function nested in another is walked twice
        key = (item["file"], item["line"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def migration_sql() -> list[str]:
    """The numbered migration SQL strings (SQLite DDL; Postgres starts from a baseline)."""
    from ontology.store.db import MIGRATIONS

    return [m for _, m in MIGRATIONS if isinstance(m, str)]


def inventory() -> tuple[int, Counter[str], dict[str, list[str]]]:
    statements = collect_sql()
    counts: Counter[str] = Counter()
    where: dict[str, list[str]] = {}
    for item in statements:
        text = item["sql"].replace("\x00", " ")
        found = [name for name, rx in CONSTRUCTS.items() if re.search(rx, text, re.IGNORECASE)]
        if any("?" in m for m in re.findall(r"'(?:[^']|'')*'", text)):
            found.append("? inside a string literal")
        if item["dynamic"]:
            found.append("dynamic SQL (f-string / concatenation / variable)")
        if item["many"]:
            found.append("executemany")
        if item["unresolved"]:
            found.append("unresolved argument (loop variable / parameter)")
        for name in found:
            counts[name] += 1
            where.setdefault(name, []).append(f"{item['file']}:{item['line']}")
    counts["(migration SQL strings, SQLite-only DDL)"] = len(migration_sql())
    lastrowid = 0
    for path in SQL_FILES:
        for i, line in enumerate(path.read_text().splitlines(), 1):
            if ".lastrowid" in line:
                lastrowid += 1
                where.setdefault("lastrowid usage sites", []).append(f"{path.name}:{i}")
    counts["lastrowid usage sites"] = lastrowid
    return len(statements), counts, where


def format_inventory() -> str:
    total, counts, where = inventory()
    lines = [f"SQL execute sites scanned: {total}", "", "| construct | statements |", "|---|---|"]
    for name, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        lines.append(f"| {name} | {n} |")
    return "\n".join(lines)


#: Constructs that only SQLite accepts: none may be left in the runtime statements of the
#: store (the migrations are SQLite-only by design and are not scanned here).
SQLITE_ONLY = (
    "INSERT OR (IGNORE/REPLACE)",
    "REPLACE INTO",
    "lastrowid usage sites",
    "json_*",
    "group_concat",
    "COLLATE NOCASE",
    "GLOB",
    "LIMIT -1",
    "datetime(/strftime(/date(",
    "random()/changes()",
    "total(/typeof(/instr(",
    "IS [NOT] <param/value> (not NULL)",
    "? inside a string literal",
)


def test_no_sqlite_only_construct_is_left_in_the_runtime_sql(capsys):
    """The port's gate (prints the construct table with ``-s``)."""
    total, counts, where = inventory()
    print("\n" + format_inventory())
    assert total > 200
    left = {name: where.get(name) for name in SQLITE_ONLY if counts.get(name)}
    runtime = {
        name: [
            w
            for w in sites
            if not w.startswith("ontology/store/db.py:")  # migrations
            or int(w.rsplit(":", 1)[1]) > 1460
        ]
        for name, sites in left.items()
    }
    assert {k: v for k, v in runtime.items() if v} == {}


if __name__ == "__main__":
    print(format_inventory())
    _, _, locations = inventory()
    for name, sites in sorted(locations.items()):
        print(f"\n{name}: " + ", ".join(sites[:40]))


# --- selection and doctor ---------------------------------------------------------


def _pg_env(monkeypatch, tmp_path, schema):
    monkeypatch.setenv("ONTOLOGY_STORE", "postgres")
    monkeypatch.setenv("ONTOLOGY_STORE_SCHEMA", schema)
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("POSTGRES_HOST", PG_HOST)
    monkeypatch.setenv("POSTGRES_PORT", str(PG_PORT))
    monkeypatch.setenv("POSTGRES_USER", "ontology")
    monkeypatch.setenv("POSTGRES_PASSWORD", "")
    monkeypatch.setenv("POSTGRES_DATABASE", "ontology")


def test_pool_size_setting(monkeypatch):
    from ontology.config import Settings

    assert Settings.from_env().store_pool == 10
    monkeypatch.setenv("ONTOLOGY_STORE_POOL", "3")
    assert Settings.from_env().store_pool == 3


def test_doctor_store_check_sqlite(tmp_path, monkeypatch):
    from ontology.config import Settings
    from ontology.doctor import check_store

    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / "home"))
    settings = Settings.from_env()
    assert check_store(settings).status == "SKIP"
    assert not Store.exists_for_settings(settings)
    Store.for_settings(settings)
    check = check_store(settings)
    assert check.status == "OK" and "sqlite" in check.detail and "schema v26" in check.detail
    assert Store.exists_for_settings(settings)


def test_no_returning_reaches_sqlite_in_the_store_sql():
    """``RETURNING`` needs SQLite 3.35; ``main`` had no such floor. Only the Postgres-only
    shared-mode module may spell it; everything else goes through ``insert_returning_id``."""
    offenders = [
        f"{item['file']}:{item['line']}"
        for item in collect_sql()
        if re.search(r"\bRETURNING\b", item["sql"], re.IGNORECASE)
        and not item["file"].endswith("ontology/store/shared.py")
    ]
    assert offenders == []


def test_insert_returning_id_sqlite_runs_the_plain_statement():
    import sqlite3

    from ontology.store.backend import insert_returning_id

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, v TEXT)")
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    assert insert_returning_id(conn, "INSERT INTO t (v) VALUES (?)", ("a",)) == 1
    assert insert_returning_id(conn, "INSERT INTO t (v) VALUES (?)", ("b",)) == 2
    assert not any("RETURNING" in s.upper() for s in seen)
    assert any("INSERT INTO t" in s for s in seen)


def test_insert_returning_id_postgres_appends_returning(pg_store):
    from ontology.store.backend import insert_returning_id

    store, _ = pg_store
    with store._conn() as conn:
        conn.execute("CREATE TEMP TABLE t_ret (id SERIAL PRIMARY KEY, v TEXT)")
        first = insert_returning_id(conn, "INSERT INTO t_ret (v) VALUES (?)", ("a",))
        second = insert_returning_id(conn, "INSERT INTO t_ret (v) VALUES (?)", ("b",))
    assert second == first + 1


def test_playground_and_alignment_inserts_never_send_returning_to_sqlite(tmp_path, monkeypatch):
    """The two real sites, with the store's own SQLite connection traced."""
    import sqlite3

    traced: list[str] = []
    real_connect = sqlite3.connect

    def connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(traced.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", connect)
    store = Store(tmp_path / "s.db")
    from ontology.playground.store import PlaygroundStore

    play = PlaygroundStore(store, store.default_project_id)
    cid = play.create_conversation("data", "t")
    assert play.add_message(cid, "user", "hi") >= 1
    assert not any("RETURNING" in s.upper() for s in traced)


def test_store_selection_follows_the_setting(tmp_path, monkeypatch, pg_store):
    _, backend = pg_store
    from ontology.config import Settings
    from ontology.doctor import check_store

    _pg_env(monkeypatch, tmp_path, backend.schema)
    monkeypatch.setenv("ONTOLOGY_STORE_POOL", "2")
    settings = Settings.from_env()
    store = Store.for_settings(settings)
    assert isinstance(store._backend, PostgresBackend) and store._backend._size == 2
    assert Store.exists_for_settings(settings)
    assert not (tmp_path / "home" / "ontology.db").exists()  # no SQLite file was made
    check = check_store(settings)
    assert check.status == "OK" and "schema v26" in check.detail
    from ontology.doctor import project_summary

    assert project_summary(settings).startswith("1 project(s)")


def test_doctor_store_check_reports_an_unreachable_postgres(tmp_path, monkeypatch):
    from ontology.config import Settings
    from ontology.doctor import check_store

    _pg_env(monkeypatch, tmp_path, "onto_store_test_nothere")
    monkeypatch.setenv("POSTGRES_PORT", "1")
    check = check_store(Settings.from_env())
    assert check.status == "FAIL" and "not reachable" in check.detail


needs_pg = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")


# --- F15: the Postgres backend's nesting, pool sharing and small fixes -----------------------


def _scratch(conn):
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS f15 (k INTEGER PRIMARY KEY, v TEXT)")


def test_a_nested_unit_that_fails_rolls_back_only_itself(pg_store):
    store, _ = pg_store
    with store._immediate() as conn:
        _scratch(conn)
        conn.execute("INSERT INTO f15 VALUES (1, 'outer')")
        with pytest.raises(psycopg.errors.UniqueViolation):
            with store._conn() as inner:
                inner.execute("INSERT INTO f15 VALUES (2, 'inner')")
                inner.execute("INSERT INTO f15 VALUES (1, 'dup')")
        conn.execute("INSERT INTO f15 VALUES (3, 'outer again')")  # the outer is not aborted
        rows = conn.execute("SELECT k FROM f15 ORDER BY k").fetchall()
    assert [r[0] for r in rows] == [1, 3]  # the nested unit's own row (2) is gone


@needs_pg
def test_nesting_works_with_a_pool_of_one(tmp_path):
    from ontology.store.db import Store

    backend = make_pg_backend(pool_size=1)
    try:
        store = Store(tmp_path / "unused.db", backend=backend)
        with store._conn() as outer:
            with store._immediate() as inner:  # takes the lock on the same transaction
                assert inner is outer
            with store._conn() as again:
                assert again is outer
        with store._immediate() as outer:
            with store._conn() as inner:
                assert inner is outer
            with store._immediate() as again:
                assert again is outer
    finally:
        backend.drop_schema()
        backend.close()


@needs_pg
def test_a_nested_immediate_on_an_unlocked_connection_waits_for_the_lock(tmp_path, monkeypatch):
    from ontology.store.backend import StoreLocked
    from ontology.store.db import Store

    backend = make_pg_backend()
    try:
        store = Store(tmp_path / "unused.db", backend=backend)
        monkeypatch.setenv("ONTOLOGY_STORE_LOCK_TIMEOUT_S", "0.3")
        holder_in, holder_out = threading.Event(), threading.Event()

        def hold():
            with store._immediate():
                holder_in.set()
                holder_out.wait(10)

        t = threading.Thread(target=hold)
        t.start()
        holder_in.wait(10)
        try:
            with store._conn():
                with pytest.raises(StoreLocked):
                    with store._immediate():
                        pass
        finally:
            holder_out.set()
            t.join(10)
    finally:
        backend.drop_schema()
        backend.close()


@needs_pg
def test_two_stores_on_one_schema_nest_into_one_connection(tmp_path):
    """Two Store objects (two backend instances, one shared pool) in one thread must not
    wait on each other's advisory lock."""
    from ontology.store.backend import PostgresBackend
    from ontology.store.db import Store

    first = make_pg_backend()
    second = PostgresBackend(
        host=PG_HOST, port=PG_PORT, user="ontology", password="", database="ontology",
        schema=first.schema, pool_size=8,
    )  # fmt: skip
    try:
        a = Store(tmp_path / "a.db", backend=first)
        b = Store(tmp_path / "b.db", backend=second)
        with a._immediate() as outer:
            start = time.monotonic()
            with b._immediate() as inner:
                assert inner is outer
            assert time.monotonic() - start < 5
    finally:
        first.drop_schema()
        first.close()
        second.close()


@needs_pg
def test_closing_one_backend_keeps_the_pool_of_the_others(tmp_path):
    from ontology.store.backend import PostgresBackend

    first = make_pg_backend()
    second = PostgresBackend(
        host=PG_HOST, port=PG_PORT, user="ontology", password="", database="ontology",
        schema=first.schema, pool_size=8,
    )  # fmt: skip
    try:
        first.close()
        with second.pool.connection() as raw:  # the shared pool is still open
            assert raw.execute("SELECT 1").fetchone()[0] == 1
    finally:
        second.drop_schema()
        second.close()


def test_the_lock_timeout_is_never_zero(pg_store, monkeypatch):
    store, backend = pg_store
    monkeypatch.setenv("ONTOLOGY_STORE_LOCK_TIMEOUT_S", "0.0004")
    with store._immediate() as conn:
        value = conn.execute("SHOW lock_timeout").fetchone()[0]
    assert value != "0"


def test_migrate_baseline_refuses_an_empty_schema_version_clearly(pg_store):
    store, backend = pg_store
    with store._immediate() as conn:
        conn.execute("DELETE FROM schema_version")
    with pytest.raises(RuntimeError, match="schema_version.*empty"):
        backend.migrate_baseline(default_project_id="prj_default", now="2026-01-01T00:00:00+00:00")


def test_insert_returning_id_tolerates_a_semicolon_and_names_a_missing_row(pg_store):
    from ontology.store.backend import insert_returning_id

    store, _ = pg_store
    with store._conn() as conn:
        conn.execute("CREATE TEMP TABLE t_semi (id SERIAL PRIMARY KEY, v TEXT)")
        assert insert_returning_id(conn, "INSERT INTO t_semi (v) VALUES (?);", ("a",)) >= 1
        with pytest.raises(RuntimeError, match="no row"):
            insert_returning_id(conn, "INSERT INTO t_semi (v) SELECT 'x' WHERE false", ())


def test_a_missing_table_is_the_same_error_class_on_both_backends(store_for, tmp_path):
    from ontology.store.backend import MissingObject

    store = store_for()
    with pytest.raises(MissingObject):
        with store._conn() as conn:
            conn.execute("SELECT 1 FROM no_such_table_f15")


def test_no_runtime_sql_has_comments_or_odd_quoted_identifiers():
    """``translate_sql`` toggles on every ``'`` and counts every ``?``: a ``'`` or ``?`` in a
    comment, or inside a double-quoted identifier, would be misread."""
    bad = []
    for item in collect_sql():
        text = item["sql"].replace("\x00", " ")
        bare = re.sub(r"'(?:[^']|'')*'", "''", text)  # string literals out
        if "--" in bare or "/*" in bare or re.search(r'"[^"]*[?\'][^"]*"', text):
            bad.append(f"{item['file']}:{item['line']}")
    assert bad == []
