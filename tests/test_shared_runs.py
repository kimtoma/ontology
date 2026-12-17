# SPDX-License-Identifier: MIT
"""Shared mode, item 1: owner identity, heartbeats and fencing of runs. Two Store handles
with different owner ids are two nodes of one installation (one Postgres schema)."""

from __future__ import annotations

import asyncio
import time
import types
import uuid

import psycopg
import pytest
from conftest import PG_PORT, PG_UP, make_pg_backend

from ontology.engine import jobs
from ontology.engine.build import refuse_if_active
from ontology.engine.jobs import JobError
from ontology.ontology import model as merged
from ontology.store.db import ProjectStore, Store
from ontology.store.shared import RUN_HEARTBEAT_TTL_S, RunFenced, split_owner
from ontology.web import app as web_app
from ontology.web import projects

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")

A_OWNER = "node-a:101:" + "a" * 32
B_OWNER = "node-b:202:" + "b" * 32


@pytest.fixture
def nodes(tmp_path):
    backend = make_pg_backend()
    a = Store(tmp_path / "unused.db", backend=backend)
    b = Store(tmp_path / "unused.db", backend=backend)
    a.owner_id, b.owner_id = A_OWNER, B_OWNER
    try:
        yield a, b
    finally:
        backend.drop_schema()
        backend.close()


def _backdate(store: Store, run_id: str, seconds: float) -> None:
    """Make the run's last heartbeat *seconds* old by the DATABASE clock."""
    with store._conn() as conn:
        conn.execute(
            "UPDATE runs SET heartbeat_at = to_char((clock_timestamp() - make_interval(secs => ?)) "
            "AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"+00:00\"') WHERE id = ?",
            (seconds, run_id),
        )


def _drive_events(api, run_id, view, *, until_end: bool) -> list[str]:
    """Run the SSE generator ``_events`` of *api* for a run; the event names it yielded."""
    from ontology.web.api import _events

    class _Request:
        headers: dict = {}  # noqa: RUF012

        async def is_disconnected(self) -> bool:
            return False

    async def go() -> list[str]:
        seen: list[str] = []
        gen = _events(api, run_id, _Request(), view)
        try:
            async with asyncio.timeout(20):
                async for event in gen:
                    seen.append(event["event"])
                    if until_end and event["event"] == "end":
                        break
                    if not until_end and event["event"] == "status":
                        break
        finally:
            await gen.aclose()
        return seen

    return asyncio.run(go())


def _fake_api(store: Store, tmp_path):
    from ontology.config import Settings

    class _Runs:
        def is_managed(self, run_id: str) -> bool:
            return False

    api = types.SimpleNamespace(
        store=store,
        runs=_Runs(),
        settings=Settings.from_env(),
        _view=lambda view=None: view,
        step_state=lambda run, project=None, redact=False: {"steps": [], "progress": {}},
    )
    return api


def test_the_owner_id_is_host_pid_and_start_uuid():
    parsed = split_owner(A_OWNER)
    assert parsed == ("node-a", 101, "a" * 32)
    assert split_owner("junk") is None and split_owner(None) is None
    from ontology.store.backend import PROCESS_OWNER

    host, pid, start = split_owner(PROCESS_OWNER)  # type: ignore[misc]
    assert host and pid > 0 and uuid.UUID(start)


def test_a_run_row_records_owner_and_heartbeat(nodes):
    a, _ = nodes
    run = a.create_run(kind="build", source_id=None)
    state = a.run_state(run.id)
    assert state["owner"] == A_OWNER and state["status"] == "running"
    assert state["age_s"] is not None and state["age_s"] < 5 and not state["cancel_requested"]
    assert a.run_still_mine(run.id)
    assert a.heartbeat_runs() == 1


