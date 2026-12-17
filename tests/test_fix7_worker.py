# SPDX-License-Identifier: MIT
"""Fix wave 2 (G5): the worker survives a transient store error, gives up on a persistent
one, and hands a run back to the queue when SIGTERM came before its first step."""

from __future__ import annotations

import threading

import pytest
from conftest import PG_PORT, PG_UP
from shared_nodes import SlowJobs, add_files_source, drop, make_node, new_schema

from ontology.engine import worker as worker_mod
from ontology.store import db as store_db
from ontology.store.db import Store

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")

OWNER = "worker-1:4242:" + "c" * 32


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    schema = new_schema()
    a = make_node(monkeypatch, tmp_path, schema, "api-a", run_mode="queue")
    add_files_source(a.client, tmp_path)
    try:
        yield a
    finally:
        drop(schema)


def _queue(node) -> str:
    res = node.client.post("/api/runs", json={"kind": "build"})
    assert res.status_code == 202, res.text
    return res.json()["run_id"]


def _status(node, run_id: str) -> str:
    return node.client.get(f"/api/runs/{run_id}").json()["status"]


def _work(node, monkeypatch, fake, **kw):
    monkeypatch.setattr(store_db, "PROCESS_OWNER", OWNER)
    return worker_mod.work(node.settings, jobs=fake.table, poll=0.01, **kw)


def test_a_transient_cycle_error_is_retried(cluster, monkeypatch):
    fake = SlowJobs()
    fake.gate.set()
    run_id = _queue(cluster)
    real = worker_mod._cycle
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("connection reset")
        return real(*a, **kw)

    monkeypatch.setattr(worker_mod, "_cycle", flaky)
    assert _work(cluster, monkeypatch, fake, once=True) == 1
    assert calls["n"] == 3 and _status(cluster, run_id) == "succeeded"


def test_a_failure_that_never_goes_away_stops_the_worker_with_the_last_error(cluster, monkeypatch):
    fake = SlowJobs()
    calls = {"n": 0}

    def broken(*a, **kw):
        calls["n"] += 1
        raise ValueError(f"bug {calls['n']}")

    monkeypatch.setattr(worker_mod, "_cycle", broken)
    with pytest.raises(worker_mod.WorkerFailed, match="bug 5"):
        _work(cluster, monkeypatch, fake)
    assert calls["n"] == worker_mod.MAX_CYCLE_FAILURES == 5


def test_a_success_resets_the_failure_count(cluster, monkeypatch):
    fake = SlowJobs()
    calls = {"n": 0}
    stop = threading.Event()

    def sometimes(*a, **kw):
        calls["n"] += 1
        if calls["n"] >= 12:
            stop.set()
            return "idle"
        if calls["n"] % 4 == 0:
            return "idle"
        raise RuntimeError("blip")

    monkeypatch.setattr(worker_mod, "_cycle", sometimes)
    _work(cluster, monkeypatch, fake, stop=stop)  # three blips, a success, ... never five in a row
    assert calls["n"] >= 12


def test_the_cli_exits_non_zero_when_the_worker_gave_up(monkeypatch):
    from typer.testing import CliRunner

    from ontology import cli

    monkeypatch.setattr(worker_mod, "check_settings", lambda _s: None)
    monkeypatch.setattr(worker_mod, "install_signal_handlers", lambda _s: None)

    def boom(*a, **kw):
        raise worker_mod.WorkerFailed("the worker stopped after 5 failed cycles in a row")

    monkeypatch.setattr(worker_mod, "work", boom)
    res = CliRunner().invoke(cli.app, ["worker", "--once"])
    assert res.exit_code == 1 and "5 failed cycles" in res.output


