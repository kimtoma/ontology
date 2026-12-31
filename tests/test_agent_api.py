# SPDX-License-Identifier: MIT
"""Outside-agent access (``ontology/web/agent_api.py``): bearer tokens, the MCP
endpoint (``POST /mcp``), the REST API under ``/agent/v1`` and the token management
routes under ``/api/agent``."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ontology.config import Settings
from ontology.ontology import model as merged
from ontology.store.agent_tokens import AgentTokens
from ontology.store.db import Store
from ontology.web import agent_api
from ontology.web import app as web
from tests.test_web_api import _seed_snapshot, _snapshot

MCP = "/mcp"
REST = "/agent/v1"


@pytest.fixture
def agent(isolated_env):
    """A service with snapshot r1 (documents + structured) and r2 (Terms only), an export
    folder for r1, and one token (no pin, no expiry)."""
    settings = Settings.from_env()
    _seed_snapshot(settings)
    Store.for_home(settings.home).save_snapshot(
        "r2", merged.build(settings.workspace, structured=[_snapshot()])
    )
    rev_dir = Path(settings.exports_dir) / "default" / "r0001"  # exports/<project slug>/
    (rev_dir / "okf").mkdir(parents=True)
    (rev_dir / "report.md").write_text("# 보고서\n", "utf-8")
    (rev_dir / "okf" / "index.md").write_text("---\nokf_version: '0.2'\n---\n", "utf-8")
    with TestClient(web.create_app(settings)) as c:
        made = c.post("/api/agent/tokens", json={"name": "claude code"}).json()
        yield c, settings, made


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _rpc(c, token, method, params=None, mid=1):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        msg["params"] = params
    resp = c.post(MCP, json=msg, headers=_auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _tool(c, token, name, args=None):
    body = _rpc(c, token, "tools/call", {"name": name, "arguments": args or {}})
    return body["result"]


# --- tokens ------------------------------------------------------------------------------


def test_token_is_shown_once_and_only_its_hash_is_stored(agent):
    c, settings, made = agent
    token = made["token"]
    assert token.startswith("aok_") and len(token) > 40
    assert made["record"]["name"] == "claude code" and made["record"]["status"] == "active"
    assert made["record"]["revision_pin"] is None and made["record"]["expires_at"] is None
    db = sqlite3.connect(Path(settings.home) / "ontology.db")
    rows = db.execute("SELECT token_hash FROM agent_tokens").fetchall()
    assert rows == [(hashlib.sha256(token.encode()).hexdigest(),)]
    dump = "\n".join(db.iterdump())
    assert token not in dump and token[4:] not in dump
    listed = c.get("/api/agent/tokens").json()["tokens"]
    assert [t["id"] for t in listed] == [made["record"]["id"]]
    assert all("token" not in t and "token_hash" not in t for t in listed)
    assert token not in json.dumps(listed)


def test_create_validates_like_the_other_routes(agent):
    c, _, _ = agent
    for body in ({}, {"name": ""}, {"name": "x", "expires_days": 7}, {"name": "x", "y": 1}):
        resp = c.post("/api/agent/tokens", json=body)
        assert resp.status_code == 400 and resp.json()["error"] == "invalid_request", body
    resp = c.post("/api/agent/tokens", json={"name": "x", "revision_pin": 9})
    assert resp.status_code == 404 and resp.json()["error"] == "unknown_revision"
    made = c.post(
        "/api/agent/tokens", json={"name": "pinned", "revision_pin": 1, "expires_days": 30}
    ).json()
    assert made["record"]["revision_pin"] == 1 and made["record"]["expires_at"]
    assert c.delete("/api/agent/tokens/nope").status_code == 404


@pytest.mark.parametrize("header", [None, "Bearer", "Bearer aok_wrong", "Basic abc", "aok_x"])
def test_unauthorized_without_a_valid_token_even_from_localhost(agent, header):
    c, _, _ = agent
    headers = {"Authorization": header} if header else {}
    for method, path in (
        ("POST", MCP),
        ("GET", f"{REST}/revisions"),
        ("GET", f"{REST}/ontology"),
        ("GET", f"{REST}/concepts?limit=abc"),  # auth comes before validation
        ("POST", f"{REST}/sparql"),
        ("GET", f"{REST}/exports/1.zip"),
        ("POST", f"{REST}/proposals/claim"),
    ):
        for host in ("127.0.0.1:7800", "localhost"):
            resp = c.request(method, path, headers={**headers, "host": host}, json={})
            assert resp.status_code == 401, (method, path, header)
            assert resp.json()["error"] == "unauthorized"
            assert resp.headers["www-authenticate"].startswith("Bearer")
    # OpenAPI metadata is public (no tenant data)
    spec = c.get(f"{REST}/openapi.json", headers={**headers, "host": "127.0.0.1:7800"})
    assert spec.status_code == 200
    assert spec.json()["openapi"] == "3.1.0"


def test_revoked_and_expired_tokens_are_refused(agent):
    c, settings, made = agent
    token, tid = made["token"], made["record"]["id"]
    assert c.get(f"{REST}/revisions", headers=_auth(token)).status_code == 200
    revoked = c.delete(f"/api/agent/tokens/{tid}").json()
    assert revoked["status"] == "revoked" and revoked["revoked_at"]
    assert c.get(f"{REST}/revisions", headers=_auth(token)).status_code == 401
    assert c.post(f"/api/agent/tokens/{tid}/rotate").status_code == 409
    # history kept, the hash cleared
    db = sqlite3.connect(Path(settings.home) / "ontology.db")
    assert db.execute("SELECT token_hash FROM agent_tokens").fetchall() == [(None,)]
    assert c.get("/api/agent/tokens").json()["tokens"][0]["status"] == "revoked"

    other = c.post("/api/agent/tokens", json={"name": "short", "expires_days": 30}).json()
    assert c.get(f"{REST}/revisions", headers=_auth(other["token"])).status_code == 200
    db.execute(
        "UPDATE agent_tokens SET expires_at = '2000-01-01T00:00:00+00:00' WHERE id = ?",
        (other["record"]["id"],),
    )
    db.commit()
    assert c.get(f"{REST}/revisions", headers=_auth(other["token"])).status_code == 401
    listed = {t["id"]: t for t in c.get("/api/agent/tokens").json()["tokens"]}
    assert listed[other["record"]["id"]]["status"] == "expired"


def test_rotate_kills_the_old_token(agent):
    c, _, made = agent
    old, tid = made["token"], made["record"]["id"]
    rotated = c.post(f"/api/agent/tokens/{tid}/rotate").json()
    new = rotated["token"]
    assert new != old and new.startswith("aok_") and rotated["record"]["id"] == tid
    assert c.get(f"{REST}/revisions", headers=_auth(old)).status_code == 401
    assert c.get(f"{REST}/revisions", headers=_auth(new)).status_code == 200


def test_migration_v7_upgrades_a_v6_store(tmp_path):
    from ontology.store.db import MIGRATIONS

    path = tmp_path / "ontology.db"
    Store(path)
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE agent_calls")
        conn.execute("DROP TABLE agent_tokens")
        conn.execute("DELETE FROM schema_version WHERE version > 6")
    store = Store(path)
    assert store.schema_version() == MIGRATIONS[-1][0] >= 7
    raw, rec = AgentTokens(store).create("x")
    assert AgentTokens(store).lookup(raw).id == rec.id


def test_store_lookup_compares_hashes(isolated_env):
    store = Store.for_home(Settings.from_env().home)
    tokens = AgentTokens(store)
    raw, rec = tokens.create("x")
    assert tokens.lookup(raw).id == rec.id
    assert tokens.lookup(raw + "x") is None and tokens.lookup("") is None


# --- MCP ---------------------------------------------------------------------------------


def test_mcp_initialize_ping_and_tools_list(agent):
    c, _, made = agent
    init = _rpc(c, made["token"], "initialize", {"protocolVersion": "2025-06-18"})
    res = init["result"]
    assert init["jsonrpc"] == "2.0" and init["id"] == 1
    assert res["protocolVersion"] == "2025-06-18"
    assert res["capabilities"] == {"tools": {"listChanged": False}}
    assert res["serverInfo"]["name"] == "ontology"
    assert "r2" in res["instructions"] and "read-only" in res["instructions"]
    assert _rpc(c, made["token"], "ping")["result"] == {}
    tools = _rpc(c, made["token"], "tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == [
        "list_revisions",
        "get_ontology_summary",
        "search_concepts",
        "get_concept",
        "verify_claim",
        "sparql_query",
        "list_exports",
    ]
    assert all(
        t["description"]
        and t["inputSchema"]["type"] == "object"
        and t["annotations"]["readOnlyHint"] is True
        and t["annotations"]["destructiveHint"] is False
        for t in tools
    )
    propose = c.post(
        "/api/agent/tokens", json={"name": "proposer", "scopes": ["read", "propose"]}
    ).json()
    propose_tools = _rpc(c, propose["token"], "tools/list")["result"]["tools"]
    assert [t["name"] for t in propose_tools] == [
        "list_revisions",
        "get_ontology_summary",
        "search_concepts",
        "get_concept",
        "verify_claim",
        "sparql_query",
        "list_exports",
        "propose_claim",
        "report_conflict",
    ]
    by_name = {t["name"]: t for t in propose_tools}
    assert by_name["propose_claim"]["annotations"]["readOnlyHint"] is False
    assert by_name["report_conflict"]["annotations"]["readOnlyHint"] is False


def test_mcp_tools_call_every_tool(agent):
    c, _, made = agent
    t = made["token"]

    def data(name, args=None):
        res = _tool(c, t, name, args)
        assert res["isError"] is False, res
        assert json.loads(res["content"][0]["text"]) == res["structuredContent"]
        assert "revision" in res["structuredContent"]
        return res["structuredContent"]

    revs = data("list_revisions")
    assert revs["revision"] == 2 and [r["revision"] for r in revs["revisions"]] == [2, 1]
    summary = data("get_ontology_summary")
    assert summary["revision"] == 2 and summary["workspace"] == "default"
    assert data("get_ontology_summary", {"revision": 1})["revision"] == 1
    found = data("search_concepts", {"query": "계약서", "revision": 1})
    assert [i["name"] for i in found["items"]] == ["Contracts"] and found["total"] == 1
    assert len(data("search_concepts", {"query": "", "limit": 1, "revision": 1})["items"]) == 1
    rules = data("search_concepts", {"query": "", "kind": "rule", "revision": 1})
    assert [i["name"] for i in rules["items"]] == ["승인 기준"]
    one = data("get_concept", {"id": "term-t-c"})
    assert one["revision"] == 2 and one["id"] == "term-t-c" and "decisions" in one
    by_name = data("get_concept", {"name": "contracts"})
    assert by_name["id"] == "term-t-c"
    by_synonym = data("get_concept", {"name": "계약서", "revision": 1})
    assert by_synonym["id"] == "term-t-c" and by_synonym["evidence"]
    ask = data("sparql_query", {"query": "ASK { ?s a owl:Class }"})
    assert ask["revision"] == 2 and ask["boolean"] is True
    exports = data("list_exports")
    assert exports["revision"] == 2 and [e["revision"] for e in exports["exports"]] == [1]


def test_mcp_domain_errors_are_tool_errors(agent):
    c, _, made = agent
    t = made["token"]
    for name, args, code in (
        ("get_concept", {"id": "term-nope"}, "unknown_concept"),
        ("get_concept", {"name": "없는 개념"}, "unknown_concept"),
        ("get_concept", {}, "invalid_arguments"),
        ("get_concept", {"id": "../x"}, "invalid_concept_id"),
        ("search_concepts", {"query": "x", "limit": 51}, "invalid_arguments"),
        ("search_concepts", {"query": "x", "bogus": 1}, "invalid_arguments"),
        ("get_ontology_summary", {"revision": 9}, "unknown_revision"),
        ("sparql_query", {"query": "SELECT * WHERE {"}, "sparql_syntax"),
        ("sparql_query", {"query": "INSERT DATA { <urn:a> <urn:b> <urn:c> }"}, "sparql_syntax"),
    ):
        res = _tool(c, t, name, args)
        assert res["isError"] is True, (name, args)
        assert json.loads(res["content"][0]["text"])["error"] == code, (name, args, res)
    unknown = _rpc(c, t, "tools/call", {"name": "drop_everything", "arguments": {}})
    assert unknown["error"]["code"] == -32602


def test_mcp_batches_notifications_and_protocol_errors(agent):
    c, _, made = agent
    h = _auth(made["token"])
    batch = [
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": "b", "method": "tools/list"},
    ]
    out = c.post(MCP, json=batch, headers=h).json()
    assert [m["id"] for m in out] == [1, "b"] and "tools" in out[1]["result"]
    note = c.post(MCP, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=h)
    assert note.status_code == 202 and note.content == b""
    only_notes = c.post(MCP, json=batch[1:2], headers=h)
    assert only_notes.status_code == 202 and only_notes.content == b""
    bad = c.post(MCP, content=b"{not json", headers={**h, "content-type": "application/json"})
    assert bad.status_code == 200 and bad.json()["error"]["code"] == -32700
    assert bad.json()["id"] is None
    missing = _rpc(c, made["token"], "resources/list")
    assert missing["error"]["code"] == -32601
    assert c.post(MCP, json=[], headers=h).json()["error"]["code"] == -32600
    assert c.post(MCP, json=[1], headers=h).json()[0]["error"]["code"] == -32600


def test_mcp_only_takes_post(agent):
    c, _, made = agent
    for method in ("GET", "PUT", "DELETE"):
        resp = c.request(method, MCP, headers=_auth(made["token"]))
        assert resp.status_code == 405 and resp.headers["allow"] == "POST"


# --- revision pin ------------------------------------------------------------------------


def test_revision_pin_is_enforced(agent):
    c, _, _ = agent
    pinned = c.post("/api/agent/tokens", json={"name": "pin", "revision_pin": 1}).json()
    t = pinned["token"]
    assert _tool(c, t, "get_ontology_summary")["structuredContent"]["revision"] == 1
    assert _tool(c, t, "get_ontology_summary", {"revision": 1})["isError"] is False
    refused = _tool(c, t, "get_ontology_summary", {"revision": 2})
    assert refused["isError"] is True
    assert json.loads(refused["content"][0]["text"])["error"] == "revision_pinned"
    revs = _tool(c, t, "list_revisions")["structuredContent"]
    assert revs["revision"] == 1 and [r["revision"] for r in revs["revisions"]] == [1]
    found = _tool(c, t, "search_concepts", {"query": "계약서"})["structuredContent"]
    assert found["revision"] == 1 and found["total"] == 1  # r2 has no synonyms from documents
    assert _tool(c, t, "sparql_query", {"query": "ASK {}"})["structuredContent"]["revision"] == 1
    init = _rpc(c, t, "initialize", {})["result"]
    assert "pinned to r1" in init["instructions"]
    rest = c.get(f"{REST}/ontology", params={"revision": 2}, headers=_auth(t))
    assert rest.status_code == 403 and rest.json()["error"] == "revision_pinned"
    assert c.get(f"{REST}/exports/1.zip", headers=_auth(t)).status_code == 200
    other_zip = c.get(f"{REST}/exports/2.zip", headers=_auth(t))
    assert other_zip.status_code == 403 and other_zip.json()["error"] == "revision_pinned"


# --- REST --------------------------------------------------------------------------------


def test_rest_mirrors_the_mcp_tools(agent):
    c, _, made = agent
    t, h = made["token"], _auth(made["token"])

    def same(path, tool, args=None, params=None):
        rest = c.get(f"{REST}{path}", params=params or {}, headers=h)
        assert rest.status_code == 200, rest.text
        assert rest.json() == _tool(c, t, tool, args)["structuredContent"]

    same("/revisions", "list_revisions")
    same("/ontology", "get_ontology_summary")
    same("/ontology", "get_ontology_summary", {"revision": 1}, {"revision": 1})
    same(
        "/concepts",
        "search_concepts",
        {"query": "계약", "limit": 3, "revision": 1},
        {"q": "계약", "limit": 3, "revision": 1},
    )
    same("/concepts/term-t-c", "get_concept", {"id": "term-t-c"})
    same("/exports", "list_exports")
    sparql = c.post(f"{REST}/sparql", json={"query": "ASK { ?s a owl:Class }"}, headers=h)
    assert sparql.status_code == 200
    assert (
        sparql.json()
        == _tool(c, t, "sparql_query", {"query": "ASK { ?s a owl:Class }"})["structuredContent"]
    )
    missing = c.get(f"{REST}/concepts/term-nope", headers=h)
    assert missing.status_code == 404 and missing.json()["error"] == "unknown_concept"
    bad = c.get(f"{REST}/concepts", params={"limit": "abc"}, headers=h)
    assert bad.status_code == 400 and bad.json()["error"] == "invalid_arguments"
    syntax = c.post(f"{REST}/sparql", json={"query": "SELECT * WHERE {"}, headers=h)
    assert syntax.status_code == 400 and syntax.json()["error"] == "sparql_syntax"


def test_zip_via_token(agent):
    c, _, made = agent
    resp = c.get(f"{REST}/exports/r0001.zip", headers=_auth(made["token"]))
    assert resp.status_code == 200 and resp.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
    assert sorted(names) == ["r0001/okf/index.md", "r0001/report.md"]
    assert c.get(f"{REST}/exports/7.zip", headers=_auth(made["token"])).status_code == 404
    # the UI route still answers the same zip
    assert c.get("/api/exports/1.zip").content == resp.content


def test_openapi_lists_only_agent_routes(agent):
    c, _, made = agent
    spec = c.get(f"{REST}/openapi.json", headers=_auth(made["token"])).json()
    assert spec["openapi"].startswith("3.")
    assert set(spec["paths"]) == {
        f"{REST}/revisions",
        f"{REST}/ontology",
        f"{REST}/concepts",
        f"{REST}/concepts/{{concept_id}}",
        f"{REST}/verify",
        f"{REST}/sparql",
        f"{REST}/exports",
        f"{REST}/exports/{{rev}}.zip",
        f"{REST}/proposals/claim",
        f"{REST}/proposals/conflict",
    }
    assert spec["components"]["securitySchemes"]["bearer"]["scheme"] == "bearer"
    # the agent routes stay out of the service's own schema
    main = c.get("/openapi.json").json()["paths"]
    assert not any(p.startswith(("/agent", "/mcp")) for p in main)


# --- limits, usage, logs -----------------------------------------------------------------


def test_rate_limit_per_token(agent, monkeypatch):
    c, _, made = agent
    monkeypatch.setenv("ONTOLOGY_AGENT_RATE_PER_MIN", "3")
    other = c.post("/api/agent/tokens", json={"name": "other"}).json()["token"]
    for _ in range(3):
        assert c.get(f"{REST}/revisions", headers=_auth(made["token"])).status_code == 200
    limited = c.get(f"{REST}/revisions", headers=_auth(made["token"]))
    assert limited.status_code == 429 and limited.json()["error"] == "rate_limited"
    assert 1 <= int(limited.headers["retry-after"]) <= 60
    assert (
        c.post(
            MCP, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=_auth(made["token"])
        ).status_code
        == 429
    )
    assert c.get(f"{REST}/revisions", headers=_auth(other)).status_code == 200


def test_body_cap(agent):
    c, _, made = agent
    big = b'{"query": "' + b"x" * (agent_api.MAX_BODY_BYTES + 10) + b'"}'
    for path in (MCP, f"{REST}/sparql"):
        resp = c.post(
            path, content=big, headers={**_auth(made["token"]), "content-type": "application/json"}
        )
        assert resp.status_code == 413 and resp.json()["error"] == "too_large", path


def test_calls_are_recorded_and_summarised(agent):
    c, _, made = agent
    t = made["token"]
    _tool(c, t, "list_revisions")
    _tool(c, t, "get_concept", {"id": "term-nope"})
    c.get(f"{REST}/ontology", headers=_auth(t))
    _rpc(c, t, "tools/list")  # not a tool call
    usage = c.get("/api/agent/usage").json()
    assert usage["total"] == 3 and usage["ok"] == 2
    by_tool = {r["tool"]: r for r in usage["by_tool"]}
    assert by_tool["get_concept"] == {**by_tool["get_concept"], "calls": 1, "ok": 0}
    assert by_tool["get_ontology_summary"]["calls"] == 1
    assert sum(d["calls"] for d in usage["by_day"]) == 3
    tok = usage["by_token"][0]
    assert tok["token_id"] == made["record"]["id"] and tok["calls"] == 3
    assert tok["name"] == "claude code" and tok["by_surface"] == {"mcp": 2, "rest": 1}
    listed = c.get("/api/agent/tokens").json()["tokens"][0]
    assert listed["last_used_at"]


def test_calls_are_pruned(isolated_env, monkeypatch):
    from ontology.store import agent_tokens

    monkeypatch.setattr(agent_tokens, "MAX_CALLS", 5)
    tokens = AgentTokens(Store.for_home(Settings.from_env().home))
    _, rec = tokens.create("x")
    for i in range(12):
        tokens.record_call(rec.id, "rest", f"t{i}", True, 1)
    assert tokens.usage()["total"] == 5
    assert {r["tool"] for r in tokens.usage()["by_tool"]} == {f"t{i}" for i in range(7, 12)}


def test_tools_route_for_the_ui(agent):
    c, _, _ = agent
    body = c.get("/api/agent/tools").json()
    assert [t["name"] for t in body["tools"]][0] == "list_revisions"
    assert body["mcp_path"] == "/mcp" and body["rest_base"] == "/agent/v1"
    assert all("inputSchema" in t for t in body["tools"])


def test_authorization_never_lands_in_logs(agent, caplog):
    c, _, made = agent
    t = made["token"]
    caplog.set_level(logging.DEBUG)
    _tool(c, t, "list_revisions")
    _tool(c, t, "get_concept", {"id": "term-nope"})
    c.get(f"{REST}/ontology", headers=_auth(t))
    c.get(f"{REST}/ontology", headers=_auth(t + "x"))
    c.post("/api/agent/tokens/" + made["record"]["id"] + "/rotate")
    text = "\n".join(f"{r.getMessage()} {r.args!r} {r.__dict__!r}" for r in caplog.records)
    assert t not in text and t[4:] not in text and "Bearer aok_" not in text


def test_the_host_guard_still_covers_the_agent_routes(agent):
    c, _, made = agent
    resp = c.get(f"{REST}/revisions", headers={**_auth(made["token"]), "host": "evil.example"})
    assert resp.status_code == 403 and resp.json()["error"] == "forbidden_host"
    cross = c.post(
        MCP,
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={**_auth(made["token"]), "origin": "https://evil.example"},
    )
    assert cross.status_code == 403


# --- review fixes: batches, nesting, pinned history, buckets ----------------------------


def _call_msg(mid, name="list_revisions"):
    return {
        "jsonrpc": "2.0",
        "id": mid,
        "method": "tools/call",
        "params": {"name": name, "arguments": {}},
    }


def test_batch_tool_calls_are_charged_to_the_rate_limit(agent, monkeypatch):
    c, _, made = agent
    monkeypatch.setenv("ONTOLOGY_AGENT_RATE_PER_MIN", "2")
    out = c.post(MCP, json=[_call_msg(i) for i in range(5)], headers=_auth(made["token"])).json()
    assert [m["id"] for m in out] == list(range(5))
    results = [m["result"] for m in out]
    assert [r["isError"] for r in results] == [False, False, True, True, True]
    for r in results[2:]:
        assert json.loads(r["content"][0]["text"])["error"] == "rate_limited"
    # the window is spent: the next request is refused before it runs
    assert c.post(MCP, json=_call_msg(9), headers=_auth(made["token"])).status_code == 429


def test_oversized_batch_is_refused(agent):
    c, _, made = agent
    batch = [_call_msg(i) for i in range(agent_api.MAX_BATCH + 1)]
    out = c.post(MCP, json=batch, headers=_auth(made["token"])).json()
    assert out["error"]["code"] == -32600 and "batch" in out["error"]["message"]
    usage = c.get("/api/agent/usage").json()
    assert usage["total"] == 0  # nothing ran


def test_deeply_nested_json_is_a_parse_error(agent):
    c, _, made = agent
    deep = b"[" * 100_000 + b"]" * 100_000
    h = {**_auth(made["token"]), "content-type": "application/json"}
    resp = c.post(MCP, content=deep, headers=h)
    assert resp.status_code == 200 and resp.json()["error"]["code"] == -32700
    rest = c.post(f"{REST}/sparql", content=deep, headers=h)
    assert rest.status_code == 400 and rest.json()["error"] == "invalid_arguments"


def test_pinned_list_revisions_finds_an_old_revision(agent, monkeypatch):
    c, _, _ = agent
    pinned = c.post("/api/agent/tokens", json={"name": "old", "revision_pin": 1}).json()
    real = Store.list_snapshots
    # as if r1 were older than any listing limit
    monkeypatch.setattr(Store, "list_snapshots", lambda self, limit=50: real(self, 1))
    revs = _tool(c, pinned["token"], "list_revisions")["structuredContent"]
    assert [r["revision"] for r in revs["revisions"]] == [1]
    assert revs["revisions"][0]["run_id"] and "counts" in revs["revisions"][0]


def test_rate_buckets_are_dropped_on_rotate_and_revoke(agent):
    c, _, made = agent
    tid = made["record"]["id"]
    service = c.app.state.agent
    assert c.get(f"{REST}/revisions", headers=_auth(made["token"])).status_code == 200
    assert tid in service._hits
    c.post(f"/api/agent/tokens/{tid}/rotate")
    assert tid not in service._hits
    new = c.post(f"/api/agent/tokens/{tid}/rotate").json()["token"]
    assert c.get(f"{REST}/revisions", headers=_auth(new)).status_code == 200
    assert tid in service._hits
    c.delete(f"/api/agent/tokens/{tid}")
    assert tid not in service._hits


# --- evidence: basis and concept status --------------------------------------------------

BASIS_KEYS = {"revision", "revision_created_at", "stale_sources", "stale"}
SCHEMA_FIXTURE = Path(__file__).parent / "fixtures" / "agent_tool_schemas.json"


def test_tool_input_schemas_are_pinned():
    """A tool's arguments are a contract with outside agents: change them on purpose, by
    regenerating tests/fixtures/agent_tool_schemas.json (and the docs that list them)."""
    pinned = json.loads(SCHEMA_FIXTURE.read_text("utf-8"))
    current = {t["name"]: t["inputSchema"] for t in agent_api.TOOLS}
    assert set(current) == set(pinned)  # the tool set (their order: the tools/list test)
    for name, schema in current.items():
        assert schema == pinned[name], f"{name}: input schema changed"


def test_every_read_tool_answers_with_revision_and_basis(agent):
    c, _, made = agent
    t = made["token"]
    calls = [
        ("list_revisions", {}),
        ("get_ontology_summary", {"revision": 1}),
        ("search_concepts", {"query": "계약", "revision": 1}),
        ("get_concept", {"id": "term-t-c", "revision": 1}),
        ("sparql_query", {"query": "ASK { ?s a owl:Class }"}),
        ("list_exports", {}),
    ]
    for name, args in calls:
        data = _tool(c, t, name, args)["structuredContent"]
        basis = data["basis"]
        assert BASIS_KEYS <= set(basis) <= BASIS_KEYS | {"basis_error"}, (name, basis)
        assert basis["revision"] == data["revision"], name
        assert basis["revision_created_at"], name
        assert isinstance(basis["stale_sources"], list) or basis["stale_sources"] is None
        assert basis["stale"] in (True, False, None)
    rest = c.get(f"{REST}/concepts/term-t-c", headers=_auth(t)).json()
    assert rest["basis"]["revision"] == rest["revision"] == 2


def test_basis_names_stale_sources_and_is_cached_per_revision(agent, monkeypatch):
    from ontology.web import freshness as freshness_mod

    c, _, made = agent
    t = made["token"]
    calls = []

    def fake(store, settings):
        calls.append(1)
        return [
            {"name": "hanbit", "stale": True, "state": "stale"},
            {"name": "hanbit-docs", "stale": False, "state": "fresh"},
            {"name": "gone", "stale": True, "state": "never_built"},
        ]

    monkeypatch.setattr(freshness_mod, "freshness", fake)
    first = _tool(c, t, "get_ontology_summary", {"revision": 1})["structuredContent"]["basis"]
    assert first["stale"] is True and first["stale_sources"] == ["hanbit", "gone"]
    assert first["revision"] == 1 and "basis_error" not in first
    again = _tool(c, t, "get_ontology_summary", {"revision": 1})["structuredContent"]["basis"]
    other = _tool(c, t, "get_ontology_summary")["structuredContent"]["basis"]
    assert (
        again == first
        and other["revision"] == 2
        and other["stale_sources"] == first["stale_sources"]
    )
    assert len(calls) == 1  # the freshness is computed once; the basis once per revision


def test_a_freshness_failure_never_breaks_a_tool_call(agent, monkeypatch):
    from ontology.web import freshness as freshness_mod

    c, _, made = agent

    def boom(store, settings):
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(freshness_mod, "freshness", boom)
    res = _tool(c, made["token"], "get_ontology_summary")
    assert res["isError"] is False
    data = res["structuredContent"]
    assert data["workspace"] == "default"
    assert data["basis"]["stale_sources"] is None and data["basis"]["stale"] is None
    assert data["basis"]["basis_error"] == "freshness_failed"
    assert data["basis"]["revision"] == 2 and "database unreachable" not in json.dumps(data)


def test_unreadable_sources_leave_stale_unknown(agent, monkeypatch):
    from ontology.web import freshness as freshness_mod

    c, _, made = agent
    rows = [{"name": "a", "stale": False}, {"name": "b", "stale": None, "state": "unknown"}]
    monkeypatch.setattr(freshness_mod, "freshness", lambda store, settings: rows)
    basis = _tool(c, made["token"], "get_ontology_summary")["structuredContent"]["basis"]
    assert basis["stale"] is None and basis["stale_sources"] == []
    assert basis["basis_error"] == "freshness_unknown"


def test_concepts_carry_status_and_evidence_with_the_document_fingerprint(agent):
    from ontology.store.decisions import Decision

    c, settings, made = agent
    t = made["token"]
    found = _tool(c, t, "search_concepts", {"query": "", "revision": 1})["structuredContent"]
    items = {i["name"]: i for i in found["items"]}
    assert items["Contracts"]["status"] == "table" and items["Customers"]["status"] == "table"
    folded = items["계약"]
    assert folded["status"] == "model_verified" and folded["evidence_count"] == 1
    assert folded["evidence"] == [
        {
            "quote": "계약은 고객과 맺는 약정",
            "verified": True,
            "page": 3,
            "document": "계약관리규정",
            "path": folded["evidence"][0]["path"],
            "sha256": "ab" * 32,
        }
    ]
    assert (
        items["승인 기준"]["status"] == "model_unverified" and items["승인 기준"]["evidence"] == []
    )
    detail = _tool(c, t, "get_concept", {"id": folded["id"], "revision": 1})["structuredContent"]
    assert detail["status"] == "model_verified"
    assert detail["evidence"][0]["sha256"] == "ab" * 32 and detail["evidence"][0]["quote"]
    assert detail["decisions"] == []  # existing fields stay
    # a person's applied decision confirms it, from the revision it was applied to on
    decisions = Store.for_home(settings.home).project().decisions()
    key = folded["id"].removeprefix("concept-")
    decisions.put(Decision("concept", key, "acknowledge", note="ok"))
    pending = _tool(c, t, "get_concept", {"id": folded["id"], "revision": 1})["structuredContent"]
    assert pending["status"] == "model_verified"  # decided, not applied yet
    decisions.mark_applied([decisions.get("concept", key)], 2)
    r1 = _tool(c, t, "get_concept", {"id": folded["id"], "revision": 1})["structuredContent"]
    r2 = _tool(c, t, "get_concept", {"id": folded["id"], "revision": 2})
    assert r1["status"] == "model_verified"  # applied to a later revision than the one served
    assert r2["isError"] is True  # the concept is not in r2 at all (Terms only)
    listed = c.get("/api/ontology/concepts", params={"revision": 1}).json()["items"]
    assert {i["name"]: i["status"] for i in listed}["Contracts"] == "table"
    ui = c.get(f"/api/ontology/concepts/{folded['id']}", params={"revision": 1}).json()
    assert ui["status"] == "model_verified" and ui["evidence"][0]["sha256"] == "ab" * 32


def test_trust_summary_counts_every_concept_by_status(agent):
    c, _settings, _made = agent
    listed = c.get("/api/ontology/concepts", params={"revision": 1, "size": 200}).json()
    summary = c.get("/api/ontology/trust", params={"revision": 1}).json()
    expected = dict.fromkeys(("confirmed", "table", "model_verified", "model_unverified"), 0)
    for item in listed["items"]:
        expected[item["status"]] += 1
    assert summary["revision"] == 1
    assert summary["by_status"] == expected
    assert summary["total"] == listed["total"] == sum(expected.values())
    assert list(summary["by_status"]) == [
        "confirmed",
        "table",
        "model_verified",
        "model_unverified",
    ]


def test_concepts_filter_by_trust_status(agent):
    c, _settings, _made = agent
    summary = c.get("/api/ontology/trust", params={"revision": 1}).json()
    for status, count in summary["by_status"].items():
        page = c.get(
            "/api/ontology/concepts", params={"revision": 1, "size": 200, "status": status}
        ).json()
        assert page["total"] == count
        assert {i["status"] for i in page["items"]} <= {status}
    bad = c.get("/api/ontology/concepts", params={"status": "nope"})
    assert bad.status_code == 400 and bad.json()["error"] == "invalid_status"


def test_applied_decision_confirms_for_the_ui_and_agents(agent):
    from ontology.store.decisions import Decision

    c, settings, made = agent
    t = made["token"]
    listed = c.get("/api/ontology/concepts", params={"revision": 1}).json()["items"]
    rule = next(i for i in listed if i["name"] == "승인 기준")
    assert rule["status"] == "model_unverified" and "evidence" not in rule
    decisions = Store.for_home(settings.home).project().decisions()
    key = rule["id"].removeprefix("concept-")
    decisions.put(Decision("concept", key, "acknowledge"))
    decisions.mark_applied([decisions.get("concept", key)], 1)
    ui = c.get(f"/api/ontology/concepts/{rule['id']}", params={"revision": 1}).json()
    assert ui["status"] == "confirmed"
    agent_view = _tool(c, t, "get_concept", {"id": rule["id"], "revision": 1})
    assert agent_view["structuredContent"]["status"] == "confirmed"
    found = _tool(c, t, "search_concepts", {"query": "승인", "revision": 1})["structuredContent"]
    assert [i["status"] for i in found["items"]] == ["confirmed"]


def test_unknown_freshness_is_not_reported_fresh_nor_cached(agent, monkeypatch):
    from ontology.web.api import Api

    c, _, made = agent
    t = made["token"]
    monkeypatch.setattr(Api, "freshness", lambda self, refresh=False, *, project=None: ([], None))
    basis = _tool(c, t, "get_ontology_summary")["structuredContent"]["basis"]
    assert basis["stale"] is None and basis["stale_sources"] is None
    assert basis["basis_error"] == "freshness_unknown"
    monkeypatch.setattr(
        Api,
        "freshness",
        lambda self, refresh=False, *, project=None: ([{"name": "a", "stale": False}], 0.0),
    )
    again = _tool(c, t, "get_ontology_summary")["structuredContent"]["basis"]
    assert again["stale"] is False and "basis_error" not in again  # the unknown was not cached


def test_an_older_revision_is_stale_for_sources_rebuilt_after_it(agent, monkeypatch):
    from ontology.web import freshness as freshness_mod

    c, _, made = agent
    pinned = c.post("/api/agent/tokens", json={"name": "pinned", "revision_pin": 1}).json()
    rows = [
        {"name": "rebuilt", "stale": False, "last_built_at": "2999-01-01T00:00:00+00:00"},
        {"name": "old", "stale": False, "last_built_at": "2000-01-01T00:00:00+00:00"},
    ]
    monkeypatch.setattr(freshness_mod, "freshness", lambda store, settings: rows)
    old = _tool(c, pinned["token"], "get_ontology_summary")["structuredContent"]["basis"]
    assert old["revision"] == 1 and old["stale"] is True and old["stale_sources"] == ["rebuilt"]
    latest = _tool(c, made["token"], "get_ontology_summary")["structuredContent"]["basis"]
    assert latest["revision"] == 2 and latest["stale"] is False and latest["stale_sources"] == []


# --- the executable-ontology layer is gone --------------------------------------------------

REMOVED_TOOLS = (
    "list_object_types",
    "search_objects",
    "get_object",
    "list_functions",
    "call_function",
    "list_actions",
    "preview_action",
    "submit_action",
    "get_action_run",
)


def test_removed_agent_tools_are_not_listed_or_callable(agent):
    c, _, made = agent
    t = made["token"]
    names = {x["name"] for x in _rpc(c, t, "tools/list")["result"]["tools"]}
    assert not names & set(REMOVED_TOOLS)
    assert {x["name"] for x in agent_api.TOOLS} - agent_api.WRITE_TOOLS == names
    propose = c.post(
        "/api/agent/tokens", json={"name": "proposer", "scopes": ["read", "propose"]}
    ).json()["token"]
    all_names = {x["name"] for x in _rpc(c, propose, "tools/list")["result"]["tools"]}
    assert {x["name"] for x in agent_api.TOOLS} == all_names
    assert not set(REMOVED_TOOLS) & agent_api.WRITE_TOOLS
    tools = c.get("/api/agent/tools").json()
    assert not {x["name"] for x in tools["tools"]} & set(REMOVED_TOOLS)
    assert tools["scopes"] == ["read", "propose"]
    for name in REMOVED_TOOLS:
        body = _rpc(c, t, "tools/call", {"name": name, "arguments": {}})
        assert "error" in body or body["result"]["isError"], name
    for path in (
        "/objects/types",
        "/objects/x",
        "/objects/x/1",
        "/functions",
        "/actions",
        "/actions/runs/act_1",
    ):
        assert c.get(f"{REST}{path}", headers=_auth(t)).status_code == 404, path
    for path in ("/functions/f/call", "/actions/a/preview", "/actions/a/submit"):
        assert c.post(f"{REST}{path}", headers=_auth(t), json={}).status_code in (404, 405), path


def test_removed_project_routes_are_not_found(agent):
    c, _, _ = agent
    for path in (
        "/api/objects/types",
        "/api/objects/x",
        "/api/logic",
        "/api/logic/candidates",
        "/api/logic/skill.zip",
        "/api/actions",
        "/api/actions/runs",
        "/api/workflows",
        "/api/workflows/runs",
    ):
        assert c.get(path).status_code == 404, path
    assert c.post("/api/runs", json={"kind": "logic"}).status_code == 400


def _legacy_token(settings, scopes: list[str]) -> str:
    """A token whose stored scopes an earlier version wrote (``execute``, ``action:<name>``)."""
    raw, record = AgentTokens(Store.for_home(settings.home)).create("legacy")
    with sqlite3.connect(Path(settings.home) / "ontology.db") as conn:
        conn.execute(
            "UPDATE agent_tokens SET scopes = ? WHERE id = ?", (json.dumps(scopes), record.id)
        )
    return raw


def test_legacy_execute_and_action_scopes_read_as_propose_and_read(agent):
    c, settings, _ = agent
    execute = _legacy_token(settings, ["read", "execute", "action:notify"])
    only_action = _legacy_token(settings, ["read", "action:notify"])
    unknown = _legacy_token(settings, ["bogus"])
    listed = [t["scopes"] for t in c.get("/api/agent/tokens").json()["tokens"]]
    assert sorted(listed, key=len) == [["read"], ["read"], ["read"], ["read", "propose"]]
    store_tokens = AgentTokens(Store.for_home(settings.home))
    assert store_tokens.lookup(execute).scopes == ("read", "propose")
    assert store_tokens.lookup(only_action).scopes == ("read",)
    assert store_tokens.lookup(unknown).scopes == ("read",)
    for raw in (execute, only_action, unknown):  # every one still authenticates and reads
        assert c.get(f"{REST}/revisions", headers=_auth(raw)).status_code == 200
    args = {"kind": "synonym", "concept": "term-t-c", "value": "x", "evidence": []}
    refused = _tool(c, only_action, "propose_claim", args)
    assert refused["isError"] and "scope_required" in refused["content"][0]["text"]
    allowed = _tool(c, execute, "propose_claim", args)  # past the scope check (bad evidence)
    assert "scope_required" not in json.dumps(allowed)


def test_new_tokens_refuse_the_retired_scopes(agent):
    c, _, _ = agent
    for scopes in (["execute"], ["action:notify"], ["propose", "execute"]):
        resp = c.post("/api/agent/tokens", json={"name": "x", "scopes": scopes})
        assert resp.status_code == 400 and resp.json()["error"] == "invalid_scope", scopes
    assert c.post("/api/agent/tokens", json={"name": "x", "actions": ["a"]}).status_code == 400
    made = c.post("/api/agent/tokens", json={"name": "p", "scopes": ["propose"]}).json()
    assert made["record"]["scopes"] == ["read", "propose"]


def test_a_qualified_name_gets_a_display_name_and_is_found_by_it():
    """The engine qualifies a Term name another project or source already uses with its
    table. ``name`` stays exact (``get_concept`` and SPARQL take it back); ``display_name``
    is the plain name, and ``get_concept`` also finds the concept by it."""
    from ontology.web.agent_api import find_by_name, with_display_name

    raw = "Contract (ontology_src_guide__quick.public.contracts)"
    item = with_display_name({"id": "term-1", "name": raw})
    assert item == {"id": "term-1", "name": raw, "display_name": "Contract"}
    plain = {
        "id": "term-2",
        "name": "Annual Recurring Revenue (ARR)",
        "synonyms": ["연간 반복 매출"],
    }
    assert with_display_name(plain) == plain  # an ordinary parenthesis is not a qualifier

    items = [item, plain, {"id": "term-3", "name": "Customer", "synonyms": ["고객"]}]
    assert find_by_name(items, raw.upper())["id"] == "term-1"
    assert find_by_name(items, " contract ")["id"] == "term-1"
    assert find_by_name(items, "고객")["id"] == "term-3"
    assert find_by_name(items, "nope") is None
    # an exact name wins over a display name; two concepts sharing a display name are not guessed
    assert (
        find_by_name([*items, {"id": "term-4", "name": "Contract"}], "contract")["id"] == "term-4"
    )
    twin = {"id": "term-5", "name": "Contract (ontology_src_other.public.contracts)"}
    assert find_by_name([item, twin], "contract") is None
