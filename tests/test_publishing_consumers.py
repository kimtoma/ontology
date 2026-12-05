# SPDX-License-Identifier: MIT
"""Publish approval, consumers: with approval on, everything a consumer reads (the default
view, the playground, agent tokens, exports, evaluation) is the published revision; a
never-published candidate is invisible to it. With approval off nothing changes."""

from __future__ import annotations

import json
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ontology import model_route, publishing
from ontology.config import Settings
from ontology.ontology import model as merged
from ontology.store.db import Store
from ontology.structured.semantic import TermInfo
from ontology.web import app as web
from ontology.web import eval_api
from tests.test_agent_api import REST, _auth, _rpc, _tool
from tests.test_verify import FakeLLM, _say
from tests.test_web_api import _seed_snapshot, _snapshot

API = "/api"
MARK = "ZetaMarker"


def _export(settings: Settings, rev: int) -> None:
    d = Path(settings.exports_dir) / "default" / f"r{rev:04d}"
    d.mkdir(parents=True)
    (d / "report.md").write_text(f"# r{rev}\n", "utf-8")


@pytest.fixture
def env(isolated_env):
    """Project with r1 (published) and r2 (a candidate holding the concept ZetaMarker),
    approval ON; export folders for both; an unpinned agent token."""
    settings = Settings.from_env()
    _seed_snapshot(settings)  # r1
    store = Store.for_home(settings.home)
    view = store.project()
    store.set_publish_approval(True, by="root")  # r1 is published history now
    snap = _snapshot()
    snap.terms.append(TermInfo("t-z", MARK, "제타", tables=[], attributes=[]))
    run = view.create_run(kind="build", source_id=None)
    view.update_run(run.id, status="succeeded")
    view.save_snapshot(run.id, merged.build(settings.workspace, structured=[snap]))  # r2
    _export(settings, 1)
    _export(settings, 2)
    with TestClient(web.create_app(settings)) as c:
        made = c.post(f"{API}/agent/tokens", json={"name": "t"}).json()
        yield c, settings, store, made["token"]


def _off(store: Store) -> None:
    store.set_publish_approval(False, by="root")


def _ok(c, path, **params):
    resp = c.get(f"{API}{path}", params=params)
    assert resp.status_code == 200, (path, resp.text)
    return resp.json()


def _clean(body) -> None:
    assert MARK not in json.dumps(body, ensure_ascii=False), body


def _data(res):
    assert res["isError"] is False, res
    return res["structuredContent"]


def _err(res):
    assert res["isError"] is True, res
    return json.loads(res["content"][0]["text"])


# --- the default view ------------------------------------------------------------------


def test_default_reads_serve_the_published_revision(env):
    c, *_ = env
    for path in (
        "/ontology",
        "/ontology/concepts",
        "/ontology/graph",
        "/ontology/quality",
        "/ontology/trust",
        "/ontology/graph/tree",
        "/ontology/concepts/term-t-c",
    ):
        body = _ok(c, path)
        _clean(body)
        if "revision" in body:
            assert body["revision"] == 1, path
    assert _ok(c, "/ontology/concepts", q=MARK)["total"] == 0
    missing = c.get(f"{API}/ontology/concepts/term-t-z")
    assert missing.status_code == 404 and missing.json()["error"] == "unknown_concept"


def test_people_can_still_preview_a_candidate_explicitly(env):
    c, *_ = env
    assert _ok(c, "/ontology", revision=2)["revision"] == 2
    assert _ok(c, "/ontology/concepts", q=MARK, revision=2)["total"] == 1
    assert _ok(c, "/ontology/concepts/term-t-z", revision=2)["id"] == "term-t-z"


def test_diff_default_and_review_inbox_stay_on_the_latest(env):
    c, *_ = env
    body = _ok(c, "/ontology/diff")
    assert body["to"] == 2 and body["from"] == 1
    assert [n["name"] for n in body["classes"]["added"]] == [MARK]
    assert _ok(c, "/review")["revision"] == 2


def test_verify_console_reads_the_published_revision(env):
    c, *_ = env
    resp = c.post(f"{API}/verify", json={"statement": MARK})
    assert resp.status_code == 200 and resp.json()["revision"] == 1
    _clean(resp.json())