def test_a_cycle_crash_after_the_claim_leaves_a_row_the_next_cycle_closes(cluster, monkeypatch):
    from ontology.engine import runner

    fake = SlowJobs()
    fake.gate.set()
    run_id = _queue(cluster)
    real = runner.execute
    calls = {"n": 0}

    def crash(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("store went away")
        return real(*a, **kw)

    monkeypatch.setattr(runner, "execute", crash)
    _work(cluster, monkeypatch, fake, once=True)
    # the claimed row was closed by the orphan sweep (the loop went on instead of dying)
    row = cluster.app.state.api.store.get_run(run_id)
    assert row.status == "failed" and row.error == "worker_orphan"


def test_sigterm_before_the_claim_claims_nothing(cluster, monkeypatch):
    fake = SlowJobs()
    run_id = _queue(cluster)
    store = Store.for_settings(cluster.settings)
    stop = threading.Event()
    stop.set()
    assert (
        worker_mod._cycle(store, cluster.settings, 0, stop, fake.table, None, lambda _m: None)
        == "idle"
    )
    assert _status(cluster, run_id) == "queued"


def test_sigterm_after_the_claim_puts_the_run_back_to_the_queue(cluster, monkeypatch):
    fake = SlowJobs()
    run_id = _queue(cluster)
    monkeypatch.setattr(store_db, "PROCESS_OWNER", OWNER)
    store = Store.for_settings(cluster.settings)
    stop = threading.Event()
    real = Store.claim_queued_run

    def claim_then_term(self):
        run = real(self)
        stop.set()  # SIGTERM lands right after the claim
        return run

    monkeypatch.setattr(Store, "claim_queued_run", claim_then_term)
    out = worker_mod._cycle(store, cluster.settings, 0, stop, fake.table, None, lambda _m: None)
    assert out == "ran" and fake.ran == []
    row = store.get_run(run_id)
    assert row.status == "queued"
    with store._conn() as conn:
        assert conn.execute("SELECT owner FROM runs WHERE id = ?", (run_id,)).fetchone()[0] is None
    monkeypatch.setattr(Store, "claim_queued_run", real)
    # the next worker runs it from the start
    fake.gate.set()
    assert _work(cluster, monkeypatch, fake, once=True) == 1
    assert _status(cluster, run_id) == "succeeded"


def test_a_stop_before_the_first_step_requeues_a_run_the_job_had_started(cluster, monkeypatch):
    """The stop arrives while the job is setting up, before any step row exists."""
    from ontology.engine import runner

    fake = SlowJobs()
    run_id = _queue(cluster)
    monkeypatch.setattr(store_db, "PROCESS_OWNER", OWNER)
    store = Store.for_settings(cluster.settings)
    row = store.claim_queued_run()
    assert row is not None
    job_runs: list[runner.JobRun] = []
    real = runner.JobRun.__init__

    def spy(self, *a, **kw):
        real(self, *a, **kw)
        self.stop_reason = "worker_stopped"
        self.cancel.set()  # the stop watcher fired before the first step
        job_runs.append(self)

    monkeypatch.setattr(runner.JobRun, "__init__", spy)
    runner.execute(store, cluster.settings, row, jobs=fake.table, stop=None)
    got = store.get_run(run_id)
    assert got.status == "queued" and fake.ran == []


# --- G6 -----------------------------------------------------------------------------------


def test_a_finished_runs_heartbeat_thread_ends_at_once(cluster):
    import time

    store = Store.for_settings(cluster.settings)
    store.owner_id = "a:1:" + "a" * 32
    run = store.create_run(kind="build", source_id=None)  # starts the run heartbeat thread
    thread = store.__dict__["_beat_thread"]
    assert thread.is_alive()
    store.stop_run_heartbeat()
    thread.join(5)  # the beat interval is minutes: only the wake-up can end it this fast
    assert not thread.is_alive()
    # and a new run starts a new one
    store.create_run(kind="export", source_id=None)
    assert store.__dict__["_beat_thread"].is_alive()
    store.stop_run_heartbeat()
    time.sleep(0.05)
    _ = run


def test_cancel_refuses_a_local_run_of_another_project(cluster):
    from ontology.web.runs import RunManager, _Active

    runs = RunManager(cluster.settings)
    active = _Active(source="*workspace*", kind="build", thread_name="t", project="prj_a")
    runs._by_run["r1"] = active
    assert runs.cancel("r1", project="prj_b") is False
    assert not active.cancel.is_set()
    assert runs.cancel("r1", project="prj_a") is True and active.cancel.is_set()
