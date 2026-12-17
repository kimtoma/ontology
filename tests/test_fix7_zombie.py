# SPDX-License-Identifier: MIT
"""Fix wave 2 (G3, G4): a run that was reaped or taken over writes nothing more."""

from __future__ import annotations

import threading

import pytest
from conftest import PG_PORT, PG_UP
from shared_nodes import drop, make_node, new_schema

from ontology.engine import jobs as engine_jobs
from ontology.engine import runner
from ontology.store.db import Store

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")


@pytest.fixture
def node(tmp_path, monkeypatch):
    schema = new_schema()
    n = make_node(monkeypatch, tmp_path, schema, "node-a")
    try:
        yield n
    finally:
        drop(schema)


def _store(node, owner: str) -> Store:
    store = Store.for_settings(node.settings)
    store.owner_id = owner
    return store


def _take_over(store: Store, run_id: str, owner: str) -> None:
    with store._conn() as conn:
        conn.execute("UPDATE runs SET owner = ? WHERE id = ?", (owner, run_id))


def test_a_zombie_cannot_reset_steps_or_set_params(node):
    mine = _store(node, "a:1:" + "a" * 32)
    other = _store(node, "b:2:" + "b" * 32)
    run = mine.create_run(kind="build", source_id=None, params={"k": 1})
    mine.start_step(run.id, "load")
    mine.finish_step(run.id, "load", status="succeeded")
    _take_over(mine, run.id, other.owner_id)  # another worker resumed the run
    mine.reset_steps(run.id, ["load"])
    assert mine.set_run_params(run.id, {"k": 2}) is False
    assert [s.status for s in mine.get_steps(run.id)] == ["succeeded"]
    assert mine.get_run(run.id).params == {"k": 1}
    # the owner still can
    assert other.set_run_params(run.id, {"k": 3}) is True
    other.reset_steps(run.id, ["load"])
    assert [s.status for s in other.get_steps(run.id)] == ["pending"]


def test_a_zombie_cannot_finish_or_skip_a_step_or_end_the_run(node):
    mine = _store(node, "a:1:" + "a" * 32)
    run = mine.create_run(kind="build", source_id=None)
    mine.start_step(run.id, "load")
    assert mine.reap_if_stale(run.id, "gone", ttl=-1.0)  # reaped (any age is stale)
    assert mine.finish_step(run.id, "load", status="skipped") is False
    assert mine.finish_step(run.id, "other", status="skipped") is False
    assert mine.update_run(run.id, status="cancelled", error="cancelled before step x") is False
    row = mine.get_run(run.id)
    assert row.status == "failed" and row.error == "gone"
    assert "other" not in [s.name for s in mine.get_steps(run.id)]


def _job_run(node, owner: str, jobs=None) -> runner.JobRun:
    return runner.JobRun(
        node.settings,
        "build",
        "*workspace*",
        thread_name="ontology-run-fix7",
        project=_store(node, owner).default_project_id,
        owner_id=owner,
        jobs=jobs or (lambda: {"build": object()}),
    )


def _run_thread(job: runner.JobRun, call, after):
    t = threading.Thread(target=lambda: job.run(call, after), name="ontology-run-fix7")
    t.start()
    t.join(30)
    assert not t.is_alive()


def test_a_fenced_run_runs_no_after_hook_and_drops_its_unflushed_logs(node):
    import logging

    owner = "a:1:" + "a" * 32
    reaper = _store(node, "z:9:" + "z" * 32)
    job = _job_run(node, owner)
    seen: list[str] = []

    def call(_fn, store):
        run = store.create_run(kind="build", source_id=None)
        logging.getLogger("ontology.test").info("line before the reap")
        # the reaper ends the run (a stale owner), then the zombie tries to end it
        assert reaper.reap_if_stale(run.id, "interrupted: stale", ttl=-1.0)
        logging.getLogger("ontology.test").info("line after the reap")
        store.update_run(run.id, status="succeeded")

    _run_thread(job, call, seen.append)
    assert seen == []  # no audit, no automatic evaluation
    run_id = job.run_id
    assert reaper.get_run(run_id).status == "failed"
    lines = [line for _, line in reaper.read_run_logs(run_id)]
    assert not any("after the reap" in line for line in lines)
    assert not any("\x01log-closed" in line for line in lines)


def test_a_run_that_ended_by_itself_still_runs_the_after_hook(node):
    owner = "a:1:" + "a" * 32
    job = _job_run(node, owner)
    seen: list[str] = []

    def call(_fn, store):
        run = store.create_run(kind="build", source_id=None)
        store.update_run(run.id, status="succeeded")

    _run_thread(job, call, seen.append)
    assert seen == [job.run_id]


def test_a_cancelled_zombie_does_not_write_its_cancel(node):
    owner = "a:1:" + "a" * 32
    reaper = _store(node, "z:9:" + "z" * 32)
    job = _job_run(node, owner)
    seen: list[str] = []

    def call(_fn, store):
        run = store.create_run(kind="build", source_id=None)
        assert reaper.reap_if_stale(run.id, "interrupted: stale", ttl=-1.0)
        raise runner.RunCancelled("load")

    _run_thread(job, call, seen.append)
    row = reaper.get_run(job.run_id)
    assert row.status == "failed" and row.error == "interrupted: stale"
    assert seen == []