def test_node_b_never_reaps_a_live_run_from_any_entry_point(nodes, tmp_path, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / "b-home"))
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    view = ProjectStore(b, b.default_project())
    ctx = types.SimpleNamespace(store=view)
    api = _fake_api(b, tmp_path)

    def still_running() -> None:
        assert b.get_run(run.id).status == "running"  # type: ignore[union-attr]

    assert jobs.stale_reason(b, run) is None
    # 1. the startup sweep and every job's pre-check (reap_stale_runs)
    assert [r.id for r in jobs.reap_stale_runs(b, None)] == [run.id]
    web_app._sweep_stale_runs(b)
    still_running()
    # 2. the global build gate
    with pytest.raises(JobError, match="active"):
        refuse_if_active(b)
    still_running()
    # 3. the project's guards (delete, rename, ...)
    from ontology.web.api import ApiError

    with pytest.raises(ApiError) as caught:
        projects._refuse_if_busy(api, ctx)
    assert caught.value.status == 409
    still_running()
    # 4. the SSE stream
    assert "status" in _drive_events(api, run.id, view, until_end=False)
    still_running()


def test_after_the_ttl_node_b_reaps_and_node_a_is_fenced(nodes):
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    _backdate(a, run.id, RUN_HEARTBEAT_TTL_S + 30)  # A stopped heartbeating
    reason = jobs.stale_reason(b, run)
    assert reason and "stopped heartbeating" in reason
    assert jobs.reap_stale_runs(b, None) == []
    reaped = b.get_run(run.id)
    assert reaped.status == "failed" and reaped.error.startswith("interrupted:")  # type: ignore[union-attr]
    # A wakes up: its next step start aborts and writes nothing
    ctx = types.SimpleNamespace(settings=_settings_for_jobs(), store=a, run=run)
    ran: list[str] = []
    with pytest.raises(JobError, match="reaped or taken over"):
        jobs._execute(
            ctx,
            ["one", "two"],
            skip={},
            already=set(),
            steps={"one": lambda c: ran.append("one") or {}, "two": lambda c: {}},
        )
    assert ran == [] and a.get_steps(run.id) == []
    after = a.get_run(run.id)
    assert (after.status, after.error) == (reaped.status, reaped.error)  # left as B set it
    # and its snapshot write is refused
    with pytest.raises(RunFenced):
        a.save_snapshot(run.id, merged.build("x"))
    assert a.latest_snapshot(with_model=False) is None


def test_a_run_reaped_between_two_steps_stops_before_the_second(nodes):
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    ctx = types.SimpleNamespace(settings=_settings_for_jobs(), store=a, run=run)
    ran: list[str] = []

    def one(_ctx):
        ran.append("one")
        _backdate(a, run.id, RUN_HEARTBEAT_TTL_S + 5)
        assert b.reap_if_stale(run.id, "interrupted: test")  # node B gets there first
        return {}

    def two(_ctx):
        ran.append("two")
        return {}

    with pytest.raises(JobError, match="reaped or taken over"):
        jobs._execute(ctx, ["one", "two"], skip={}, already=set(), steps={"one": one, "two": two})
    assert ran == ["one"]
    assert a.get_run(run.id).error == "interrupted: test"  # type: ignore[union-attr]
    assert not a.run_still_mine(run.id)


def test_a_step_that_dies_after_the_run_was_reaped_does_not_rewrite_the_run(nodes):
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    ctx = types.SimpleNamespace(settings=_settings_for_jobs(), store=a, run=run)

    def one(_ctx):
        _backdate(a, run.id, RUN_HEARTBEAT_TTL_S + 5)
        assert b.reap_if_stale(run.id, "interrupted: by B")
        raise RuntimeError("boom")

    with pytest.raises(JobError, match="no longer belongs"):
        jobs._execute(ctx, ["one"], skip={}, already=set(), steps={"one": one})
    assert a.get_run(run.id).error == "interrupted: by B"  # type: ignore[union-attr]


def test_a_fresh_heartbeat_wins_the_race_with_the_reaper(nodes):
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    _backdate(a, run.id, RUN_HEARTBEAT_TTL_S + 30)
    assert jobs.stale_reason(b, run)  # B judged it stale ...
    assert a.heartbeat_runs() == 1  # ... and A heartbeats before B writes
    assert jobs.reap_run(b, run, "stale") is False
    assert b.get_run(run.id).status == "running"  # type: ignore[union-attr]


