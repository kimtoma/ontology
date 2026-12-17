# SPDX-License-Identifier: MIT
"""``RunManager.busy`` / ``claim_idle`` answer the same in shared mode (what ANOTHER node
holds, read from the store's lease rows) as inline (what this service holds in memory)."""

from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

import pytest
from conftest import PG_PORT, PG_UP
from shared_nodes import drop, make_node, new_schema

from ontology.config import Settings
from ontology.engine import jobs, runner
from ontology.engine.build import WORKSPACE_LEASE
from ontology.store.db import Store
from ontology.web.runs import WORKSPACE, RunManager, RunStartError

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")


class Hold:
    """Jobs of the three kinds that hold the leases the real ones hold (the engine gate and
    the project's workspace) until ``gate`` is set."""

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.started = threading.Event()

    def job(self, kind: str):
        def run(store, settings, **kw):
            with jobs.hold_engine(store, kind), jobs.hold_sources(store, [WORKSPACE_LEASE], kind):
                run_row = store.create_run(kind=kind, source_id=None, params={"pid": os.getpid()})
                ctx = SimpleNamespace(settings=settings, store=store, run=run_row)

                def step(_ctx):
                    self.started.set()
                    self.gate.wait(30)
                    return {}

                return jobs._execute(ctx, ["one"], skip={}, already=set(), steps={"one": step})

        return run

    def table(self):
        return {k: self.job(k) for k in ("build", "export", "apply")}


def _answers(observer: RunManager, mine: str, other: str) -> dict[str, bool]:
    def raises() -> bool:
        try:
            observer.claim_idle("*workspace*", "restart")
        except RunStartError:
            return True
        observer.release_idle("*workspace*")
        return False

    return {
        "busy(None)": observer.busy() is not None,
        "busy(same)": observer.busy(project=mine) is not None,
        "busy(other)": observer.busy(project=other) is not None,
        "claim_idle refused": raises(),
    }


@pytest.mark.parametrize("kind", ["build", "export", "apply"])
@pytest.mark.parametrize("building", ["default", "beta"])
def test_busy_answers_match_between_inline_and_shared(kind, building, tmp_path, monkeypatch):
    # inline / SQLite: one manager, the run is in its own memory
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / "inline"))
    s = Settings.from_env()
    store = Store.for_settings(s)
    beta = store.create_project("beta")
    hold = Hold()
    inline = RunManager(s, jobs=hold.table)
    ids = {"default": store.default_project_id, "beta": beta.id}
    mine = ids[building]
    other = ids["beta" if building == "default" else "default"]
    request = runner.request_of(kind)
    inline.start(
        kind, WORKSPACE, runner.call_for(kind, request, s, mine), project=mine, request=request
    )
    assert hold.started.wait(10)
    expected = _answers(inline, mine, other)
    hold.gate.set()
    for t in list(inline._threads.values()):
        t.join(15)
    assert expected == {
        "busy(None)": True,
        "busy(same)": True,
        "busy(other)": False,
        "claim_idle refused": True,
    }

    # shared / Postgres: node A runs it, node B (another process) observes
    schema = new_schema()
    hold2 = Hold()
    try:
        a = make_node(monkeypatch, tmp_path, schema, "node-a", jobs=hold2.table)
        b = make_node(monkeypatch, tmp_path, schema, "node-b")
        sa = a.app.state.api
        beta2 = sa.store.create_project("beta")
        ids2 = {"default": sa.store.default_project_id, "beta": beta2.id}
        mine2, other2 = ids2[building], ids2["beta" if building == "default" else "default"]
        req = runner.request_of(kind)
        sa.runs.start(
            kind,
            WORKSPACE,
            runner.call_for(kind, req, a.settings, mine2),
            project=mine2,
            request=req,
        )
        assert hold2.started.wait(10)
        got = _answers(b.app.state.api.runs, mine2, other2)
        hold2.gate.set()
        for t in list(sa.runs._threads.values()):
            t.join(15)
        assert got == expected
        # once the run is over nothing is busy
        time.sleep(0.1)
        assert b.app.state.api.runs.busy() is None
    finally:
        hold2.gate.set()
        drop(schema)


# --- F4: enqueue vs claim, claim vs build ---------------------------------------------------


@pytest.fixture
def queue_nodes(tmp_path, monkeypatch):
    schema = new_schema()
    a = make_node(monkeypatch, tmp_path, schema, "node-a", run_mode="queue")
    b = make_node(monkeypatch, tmp_path, schema, "node-b", run_mode="queue")
    try:
        yield a, b
    finally:
        drop(schema)


def _race(first, second, rounds=12):
    """Run two callables at the same instant, *rounds* times; yield (ok1, ok2) per round."""
    out = []
    for _ in range(rounds):
        barrier = threading.Barrier(2)
        res = {}

        def go(name, fn):
            barrier.wait()
            try:
                fn()
                res[name] = True
            except RunStartError:
                res[name] = False

        ts = [
            threading.Thread(target=go, args=("1", first)),
            threading.Thread(target=go, args=("2", second)),
        ]
        for t in ts:
            t.start()
        for t in ts:
            t.join(20)
        out.append((res["1"], res["2"]))
        yield out[-1]


@pytest.mark.parametrize("source", [WORKSPACE, "shop"])
def test_exactly_one_of_a_claim_and_an_enqueue_wins(queue_nodes, source):
    a, b = queue_nodes
    ra, rb = a.app.state.api.runs, b.app.state.api.runs
    pid = a.app.state.api.store.default_project_id
    request = runner.request_of("build")
    for claimed, queued in _race(
        lambda: ra.claim(source, "rename", project=pid),
        lambda: rb.enqueue("build", WORKSPACE, request, project=pid),
    ):
        assert claimed != queued  # exactly one side wins
        if claimed:
            ra.release(source, project=pid)
        else:
            for run in ra.claim_store().queued_runs(pid):
                ra.claim_store().cancel_queued_run(run.id)


def test_a_project_wide_claim_and_a_build_exclude_each_other(queue_nodes):
    from ontology.store.db import SourceBusy

    a, _ = queue_nodes
    store = a.app.state.api.store
    pid = store.default_project_id
    token = store.acquire_leases(["*claim:workspace*"], "claim:rename", project_id=pid)
    with pytest.raises(SourceBusy):
        store.acquire_leases([WORKSPACE_LEASE], "build", project_id=pid)
    with pytest.raises(SourceBusy):
        store.acquire_leases(["shop"], "claim:upload", project_id=pid)  # a source claim waits too
    store.release_lease(token)
    build = store.acquire_leases([WORKSPACE_LEASE], "build", project_id=pid)
    with pytest.raises(SourceBusy):
        store.acquire_leases(["*claim:workspace*"], "claim:rename", project_id=pid)
    store.release_lease(build)


def test_rename_is_refused_while_a_build_runs_on_another_node(queue_nodes):
    a, b = queue_nodes
    ra, rb = a.app.state.api.runs, b.app.state.api.runs
    store = a.app.state.api.store
    pid = store.default_project_id
    store.create_run(kind="build", source_id=None)  # a running build row of the project
    with pytest.raises(RunStartError):
        rb.claim(WORKSPACE, "rename", project=pid)
    _ = ra
