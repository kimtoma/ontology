# SPDX-License-Identifier: MIT
"""Fix wave 2 (G2): claims and shared-inline starts are decided by one store method."""

from __future__ import annotations

import threading

import pytest
from conftest import PG_PORT, PG_UP
from shared_nodes import SlowJobs, drop, make_node, new_schema

from ontology.engine.build import WORKSPACE_LEASE
from ontology.web.runs import WORKSPACE, RunManager, RunStartError

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")


@pytest.fixture(params=["inline", "queue"])
def nodes(request, tmp_path, monkeypatch):
    schema = new_schema()
    fake = SlowJobs()
    a = make_node(monkeypatch, tmp_path, schema, "node-a", run_mode=request.param, jobs=fake.table)
    b = make_node(monkeypatch, tmp_path, schema, "node-b", run_mode=request.param, jobs=fake.table)
    try:
        yield a, b, fake
    finally:
        fake.gate.set()
        drop(schema)


def _runs(node) -> RunManager:
    return node.app.state.api.runs


def _pid(node) -> str:
    return node.app.state.api.store.default_project_id


def _race(first, second, rounds=10):
    """Run two callables at the same instant, *rounds* times; yield (ok1, ok2) per round."""
    for _ in range(rounds):
        barrier = threading.Barrier(2)
        res: dict[str, bool] = {}

        def go(name, fn, barrier=barrier, res=res):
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
            t.join(30)
        yield res["1"], res["2"]


def _source_job(source: str, release: threading.Event):
    """A job of one source: holds only that source's lease (a source-level run)."""
    from ontology.engine import jobs

    def call(_job_fn, store):
        with jobs.hold_sources(store, [source], "build"):
            run = store.create_run(kind="build", source_id=None)
            release.wait(30)
            store.update_run(run.id, status="succeeded")

    return call


def test_probe_rename_sequence(nodes):
    """A project-wide claim followed by its own operation's leases (what rename does)."""
    a, _, _ = nodes
    store = a.app.state.api.store
    pid = store.default_project_id
    ra = _runs(a)
    ra.claim(WORKSPACE, "rename", project=pid)
    with store.lease([WORKSPACE_LEASE], "rename"):
        pass
    ra.release(WORKSPACE, project=pid)


def test_a_source_claim_is_refused_while_another_node_holds_a_project_claim(nodes):
    a, b, _ = nodes
    pid = _pid(a)
    _runs(a).claim(WORKSPACE, "rename", project=pid)
    try:
        with pytest.raises(RunStartError) as err:
            _runs(b).claim("shop", "upload", project=pid)
        assert err.value.status == 409
        with pytest.raises(RunStartError):
            _runs(b).claim(WORKSPACE, "delete", project=pid)
        assert _runs(b).active_source("shop", project=pid) is not None  # holder_of sees it
    finally:
        _runs(a).release(WORKSPACE, project=pid)
    _runs(b).claim("shop", "upload", project=pid)
    _runs(b).release("shop", project=pid)


def test_a_project_claim_is_refused_while_another_node_holds_a_source_claim(nodes):
    a, b, _ = nodes
    pid = _pid(a)
    _runs(a).claim("shop", "upload", project=pid)
    try:
        with pytest.raises(RunStartError):
            _runs(b).claim(WORKSPACE, "rename", project=pid)
    finally:
        _runs(a).release("shop", project=pid)


def test_a_shared_inline_start_is_refused_while_a_project_claim_is_held_elsewhere(
    nodes, monkeypatch
):
    a, b, fake = nodes
    if a.settings.run_mode == "queue":
        pytest.skip("inline start only")
    pid = _pid(a)
    _runs(a).claim(WORKSPACE, "rename", project=pid)
    try:
        done = threading.Event()
        done.set()
        with pytest.raises(RunStartError) as err:
            _runs(b).start("build", "shop", _source_job("shop", done), project=pid)
        assert err.value.status == 409
    finally:
        _runs(a).release(WORKSPACE, project=pid)