def test_sparql_serves_the_published_graph(env):
    c, *_ = env
    q = f'SELECT ?s WHERE {{ ?s ?p ?o . FILTER(CONTAINS(STR(?s), "t-z") || CONTAINS(STR(?o), "{MARK}")) }}'
    resp = c.post(f"{API}/playground/sparql", json={"query": q})
    assert resp.status_code == 200, resp.text
    assert resp.json()["revision"] == 1 and resp.json()["rows"] == []


def test_playground_scope_is_the_published_revision(env):
    c, *_ = env
    revision, model = c.app.state.api.latest_model()
    assert revision == 1
    assert MARK not in {x.label for x in model.classes.values()}


# --- revision rows and the project row -------------------------------------------------


def test_people_rows_carry_the_flags_only_while_approval_is_on(env):
    c, _, store, _ = env
    rows = {r["revision"]: r for r in _ok(c, "/ontology/revisions")["revisions"]}
    assert rows[1]["published"] is True and rows[1]["was_published"] is True
    assert rows[2]["candidate"] is True and rows[2]["published"] is False
    assert rows[2]["was_published"] is False and "created_by" in rows[2]
    proj = c.get(f"{API}/projects").json()["projects"][0]
    assert proj["publish_approval"] is True
    assert (proj["published_revision"], proj["candidate_revision"]) == (1, 2)
    _off(store)
    rows = _ok(c, "/ontology/revisions")["revisions"]
    for r in rows:
        assert not {"published", "candidate", "was_published", "created_by"} & set(r)
    proj = c.get(f"{API}/projects").json()["projects"][0]
    assert not {"publish_approval", "published_revision", "candidate_revision"} & set(proj)


# --- agents ----------------------------------------------------------------------------


def test_every_agent_tool_answers_from_the_published_revision(env):
    c, _, _, t = env
    calls = [
        ("get_ontology_summary", {}),
        ("search_concepts", {"query": MARK}),
        ("search_concepts", {"query": ""}),
        ("get_concept", {"id": "term-t-c"}),
        ("verify_claim", {"statement": MARK}),
        ("sparql_query", {"query": "SELECT ?s WHERE { ?s ?p ?o } LIMIT 500"}),
        ("list_revisions", {}),
        ("list_exports", {}),
    ]
    llm = FakeLLM(lambda msgs: _say("not_found", explanation="nothing"))
    c.app.state.api.verify_llm_factory = lambda: llm
    for name, args in calls:
        res = _tool(c, t, name, args)
        body = _data(res)
        _clean(body)
        assert body["revision"] == 1, name
        assert body.get("basis", {}).get("revision", 1) == 1, name
    assert _data(_tool(c, t, "search_concepts", {"query": MARK}))["total"] == 0
    revs = _data(_tool(c, t, "list_revisions"))
    assert [r["revision"] for r in revs["revisions"]] == [1]
    assert not {"published", "candidate", "was_published", "created_by"} & set(revs["revisions"][0])
    exports = _data(_tool(c, t, "list_exports"))
    assert [e["revision"] for e in exports["exports"]] == [1]


def test_agent_rest_mirrors_the_tools_and_hides_the_candidate(env):
    c, _, _, t = env
    h = _auth(t)
    for path in ("/ontology", "/concepts", "/revisions", "/exports", "/concepts/term-t-c"):
        resp = c.get(f"{REST}{path}", headers=h)
        assert resp.status_code == 200, path
        _clean(resp.json())
    assert c.get(f"{REST}/ontology", headers=h).json()["revision"] == 1


def test_agent_instructions_name_the_published_revision_only(env):
    c, _, _, t = env
    text = _rpc(c, t, "initialize", {})["result"]["instructions"]
    assert "r1" in text and "r2" not in text