def test_a_host_clock_jump_changes_nothing(nodes, monkeypatch):
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 10 * 3600)
    monkeypatch.setattr(time, "monotonic", lambda: real() + 10 * 3600)
    assert jobs.stale_reason(b, run) is None
    assert b.get_run(run.id).status == "running"  # type: ignore[union-attr]
    monkeypatch.setattr(time, "time", lambda: real() - 10 * 3600)
    _backdate(a, run.id, RUN_HEARTBEAT_TTL_S + 30)
    assert jobs.stale_reason(b, run)  # the database clock decides, whatever this host says


def test_the_pid_shortcut_needs_the_same_host_and_start_uuid(nodes):
    a, b = nodes
    host, _, start = B_OWNER.rsplit(":", 2)[0], 0, B_OWNER.rsplit(":", 1)[1]
    # an earlier run of this very process whose pid is gone: judged at once
    dead_here = a.create_run(kind="build", source_id=None)
    with a._conn() as conn:
        conn.execute(
            "UPDATE runs SET owner = ? WHERE id = ?", (f"{host}:99999999:{start}", dead_here.id)
        )
    assert "is gone" in (jobs.stale_reason(b, dead_here) or "")
    # the same pid on another host / another process start: a fresh heartbeat is believed
    other = a.create_run(kind="build", source_id=None)
    with a._conn() as conn:
        conn.execute(
            "UPDATE runs SET owner = ? WHERE id = ?", (f"{host}:99999999:{'c' * 32}", other.id)
        )
    assert jobs.stale_reason(b, other) is None
    # a run of this process is never judged here
    mine = b.create_run(kind="build", source_id=None)
    _backdate(b, mine.id, RUN_HEARTBEAT_TTL_S + 30)
    assert jobs.stale_reason(b, mine) is None


def test_a_failing_heartbeat_is_logged_and_stops_the_run_after_three(nodes, monkeypatch, caplog):
    a, _ = nodes

    def broken() -> int:
        raise psycopg.OperationalError("database is down")

    monkeypatch.setattr(a, "heartbeat_runs", broken)
    with caplog.at_level("WARNING", logger="ontology.store"):
        with a.lease(["src"], "build", ttl=0.3) as held:
            deadline = time.monotonic() + 10
            while not held.lost.is_set() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert held.lost.is_set()
    assert sum("heartbeat of the build lease failed" in r.message for r in caplog.records) >= 3


def test_heartbeats_run_on_the_lease_thread(nodes):
    a, _ = nodes
    run = a.create_run(kind="build", source_id=None)
    _backdate(a, run.id, 50)
    with a.lease(["src"], "build", ttl=0.3):
        deadline = time.monotonic() + 10
        while (a.run_state(run.id)["age_s"] or 99) > 20 and time.monotonic() < deadline:
            time.sleep(0.05)
    assert a.run_state(run.id)["age_s"] < 20


def _settings_for_jobs():
    from ontology.config import Settings

    return Settings.from_env()


# --- F2: a run that holds no lease keeps its own heartbeat --------------------------------


def test_a_run_without_a_lease_is_not_reaped_while_its_process_is_alive(nodes, monkeypatch):
    from ontology.store import shared

    a, b = nodes
    monkeypatch.setattr(shared, "RUN_HEARTBEAT_TTL_S", 0.9)
    run = a.create_run(kind="ingest", source_id=None)  # no lease held anywhere
    time.sleep(2.4)  # well past the TTL: only the run's own heartbeat keeps it fresh
    assert b.reap_if_stale(run.id, "stale", ttl=0.9) is False
    assert a.get_run(run.id).status == "running"
    a.stop_run_heartbeat()  # the job ended without closing the row
    time.sleep(1.3)
    assert b.reap_if_stale(run.id, "stale", ttl=0.9) is True
    assert a.get_run(run.id).status == "failed"


def test_a_finished_run_stops_beating(nodes, monkeypatch):
    from ontology.store import shared

    a, _ = nodes
    monkeypatch.setattr(shared, "RUN_HEARTBEAT_TTL_S", 0.6)
    run = a.create_run(kind="ingest", source_id=None)
    a.update_run(run.id, status="succeeded")
    time.sleep(0.8)
    assert a.__dict__["_beat_ids"] == set()
    assert a.__dict__.get("_beat_thread") is None


