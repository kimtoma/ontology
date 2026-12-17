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