def test_the_job_leases_alone_refuse_a_source_run_under_a_project_claim(nodes):
    """Even without the start's pre-check (a CLI run on another host): the lease decision."""
    from ontology.store.db import SourceBusy

    a, b, _ = nodes
    pid = _pid(a)
    store_b = _runs(b).claim_store()
    _runs(a).claim(WORKSPACE, "delete", project=pid)
    try:
        with pytest.raises(SourceBusy):
            store_b.acquire_leases(["shop"], "build", project_id=pid)
    finally:
        _runs(a).release(WORKSPACE, project=pid)


def test_an_installation_claim_holds_every_other_claim_off(nodes):
    a, b, _ = nodes
    pid = _pid(a)
    _runs(a).claim_idle(WORKSPACE, "restart")
    try:
        with pytest.raises(RunStartError):
            _runs(b).claim("shop", "upload", project=pid)
        with pytest.raises(RunStartError):
            _runs(b).claim(WORKSPACE, "rename", project=pid)
    finally:
        _runs(a).release_idle(WORKSPACE)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (("shop", "upload"), (WORKSPACE, "rename")),
        ((WORKSPACE, "delete"), (WORKSPACE, "rename")),
        (("shop", "upload"), ("shop", "upload")),
    ],
)
def test_two_claims_racing_exactly_one_wins(nodes, first, second):
    a, b, _ = nodes
    pid = _pid(a)
    for ok1, ok2 in _race(
        lambda: _runs(a).claim(first[0], first[1], project=pid),
        lambda: _runs(b).claim(second[0], second[1], project=pid),
    ):
        assert ok1 != ok2
        (_runs(a) if ok1 else _runs(b)).release(first[0] if ok1 else second[0], project=pid)


def test_a_claim_and_an_idle_claim_racing_exactly_one_wins(nodes):
    a, b, _ = nodes
    pid = _pid(a)
    for ok1, ok2 in _race(
        lambda: _runs(a).claim("shop", "upload", project=pid),
        lambda: _runs(b).claim_idle(WORKSPACE, "restart"),
    ):
        assert ok1 != ok2
        if ok1:
            _runs(a).release("shop", project=pid)
        else:
            _runs(b).release_idle(WORKSPACE)


def test_a_project_claim_and_an_inline_start_racing_exactly_one_wins(nodes):
    a, b, _ = nodes
    if a.settings.run_mode == "queue":
        pytest.skip("inline start only")
    pid = _pid(a)
    for _ in range(6):
        gate = threading.Event()
        gate.set()
        got: dict[str, str] = {}

        def start(gate=gate, got=got):
            got["run"] = _runs(b).start("build", "shop", _source_job("shop", gate), project=pid)

        for ok1, ok2 in _race(
            lambda: _runs(a).claim(WORKSPACE, "rename", project=pid), start, rounds=1
        ):
            assert ok1 != ok2
        _runs(a).release(WORKSPACE, project=pid)
        _runs(b).join(got.get("run", ""), 20) if got.get("run") else None
        for t in list(_runs(b)._threads.values()):
            t.join(20)


def test_a_project_claim_and_an_enqueue_racing_exactly_one_wins(nodes):
    from ontology.engine import runner

    a, b, _ = nodes
    if a.settings.run_mode != "queue":
        pytest.skip("queue mode only")
    pid = _pid(a)
    request = runner.request_of("build")
    for ok1, ok2 in _race(
        lambda: _runs(a).claim(WORKSPACE, "rename", project=pid),
        lambda: _runs(b).enqueue("build", WORKSPACE, request, project=pid),
    ):
        assert ok1 != ok2
        _runs(a).release(WORKSPACE, project=pid)
        for run in _runs(a).claim_store().queued_runs(pid):
            _runs(a).claim_store().cancel_queued_run(run.id)