# --- F6: the stream ends only after the writer's last line -------------------------------


def _log_events(api, run_id, view) -> list[tuple[str, str]]:
    from ontology.web.api import _events

    class _Request:
        headers: dict = {}  # noqa: RUF012

        async def is_disconnected(self) -> bool:
            return False

    async def go():
        seen = []
        gen = _events(api, run_id, _Request(), view)
        try:
            async with asyncio.timeout(20):
                async for event in gen:
                    seen.append((event["event"], event["data"]))
                    if event["event"] == "end":
                        break
        finally:
            await gen.aclose()
        return seen

    return asyncio.run(go())


def test_the_last_log_lines_reach_a_stream_on_another_node(nodes, tmp_path, monkeypatch):
    import threading

    from ontology.web import runlog

    a, b = nodes
    monkeypatch.setattr(runlog, "FLUSH_EVERY_S", 30.0)  # only close() flushes
    api = _fake_api(b, tmp_path)
    run = a.create_run(kind="build", source_id=None)
    writer = runlog.StoreRunLogWriter(a, run.id)
    writer.write("first line")
    writer.write("the last line")
    a.update_run(run.id, status="succeeded")  # the row ends BEFORE the writer's final flush
    closer = threading.Timer(0.8, writer.close)
    closer.start()
    seen = _log_events(api, run.id, b)
    closer.join()
    logs = [d for e, d in seen if e == "log"]
    assert logs == ["first line", "the last line"]  # no marker leaks into the stream
    assert seen[-1][0] == "end"


def test_a_stream_gives_up_waiting_for_a_dead_writer(nodes, tmp_path, monkeypatch):
    from ontology.web import runlog

    a, b = nodes
    monkeypatch.setattr(runlog, "CLOSE_WAIT_S", 0.5)
    api = _fake_api(b, tmp_path)
    run = a.create_run(kind="build", source_id=None)
    a.append_run_logs(run.id, [(1, "t", "only line")])  # no marker: the writer died
    a.update_run(run.id, status="failed")
    seen = _log_events(api, run.id, b)
    assert [d for e, d in seen if e == "log"] == ["only line"] and seen[-1][0] == "end"


# --- F8: resume in queue mode --------------------------------------------------------------


def _resume(store, project_id):
    return store.enqueue_run(
        kind="build", project_id=project_id, params={"resume": True}, resume=True
    )


def test_resume_while_the_latest_build_runs_is_refused_like_inline(nodes):
    from ontology.store.shared import QueueBusy

    a, b = nodes
    run = a.create_run(kind="build", source_id=None)  # running
    with pytest.raises(QueueBusy) as err:
        _resume(b, a.default_project_id)
    assert err.value.run_id == run.id


def test_resume_never_requeues_a_succeeded_build(nodes):
    a, _ = nodes
    done = a.create_run(kind="build", source_id=None)
    a.update_run(done.id, status="succeeded")
    queued = _resume(a, a.default_project_id)
    assert queued.id != done.id and queued.status == "queued"
    assert a.get_run(done.id).status == "succeeded"


def test_resume_requeues_the_failed_row_and_the_worker_resolves_it(nodes):
    from ontology.engine.build import _previous_build
    from ontology.engine.runner import TrackingStore

    a, b = nodes
    failed = a.create_run(kind="build", source_id=None)
    a.update_run(failed.id, status="failed", error="boom")
    queued = _resume(a, a.default_project_id)
    assert queued.id == failed.id  # the same row, queued again
    claimed = b.claim_queued_run()
    worker = TrackingStore(
        b.path,
        lambda r: None,
        lambda: False,
        lambda n: False,
        backend=b._backend,
        owner_id=B_OWNER,
        adopt=claimed.id,
    )
    assert _previous_build(worker.project(a.default_project_id)).id == failed.id


def test_a_fresh_queued_resume_has_nothing_to_resume(nodes):
    from ontology.engine.build import _previous_build
    from ontology.engine.runner import TrackingStore

    a, b = nodes
    old = a.create_run(kind="build", source_id=None)
    a.update_run(old.id, status="succeeded")
    queued = _resume(a, a.default_project_id)
    claimed = b.claim_queued_run()
    assert claimed.id == queued.id
    worker = TrackingStore(
        b.path,
        lambda r: None,
        lambda: False,
        lambda n: False,
        backend=b._backend,
        owner_id=B_OWNER,
        adopt=claimed.id,
    )
    assert _previous_build(worker.project(a.default_project_id)) is None


