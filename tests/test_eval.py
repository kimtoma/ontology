# SPDX-License-Identifier: MIT
"""Batch evaluation of the claim check: scoring library, store (schema v18), the
``/api/eval`` routes with a fake judge (no model is reached), restart handling, comparison
with the previous run and the ``onto eval`` commands."""

from __future__ import annotations

import csv
import json
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from ontology import cli_ops
from ontology.cli import app as cli_app
from ontology.config import Settings
from ontology.ontology import evaluation as ev
from ontology.store import db
from ontology.store.db import Store
from ontology.store.evaluation import DuplicateClaim, RunInProgress
from ontology.web import app as web
from ontology.web.eval_api import wait_runs
from tests.test_verify import CLAIM, FakeLLM, _ids, _say, svc  # noqa: F401 - fixture
from tests.test_web_api import _seed_snapshot

API = "/api"
runner = CliRunner()


# --- scoring library ---------------------------------------------------------------------


def _row(expected, verdict, bad=0):
    return {"expected": expected, "verdict": verdict, "fabricated": bad}


def test_score_counts_and_extended_metrics():
    m = ev.score(
        [
            _row("supported", "supported"),
            _row("supported", "not_found"),
            _row("not_found", "supported", bad=2),
            _row("contradicted", "error"),
        ]
    )
    assert m["total"] == 4 and m["correct"] == 1 and m["accuracy"] == 0.25
    assert m["supported_said"] == 2 and m["supported_precision"] == 0.5
    assert m["supported_recall"] == 0.5 and m["fabricated_citations"] == 2 and m["errors"] == 1
    assert m["by_expected"] == {"supported": 2, "not_found": 1, "contradicted": 1}
    assert m["by_verdict"] == {"supported": 2, "not_found": 1, "error": 1}
    assert not ev.passed(m)
    assert ev.score([])["accuracy"] == 0.0


def test_clean_item_and_sample_file():
    assert ev.clean_item({"claim": "  a  ", "expected": "supported"}) == {
        "claim": "a",
        "expected": "supported",
        "note": "",
    }
    for bad in (
        "x",
        {"claim": "", "expected": "supported"},
        {"claim": "x" * 501, "expected": "supported"},
        {"claim": "a", "expected": "maybe"},
        {"claim": 5, "expected": "supported"},
        {"claim": "a", "expected": "supported", "note": "n" * 501},
    ):
        with pytest.raises(ValueError):
            ev.clean_item(bad)
    assert ev.SAMPLE_PATH.is_file() and len(ev.load_claims()) == 40


# --- store -------------------------------------------------------------------------------


@pytest.mark.sqlite_only
def test_migration_v18_is_idempotent(store):
    last = db.MIGRATIONS[-1][0]
    assert last >= 18 and store.schema_version() == last
    with sqlite3.connect(store.path) as conn:
        conn.executescript("DROP TABLE eval_results; DROP TABLE eval_runs; DROP TABLE eval_items;")
        conn.execute("DELETE FROM schema_version WHERE version >= 18")
    assert store.migrate() == last and store.migrate() == last
    with sqlite3.connect(store.path) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_runs)")}
    assert {"revision", "status", "metrics_json", "done", "total", "error"} <= cols


@pytest.mark.sqlite_only
def test_items_are_per_project_and_unique(store):
    a = store.project().evaluation()
    first = a.add_item("claim one", "supported", "n", "me")
    assert first["id"].startswith("evi_") and first["created_by"] == "me"
    with pytest.raises(DuplicateClaim):
        a.add_item("claim one", "not_found")
    got = a.import_items(
        [
            {"claim": "claim one", "expected": "supported"},
            {"claim": "two", "expected": "contradicted"},
            {"claim": "two", "expected": "contradicted"},
        ]
    )
    assert (got["added"], got["skipped"]) == (1, 2)
    assert [i["claim"] for i in a.list_items()] == ["claim one", "two"]
    assert a.delete_item(first["id"]) and not a.delete_item(first["id"])
    with sqlite3.connect(store.path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO eval_items (id, project_id, claim, expected, created_at) "
                "VALUES ('x', ?, 'c', 'bogus', 't')",
                (store.default_project_id,),
            )


