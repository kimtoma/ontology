# SPDX-License-Identifier: MIT
"""Store hygiene the shared mode relies on: no stray file named after a Postgres store, a
thread holding ``_immediate`` never needs a second pooled connection, the ``users.email``
lookup uses an index on both dialects, and a store created at v24 migrates to v25."""

from __future__ import annotations

import sqlite3
import threading
import uuid

import pytest
from conftest import PG_PORT, PG_UP, make_pg_backend

from ontology.store.accounts import Accounts
from ontology.store.db import Store
from ontology.store.pg_schema import PG_BASELINE_V24

needs_pg = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")


def _named_after_the_store(*roots) -> list[str]:
    return [
        str(p)
        for root in roots
        for p in root.rglob("*")
        if p.name.startswith("postgres:") or "onto_store" in p.name
    ]


@needs_pg
def test_a_postgres_store_creates_no_file_named_after_it(pg_store, tmp_path, monkeypatch):
    store, _ = pg_store
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    home.mkdir()
    # the scenario: runs, steps, leases, accounts, a snapshot-less project
    run = store.create_run(kind="build", source_id=None)
    store.start_step(run.id, "load")
    store.finish_step(run.id, "load", status="succeeded")
    with store.lease(["x"], "build"):
        pass
    Accounts(store).create_user("a@example.com", name="A")
    Store(store.path, backend=store._backend)  # reopened the way the app does
    repr(store.project(store.default_project().slug))
    assert _named_after_the_store(cwd, home, tmp_path) == []
    # and a path-based open of the nominal path fails loudly instead of creating a file
    with pytest.raises(sqlite3.OperationalError):
        sqlite3.connect(store.path)
    assert _named_after_the_store(cwd, home, tmp_path) == []


@needs_pg
def test_a_thread_in_immediate_needs_no_second_pooled_connection(tmp_path):
    backend = make_pg_backend(pool_size=1)
    store = Store(tmp_path / "unused.db", backend=backend)
    done = threading.Event()
    errors: list[BaseException] = []

    def work() -> None:
        try:
            with store._immediate() as conn:
                conn.execute("INSERT INTO store_meta (key, value) VALUES ('k', 'v')")
                # a nested read (a store method) and a nested write reuse the held connection
                assert store.get_meta("k") == "v"
                store.set_meta("k2", "v2")
                with store._immediate() as inner:
                    assert inner is conn
            assert store.get_meta("k2") == "v2"
            done.set()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
            done.set()

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    try:
        assert done.wait(20), "the thread waited for a second pooled connection (pool size 1)"
        assert not errors, errors
        # the pool is free again for another thread
        assert store.get_meta("k") == "v"
    finally:
        backend.drop_schema()
        backend.close()


def test_the_email_lookup_uses_an_index_on_sqlite(tmp_path):
    store = Store(tmp_path / "ontology.db")
    with sqlite3.connect(store.path) as conn:
        plan = " ".join(
            str(r[3])
            for r in conn.execute(
                "EXPLAIN QUERY PLAN SELECT id FROM users WHERE lower(email) = lower(?)", ("a@b.c",)
            )
        )
    assert "users_email_lower_uidx" in plan and "SCAN" not in plan.replace("SEARCH", "")


@needs_pg
def test_the_email_lookup_uses_an_index_on_postgres(pg_store):
    store, backend = pg_store
    with backend.pool.connection() as raw, raw.transaction():
        raw.execute("SET LOCAL enable_seqscan = off")  # a tiny table would be scanned anyway
        plan = "\n".join(
            r[0]
            for r in raw.execute(
                "EXPLAIN SELECT id FROM users WHERE lower(email) = lower(%s)", ("a@b.c",)
            ).fetchall()
        )
    assert "users_email_lower_uidx" in plan, plan


@needs_pg
def test_a_postgres_store_created_at_v24_migrates_to_v25(tmp_path):
    backend = make_pg_backend()
    try:
        with backend.pool.connection() as raw:
            raw.execute(f'CREATE SCHEMA "{backend.schema}"')
            for statement in PG_BASELINE_V24:
                raw.execute(statement)
            raw.execute("INSERT INTO schema_version (version, applied_at) VALUES (24, 'x')")
            raw.execute(
                "INSERT INTO projects (id, slug, name, description, created_at) "
                "VALUES ('prj_default', 'default', 'default', '', 'x')"
            )
            raw.execute(
                "INSERT INTO store_meta (key, value) VALUES ('default_project_id', 'prj_default')"
            )
            raw.execute(
                "INSERT INTO runs (id, kind, status, started_at, params_json, project_id) "
                "VALUES ('old', 'build', 'failed', 'x', '{}', 'prj_default')"
            )
        store = Store(tmp_path / "unused.db", backend=backend)
        assert store.schema_version() == 25
        with backend.pool.connection() as raw:
            cols = {
                r[0]
                for r in raw.execute(
                    "SELECT column_name FROM information_schema.columns WHERE "
                    "table_schema = %s AND table_name = 'runs'",
                    (backend.schema,),
                )
            }
            tables = {
                r[0]
                for r in raw.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
                    (backend.schema,),
                )
            }
        assert {"owner", "heartbeat_at", "cancel_requested"} <= cols
        assert {"run_logs", "rate_windows", "seen_tokens"} <= tables
        assert store.get_run("old").status == "failed"  # type: ignore[union-attr]
        again = Store(tmp_path / "unused.db", backend=backend)  # a second start changes nothing
        assert again.schema_version() == 25
    finally:
        backend.drop_schema()
        backend.close()


def test_a_sqlite_store_has_the_v25_schema_and_unchanged_run_rows(tmp_path):
    store = Store(tmp_path / "ontology.db")
    assert store.schema_version() == 25
    run = store.create_run(kind="build", source_id=None)
    assert not store.shared
    with sqlite3.connect(store.path) as conn:
        row = conn.execute(
            "SELECT owner, heartbeat_at, cancel_requested FROM runs WHERE id = ?", (run.id,)
        ).fetchone()
    assert row == (None, None, 0)  # SQLite mode writes none of the shared-mode state
    assert "owner" not in vars(run) and run.status == "running"
    uuid.UUID(store.owner_id.rsplit(":", 1)[1])  # <host>:<pid>:<start uuid>
