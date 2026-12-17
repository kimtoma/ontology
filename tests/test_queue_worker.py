# SPDX-License-Identifier: MIT
"""Queue mode: ``POST /runs`` queues, ``onto worker`` claims and runs through the shared
runner. Fake jobs (no engine, no model) on a real Postgres schema; the API nodes are
``create_app`` apps in ``ONTOLOGY_RUN_MODE=queue``, the worker is called in-process and, for
the kill/pause/stop scenarios, as a real subprocess (``python -m ontology worker``)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time

import pytest
from conftest import PG_PORT, PG_UP
from shared_nodes import SlowJobs, add_files_source, drop, make_node, new_schema

from ontology.config import Settings
from ontology.engine import jobs as engine_jobs
from ontology.engine import runner
from ontology.engine import worker as worker_mod
from ontology.store import db as store_db
from ontology.store.db import Store
from ontology.web import api as web_api

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")

WORKER_OWNER = "worker-1:4242:" + "c" * 32


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    monkeypatch.setattr(web_api, "SSE_POLL_S", 0.01)
    schema = new_schema()
    a = make_node(monkeypatch, tmp_path, schema, "api-a", run_mode="queue")
    b = make_node(monkeypatch, tmp_path, schema, "api-b", run_mode="queue")
    add_files_source(a.client, tmp_path)
    try:
        yield a, b, schema
    finally:
        drop(schema)


def _store(node, monkeypatch, owner: str = WORKER_OWNER) -> Store:
    """A Store handle of a worker node: its own owner id, the cluster's schema."""
    monkeypatch.setattr(store_db, "PROCESS_OWNER", owner)
    return Store.for_settings(node.settings)


def _work(node, monkeypatch, fake: SlowJobs, **kw) -> int:
    monkeypatch.setattr(store_db, "PROCESS_OWNER", WORKER_OWNER)
    return worker_mod.work(node.settings, once=True, jobs=fake.table, **kw)


def _status(node, run_id: str) -> str:
    return node.client.get(f"/api/runs/{run_id}").json()["status"]


def _queue(node, **body) -> str:
    res = node.client.post("/api/runs", json={"kind": "build", **body})
    assert res.status_code == 202, res.text
    return res.json()["run_id"]