def test_a_zombie_resume_does_not_reset_the_steps_of_the_new_owner(node):
    owner = "a:1:" + "a" * 32
    other = _store(node, "b:2:" + "b" * 32)
    mine = _store(node, owner)
    run = mine.create_run(kind="build", source_id=None)
    for name in ("one", "two"):
        mine.start_step(run.id, name)
        mine.finish_step(run.id, name, status="succeeded")
    _take_over(mine, run.id, other.owner_id)

    class Ctx:
        settings = node.settings
        store = mine

    Ctx.run = run
    with pytest.raises(engine_jobs.JobError):
        engine_jobs._execute(
            Ctx,
            ["zero", "one", "two"],
            skip={},
            already={"one", "two"},
            steps={"zero": lambda _c: {}, "one": lambda _c: {}, "two": lambda _c: {}},
        )
    assert {s.name: s.status for s in mine.get_steps(run.id)} == {
        "one": "succeeded",
        "two": "succeeded",
    }


def test_reaping_fails_the_running_steps_in_the_same_transaction(node):
    mine = _store(node, "a:1:" + "a" * 32)
    run = mine.create_run(kind="build", source_id=None)
    mine.start_step(run.id, "load")
    reaper = _store(node, "z:9:" + "z" * 32)
    assert reaper.reap_if_stale(run.id, "interrupted: stale", ttl=-1.0)
    assert [(s.name, s.status) for s in reaper.get_steps(run.id)] == [("load", "failed")]
    assert reaper.get_steps(run.id)[0].detail == {"error": "interrupted"}


def test_a_resume_between_the_reap_and_the_step_writes_keeps_its_live_step(node, monkeypatch):
    mine = _store(node, "a:1:" + "a" * 32)
    taker = _store(node, "b:2:" + "b" * 32)
    run = mine.create_run(kind="build", source_id=None)
    mine.start_step(run.id, "load")
    reaper = _store(node, "z:9:" + "z" * 32)
    real = Store.reap_if_stale

    def reap_then_resume(self, run_id, error, **kw):
        done = real(self, run_id, error, ttl=-1.0)
        if done:  # another worker resumes the same run id at once and starts its step
            taker.update_run(run_id, status="running")
            taker.start_step(run_id, "load")
        return done

    monkeypatch.setattr(Store, "reap_if_stale", reap_then_resume)
    assert engine_jobs.reap_run(reaper, run, "stale")
    monkeypatch.undo()
    assert [(s.name, s.status) for s in taker.get_steps(run.id)] == [("load", "running")]
    assert taker.get_run(run.id).status == "running"


def test_a_run_that_is_not_stale_is_not_touched(node):
    mine = _store(node, "a:1:" + "a" * 32)
    run = mine.create_run(kind="build", source_id=None)
    mine.start_step(run.id, "load")
    assert not mine.reap_if_stale(run.id, "interrupted: stale", ttl=3600.0)
    assert [s.status for s in mine.get_steps(run.id)] == ["running"]


def test_an_expired_preheld_engine_gate_taken_over_is_noticed_at_the_next_check(node):
    """SIGSTOP past the TTL: once another owner took the pre-held gate, check_leases (run
    before every step) raises, preheld or not; an expired gate nobody took stays ours."""
    from contextlib import ExitStack

    store = _store(node, "a:1:" + "a" * 32)
    rival = _store(node, "b:2:" + "b" * 32)
    pid = store.default_project_id
    with ExitStack() as stack:
        lease = stack.enter_context(
            store.lease([engine_jobs.ENGINE_LEASE], "worker", project_id=pid)
        )
        token = engine_jobs.preheld_engine.set(lease)
        try:
            with engine_jobs.hold_engine(store, "build"):
                engine_jobs.check_leases()  # fine
                with store._conn() as conn:  # frozen past the TTL: the row expired
                    conn.execute(
                        "UPDATE source_leases SET expires_at = expires_at - 100000 WHERE token = ?",
                        (lease.token,),
                    )
                engine_jobs.check_leases()  # expired but nobody took it: still ours
                taken = rival.acquire_leases([engine_jobs.ENGINE_LEASE], "worker", project_id=pid)
                with pytest.raises(engine_jobs.LeaseLost):
                    engine_jobs.check_leases()
                rival.release_lease(taken)
        finally:
            engine_jobs.preheld_engine.reset(token)


@pytest.mark.parametrize(
    "steps",
    [
        ("collect", "serialize", "upstream", "ossie", "okf", "report"),  # export
        ("decisions", "merge", "snapshot"),  # apply
    ],
)
def test_a_cancel_flag_set_by_another_node_stops_export_and_apply_at_their_next_step(node, steps):
    job = _job_run(node, "a:1:" + "a" * 32)
    other = _store(node, "z:9:" + "z" * 32)
    store = job.store
    project = store.project(store.default_project_id)  # what the jobs write through
    run = project.create_run(kind="export", source_id=None)
    store.run_id = run.id
    project.start_step(run.id, steps[0])  # no flag yet
    assert other.request_run_cancel(run.id)
    with pytest.raises(runner.RunCancelled):
        project.start_step(run.id, steps[1])
    store.stop_run_heartbeat()
    job.handler.close()
    import logging

    logging.getLogger().removeHandler(job.handler)
