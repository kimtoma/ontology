# SPDX-License-Identifier: MIT
"""The background stale-run sweeper of a service process (shared mode only)."""

from __future__ import annotations

import threading
import time

import pytest
from conftest import PG_PORT, PG_UP, make_pg_backend

from ontology.store.db import Store
from ontology.web import app as web_app


def _threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "ontology-run-sweeper"]


def test_sqlite_mode_starts_no_thread(tmp_path):
    store = Store(tmp_path / "s.db")
    assert web_app._start_sweeper(store) is None
    assert _threads() == []


@pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")
def test_a_dead_owners_run_fails_without_any_request_and_the_thread_stops(tmp_path, monkeypatch):
    backend = make_pg_backend()
    try:
        worker = Store(tmp_path / "unused.db", backend=backend)
        worker.owner_id = "node-w:1:" + "a" * 32
        node = Store(tmp_path / "unused.db", backend=backend)
        node.owner_id = "node-n:2:" + "b" * 32
        run = worker.create_run(kind="build", source_id=None)
        with worker._conn() as conn:  # the owner stopped heartbeating 10 minutes ago
            conn.execute(
                "UPDATE runs SET heartbeat_at = to_char((clock_timestamp() - make_interval("
                "secs => 600)) AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"+00:00\"') "
                "WHERE id = ?",
                (run.id,),
            )
        monkeypatch.setattr(web_app, "SWEEP_INTERVAL_S", 0.05)
        sweeper = web_app._start_sweeper(node)
        assert sweeper is not None and len(_threads()) == 1
        deadline = time.time() + 10
        while time.time() < deadline and node.get_run(run.id).status == "running":
            time.sleep(0.05)
        assert node.get_run(run.id).status == "failed"
        sweeper[0].set()
        sweeper[1].join(timeout=5)
        assert not sweeper[1].is_alive() and _threads() == []
    finally:
        backend.drop_schema()
        backend.close()


def test_the_app_stops_the_sweeper_at_shutdown(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ontology.config import Settings

    stop = threading.Event()
    thread = threading.Thread(target=stop.wait, daemon=True)
    thread.start()
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path))
    monkeypatch.setattr(web_app, "_start_sweeper", lambda store: (stop, thread))
    with TestClient(web_app.create_app(Settings.from_env())):
        assert thread.is_alive()
    assert stop.is_set() and not thread.is_alive()