def test_explicit_agent_request_for_a_candidate_is_an_unknown_revision(env):
    c, _, _, t = env
    asked = _err(_tool(c, t, "get_ontology_summary", {"revision": 2}))
    absent = _err(_tool(c, t, "get_ontology_summary", {"revision": 9}))
    assert asked["error"] == absent["error"] == "unknown_revision"
    assert asked["detail"].replace("2", "9") == absent["detail"]
    assert _data(_tool(c, t, "get_ontology_summary", {"revision": 1}))["revision"] == 1
    rest = c.get(f"{REST}/ontology", params={"revision": 2}, headers=_auth(t))
    assert rest.status_code == 404 and rest.json()["error"] == "unknown_revision"


def test_a_pin_to_a_candidate_is_refused_and_a_pin_to_history_works(env):
    c, *_ = env
    refused = c.post(f"{API}/agent/tokens", json={"name": "p", "revision_pin": 2})
    assert refused.status_code == 404 and refused.json()["error"] == "unknown_revision"
    ok = c.post(f"{API}/agent/tokens", json={"name": "p", "revision_pin": 1})
    assert ok.status_code == 201


def test_a_pre_existing_pin_to_a_candidate_serves_nothing(env):
    c, settings, store, _ = env
    raw, _ = store.project().agent_tokens().create("late", revision_pin=2)
    res = _tool(c, raw, "get_ontology_summary")
    assert _err(res)["error"] == "unknown_revision"
    assert _data(_tool(c, raw, "list_revisions"))["revisions"] == []


def test_agent_export_zip_of_a_candidate_is_not_there(env):
    c, _, _, t = env
    ok = c.get(f"{REST}/exports/r0001.zip", headers=_auth(t))
    assert ok.status_code == 200
    assert zipfile.ZipFile(BytesIO(ok.content)).namelist() == ["r0001/report.md"]
    for rev in ("r0002", "2"):
        hidden = c.get(f"{REST}/exports/{rev}.zip", headers=_auth(t))
        absent = c.get(f"{REST}/exports/r0009.zip", headers=_auth(t))
        assert hidden.status_code == absent.status_code == 404
        assert hidden.json()["error"] == absent.json()["error"] == "unknown_export"
    # people with exports.read still download a candidate's export (preview)
    assert c.get(f"{API}/exports/r0002.zip").status_code == 200


def test_basis_is_judged_as_before_and_names_no_candidate(env, monkeypatch):
    c, _, _, t = env
    rows = [{"name": "hanbit", "stale": False, "last_built_at": "2999-01-01T00:00:00+00:00"}]
    monkeypatch.setattr(
        c.app.state.api, "freshness", lambda refresh=False, project=None: (rows, 0.0)
    )
    body = _data(_tool(c, t, "get_ontology_summary"))
    # a source rebuilt after the published revision was made: stale, exactly as with approval
    # off (the old pin "no hint" judged against the published revision and called it fresh)
    assert body["basis"]["revision"] == 1 and body["basis"]["stale_sources"] == ["hanbit"]
    assert "2" not in {str(v) for v in body["basis"].values()}


def test_a_decision_applied_into_a_candidate_shows_as_pending_on_the_published_concept(env):
    c, _, store, t = env
    from ontology.store.decisions import Decision, DecisionStore

    ds = DecisionStore(store.project())
    ds.put(Decision("alias", "t-c|a", "accept", decided_at="2026-01-01T00:00:00+00:00"))
    ds.put(Decision("alias", "t-c|b", "accept", decided_at="2026-01-01T00:00:00+00:00"))
    ds.put(Decision("alias", "t-c|c", "accept", decided_at="2026-01-01T00:00:00+00:00"))
    by_key = {d.subject_key: d for d in ds.list("alias")}
    ds.mark_applied([by_key["t-c|b"]], 1)
    ds.mark_applied([by_key["t-c|c"]], 2)
    body = _data(_tool(c, t, "get_concept", {"id": "term-t-c"}))
    # pending + applied r1 + (applied into the unserved r2) shown as still pending
    rows = {d["alias"]: d["applied_revision"] for d in body["decisions"]}
    assert rows == {"a": None, "b": 1, "c": None}
    people = _ok(c, "/ontology/concepts/term-t-c", revision=2)
    assert sorted(d["alias"] for d in people["decisions"]) == ["a", "b", "c"]


# --- nothing served yet ----------------------------------------------------------------


