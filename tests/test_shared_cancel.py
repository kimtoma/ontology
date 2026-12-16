# SPDX-License-Identifier: MIT
"""Shared mode, item 2: cancel, claims and evaluation runs across processes. Two apps
(``create_app`` with their own home and owner id) on one Postgres schema and one shared
directory are two nodes of one installation."""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from conftest import PG_PORT, PG_UP
from shared_nodes import SlowJobs, add_files_source, drop, make_node, new_schema

from ontology.store.shared import RUN_HEARTBEAT_TTL_S
from ontology.web import api as web_api

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    monkeypatch.setattr(web_api, "SSE_POLL_S", 0.01)
    schema = new_schema()
    fake = SlowJobs()
    a = make_node(monkeypatch, tmp_path, schema, "node-a", jobs=fake.table)
    b = make_node(monkeypatch, tmp_path, schema, "node-b")
    try:
        yield a, b, fake
    finally:
        fake.gate.set()
        for node in (a, b):
            for thread in list(node.app.state.api.runs._threads.values()):
                thread.join(15)
        drop(schema)


def _wait(predicate, seconds: float = 15.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("timed out")


def _events(node, run_id: str, *, stop_on: str) -> list[dict]:
    """Drive the SSE generator of *node* for a run until an event named *stop_on*."""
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


def test_b_sees_cancels_and_guards_a_run_of_a(cluster, tmp_path):
    a, b, fake = cluster
    add_files_source(a.client, tmp_path)
    started = a.client.post("/api/runs", json={"kind": "build"})
    assert started.status_code == 202, started.text
    run_id = started.json()["run_id"]
    assert fake.started.wait(15)

    # B lists it as running and shows its steps (the store, not A's memory)
    listed = b.client.get("/api/runs").json()["runs"]
    assert [(r["id"], r["status"]) for r in listed] == [(run_id, "running")]
    shown = b.client.get(f"/api/runs/{run_id}").json()
    assert shown["status"] == "running" and shown["managed"] is False
    events = _events(b, run_id, stop_on="status")
    steps = {
        step["name"]: step["status"]
        for step in (json.loads(e["data"]) for e in events if e["event"] == "step")
    }
    assert steps["one"] == "running"

    # B's guards see A's run (source delete, upload, sample load, project busy)
    gone = b.client.delete("/api/sources/shop?force=true")
    assert gone.status_code == 409 and gone.json()["error"] == "run_active"
    upload = b.client.post(
        "/api/sources",
        data={"name": "fresh", "kind": "files"},
        files=[("files", ("b.csv", b"x\n1\n", "text/csv"))],
    )
    assert upload.status_code == 409, upload.text
    samples = b.client.post("/api/samples/quickstart/load", json={})
    assert samples.status_code in (404, 409), samples.text
    assert b.app.state.api.runs.busy(project=b.app.state.api.store.default_project_id) is not None
    assert b.client.get("/api/projects").json()["projects"][0]["active"] is True

    # B cancels; A's run stops at its next step exactly like an in-memory cancel
    resp = b.client.post(f"/api/runs/{run_id}/cancel")
    assert resp.status_code == 202 and resp.json()["cancel_requested"] is True
    fake.gate.set()
    _wait(lambda: a.client.get(f"/api/runs/{run_id}").json()["status"] == "cancelled")
    final = b.client.get(f"/api/runs/{run_id}").json()
    assert final["status"] == "cancelled" and "cancelled before step" in final["error"]
    assert fake.ran == ["one"]  # the second step never started
    assert b.client.post(f"/api/runs/{run_id}/cancel").status_code == 409  # not running any more
    a.app.state.api.runs.join(run_id, 15)
    # once A is done the guards open again
    freed = b.client.delete("/api/sources/shop?force=true")
    assert freed.status_code == 200, freed.text


def test_a_claim_of_one_node_blocks_the_other_and_expires_with_its_heartbeat(cluster, tmp_path):
    from ontology.web.runs import RunStartError

    a, b, _ = cluster
    ra, rb = a.app.state.api.runs, b.app.state.api.runs
    ra.claim("shop", "upload")
    with pytest.raises(RunStartError, match="busy"):
        rb.claim("shop", "upload")
    assert rb.active_source("shop").kind == "upload"
    ra.release("shop")
    rb.claim("shop", "upload")  # free again
    rb.release("shop")

    ra.claim_idle("*workspace*", "samples")
    with pytest.raises(RunStartError, match="busy"):
        rb.claim("shop", "upload")
    with pytest.raises(RunStartError, match="busy"):
        rb.claim_idle("*workspace*", "restart")
    assert rb.busy() is not None
    ra.release_idle("*workspace*")
    assert rb.busy() is None
    # a claim whose holder died (no heartbeat) is not held for ever: its lease expires
    ra.claim("shop", "upload")
    store = a.app.state.api.store
    with store._conn() as conn:
        conn.execute("UPDATE source_leases SET expires_at = expires_at - 1000")
    rb.claim("shop", "upload")
    rb.release("shop")


def test_an_evaluation_run_of_a_is_not_failed_by_b_and_b_can_cancel_it(cluster):
    a, b, _ = cluster
    store_a, store_b = a.app.state.api.store, b.app.state.api.store
    pid = store_a.default_project_id
    started = store_a.project(pid).evaluation().start_run(1, 3, "tester")
    run_id = started["id"]

    # B's list and show sweep: the run is live (A heartbeats), so it stays running
    assert b.client.get("/api/eval/runs").json()["runs"][0]["status"] == "running"
    assert b.client.get(f"/api/eval/runs/{run_id}").json()["run"]["status"] == "running"
    assert store_b.project(pid).evaluation().sweep(set()) == 0  # "not in my set" decides nothing

    # B cancels: A's evaluation loop reads the flag
    resp = b.client.post(f"/api/eval/runs/{run_id}/cancel")
    assert resp.status_code == 200, resp.text
    assert store_a.project(pid).evaluation().cancel_requested(run_id)

    # A stops heartbeating (it died): after the TTL B's sweep closes the run
    with store_a._conn() as conn:
        conn.execute(
            "UPDATE eval_runs SET heartbeat_at = to_char((clock_timestamp() - make_interval(secs => ?)) "
            "AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"+00:00\"') WHERE id = ?",
            (RUN_HEARTBEAT_TTL_S + 30, run_id),
        )
    assert store_b.project(pid).evaluation().sweep(set()) == 1
    run = store_b.project(pid).evaluation().get_run(run_id)
    assert run["status"] == "failed" and run["error"] == "interrupted"