def test_run_lifecycle_one_running_and_sweep(store):
    e = store.project().evaluation()
    run = e.start_run(1, 2, "me")
    assert run["status"] == "running" and (run["done"], run["total"]) == (0, 2)
    with pytest.raises(RunInProgress) as busy:
        e.start_run(1, 2)
    assert busy.value.run_id == run["id"]
    e.record_result(
        run["id"],
        {
            "item_id": "i1",
            "claim": "c",
            "expected": "supported",
            "verdict": "supported",
            "citations": [{"id": "E1"}],
        },
    )
    assert e.get_run(run["id"])["done"] == 1
    assert e.results(run["id"])[0]["citations"] == [{"id": "E1"}]
    assert e.sweep({run["id"]}) == 0 and e.running()["id"] == run["id"]  # a live job stays
    if store.shared:  # the owner's heartbeat decides, never "not in my set"
        assert e.sweep() == 0
        with store._conn() as conn:
            conn.execute("UPDATE eval_runs SET heartbeat_at = '2000-01-01T00:00:00.000+00:00'")
    assert e.sweep() == 1
    swept = e.get_run(run["id"])
    assert swept["status"] == "failed" and swept["error"] == "interrupted"
    assert not e.finish_run(run["id"], "succeeded")  # already closed
    assert e.start_run(2, 1)["status"] == "running"  # the slot is free again


def test_results_survive_item_deletion_and_previous_is_succeeded_only(store):
    e = store.project().evaluation()
    item = e.add_item("c", "supported")
    r1 = e.start_run(1, 1)
    e.record_result(
        r1["id"],
        {"item_id": item["id"], "claim": "c", "expected": "supported", "verdict": "supported"},
    )
    e.finish_run(r1["id"], "succeeded", metrics={"accuracy": 1.0})
    r2 = e.start_run(1, 1)
    e.finish_run(r2["id"], "failed", error="boom")
    r3 = e.start_run(1, 1)
    e.delete_item(item["id"])
    assert e.results(r1["id"])[0]["claim"] == "c"
    assert e.previous_succeeded(r3)["id"] == r1["id"]
    assert e.previous_succeeded(r1) is None
    assert [r["id"] for r in e.list_runs()] == [r3["id"], r2["id"], r1["id"]]


# --- API ---------------------------------------------------------------------------------

NOTHING = "zzz qqq"


def _set(c, prefix=API):
    for claim, expected in ((CLAIM, "supported"), (NOTHING, "not_found")):
        assert (
            c.post(f"{prefix}/eval/items", json={"claim": claim, "expected": expected}).status_code
            == 201
        )


def _wait(c, run_id, prefix=API, until=("succeeded", "failed", "cancelled")):
    end = time.monotonic() + 20
    while time.monotonic() < end:
        run = c.get(f"{prefix}/eval/runs/{run_id}").json()
        if run["run"]["status"] in until:
            return run
        time.sleep(0.02)
    raise AssertionError("run did not finish")


def test_item_routes(svc):  # noqa: F811
    c, _, _ = svc
    assert c.get(f"{API}/eval/items").json() == {"items": [], "count": 0}
    made = c.post(
        f"{API}/eval/items", json={"claim": "  a claim ", "expected": "contradicted", "note": "n"}
    )
    assert made.status_code == 201
    item = made.json()
    assert item["claim"] == "a claim" and item["expected"] == "contradicted" and item["note"] == "n"
    assert (
        c.post(f"{API}/eval/items", json={"claim": "a claim", "expected": "supported"}).status_code
        == 409
    )
    for bad in (
        {},
        {"claim": "a"},
        {"claim": "b", "expected": "x"},
        {"claim": "y" * 501, "expected": "supported"},
    ):
        resp = c.post(f"{API}/eval/items", json=bad)
        assert resp.status_code == 400 and resp.json()["error"] == "invalid_item", bad
    imp = c.post(
        f"{API}/eval/items/import",
        json={
            "items": [
                {"claim": "a claim", "expected": "supported"},
                {"claim": "new", "expected": "not_found"},
                {"claim": "", "expected": "supported"},
                "junk",
            ]
        },
    ).json()
    assert (imp["added"], imp["skipped"], imp["count"]) == (1, 1, 2)
    assert [i["index"] for i in imp["invalid"]] == [2, 3]
    too_many = c.post(
        f"{API}/eval/items/import",
        json={"items": [{"claim": str(i), "expected": "supported"} for i in range(501)]},
    )
    assert too_many.status_code == 400 and too_many.json()["error"] == "too_many_items"
    assert c.post(f"{API}/eval/items/import", json={"items": "x"}).status_code == 400
    assert c.delete(f"{API}/eval/items/{item['id']}").json() == {"deleted": item["id"]}
    assert c.delete(f"{API}/eval/items/{item['id']}").status_code == 404
    assert c.get(f"{API}/eval/items").json()["count"] == 1