# --- F12-F14: the fence fails closed, and every run/step write is owner-conditional ----------


def _ctx(store, run):
    return types.SimpleNamespace(store=store, run=run)


def test_a_fence_check_that_cannot_be_answered_counts_as_lost(nodes, monkeypatch):
    a, _ = nodes
    run = a.create_run(kind="build", source_id=None)
    monkeypatch.setattr(jobs, "FENCE_RETRY_S", (0.0, 0.0))
    calls = {"n": 0}

    def broken(run_id):
        calls["n"] += 1
        raise psycopg.OperationalError("store down")

    monkeypatch.setattr(a, "run_still_mine", broken)
    assert jobs._still_mine(_ctx(a, run)) is False and calls["n"] == 3
    with pytest.raises(JobError, match="no longer belongs|reaped or taken over"):
        jobs._fence(_ctx(a, run), "step", None)


def test_a_fence_check_that_recovers_is_believed(nodes, monkeypatch):
    a, _ = nodes
    run = a.create_run(kind="build", source_id=None)
    monkeypatch.setattr(jobs, "FENCE_RETRY_S", (0.0, 0.0))
    real, calls = a.run_still_mine, {"n": 0}

    def flaky(run_id):
        calls["n"] += 1
        if calls["n"] < 3:
            raise psycopg.OperationalError("blip")
        return real(run_id)

    monkeypatch.setattr(a, "run_still_mine", flaky)
    assert jobs._still_mine(_ctx(a, run)) is True


def test_sqlite_fence_is_unchanged(tmp_path):
    store = Store(tmp_path / "s.db")
    run = store.create_run(kind="build", source_id=None)
    assert jobs._still_mine(_ctx(store, run)) is True


def test_a_zombies_failure_write_after_a_takeover_changes_nothing(nodes):
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    assert b.update_run(run.id, status="running") is True  # B resumed it: B owns it now
    assert a.update_run(run.id, status="failed", error="zombie") is False
    row = a.get_run(run.id)
    assert row.status == "running" and row.error is None
    assert b.update_run(run.id, status="succeeded") is True  # the owner's end applies


def test_a_reaped_run_is_not_overwritten_as_succeeded(nodes):
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    _backdate(a, run.id, 1000)
    assert b.reap_if_stale(run.id, "stale") is True
    assert a.update_run(run.id, status="succeeded") is False
    assert a.get_run(run.id).status == "failed"


def test_a_requeued_run_keeps_its_id_and_the_old_owner_is_fenced(nodes):
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    a.update_run(run.id, status="failed", error="boom")
    queued = b.enqueue_run(kind="build", project_id=a.default_project_id, params={}, resume=True)
    assert queued.id == run.id
    claimed = b.claim_queued_run()
    assert claimed.id == run.id
    assert a.update_run(run.id, status="succeeded") is False  # A is no longer the owner
    assert a.get_run(run.id).status == "running"


def test_a_reaped_step_is_not_overwritten_as_succeeded(nodes):
    a, b = nodes
    run = a.create_run(kind="build", source_id=None)
    a.start_step(run.id, "load")
    _backdate(a, run.id, 1000)
    reason = jobs.stale_reason(b, a.get_run(run.id))
    assert reason is not None and jobs.reap_run(b, a.get_run(run.id), reason)
    assert [s.status for s in a.get_steps(run.id)] == ["failed"]  # the reaper's own write applied
    assert a.finish_step(run.id, "load", status="succeeded") is False
    assert [s.status for s in a.get_steps(run.id)] == ["failed"]


def test_the_owner_finishes_its_steps(nodes):
    a, _ = nodes
    run = a.create_run(kind="build", source_id=None)
    a.start_step(run.id, "load")
    assert a.finish_step(run.id, "load", status="succeeded") is True
    assert [s.status for s in a.get_steps(run.id)] == ["succeeded"]