def test_approval_on_with_nothing_published_serves_nothing(isolated_env):
    settings = Settings.from_env()
    store = Store.for_home(settings.home)
    store.set_publish_approval(True, by="root")  # no revision yet: nothing published
    view = store.project()
    run = view.create_run(kind="build", source_id=None)
    view.save_snapshot(run.id, merged.build(settings.workspace, structured=[_snapshot()]))
    with TestClient(web.create_app(settings)) as c:
        assert c.get(f"{API}/ontology").json()["error"] == "no_snapshot"
        assert c.get(f"{API}/ontology/concepts").json()["error"] == "no_snapshot"
        assert c.get(f"{API}/ontology", params={"revision": 1}).status_code == 200
        t = c.post(f"{API}/agent/tokens", json={"name": "t"}).json()["token"]
        assert _err(_tool(c, t, "get_ontology_summary"))["error"] == "no_snapshot"
        assert (
            "No ontology has been built yet."
            in _rpc(c, t, "initialize", {})["result"]["instructions"]
        )
        assert _data(_tool(c, t, "list_revisions"))["revisions"] == []
        assert _data(_tool(c, t, "list_revisions"))["revision"] is None


# --- exports, evaluation, grade routing ------------------------------------------------


def test_export_default_is_the_published_revision(env, monkeypatch):
    _, settings, store, _ = env
    from ontology.engine import export_job

    seen = []
    monkeypatch.setattr(
        export_job, "_run_export_held", lambda **kw: seen.append(kw["snapshot"].revision)
    )
    export_job.run_export(store.project(), settings)
    export_job.run_export(store.project(), settings, revision=2)  # a person's explicit ask
    assert seen == [1, 2]
    _off(store)
    export_job.run_export(store.project(), settings)
    assert seen == [1, 2, 2]


def test_manual_eval_scores_the_published_revision(env, monkeypatch):
    c, _, store, _ = env
    started = []
    monkeypatch.setattr(eval_api, "execute", lambda *a, **k: started.append(a[3]))
    resp = c.post(f"{API}/eval/items", json={"claim": MARK, "expected": "not_found"})
    assert resp.status_code == 201, resp.text
    run = c.post(f"{API}/eval/runs")
    assert run.status_code == 202, run.text
    import time

    for _ in range(100):
        if started:
            break
        time.sleep(0.02)
    assert started == [1]


def test_consumer_grade_routing_passes_the_read_revision(env, monkeypatch):
    c, _, store, _ = env
    seen: list[int | None] = []

    def spy(store_, settings, *, project_id=None, revision=None):
        seen.append(revision)
        return ""

    monkeypatch.setattr(model_route, "data_grade", spy)
    c.post(f"{API}/playground/checks/run")  # asks the embedding guard for the grade
    assert seen and set(seen) == {1}
    seen.clear()
    _off(store)
    c.post(f"{API}/playground/checks/run")
    assert seen and set(seen) == {None}  # off: the latest, as always


# --- approval off: identical -----------------------------------------------------------


def test_off_serves_the_latest_everywhere(env):
    c, _, store, t = env
    _off(store)
    assert publishing.served_revision(store.project()) is None
    assert _ok(c, "/ontology")["revision"] == 2
    assert _ok(c, "/ontology/concepts", q=MARK)["total"] == 1
    assert _data(_tool(c, t, "get_ontology_summary"))["revision"] == 2
    assert _data(_tool(c, t, "search_concepts", {"query": MARK}))["total"] == 1
    revs = _data(_tool(c, t, "list_revisions"))
    assert [r["revision"] for r in revs["revisions"]] == [2, 1]
    assert not {"published", "candidate", "was_published", "created_by"} & set(revs["revisions"][0])
    assert [e["revision"] for e in _data(_tool(c, t, "list_exports"))["exports"]] == [2, 1]
    text = _rpc(c, t, "initialize", {})["result"]["instructions"]
    assert "The latest revision is r2" in text
    assert c.get(f"{REST}/exports/r0002.zip", headers=_auth(t)).status_code == 200
    assert c.post(f"{API}/agent/tokens", json={"name": "p", "revision_pin": 2}).status_code == 201
    assert _ok(c, "/ontology/diff")["to"] == 2