def test_sample_route_loads_the_hanbit_claims_once(svc):  # noqa: F811
    c, _, _ = svc
    first = c.post(f"{API}/eval/sample").json()
    assert (first["added"], first["skipped"], first["count"]) == (40, 0, 40)
    again = c.post(f"{API}/eval/sample").json()
    assert (again["added"], again["skipped"]) == (0, 40)


def test_audit_entries(svc):  # noqa: F811
    c, _, _ = svc
    item = c.post(f"{API}/eval/items", json={"claim": CLAIM, "expected": "supported"}).json()
    c.post(f"{API}/eval/items/import", json={"items": []})
    c.delete(f"{API}/eval/items/{item['id']}")
    store = Store.for_home(Settings.from_env().home)
    with store._conn() as conn:
        actions = {r[0] for r in conn.execute("SELECT action FROM audit_log")}
    assert {"eval.item.add", "eval.item.import", "eval.item.delete"} <= actions


def test_run_needs_a_build_and_items(isolated_env):
    with TestClient(web.create_app(Settings.from_env())) as c:
        resp = c.post(f"{API}/eval/runs")
        assert resp.status_code == 400 and resp.json()["error"] == "not_built"
    settings = Settings.from_env()
    _seed_snapshot(settings)
    with TestClient(web.create_app(settings)) as c:
        resp = c.post(f"{API}/eval/runs")
        assert resp.status_code == 400 and resp.json()["error"] == "no_items"


def test_run_scores_items_and_reports_progress(svc):  # noqa: F811
    c, _, llm = svc
    _set(c)
    started = c.post(f"{API}/eval/runs")
    assert started.status_code == 202
    run = started.json()["run"]
    assert run["status"] == "running" and run["total"] == 2 and run["revision"] == 1
    done = _wait(c, run["id"])
    r = done["run"]
    assert r["status"] == "succeeded" and r["done"] == 2 and r["finished_at"]
    m = r["metrics"]
    assert m["total"] == 2 and m["accuracy"] == 1.0 and m["supported_precision"] == 1.0
    assert m["fabricated_citations"] == 0 and m["passed"] is True and m["model_calls"] == 1
    by = {x["claim"]: x for x in done["results"]}
    assert by[CLAIM]["verdict"] == "supported" and by[CLAIM]["correct"] is True
    assert by[CLAIM]["citations"][0]["quote"] == "계약은 고객과 맺는 약정"
    assert by[NOTHING]["verdict"] == "not_found" and by[NOTHING]["reason"] == "no_match"
    assert done["previous_run_id"] is None and done["changed"] == 0
    assert all(x["previous_verdict"] is None and x["changed"] is False for x in done["results"])
    assert len(llm.calls) == 1
    assert [x["id"] for x in c.get(f"{API}/eval/runs").json()["runs"]] == [run["id"]]
    # the project-scoped route is the same data
    assert c.get(f"{API}/projects/default/eval/runs/{run['id']}").json()["run"]["id"] == run["id"]
    assert c.get(f"{API}/eval/runs/evr_nope").status_code == 404


def test_fabricated_citation_is_counted(svc):  # noqa: F811
    c, _, llm = svc
    llm.answers = [lambda msgs: _say("supported", _ids(msgs)[0])]
    _set(c)
    import ontology.web.eval_api as eapi

    real = eapi.core.fabricated
    eapi.core.fabricated = lambda cites, model: list(cites)  # every citation judged made up
    try:
        run = c.post(f"{API}/eval/runs").json()["run"]
        done = _wait(c, run["id"])
    finally:
        eapi.core.fabricated = real
    assert (
        done["run"]["metrics"]["fabricated_citations"] == 1
        and done["run"]["metrics"]["passed"] is False
    )


