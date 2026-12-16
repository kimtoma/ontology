# SPDX-License-Identifier: MIT
"""The ``queued`` run status (schema v26) on both dialects: allowed by the CHECK, one queued
run per project (partial unique index), and the queue methods of the shared store."""

from __future__ import annotations

import sqlite3

import pytest
from conftest import PG_UP, make_pg_backend

from ontology.store.backend import IntegrityError
from ontology.store.db import ACTIVE_RUN_STATUSES, Store, _migrate_v26
from ontology.store.shared import QueueBusy


def test_queued_is_an_active_status():
    assert "queued" in ACTIVE_RUN_STATUSES


def test_sqlite_allows_queued_and_one_per_project(tmp_path):
    store = Store(tmp_path / "ontology.db")
    first = store.create_run(kind="build", source_id=None, status="queued")
    assert first.status == "queued" and [r.id for r in store.active_runs()] == [first.id]
    with pytest.raises(IntegrityError):  # a second queued run of the project
        store.create_run(kind="export", source_id=None, status="queued")
    store.update_run(first.id, status="cancelled")
    assert store.create_run(kind="export", source_id=None, status="queued").status == "queued"
    with sqlite3.connect(store.path) as conn:  # re-running the migration changes nothing
        conn.row_factory = sqlite3.Row
        before = conn.execute("SELECT count(*) FROM runs").fetchone()[0]
        _migrate_v26(conn)
        assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == before


@pytest.mark.skipif(not PG_UP, reason="no Postgres")
def test_postgres_queue_methods(tmp_path):
    backend = make_pg_backend()
    try:
        store = Store(tmp_path / "unused.db", backend=backend)
        pid = store.default_project_id
        queued = store.enqueue_run(kind="build", project_id=pid, params={"kind": "build"})
        assert queued.status == "queued" and queued.params == {"request": {"kind": "build"}}
        with pytest.raises(QueueBusy):
            store.enqueue_run(kind="export", project_id=pid, params={})
        assert [r.id for r in store.queued_runs(pid)] == [queued.id]
        claimed = store.claim_queued_run()
        assert claimed.id == queued.id and claimed.status == "running"
        assert store.claim_queued_run() is None
        assert store.run_still_mine(claimed.id)
        assert not store.cancel_queued_run(claimed.id)  # running, not queued
        store.update_run(claimed.id, status="failed", error="x")
        # resume queues the failed row again (the id a follower already has)
        again = store.enqueue_run(
            kind="build", project_id=pid, params={"resume": True}, resume=True
        )
        assert again.id == claimed.id and again.status == "queued" and again.error is None
        assert store.cancel_queued_run(again.id)
        assert store.get_run(again.id).status == "cancelled"
    finally:
        backend.drop_schema()
        backend.close()