def _wait(predicate, seconds: float = 30.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("timed out")


def _events(node, run_id: str, *, stop_on: str) -> list[dict]:
    import asyncio

    from ontology.web.api import _events as events

    class _Request:
        headers: dict = {}  # noqa: RUF012

        async def is_disconnected(self) -> bool:
            return False

    api = node.app.state.api

    async def go() -> list[dict]:
        seen: list[dict] = []
        gen = events(api, run_id, _Request(), api._view(None))
        try:
            async with asyncio.timeout(20):
                async for event in gen:
                    seen.append(event)
                    if event["event"] == stop_on:
                        break
        finally:
            await gen.aclose()
        return seen

    return asyncio.run(go())


def _backdate(store: Store, run_id: str, seconds: float = 3600.0) -> None:
    """Age the run's heartbeat and every lease by *seconds* of DATABASE time (the owner
    is "gone for longer than the TTL")."""
    with store._conn() as conn:
        conn.execute(
            "UPDATE runs SET heartbeat_at = to_char((clock_timestamp() - make_interval("
            "secs => ?)) AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"+00:00\"') "
            "WHERE id = ?",
            (seconds, run_id),
        )
        conn.execute(
            "UPDATE source_leases SET expires_at = extract(epoch FROM clock_timestamp()) - 1"
        )


# --- the queue ---------------------------------------------------------------------------


def test_post_queues_the_run_and_the_worker_runs_it_with_its_hooks(cluster, monkeypatch):
    a, b, _schema = cluster
    fake = SlowJobs()
    fake.gate.set()
    hooks: list[tuple[str, str]] = []
    import ontology.web.eval_api as eval_api

    monkeypatch.setattr(
        eval_api, "auto_evaluate", lambda _api, ctx, run_id: hooks.append((ctx.actor, run_id))
    )
    res = a.client.post("/api/runs", json={"kind": "build"})
    assert res.status_code == 202 and res.json()["status"] == "queued"
    run_id = res.json()["run_id"]
    shown = a.client.get(f"/api/runs/{run_id}").json()
    assert shown["status"] == "queued" and shown["managed"] is False
    assert "request" not in shown["params"]  # who asked is not an API field
    assert fake.ran == []  # the API node ran nothing

    assert _work(a, monkeypatch, fake) == 1
    final = b.client.get(f"/api/runs/{run_id}").json()  # a second app instance sees it
    assert final["status"] == "succeeded", final
    assert fake.ran == ["one", "two", "three"]
    events = _events(b, run_id, stop_on="end")
    assert events[-1]["event"] == "end" and json.loads(events[-1]["data"])["status"] == "succeeded"
    logs = [e["data"] for e in events if e["event"] == "log"]
    assert any("one" in line for line in logs), logs  # the worker's log lines, from the store
    assert hooks == [("local", run_id)]  # the after-run hook ran in the worker, as the requester
    audit = a.client.get("/api/audit?action=run.start").json()
    assert [r["target"] for r in audit["entries"]] == [run_id]


def test_the_worker_does_not_claim_while_the_engine_gate_is_held(cluster, monkeypatch):
    a, _b, _schema = cluster
    fake = SlowJobs()
    fake.gate.set()
    run_id = _queue(a)
    holder = _store(a, monkeypatch, "other-node:1:" + "d" * 32)
    token = holder.acquire_leases(
        [engine_jobs.ENGINE_LEASE], "build of project 'x'", project_id=holder.default_project_id
    )
    try:
        assert _work(a, monkeypatch, fake) == 0
        assert _status(a, run_id) == "queued" and fake.ran == []
    finally:
        holder.release_lease(token)
    assert _work(a, monkeypatch, fake) == 1
    assert _status(a, run_id) == "succeeded"


def test_two_workers_racing_claim_exactly_one(cluster, monkeypatch):
    a, _b, _schema = cluster
    run_id = _queue(a)
    stores = [_store(a, monkeypatch, f"w{i}:{i}:" + "e" * 32) for i in (1, 2)]
    got: list[object] = []
    barrier = threading.Barrier(2)

    def claim(store: Store) -> None:
        barrier.wait()
        got.append(store.claim_queued_run())

    threads = [threading.Thread(target=claim, args=(s,)) for s in stores]
    [t.start() for t in threads]
    [t.join() for t in threads]
    won = [r for r in got if r is not None]
    assert len(won) == 1 and won[0].id == run_id and won[0].status == "running"
    assert stores[0].claim_queued_run() is None and stores[1].claim_queued_run() is None


def test_a_second_queued_run_of_a_project_is_a_409_and_a_queued_run_can_be_cancelled(
    cluster, monkeypatch
):
    a, b, _schema = cluster
    fake = SlowJobs()
    fake.gate.set()
    run_id = _queue(a)
    again = b.client.post("/api/runs", json={"kind": "build"})
    assert again.status_code == 409 and again.json()["error"] == "run_active", again.text
    export = a.client.post("/api/runs", json={"kind": "export"})
    assert export.status_code in (404, 409), export.text  # one waits per project, whatever kind

    cancelled = b.client.post(f"/api/runs/{run_id}/cancel")
    assert cancelled.status_code == 202, cancelled.text
    assert _status(a, run_id) == "cancelled"
    assert a.client.get(f"/api/runs/{run_id}").json()["error"] == "cancelled while queued"
    assert _work(a, monkeypatch, fake) == 0 and fake.ran == []  # it never ran
    assert b.client.post(f"/api/runs/{run_id}/cancel").status_code == 409
    again = a.client.post("/api/runs", json={"kind": "build"})  # the slot is free again
    assert again.status_code == 202


def test_a_running_run_is_cancelled_at_its_next_step_and_the_next_one_can_wait(
    cluster, monkeypatch
):
    a, b, _schema = cluster
    fake = SlowJobs()
    run_id = _queue(a)
    ran = threading.Thread(target=_work, args=(a, monkeypatch, fake), daemon=True)
    ran.start()
    assert fake.started.wait(15)
    assert _status(b, run_id) == "running"
    waiting = _queue(b)  # a running run does not stop one more from waiting
    assert _status(b, waiting) == "queued"
    res = b.client.post(f"/api/runs/{run_id}/cancel")
    assert res.status_code == 202 and res.json()["cancel_requested"] is True
    fake.gate.set()
    ran.join(30)
    final = a.client.get(f"/api/runs/{run_id}").json()
    assert final["status"] == "cancelled" and "cancelled before step" in final["error"]
    assert fake.ran == ["one"]  # the flag was seen at the next step
    assert _status(a, waiting) == "queued"


def test_queued_runs_count_as_active_for_every_guard(cluster):
    a, b, _schema = cluster
    run_id = _queue(a)
    api = b.app.state.api
    assert api.runs.busy(project=api.store.default_project_id) is not None
    assert api.runs.active_source("shop") is not None
    assert [r.id for r in api.store.active_runs()] == [run_id]
    gone = b.client.delete("/api/sources/shop?force=true")
    assert gone.status_code == 409 and gone.json()["error"] == "run_active"
    upload = b.client.post(
        "/api/sources",
        data={"name": "fresh", "kind": "files"},
        files=[("files", ("b.csv", b"x\n1\n", "text/csv"))],
    )
    assert upload.status_code == 409, upload.text
    from ontology.web.runs import RunStartError

    with pytest.raises(RunStartError) as busy:
        api.runs.claim("*workspace*", "rename")
    assert busy.value.status == 409
    assert b.client.get("/api/projects").json()["projects"][0]["active"] is True
    assert b.client.post(f"/api/runs/{run_id}/cancel").status_code == 202
    assert b.client.delete("/api/sources/shop?force=true").status_code == 200  # free again


def test_a_claim_of_a_node_refuses_a_run_to_be_queued(cluster):
    a, b, _schema = cluster
    a.app.state.api.runs.claim("*workspace*", "rename")
    try:
        res = b.client.post("/api/runs", json={"kind": "build"})
        assert res.status_code == 409, res.text
    finally:
        a.app.state.api.runs.release("*workspace*")
    assert b.client.post("/api/runs", json={"kind": "build"}).status_code == 202


def test_worker_refuses_to_start_without_postgres_and_queue_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ONTOLOGY_STORE", "sqlite")
    monkeypatch.setenv("ONTOLOGY_RUN_MODE", "inline")
    settings = Settings.from_env()
    with pytest.raises(worker_mod.WorkerError, match="ONTOLOGY_STORE=postgres"):
        worker_mod.work(settings, once=True)
    monkeypatch.setenv("ONTOLOGY_RUN_MODE", "queue")
    with pytest.raises(ValueError, match="ONTOLOGY_RUN_MODE=queue needs ONTOLOGY_STORE=postgres"):
        Settings.from_env()
    out = _cli(
        ["worker", "--once"], env={"ONTOLOGY_STORE": "sqlite", "ONTOLOGY_RUN_MODE": "inline"}
    )
    assert out.returncode == 2 and "ONTOLOGY_STORE=postgres" in out.stderr


def test_the_worker_beat_feeds_the_doctor_check(cluster, monkeypatch):
    a, _b, _schema = cluster
    from ontology import doctor

    check = doctor.check_worker(a.settings)
    assert check.status == "WARN" and "runs will stay queued" in check.detail
    _queue(a)
    assert "1 queued" in doctor.check_worker(a.settings).detail
    fake = SlowJobs()
    fake.gate.set()
    _work(a, monkeypatch, fake)  # a worker beats when it starts
    assert doctor.check_worker(a.settings).status == "OK"


# --- real processes --------------------------------------------------------------------------

FAKE_BUILD = textwrap.dedent(
    """
    import os, sys, time
    from pathlib import Path
    from types import SimpleNamespace

    from ontology.engine import build, jobs
    from ontology.engine.build import WORKSPACE_LEASE

    MARK = Path(os.environ["FAKE_MARK"])
    STEP_S = float(os.environ.get("FAKE_STEP_S", "0"))
    STEPS = os.environ.get("FAKE_STEPS", "one,two,three").split(",")


    def fake_build(store, settings, **kw):
        names = [WORKSPACE_LEASE, *(s.name for s in store.list_sources())]
        with jobs.hold_engine(store, "build"), jobs.hold_sources(store, names, "build"):
            run = store.create_run(kind="build", source_id=None, params={"pid": os.getpid()})
            ctx = SimpleNamespace(settings=settings, store=store, run=run)

            def step(name):
                def fn(_ctx):
                    with MARK.open("a") as f:
                        f.write(name + "\\n")
                    time.sleep(STEP_S)
                    if name == "snapshot":
                        from ontology.ontology import model as merged

                        store.save_snapshot(run.id, merged.build("x"))
                    return {}

                return fn

            return jobs._execute(
                ctx, STEPS, skip={}, already=set(), steps={n: step(n) for n in STEPS}
            )


    build.run_build = fake_build
    from ontology.cli import app

    app(sys.argv[1:], standalone_mode=False)
    """
)


def _cli(args: list[str], *, env: dict[str, str] | None = None):
    """``onto <args>`` as a real process."""
    return subprocess.run(
        [sys.executable, "-m", "ontology", *args],
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, **(env or {})},
    )