def test_compare_with_the_previous_run(svc):  # noqa: F811
    c, _, llm = svc
    _set(c)
    first = _wait(c, c.post(f"{API}/eval/runs").json()["run"]["id"])
    llm.answers = [_say("not_found")]  # the model changes its mind about CLAIM
    second = _wait(c, c.post(f"{API}/eval/runs").json()["run"]["id"])
    assert second["previous_run_id"] == first["run"]["id"]
    assert (
        second["previous_metrics"]["accuracy"] == 1.0
        and second["run"]["metrics"]["accuracy"] == 0.5
    )
    by = {x["claim"]: x for x in second["results"]}
    assert by[CLAIM]["previous_verdict"] == "supported" and by[CLAIM]["changed"] is True
    assert by[NOTHING]["previous_verdict"] == "not_found" and by[NOTHING]["changed"] is False
    assert second["changed"] == 1
    # the first run still reads the same
    assert _wait(c, first["run"]["id"])["previous_run_id"] is None


def test_one_run_at_a_time_and_cancel(svc):  # noqa: F811
    c, _, llm = svc
    gate, entered = threading.Event(), threading.Event()

    def slow(msgs):
        entered.set()
        gate.wait(10)
        return _say("supported", _ids(msgs)[0])

    llm.answers = [slow]
    for claim in (CLAIM, NOTHING + " a", NOTHING + " b"):
        c.post(f"{API}/eval/items", json={"claim": claim, "expected": "supported"})
    run = c.post(f"{API}/eval/runs").json()["run"]
    assert entered.wait(10)
    clash = c.post(f"{API}/eval/runs")
    assert clash.status_code == 409 and clash.json()["error"] == "run_in_progress"
    assert clash.json()["run_id"] == run["id"]
    cancelled = c.post(f"{API}/eval/runs/{run['id']}/cancel")
    assert cancelled.status_code == 200
    gate.set()
    done = _wait(c, run["id"])
    assert done["run"]["status"] == "cancelled" and done["run"]["done"] < 3
    assert c.post(f"{API}/eval/runs/{run['id']}/cancel").status_code == 409
    assert c.post(f"{API}/eval/runs/evr_nope/cancel").status_code == 404
    assert wait_runs(c.app.state.api)
    assert c.post(f"{API}/eval/runs").status_code == 202  # the slot is free again
    _wait(c, c.get(f"{API}/eval/runs").json()["runs"][0]["id"])


def test_a_run_left_running_by_a_restart_is_failed_as_interrupted(svc):  # noqa: F811
    c, _, _ = svc
    _set(c)
    store = Store.for_home(Settings.from_env().home).project().evaluation()
    ghost = store.start_run(1, 2, "someone")  # no job of this process works on it
    listed = c.get(f"{API}/eval/runs").json()["runs"]
    assert listed[0]["id"] == ghost["id"]
    assert listed[0]["status"] == "failed" and listed[0]["error"] == "interrupted"
    ghost2 = store.start_run(1, 2)
    resp = c.post(f"{API}/eval/runs")  # starting also sweeps, then runs
    assert resp.status_code == 202
    assert store.get_run(ghost2["id"])["error"] == "interrupted"
    _wait(c, resp.json()["run"]["id"])
    third = store.start_run(1, 2)
    assert c.post(f"{API}/eval/runs/{third['id']}/cancel").status_code == 409  # swept: failed


def test_provider_failure_ends_the_run_early(svc):  # noqa: F811
    c, _, llm = svc
    llm.answers = [Exception("boom")]
    for i in range(8):
        c.post(f"{API}/eval/items", json={"claim": f"{CLAIM} {i}", "expected": "supported"})
    run = c.post(f"{API}/eval/runs").json()["run"]
    done = _wait(c, run["id"])
    assert done["run"]["status"] == "failed" and "in a row" in done["run"]["error"]
    assert (
        done["run"]["done"] == 5
        and done["run"]["metrics"]["errors"]
        + done["run"]["metrics"]["by_verdict"].get("not_found", 0)
        == 5
    )


