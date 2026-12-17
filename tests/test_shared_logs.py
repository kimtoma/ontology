# SPDX-License-Identifier: MIT
"""Shared mode, item 3: run logs in the store (``run_logs``), through the RunLog
abstraction: lines written by node A are read through node B's stream, in order and without
duplicates across a reconnect; batching, retention, NUL and invalid UTF-8."""

from __future__ import annotations

import asyncio
import json
import threading
import time

import pytest
from conftest import PG_HOST, PG_PORT, PG_UP, make_pg_backend
from shared_nodes import SlowJobs, add_files_source, drop, make_node, new_schema

from ontology.store.db import Store
from ontology.web import api as web_api
from ontology.web import runlog

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")


@pytest.fixture
def store(tmp_path):
    backend = make_pg_backend()
    s = Store(tmp_path / "unused.db", backend=backend)
    try:
        yield s
    finally:
        backend.drop_schema()
        backend.close()


def _wait(predicate, seconds: float = 15.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


def _lines(store: Store, run_id: str) -> list[tuple[int, str]]:
    """The lines of a run (the writer's closing marker row is not a line)."""
    return [(n, t) for n, t in store.read_run_logs(run_id, 0, 10000) if t != runlog.CLOSE_MARKER]


# --- the writer ------------------------------------------------------------------------


def test_the_store_writer_batches_and_flushes_at_the_end(store):
    run = store.create_run(kind="build", source_id=None)
    writer = runlog.StoreRunLogWriter(store, run.id, project_id=run.project_id)
    for i in range(3):
        writer.write(f"line {i}")
    # a small batch is written by the 0.5 s tick, not line by line
    _wait(lambda: len(_lines(store, run.id)) == 3)
    for i in range(3, 10):
        writer.write(f"line {i}")
    writer.close()  # the run ended: everything pending is flushed
    assert [t for _, t in _lines(store, run.id)] == [f"line {i}" for i in range(10)]
    assert [s for s, _ in _lines(store, run.id)] == list(range(1, 11))


def test_fifty_lines_are_written_without_waiting_for_the_tick(store, monkeypatch):
    monkeypatch.setattr(runlog, "FLUSH_EVERY_S", 30.0)
    run = store.create_run(kind="build", source_id=None)
    writer = runlog.StoreRunLogWriter(store, run.id)
    for i in range(runlog.FLUSH_LINES):
        writer.write(f"l{i}")
    _wait(lambda: len(_lines(store, run.id)) == runlog.FLUSH_LINES, 10)
    writer.close()


def test_nul_and_invalid_utf8_do_not_break_the_writer(store):
    run = store.create_run(kind="build", source_id=None)
    writer = runlog.StoreRunLogWriter(store, run.id)
    writer.write("before")
    writer.write("nul\x00byte")
    writer.write("lone surrogate \udcff here")
    writer.write("after")
    writer.close()
    lines = [t for _, t in _lines(store, run.id)]
    assert lines[0] == "before" and lines[1] == "nulbyte" and lines[3] == "after"
    assert "\x00" not in "".join(lines) and lines[2].startswith("lone surrogate")


def test_a_failed_flush_is_retried_and_loses_nothing(store, monkeypatch, caplog):
    run = store.create_run(kind="build", source_id=None)
    real = store.append_run_logs
    calls = {"n": 0}

    def flaky(run_id, rows):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("store hiccup")
        return real(run_id, rows)

    monkeypatch.setattr(store, "append_run_logs", flaky)
    monkeypatch.setattr(runlog, "FLUSH_EVERY_S", 0.05)
    writer = runlog.StoreRunLogWriter(store, run.id)
    writer.write("one")
    writer.write("two")
    _wait(lambda: len(_lines(store, run.id)) == 2)
    writer.write("three")
    writer.close()
    assert [t for _, t in _lines(store, run.id)] == ["one", "two", "three"]
    assert any("failed" in r.message for r in caplog.records)


def test_the_writer_never_works_inside_the_store_write_lock(store):
    run = store.create_run(kind="build", source_id=None)
    writer = runlog.StoreRunLogWriter(store, run.id)
    started = threading.Event()
    seen: list[int] = []

    def hold() -> None:
        with store._immediate():  # another thread holds the global write lock for a while
            started.set()
            _wait(lambda: len(seen) == 1, 10)

    holder = threading.Thread(target=hold)
    holder.start()
    started.wait(5)
    writer.write("written while the write lock is held elsewhere")
    _wait(lambda: len(_lines(store, run.id)) == 1)  # no wait for the lock
    seen.append(1)
    holder.join(10)
    writer.close()


def test_a_resumed_run_continues_its_numbering(store):
    run = store.create_run(kind="build", source_id=None)
    first = runlog.StoreRunLogWriter(store, run.id)
    first.write("a")
    first.write("b")
    first.close()
    second = runlog.StoreRunLogWriter(store, run.id)
    second.write("c")
    second.close()
    # numbering continues past the first writer's closing marker (seq 3)
    assert _lines(store, run.id) == [(1, "a"), (2, "b"), (4, "c")]


def test_the_newest_runs_keep_their_logs_and_project_delete_removes_them(store, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_RUN_LOG_KEEP", "2")
    assert runlog.keep_runs() == 2
    runs = []
    for i in range(4):
        run = store.create_run(kind="build", source_id=None)
        writer = runlog.StoreRunLogWriter(store, run.id, project_id=run.project_id)
        writer.write(f"run {i}")
        writer.close()  # a run finishing: its logs are written, then older ones pruned
        runs.append(run)
        time.sleep(0.01)
    kept = [bool(_lines(store, r.id)) for r in runs]
    assert kept == [False, False, True, True]
    monkeypatch.delenv("ONTOLOGY_RUN_LOG_KEEP")
    assert runlog.keep_runs() == 50
    monkeypatch.setenv("ONTOLOGY_RUN_LOG_KEEP", "junk")
    assert runlog.keep_runs() == 50
    # project delete: the logs of its runs go with it
    project = store.create_project("gone", name="Gone")
    run = store.project(project.id).create_run(kind="build", source_id=None)
    w = runlog.StoreRunLogWriter(store, run.id)
    w.write("x")
    w.close()
    assert _lines(store, run.id)
    store.archive_project(project.id)
    store.delete_project(project.id)
    assert _lines(store, run.id) == []


# --- across nodes -------------------------------------------------------------------------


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


def _sse(node, run_id: str, *, last_id: str | None = None, stop_on: str = "end") -> list[dict]:
    from ontology.web.api import _events

    class _Request:
        headers = {"last-event-id": last_id} if last_id else {}  # noqa: RUF012

        async def is_disconnected(self) -> bool:
            return False

    api = node.app.state.api

    async def go() -> list[dict]:
        seen: list[dict] = []
        gen = _events(api, run_id, _Request(), api._view(None))
        try:
            async with asyncio.timeout(30):
                async for event in gen:
                    seen.append(event)
                    if event["event"] == stop_on:
                        break
        finally:
            await gen.aclose()
        return seen

    return asyncio.run(go())


def test_lines_of_a_run_on_a_reach_the_stream_of_b_in_order_without_duplicates(cluster, tmp_path):
    a, b, fake = cluster
    add_files_source(a.client, tmp_path)
    run_id = a.client.post("/api/runs", json={"kind": "build"}).json()["run_id"]
    assert fake.started.wait(15)
    # while A runs, B's stream already shows what A has logged ("[1/3] one ...")
    live = _sse(b, run_id, stop_on="log")
    assert live[-1]["event"] == "log" and "[1/3] one" in live[-1]["data"]
    fake.gate.set()
    a.app.state.api.runs.join(run_id, 15)
    full = _sse(b, run_id)
    logs = [e for e in full if e["event"] == "log"]
    ids = [int(e["id"]) for e in logs]
    assert ids == sorted(set(ids)) and len(ids) >= 6  # strictly increasing: no duplicates
    assert [e["data"] for e in logs][0].endswith("[1/3] one ...")
    assert full[-1]["event"] == "end"
    # a reconnect with Last-Event-ID resumes after that line
    again = _sse(b, run_id, last_id=str(ids[2]))
    assert [int(e["id"]) for e in again if e["event"] == "log"] == ids[3:]
    # the CLI reads the same lines through the same abstraction
    store = b.app.state.api.store
    assert [t for _, t in _lines(store, run_id)] == [e["data"] for e in logs]
    # A's node-local logs directory holds no per-run file: the store is the log
    assert not list((a.settings.logs_dir / "runs").glob("*.log"))


# --- the clearance redaction holds on the store implementation ---------------------------------

SENTINEL = "ZZ-SENTINEL-Invoice-계약id"
LOC = json.dumps({"path": "/nonexistent/docs", "recursive": True})


@pytest.fixture
def shared_env(isolated_env, monkeypatch):
    from tests.test_permissions import Env

    schema = new_schema()
    env = {
        "ONTOLOGY_STORE": "postgres",
        "ONTOLOGY_STORE_SCHEMA": schema,
        "POSTGRES_HOST": PG_HOST,
        "POSTGRES_PORT": str(PG_PORT),
        "POSTGRES_USER": "ontology",
        "POSTGRES_PASSWORD": "",
        "POSTGRES_DATABASE": "ontology",
        "ONTOLOGY_DATA_GRADES": "1",
    }
    from ontology.config import Settings

    monkeypatch.setattr(
        Store,
        "for_home",
        classmethod(lambda cls, home, **kw: cls.for_settings(Settings.from_env())),
    )
    e = Env(monkeypatch, **env)
    e.source = e.beta.add_source(name="docs", kind="documents", locator=LOC)
    e.beta.confirm_source_grades({e.source.id: "S"}, by="seed")
    try:
        yield e
    finally:
        drop(schema)


def _run_with_content(env):
    run = env.beta.create_run(kind="build", source_id=None)
    env.beta.start_step(run.id, "snapshot")
    env.beta.finish_step(run.id, "snapshot", status="succeeded", detail={"term": SENTINEL})
    env.beta.update_run(run.id, status="failed", error=f"boom {SENTINEL}")
    env.store.append_run_logs(run.id, [(1, "t", f"INFO Term {SENTINEL}: 1 synonym(s)")])
    return run


def test_under_cleared_caller_gets_progress_without_log_content_from_the_store(shared_env):
    from tests.test_permissions import BETA

    env = shared_env
    run = _run_with_content(env)
    viewer = env.client("v@example.com", role="viewer")
    events = viewer.get(f"{BETA}/runs/{run.id}/events")
    assert events.status_code == 200
    assert SENTINEL not in events.text and "event: log" not in events.text
    assert "event: step" in events.text and "run_failed" in events.text
    for url in (f"{BETA}/runs/{run.id}", f"{BETA}/runs"):
        body = viewer.get(url)
        assert body.status_code == 200 and SENTINEL not in body.text, url


def test_cleared_caller_and_cli_still_see_the_store_log(shared_env):
    from ontology.config import internal_headers
    from tests.test_permissions import BETA

    env = shared_env
    run = _run_with_content(env)
    cleared = env.client("c@example.com", role="viewer")
    env.accounts.set_clearance(env.users["c@example.com"].id, "S")
    for resp in (
        cleared.get(f"{BETA}/runs/{run.id}/events"),
        env.client(None).get(
            f"{BETA}/runs/{run.id}/events", headers=internal_headers(env.settings)
        ),
    ):
        assert SENTINEL in resp.text and "event: log" in resp.text