def _spawn(args: list[str], mark, **env: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-c", FAKE_BUILD, *args],
        env={**os.environ, "FAKE_MARK": str(mark), **env},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_a_real_worker_process_runs_a_queued_run(cluster, tmp_path):
    a, b, _schema = cluster
    run_id = _queue(a)
    mark = tmp_path / "mark"
    proc = _spawn(["worker", "--once"], mark)
    out, err = proc.communicate(timeout=120)
    assert proc.returncode == 0, err
    assert "claimed build run" in out
    assert _status(b, run_id) == "succeeded"
    assert mark.read_text().split() == ["one", "two", "three"]


def test_two_worker_processes_racing_run_the_run_once(cluster, tmp_path):
    a, _b, _schema = cluster
    run_id = _queue(a)
    mark = tmp_path / "mark"
    procs = [_spawn(["worker", "--once"], mark, FAKE_STEP_S="0.5") for _ in range(2)]
    outs = [p.communicate(timeout=120) for p in procs]
    assert [p.returncode for p in procs] == [0, 0], outs
    assert sum("claimed build run" in out for out, _ in outs) == 1, outs
    assert _status(a, run_id) == "succeeded"
    assert mark.read_text().split() == ["one", "two", "three"]  # the steps ran once


def test_a_killed_worker_is_reaped_after_the_ttl_and_a_resume_completes(
    cluster, tmp_path, monkeypatch
):
    a, b, _schema = cluster
    run_id = _queue(a)
    mark = tmp_path / "mark"
    proc = _spawn(["worker"], mark, FAKE_STEP_S="60")  # the loop, not --once
    try:
        _wait(lambda: mark.exists() and _status(a, run_id) == "running")
        proc.kill()  # SIGKILL in the middle of a step
        proc.wait(30)
    finally:
        if proc.poll() is None:
            proc.kill()
    other = _store(b, monkeypatch, "node-b:77:" + "f" * 32)
    assert other.get_run(run_id).status == "running"  # nothing noticed yet
    assert engine_jobs.reap_stale_runs(other, None)  # inside the TTL: still alive
    _backdate(other, run_id)  # the TTL passes
    assert engine_jobs.reap_stale_runs(other, None) == []
    run = other.get_run(run_id)
    assert run.status == "failed" and "stopped heartbeating" in run.error
    assert run.error.startswith("interrupted:")

    # nothing restarts it; the user resumes: the same row is queued again and completes
    res = a.client.post("/api/runs", json={"kind": "build", "resume": True})
    assert res.status_code == 202 and res.json()["run_id"] == run_id, res.text
    assert _status(a, run_id) == "queued"
    fake = SlowJobs()
    fake.gate.set()
    assert _work(b, monkeypatch, fake) == 1  # the killed worker's gate lease was taken over
    assert _status(a, run_id) == "succeeded"


def test_a_paused_worker_is_fenced_and_writes_nothing_when_it_wakes(cluster, tmp_path, monkeypatch):
    a, b, _schema = cluster
    run_id = _queue(a)
    mark = tmp_path / "mark"
    proc = _spawn(["worker", "--once"], mark, FAKE_STEP_S="4", FAKE_STEPS="one,snapshot")
    try:
        _wait(lambda: mark.exists() and _status(a, run_id) == "running")
        os.kill(proc.pid, signal.SIGSTOP)  # frozen mid-step: no heartbeat, no writes
        other = _store(b, monkeypatch, "node-b:78:" + "a" * 32)
        _backdate(other, run_id)
        assert engine_jobs.reap_stale_runs(other, None) == []  # the TTL passed: reaped
        reaped = other.get_run(run_id)
        assert reaped.status == "failed"
        os.kill(proc.pid, signal.SIGCONT)
        out, err = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, err
    after = other.get_run(run_id)
    assert (after.status, after.error, after.finished_at) == (
        reaped.status,
        reaped.error,
        reaped.finished_at,
    )  # the reaped row was not touched
    assert mark.read_text().split() == ["one"]  # the next step never started
    assert other.latest_snapshot(with_model=False) is None  # no snapshot


def test_sigterm_stops_the_run_at_its_next_step_resumable_and_exits_zero(cluster, tmp_path):
    a, _b, _schema = cluster
    run_id = _queue(a)
    mark = tmp_path / "mark"
    proc = _spawn(["worker"], mark, FAKE_STEP_S="3")
    try:
        _wait(lambda: mark.exists() and _status(a, run_id) == "running")
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, err
    run = a.client.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "failed" and run["error"].startswith("worker_stopped"), run
    assert mark.read_text().split() == ["one"]  # the current step finished, the next did not start
    res = a.client.post("/api/runs", json={"kind": "build", "resume": True})  # resumable
    assert res.status_code == 202 and res.json()["run_id"] == run_id


def test_onto_build_queues_and_follows_the_run_unless_local(cluster, tmp_path):
    a, _b, _schema = cluster
    mark = tmp_path / "mark"
    worker = _spawn(["worker"], mark)  # a loop worker
    try:
        out = _cli(["build"], env={"FAKE_MARK": str(mark)})
        assert out.returncode == 0, out.stderr
        assert "queued for a worker" in out.stdout and "status: succeeded" in out.stdout
        assert "succeeded in" in out.stdout
    finally:
        worker.send_signal(signal.SIGTERM)
        worker.communicate(timeout=60)
    assert mark.read_text().split() == ["one", "two", "three"]


def test_the_runner_describes_a_job_as_data():
    request = runner.request_of("build", sources=["a"], resume=True, created_by="me")
    assert request["kind"] == "build" and request["created_by"] == "me"
    assert request["created_by_user_id"] is None
    with pytest.raises(ValueError):
        runner.request_of("nope")


def test_the_real_build_step_loop_is_fenced_once_its_run_was_reaped(cluster, monkeypatch):
    """``build._execute`` (not the generic job loop): after the run was reaped, the next
    step never starts and the final status is not written over the reaper's row."""
    from types import SimpleNamespace

    from ontology.engine import build as bj
    from ontology.engine.jobs import JobError

    a, _b, _schema = cluster
    mine = _store(a, monkeypatch, "node-x:5:" + "1" * 32)
    other = _store(a, monkeypatch, "node-y:6:" + "2" * 32)
    view = mine.project()
    run = mine.create_run(kind="build", source_id=None)
    ran: list[str] = []

    def first():
        ran.append("first")
        _backdate(other, run.id)  # this node's heartbeat is "gone for longer than the TTL"
        assert other.reap_if_stale(run.id, "interrupted: test")  # another node reaps it
        return {}

    def second():
        ran.append("second")
        return {}

    plan = [bj._Step("s1", bj.GLOBAL, first), bj._Step("s2", bj.GLOBAL, second)]
    ctx = SimpleNamespace(store=view, run=run, sources=[])
    with pytest.raises(JobError, match="reaped or taken over"):
        bj._execute(
            ctx, plan, already=set(), skip={}, log=lambda _m: None, log_path=a.settings.home / "x"
        )
    assert ran == ["first"]  # the second step never started
    row = other.get_run(run.id)
    assert (row.status, row.error) == ("failed", "interrupted: test")  # the reaper's row, as it was
    with pytest.raises(JobError, match="reaped or taken over"):  # and the final status either
        bj._finish(ctx, bj.BuildResult(run_id=run.id, status="running"))
    assert other.get_run(run.id).error == "interrupted: test"


def test_a_worker_closes_the_running_rows_it_left_behind(cluster, monkeypatch):
    """The stale sweep never judges its own owner, so an orphan of this very worker would
    hold the engine gate for ever: the worker closes it at the loop start."""
    a, _, _ = cluster
    store = _store(a, monkeypatch)
    orphan = store.create_run(kind="build", source_id=None)  # running, owned by the worker
    store.start_step(orphan.id, "load")
    other = Store.for_settings(a.settings)
    other.owner_id = "someone-else:1:" + "d" * 32
    theirs = other.create_run(kind="export", source_id=None)  # another owner's: untouched
    fake = SlowJobs()
    fake.gate.set()
    assert _work(a, monkeypatch, fake) == 0  # nothing queued
    row = store.get_run(orphan.id)
    assert row.status == "failed" and row.error == "worker_orphan"
    assert [s.status for s in store.get_steps(orphan.id)] == ["failed"]
    assert store.get_run(theirs.id).status == "running"


def test_close_orphans_spares_the_current_run(cluster, monkeypatch):
    a, _, _ = cluster
    store = _store(a, monkeypatch)
    current = store.create_run(kind="build", source_id=None)
    stray = store.create_run(kind="apply", source_id=None)
    assert store.close_own_orphans("worker_orphan", keep=current.id) == [stray.id]
    assert store.get_run(current.id).status == "running"


def test_close_orphans_writes_a_timestamp_and_the_given_error_on_the_steps(cluster, monkeypatch):
    a, _, _ = cluster
    store = _store(a, monkeypatch)
    stray = store.create_run(kind="apply", source_id=None)
    store.start_step(stray.id, "load")
    assert store.close_own_orphans("shutdown: test") == [stray.id]
    with store._conn() as conn:
        row = conn.execute(
            "SELECT finished_at, detail_json FROM steps WHERE run_id = ?", (stray.id,)
        ).fetchone()
    assert row["finished_at"].startswith("20") and "T" in row["finished_at"]
    assert json.loads(row["detail_json"]) == {"error": "shutdown: test"}


def _eval_store(store):
    return store.project(store.default_project_id).evaluation()


def test_a_zombie_cannot_end_an_evaluation_run_it_lost(cluster, monkeypatch):
    a, _, _ = cluster
    mine = _store(a, monkeypatch)
    ev = _eval_store(mine)
    run = ev.start_run(1, 3, "t")
    with mine._conn() as conn:  # another process took the run over
        conn.execute(
            "UPDATE eval_runs SET owner = 'other:2:" + "e" * 32 + "' WHERE id = ?", (run["id"],)
        )
    assert ev.finish_run(run["id"], "succeeded", metrics={}) is False
    assert ev.get_run(run["id"])["status"] == "running"


def test_leaving_cancels_an_unfinished_evaluation_with_a_reason(cluster, monkeypatch):
    from ontology.web import eval_api

    a, _, _ = cluster
    store = _store(a, monkeypatch)
    ev = _eval_store(store)
    run = ev.start_run(1, 3, "t")
    api = type("A", (), {})()
    jobs = eval_api.jobs_of(api)
    cancel = threading.Event()

    def body():  # what execute() does on a cancel
        cancel.wait(30)
        ev.finish_run(run["id"], "cancelled", metrics={})
        jobs.live.pop(run["id"], None)

    thread = threading.Thread(target=body, daemon=True)
    jobs.live[run["id"]] = (cancel, thread)
    thread.start()
    stop = threading.Event()
    stop.set()  # SIGTERM
    assert eval_api.drain(api, store, stop, timeout=30) == [run["id"]]
    row = ev.get_run(run["id"])
    assert row["status"] == "cancelled" and row["error"].startswith("worker_stopped")


def test_a_stuck_evaluation_is_cancelled_at_the_timeout(cluster, monkeypatch):
    from ontology.web import eval_api

    a, _, _ = cluster
    store = _store(a, monkeypatch)
    ev = _eval_store(store)
    run = ev.start_run(1, 3, "t")
    api = type("A", (), {})()
    jobs = eval_api.jobs_of(api)
    cancel = threading.Event()
    jobs.live[run["id"]] = (cancel, None)  # a thread that never ends
    monkeypatch.setattr(eval_api, "wait_runs", lambda api, timeout=0: True)
    assert eval_api.drain(api, store, None, timeout=0.1) == [run["id"]]
    row = ev.get_run(run["id"])
    assert row["status"] == "cancelled" and row["error"].startswith("evaluation_timeout")