# --- CLI ---------------------------------------------------------------------------------


@pytest.fixture
def served(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cli_ops, "EVAL_POLL_S", 0.01)
    c, _, _ = svc
    monkeypatch.setattr(cli_ops, "http_client", lambda s: c)
    return c


def _cli(*args):
    res = runner.invoke(cli_app, list(args))
    return res


def test_cli_items_add_import_remove(served, tmp_path):
    assert "no evaluation items" in _cli("eval", "items").output.lower()
    add = _cli("eval", "add", CLAIM, "--expect", "supported", "--note", "n", "--json")
    assert add.exit_code == 0, add.output
    item = json.loads(add.output)
    assert item["claim"] == CLAIM
    assert _cli("eval", "add", CLAIM, "--expect", "supported").exit_code == 1  # duplicate
    assert _cli("eval", "add", "x", "--expect", "maybe").exit_code == 2
    js = tmp_path / "s.json"
    js.write_text(
        json.dumps(
            [{"claim": "j1", "expected": "not_found"}, {"claim": CLAIM, "expected": "supported"}]
        ),
        "utf-8",
    )
    out = json.loads(_cli("eval", "import", str(js), "--json").output)
    assert (out["added"], out["skipped"]) == (1, 1)
    cs = tmp_path / "s.csv"
    with cs.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["claim", "expected", "note"])
        w.writerow(["c1", "contradicted", "why"])
        w.writerow(["c2", "bogus", ""])
    out = json.loads(_cli("eval", "import", str(cs), "--json").output)
    assert out["added"] == 1 and len(out["invalid"]) == 1
    assert _cli("eval", "import", str(tmp_path / "nope.json")).exit_code == 2
    listed = json.loads(_cli("eval", "items", "--json").output)
    assert listed["count"] == 3
    assert _cli("eval", "remove", item["id"]).exit_code == 0
    assert _cli("eval", "remove", item["id"]).exit_code == 1
    assert json.loads(_cli("eval", "sample", "--json").output)["added"] == 40


def test_cli_run_wait_runs_and_show(served):
    _set(served)
    res = _cli("eval", "run", "--wait", "--json")
    assert res.exit_code == 0, res.output
    run = json.loads(res.output)["run"]
    assert run["status"] == "succeeded" and run["metrics"]["accuracy"] == 1.0
    text = _cli("eval", "run", "--wait")
    assert text.exit_code == 0 and "accuracy" in text.output.lower()
    runs = json.loads(_cli("eval", "runs", "--json").output)["runs"]
    assert len(runs) == 2
    table = _cli("eval", "runs")
    assert table.exit_code == 0 and runs[0]["id"] in table.output
    shown = _cli("eval", "show", run["id"])
    assert shown.exit_code == 0 and CLAIM[:10] in shown.output
    assert json.loads(_cli("eval", "show", run["id"], "--json").output)["run"]["id"] == run["id"]
    assert _cli("eval", "show", "../x").exit_code == 2
    started = json.loads(_cli("eval", "run", "--json").output)["run"]
    _wait(served, started["id"])


def test_cli_run_needs_the_service(svc, monkeypatch):  # noqa: F811
    import httpx

    def refuse(request):
        raise httpx.ConnectError("refused", request=request)

    monkeypatch.setattr(
        cli_ops,
        "http_client",
        lambda s: httpx.Client(base_url=s.service_url, transport=httpx.MockTransport(refuse)),
    )
    assert _cli("eval", "run").exit_code == 2


# --- review fixes: start/sweep race, set cap ----------------------------------------------


def test_run_is_registered_live_before_its_row_commits(svc, monkeypatch):  # noqa: F811
    from ontology.store.evaluation import EvalStore
    from ontology.web.eval_api import jobs_of

    c, _, _ = svc
    _set(c)
    api = c.app.state.api
    real = EvalStore.start_run
    seen: dict = {}

    def hooked(self, revision, total, started_by="", run_id=None):
        # between "register" and "commit": the id is live, and a concurrent sweep/list blocks
        # on the jobs lock instead of closing the not-yet-committed run
        seen["live_first"] = run_id in jobs_of(api).live
        other = threading.Thread(target=lambda: seen.update(listed=c.get(f"{API}/eval/runs")))
        other.start()
        other.join(0.3)
        seen["blocked"] = other.is_alive()
        run = real(self, revision, total, started_by, run_id)
        seen["thread"] = other
        return run

    monkeypatch.setattr(EvalStore, "start_run", hooked)
    resp = c.post(f"{API}/eval/runs")
    assert resp.status_code == 202
    seen["thread"].join(10)
    assert seen["live_first"] and seen["blocked"]
    run_id = resp.json()["run"]["id"]
    for r in seen["listed"].json()["runs"]:
        assert r["error"] != "interrupted"
    assert _wait(c, run_id)["run"]["status"] == "succeeded"


def test_failed_start_unregisters_the_run(svc, monkeypatch):  # noqa: F811
    from ontology.store.evaluation import EvalStore
    from ontology.web.eval_api import jobs_of

    c, _, _ = svc
    _set(c)
    store = Store.for_home(Settings.from_env().home).project().evaluation()

    def busy(self, *a, **k):
        raise RunInProgress("evr_other")

    monkeypatch.setattr(EvalStore, "start_run", busy)
    resp = c.post(f"{API}/eval/runs")
    assert resp.status_code == 409 and resp.json()["run_id"] == "evr_other"
    assert jobs_of(c.app.state.api).ids() == set()
    assert store.list_runs() == []


def test_eval_set_is_capped_per_project(store):
    from ontology.store.evaluation import MAX_ITEMS, SetFull

    e = store.project().evaluation()
    first = e.import_items(
        [{"claim": f"c{i}", "expected": "supported"} for i in range(MAX_ITEMS - 1)]
    )
    assert first["added"] == MAX_ITEMS - 1 and first["overflow"] == []
    more = e.import_items(
        [{"claim": f"x{i}", "expected": "supported"} for i in range(3)]
        + [{"claim": "c0", "expected": "supported"}]
    )
    assert (more["added"], more["skipped"], more["overflow"]) == (1, 1, [1, 2])
    assert len(e.list_items()) == MAX_ITEMS
    with pytest.raises(SetFull):
        e.add_item("brand new", "supported")
    with pytest.raises(DuplicateClaim):
        e.add_item("c0", "supported")
    assert e.delete_item(e.list_items()[0]["id"])
    assert e.add_item("brand new", "supported")["claim"] == "brand new"


def test_eval_set_cap_through_the_api(svc, monkeypatch):  # noqa: F811
    import ontology.store.evaluation as store_eval

    monkeypatch.setattr(store_eval, "MAX_ITEMS", 3)
    import ontology.web.eval_api as eval_api

    monkeypatch.setattr(eval_api, "MAX_ITEMS", 3)
    c, _, _ = svc
    imp = c.post(
        f"{API}/eval/items/import",
        json={"items": [{"claim": f"k{i}", "expected": "supported"} for i in range(5)]},
    ).json()
    assert (imp["added"], imp["count"]) == (3, 3)
    assert [(e["index"], e["code"]) for e in imp["invalid"]] == [(3, "set_full"), (4, "set_full")]
    full = c.post(f"{API}/eval/items", json={"claim": "one more", "expected": "supported"})
    assert full.status_code == 409 and full.json()["error"] == "set_full"


def test_cli_eval_set_full_messages(served, tmp_path, monkeypatch):
    import ontology.store.evaluation as store_eval
    import ontology.web.eval_api as eval_api

    monkeypatch.setattr(store_eval, "MAX_ITEMS", 2)
    monkeypatch.setattr(eval_api, "MAX_ITEMS", 2)
    f = tmp_path / "items.json"
    f.write_text(json.dumps([{"claim": f"q{i}", "expected": "supported"} for i in range(4)]))
    res = _cli("eval", "import", str(f))
    assert (
        res.exit_code == 0 and "added 2" in res.output and "2 claims were not added" in res.output
    )
    res = _cli("eval", "add", "one more", "--expect", "supported")
    assert res.exit_code == 1 and "evaluation set is full" in res.output
