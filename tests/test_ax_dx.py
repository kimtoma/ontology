# SPDX-License-Identifier: MIT
"""Tests for AX/DX improvements: MCP 2025-06-18 annotations & scope filtering, public OpenAPI,
/llms.txt & /.well-known/mcp discovery, agent audit filtering, unlocked source profiling,
local /site preview route, remote-capable & CI-grade CLI, and bootstrap.sh --fast."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from ontology import cli, cli_ops
from ontology.config import (
    Settings,
    clear_cli_config,
    load_cli_config,
    normalize_server_url,
    save_cli_config,
)
from ontology.doctor import Check
from ontology.store.db import Store
from ontology.web import agent_api
from ontology.web import api as web_api
from ontology.web import app as web_app
from ontology.web.runs import RunManager
from tests.test_permissions import Env
from tests.test_web_api import _seed_snapshot

runner = CliRunner()


# --- 1 & 2. MCP 2025-06-18, /api/agent/tools, /api/agent/tokens, OpenAPI, discovery ---------


def test_agent_tools_catalog_and_token_creator_email(isolated_env, monkeypatch):
    env = Env(monkeypatch)
    owner = env.client("owner@example.com", role="owner")
    created = owner.post("/api/projects/beta/agent/tokens", json={"name": "bot"}).json()
    assert created["record"]["id"]
    listed = owner.get("/api/projects/beta/agent/tokens").json()["tokens"]
    assert len(listed) == 1
    assert listed[0]["id"] == created["record"]["id"]
    assert listed[0]["created_by"] == "owner@example.com"

    catalog = owner.get("/api/projects/beta/agent/tools").json()
    assert catalog["protocol"] == "2025-06-18"
    assert catalog["scopes"] == ["read", "propose"]
    assert set(catalog["write_tools"]) == {"propose_claim", "report_conflict"}
    by_name = {t["name"]: t for t in catalog["tools"]}
    assert set(by_name) == {t["name"] for t in agent_api.TOOLS}
    for name, entry in by_name.items():
        assert entry["description"]
        assert entry["inputSchema"]["type"] == "object"
        assert entry["rate_weight"] >= 1
        assert entry["annotations"]["destructiveHint"] is False
        assert entry["annotations"]["openWorldHint"] is False
        if name in agent_api.WRITE_TOOLS:
            assert entry["scope"] == "propose"
            assert entry["annotations"]["readOnlyHint"] is False
        else:
            assert entry["scope"] == "read"
            assert entry["annotations"]["readOnlyHint"] is True


def test_public_openapi_typed_and_rate_limit_exempt(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_AGENT_RATE_PER_MIN", "2")
    settings = Settings.from_env()
    _seed_snapshot(settings)
    client = TestClient(web_app.create_app(settings, runs=RunManager(settings, jobs=dict)))
    # Unauthenticated and exempt from rate limiting even when calling > rate_per_min
    for _ in range(5):
        resp = client.get("/agent/v1/openapi.json")
        assert resp.status_code == 200
    spec = resp.json()
    assert spec["openapi"] == "3.1.0"
    schemas = spec["components"]["schemas"]
    for required in ("TrustEnvelope", "Basis", "ConceptHit", "VerifyResult", "OntologySummary"):
        assert required in schemas, required
    assert {"revision", "basis"} <= set(schemas["TrustEnvelope"]["properties"])
    assert {"stale_sources", "stale"} <= set(schemas["Basis"]["properties"])
    assert "verdict" in schemas["VerifyResult"]["allOf"][1]["properties"]
    verify_200 = spec["paths"]["/agent/v1/verify"]["post"]["responses"]["200"]
    assert verify_200["content"]["application/json"]["schema"]["$ref"] == (
        "#/components/schemas/VerifyResult"
    )
    concepts_200 = spec["paths"]["/agent/v1/concepts"]["get"]["responses"]["200"]
    assert concepts_200["content"]["application/json"]["schema"]["$ref"] == (
        "#/components/schemas/ConceptSearchResult"
    )


def test_llms_txt_and_well_known_mcp_public_without_secrets(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_OPENAI_API_KEY", "sk-super-secret-value")
    # Accounts off
    settings = Settings.from_env()
    client = TestClient(web_app.create_app(settings, runs=RunManager(settings, jobs=dict)))
    llms = client.get("/llms.txt")
    assert llms.status_code == 200
    assert llms.headers["content-type"].startswith("text/plain")
    assert "/mcp" in llms.text
    assert "/agent/v1/openapi.json" in llms.text
    assert "sk-super-secret-value" not in llms.text

    wk = client.get("/.well-known/mcp")
    assert wk.status_code == 200
    assert wk.headers["content-type"].startswith("application/json")
    body = wk.json()
    assert body["protocolVersion"] == "2025-06-18"
    assert body["transport"]["endpoint"].endswith("/mcp")
    assert body["rest"]["base"].endswith("/agent/v1")
    assert body["rest"]["openapi"].endswith("/agent/v1/openapi.json")
    assert "sk-super-secret-value" not in json.dumps(body)

    # Accounts on: still anonymously reachable with no tenant data
    env = Env(monkeypatch)
    anon = env.client(None)
    assert anon.get("/llms.txt").status_code == 200
    assert "beta" not in anon.get("/llms.txt").text
    wk_auth = anon.get("/.well-known/mcp")
    assert wk_auth.status_code == 200
    assert "beta" not in wk_auth.text


# --- 3. Agent audit trail filtering ---------------------------------------------------------


def test_audit_filters_agent_tok_prefix_and_system_actors(isolated_env, monkeypatch):
    env = Env(monkeypatch)
    alice = env.users["alice@example.com"] if "alice@example.com" in env.users else None
    if alice is None:
        env.client("alice@example.com", role="viewer")
    env.accounts.record("agent.propose", actor="agent:tok_alpha", project_id=env.beta.id)
    env.accounts.record("agent.conflict", actor="agent:tok_beta", project_id=env.beta.id)
    env.accounts.record("build.start", actor="local", project_id=env.beta.id)
    env.accounts.record("system.sweep", actor="system", project_id=env.beta.id)
    env.accounts.record("source.add", user_id=env.users["alice@example.com"].id)

    def actors(query: str) -> list[str]:
        resp = env.admin.get("/api/audit", params={"user": query})
        assert resp.status_code == 200
        return [e["actor"] for e in resp.json()["entries"]]

    assert actors("agent:tok_alpha") == ["agent:tok_alpha"]
    assert actors("tok_alpha") == ["agent:tok_alpha"]
    assert set(actors("agent:")) == {"agent:tok_alpha", "agent:tok_beta"}
    assert actors("local") == ["local"]
    assert actors("system") == ["system"]
    assert actors("alice@example.com") == ["alice@example.com"]
    assert actors("nobody@example.com") == []

    # CLI parity for audit actor filtering
    res = runner.invoke(cli.app, ["audit", "--user", "tok_alpha", "--json"])
    assert res.exit_code == 0, res.output
    cli_actors = [e["actor"] for e in json.loads(res.output)["entries"]]
    assert cli_actors == ["agent:tok_alpha"]

    res_all = runner.invoke(cli.app, ["audit", "--user", "agent:", "--json"])
    assert res_all.exit_code == 0, res_all.output
    assert {e["actor"] for e in json.loads(res_all.output)["entries"]} == {
        "agent:tok_alpha",
        "agent:tok_beta",
    }


def test_audit_actor_filter_is_narrowed_in_the_store(isolated_env, monkeypatch):
    """A rare actor among many rows is found in one store query, and a row that only mentions
    the actor's name elsewhere in its detail is not returned."""
    from ontology.web.accounts_api import list_audit_by_actor

    env = Env(monkeypatch)
    env.accounts.record("agent.propose", actor="agent:tok_rare", project_id=env.beta.id)
    env.accounts.record("agent.propose", actor="agent:tokXrare", project_id=env.beta.id)
    env.accounts.record(
        "build.start", actor="local", project_id=env.beta.id, detail={"note": "agent:tok_rare"}
    )
    for _ in range(450):
        env.accounts.record("build.start", actor="local", project_id=env.beta.id)

    calls = []
    real = env.accounts.list_audit

    def counted(**kw):
        calls.append(kw)
        return real(**kw)

    monkeypatch.setattr(env.accounts, "list_audit", counted)
    found = list_audit_by_actor(env.accounts, "agent:tok_rare", project_id=env.beta.id, limit=50)
    assert [e["actor"] for e in found] == ["agent:tok_rare"]
    assert len(calls) == 1
    assert list_audit_by_actor(env.accounts, "agent:tok_none", limit=50) == []
    assert len(calls) == 2
    every = list_audit_by_actor(env.accounts, "agent:", prefix=True, limit=50)
    assert sorted(e["actor"] for e in every) == ["agent:tokXrare", "agent:tok_rare"]


# --- 4. Source column profile unlocked with ONTOLOGY_DATA_GRADES=0 --------------------------


def test_source_profile_lazily_profiles_when_data_grades_off(isolated_env, monkeypatch, tmp_path):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "0")
    settings = Settings.from_env()
    store = Store.for_settings(settings)
    folder = tmp_path / "csvs"
    folder.mkdir()
    secret_email = "topsecret@internal.example"
    (folder / "customers.csv").write_text(
        f"id,email,tier\n1,{secret_email},gold\n2,other@internal.example,silver\n",
        encoding="utf-8",
    )
    src = store.add_source(
        name="crm",
        kind="files",
        locator=json.dumps({"path": str(folder), "recursive": False}),
    )
    store.set_catalog_database_id(src.id, "cat-crm")
    # the load recorded which file it read; no source_profiles row is stored beforehand
    stamp = store.set_file_manifest(
        src.id,
        {"customers": {"source_file": str(folder / "customers.csv"), "sheet": None, "columns": {}}},
    )
    assert store.get_source_profile(src.id) is None

    client = TestClient(web_app.create_app(settings, runs=RunManager(settings, jobs=dict)))
    resp = client.get("/api/sources/crm/profile")
    assert store.get_source_profile(src.id)["lineage"]["load_key"] == stamp
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "grade" not in body
    assert body["source"] == "crm" and body["kind"] == "files"
    assert len(body["tables"]) == 1
    table = body["tables"][0]
    assert table["name"] == "customers" and table["rows"] == 2
    assert table["origin"]["file"] == "customers.csv"
    cols = {c["name"]: c for c in table["columns"]}
    assert set(cols) == {"id", "email", "tier"}
    assert cols["email"]["distinct"] == 2 and cols["email"]["nulls"] == 0
    assert cols["email"]["masked"] == "rule"
    assert cols["tier"]["masked"] == "unconfirmed"
    assert "top" not in cols["email"] and "min" not in cols["email"] and "max" not in cols["email"]
    assert "top" not in cols["tier"] and "min" not in cols["tier"] and "max" not in cols["tier"]
    assert secret_email not in json.dumps(body) and "gold" not in json.dumps(body)


def _crm_files_source(store, folder, *, manifest=True):
    folder.mkdir()
    (folder / "customers.csv").write_text("id,tier\n1,gold\n2,silver\n", encoding="utf-8")
    src = store.add_source(
        name="crm", kind="files", locator=json.dumps({"path": str(folder), "recursive": False})
    )
    store.set_catalog_database_id(src.id, "cat-crm")
    if manifest:
        store.set_file_manifest(
            src.id,
            {
                "customers": {
                    "source_file": str(folder / "customers.csv"),
                    "sheet": None,
                    "columns": {},
                }
            },
        )
    return src


def _grades_off_client(monkeypatch):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "0")
    settings = Settings.from_env()
    store = Store.for_settings(settings)
    client = TestClient(web_app.create_app(settings, runs=RunManager(settings, jobs=dict)))
    return store, client


def test_lazy_profile_refuses_files_changed_since_the_load(isolated_env, monkeypatch, tmp_path):
    """Files that changed after the build are never profiled as if they were the built data."""
    store, client = _grades_off_client(monkeypatch)
    src = _crm_files_source(store, tmp_path / "csvs")
    later = os.stat(tmp_path / "csvs" / "customers.csv").st_mtime + 3600
    (tmp_path / "csvs" / "customers.csv").write_text("id,tier,leak\n1,gold,x\n", encoding="utf-8")
    os.utime(tmp_path / "csvs" / "customers.csv", (later, later))
    body = client.get("/api/sources/crm/profile").json()
    assert body["tables"] == [] and body["unavailable"] == "stale"
    assert store.get_source_profile(src.id) is None

    # a file the load never read makes the folder differ from the load too
    os.utime(tmp_path / "csvs" / "customers.csv", (later - 7200, later - 7200))
    (tmp_path / "csvs" / "extra.csv").write_text("a\n1\n", encoding="utf-8")
    old = later - 7200
    os.utime(tmp_path / "csvs" / "extra.csv", (old, old))
    body = client.get("/api/sources/crm/profile").json()
    assert body["tables"] == [] and body["unavailable"] == "stale"
    assert store.get_source_profile(src.id) is None


def test_lazy_profile_without_a_manifest_reads_no_files(isolated_env, monkeypatch, tmp_path):
    """No manifest: nothing says what the load read, so the files are not profiled."""
    from ontology import source_profiles

    store, client = _grades_off_client(monkeypatch)
    src = _crm_files_source(store, tmp_path / "csvs", manifest=False)
    monkeypatch.setattr(
        source_profiles, "profile_tables", lambda *a, **k: pytest.fail("profiled unverified files")
    )
    body = client.get("/api/sources/crm/profile").json()
    assert body["tables"] == [] and body["unavailable"] == "not_built"
    assert store.get_source_profile(src.id) is None


def test_lazy_profile_runs_once_for_concurrent_first_opens(isolated_env, monkeypatch, tmp_path):
    import threading
    import time

    from ontology import source_profiles

    store, client = _grades_off_client(monkeypatch)
    _crm_files_source(store, tmp_path / "csvs")
    real = source_profiles.profile_tables
    calls = []

    def slow(*args, **kwargs):
        calls.append(1)
        time.sleep(0.3)
        return real(*args, **kwargs)

    monkeypatch.setattr(source_profiles, "profile_tables", slow)
    bodies = []
    threads = [
        threading.Thread(target=lambda: bodies.append(client.get("/api/sources/crm/profile")))
        for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
    assert [b.status_code for b in bodies] == [200] * 4
    assert all(b.json()["tables"][0]["rows"] == 2 for b in bodies)


def test_database_columns_follow_the_snapshot_and_are_not_stored(isolated_env, monkeypatch):
    """A database source has no load stamp, so a stored snapshot-derived lineage would never
    go stale: with grades off its columns are derived per request."""
    from ontology.ontology import model as m

    store, client = _grades_off_client(monkeypatch)
    src = store.add_source(name="erp", kind="database", locator="postgres://u:p@h:5432/erp")
    store.set_catalog_database_id(src.id, "cat-erp")

    def snapshot_with(*columns):
        model = m.MergedOntology(name="x", base="http://x/")
        model.classes = {"term-t1": m.OClass("term-t1", "Orders", "structured", term_id="t1")}
        model.properties = {
            f"attr-{i}": m.OProperty(
                f"attr-{i}",
                "datatype",
                col,
                "term-t1",
                "LITERAL",
                "structured",
                source_column=f"sales.orders.{col}",
                owner="erp",
            )
            for i, col in enumerate(columns)
        }
        monkeypatch.setattr(web_api.Api, "snapshot", lambda self, **_k: (None, model))

    snapshot_with("id", "amount")
    body = client.get("/api/sources/erp/profile").json()
    assert [t["name"] for t in body["tables"]] == ["sales.orders"]
    assert {c["name"] for c in body["tables"][0]["columns"]} == {"id", "amount"}
    assert store.get_source_profile(src.id) is None

    snapshot_with("id", "amount", "currency")  # a rebuild added a column
    body = client.get("/api/sources/erp/profile").json()
    assert {c["name"] for c in body["tables"][0]["columns"]} == {"id", "amount", "currency"}
    assert store.get_source_profile(src.id) is None


# --- 5. Local preview route for landing page (/site, /_site) --------------------------------


def test_local_site_preview_routes_and_security(isolated_env, monkeypatch, tmp_path):
    dist = tmp_path / "site_dist"
    (dist / "en").mkdir(parents=True)
    (dist / "_site").mkdir(parents=True)
    (dist / "index.html").write_text("<html>KO HOME</html>", encoding="utf-8")
    (dist / "en" / "index.html").write_text("<html>EN HOME</html>", encoding="utf-8")
    (dist / "_site" / "app.css").write_text("body { color: #000; }", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")
    (dist / "_site" / "escape.txt").symlink_to(tmp_path / "secret.txt")

    monkeypatch.setattr(web_api, "SITE_DIST", dist)
    settings = Settings.from_env()
    client = TestClient(web_app.create_app(settings, runs=RunManager(settings, jobs=dict)))

    # GET / still redirects to /ui/
    root = client.get("/", follow_redirects=False)
    assert root.status_code == 307 and root.headers["location"] == "/ui/"

    for path, expected in (
        ("/site", "KO HOME"),
        ("/site/", "KO HOME"),
        ("/site/en", "EN HOME"),
        ("/site/en/", "EN HOME"),
    ):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert expected in resp.text

    css = client.get("/_site/app.css")
    assert css.status_code == 200 and "color: #000" in css.text

    # Path traversal and symlink escape are refused
    assert client.get("/_site/escape.txt").status_code == 404
    assert client.get("/_site/../index.html").status_code == 404
    assert client.get("/_site/%2e%2e/index.html").status_code == 404

    # Disabled when ONTOLOGY_SERVE_SITE=0
    monkeypatch.setenv("ONTOLOGY_SERVE_SITE", "0")
    off_client = TestClient(web_app.create_app(settings, runs=RunManager(settings, jobs=dict)))
    assert off_client.get("/site").status_code == 404
    assert off_client.get("/_site/app.css").status_code == 404

    # Works anonymously even under ONTOLOGY_AUTH=accounts
    monkeypatch.delenv("ONTOLOGY_SERVE_SITE")
    env = Env(monkeypatch)
    anon = env.client(None)
    assert anon.get("/site/").status_code == 200
    assert anon.get("/_site/app.css").status_code == 200


# --- 6. Remote CLI config, login/logout/whoami, verify, eval thresholds, doctor --json ------


def test_cli_config_roundtrip_and_0600_permissions(tmp_path):
    cfg_path = tmp_path / "nested" / "cli.json"
    saved = save_cli_config(
        server="https://onto.example.com/",
        token="aok_secret_token",
        project="acme",
        path=cfg_path,
    )
    assert saved == cfg_path
    mode = stat.S_IMODE(cfg_path.stat().st_mode)
    assert mode == 0o600
    loaded = load_cli_config(cfg_path)
    assert loaded.server == "https://onto.example.com"
    assert loaded.token == "aok_secret_token"
    assert loaded.project == "acme"
    assert "aok_secret_token" not in repr(loaded)
    assert clear_cli_config(cfg_path) is True
    assert clear_cli_config(cfg_path) is False
    assert load_cli_config(cfg_path).configured is False

    with pytest.raises(ValueError):
        normalize_server_url("ftp://bad.example.com")
    with pytest.raises(ValueError):
        normalize_server_url("https://bad.example.com/?q=1")


def test_cli_login_logout_whoami_and_remote_origin_isolation(isolated_env, monkeypatch, tmp_path):
    cfg_path = Path(os.environ["ONTOLOGY_CLI_CONFIG"])
    # Login via --token
    res = runner.invoke(
        cli.app,
        [
            "login",
            "--server",
            "https://onto.example.com/",
            "--token",
            "aok_secret_abc",
            "--project",
            "beta",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    assert "aok_secret_abc" not in res.output
    data = json.loads(res.output)
    assert data["server"] == "https://onto.example.com"
    assert data["project"] == "beta"
    assert data["token_set"] is True
    assert data["token_type"] == "agent"
    assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600

    # remote_http_client enables proxy trust_env=True and Authorization header
    rc = cli_ops.remote_http_client("https://onto.example.com", "aok_secret_abc")
    try:
        assert rc.headers["authorization"] == "Bearer aok_secret_abc"
        assert rc._trust_env is True
    finally:
        rc.close()

    # Overriding --server to a DIFFERENT origin must NOT leak the saved token!
    seen_calls: list[tuple[str, str]] = []

    def fake_remote(base_url: str, token: str = "") -> httpx.Client:
        seen_calls.append((base_url, token))
        return httpx.Client(
            base_url=base_url,
            transport=httpx.MockTransport(
                # the real shape of GET /api/auth/me for an anonymous caller in accounts mode
                lambda req: httpx.Response(
                    200, json={"auth": "accounts", "authenticated": False, "user": None}
                )
            ),
        )

    monkeypatch.setattr(cli_ops, "remote_http_client", fake_remote)
    res_other = runner.invoke(
        cli.app, ["--server", "https://other.example.com", "whoami", "--json"]
    )
    assert res_other.exit_code == 0, res_other.output
    assert seen_calls[-1] == ("https://other.example.com", "")
    other = json.loads(res_other.output)
    assert other["auth"] == "accounts" and other["authenticated"] is False
    assert other["token_set"] is False
    text = runner.invoke(cli.app, ["--server", "https://other.example.com", "whoami"])
    assert "auth     accounts" in text.output and "signed   out" in text.output

    # Login via --token-stdin + remote agent-token whoami
    res_stdin = runner.invoke(
        cli.app,
        ["login", "--server", "https://onto.example.com", "--token-stdin", "--json"],
        input="aok_from_stdin\n",
    )
    assert res_stdin.exit_code == 0, res_stdin.output
    assert load_cli_config().token == "aok_from_stdin"

    def fake_agent_remote(base_url: str, token: str = "") -> httpx.Client:
        assert token == "aok_from_stdin"
        return httpx.Client(
            base_url=base_url,
            transport=httpx.MockTransport(
                lambda req: (
                    httpx.Response(
                        200,
                        json={
                            "revision": 3,
                            "revisions": [],
                            "trust": {"status": "trusted", "revision": 3},
                        },
                    )
                    if req.url.path == "/agent/v1/revisions"
                    else httpx.Response(404)
                )
            ),
        )

    monkeypatch.setattr(cli_ops, "remote_http_client", fake_agent_remote)
    who = runner.invoke(cli.app, ["whoami", "--json"])
    assert who.exit_code == 0, who.output
    who_data = json.loads(who.output)
    assert who_data["mode"] == "remote"
    assert who_data["auth"] == "agent_token"
    assert who_data["revision"] == 3

    # Logout removes config
    out = runner.invoke(cli.app, ["logout", "--json"])
    assert out.exit_code == 0
    assert json.loads(out.output)["removed"] is True
    assert not cfg_path.exists()


def test_cli_verify_local_and_remote_agent_mode(isolated_env, monkeypatch):
    seen_requests: list[tuple[str, dict]] = []
    verdict_payload = {
        "revision": 2,
        "verdict": "supported",
        "explanation": "Contract policy requires VP sign-off.",
        "citations": [
            {"id": "E1", "document": "policy.pdf", "page": 4, "quote": "VP approval required."}
        ],
        "concepts": [{"id": "term-1", "label": "Contract", "status": "confirmed"}],
        "basis": {"stale_sources": ["hr"]},
        "model_called": True,
    }

    def fake_local_http(_settings) -> httpx.Client:
        def handler(req: httpx.Request) -> httpx.Response:
            seen_requests.append((req.url.path, json.loads(req.content)))
            return httpx.Response(200, json=verdict_payload)

        return httpx.Client(
            base_url="http://127.0.0.1:7800", transport=httpx.MockTransport(handler)
        )

    monkeypatch.setattr(cli_ops, "http_client", fake_local_http)
    res = runner.invoke(cli.app, ["verify", "VP approval is required", "--revision", "2"])
    assert res.exit_code == 0, res.output
    assert seen_requests[-1] == (
        "/api/verify",
        {"statement": "VP approval is required", "revision": 2},
    )
    assert "verdict: supported (r2)" in res.output
    assert "policy.pdf p.4" in res.output
    assert "stale sources: hr" in res.output

    # Remote agent-token mode targets /agent/v1/verify with Bearer auth
    save_cli_config(server="https://onto.example.com", token="aok_verify_tok")

    def fake_remote_http(base_url: str, token: str = "") -> httpx.Client:
        def handler(req: httpx.Request) -> httpx.Response:
            assert req.headers["authorization"] == "Bearer aok_verify_tok"
            seen_requests.append((req.url.path, json.loads(req.content)))
            return httpx.Response(200, json=verdict_payload)

        return httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},
            transport=httpx.MockTransport(handler),
        )

    monkeypatch.setattr(cli_ops, "remote_http_client", fake_remote_http)
    res_json = runner.invoke(cli.app, ["verify", "VP approval is required", "--json"])
    assert res_json.exit_code == 0, res_json.output
    assert seen_requests[-1] == ("/agent/v1/verify", {"statement": "VP approval is required"})
    assert json.loads(res_json.output)["verdict"] == "supported"


def test_api_verify_accepts_optional_revision(isolated_env, monkeypatch):
    settings = Settings.from_env()
    _seed_snapshot(settings)
    client = TestClient(web_app.create_app(settings, runs=RunManager(settings, jobs=dict)))
    # Valid revision=1 works (returns deterministic not_found without calling LLM)
    r1 = client.post("/api/verify", json={"statement": "completely unrelated", "revision": 1})
    assert r1.status_code == 200, r1.text
    assert r1.json()["revision"] == 1
    # Unknown revision returns 404
    r99 = client.post("/api/verify", json={"statement": "completely unrelated", "revision": 99})
    assert r99.status_code == 404 and r99.json()["error"] == "unknown_revision"


def test_eval_run_revision_and_ci_thresholds(isolated_env, monkeypatch):
    posted_bodies: list[dict | None] = []
    run_detail = {
        "run": {
            "id": "evr_1234",
            "revision": 2,
            "status": "succeeded",
            "done": 10,
            "total": 10,
            "metrics": {
                "accuracy": 0.75,
                "correct": 7,
                "total": 10,
                "supported_precision": 0.8,
                "supported_recall": 0.7,
                "fabricated_citations": 1,
                "errors": 0,
            },
        },
        "results": [],
    }

    def fake_http(_settings) -> httpx.Client:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.method == "POST" and req.url.path == "/api/eval/runs":
                posted_bodies.append(json.loads(req.content) if req.content else None)
                return httpx.Response(202, json={"run": run_detail["run"]})
            if req.method == "GET" and req.url.path == "/api/eval/runs/evr_1234":
                return httpx.Response(200, json=run_detail)
            return httpx.Response(404)

        return httpx.Client(
            base_url="http://127.0.0.1:7800", transport=httpx.MockTransport(handler)
        )

    monkeypatch.setattr(cli_ops, "http_client", fake_http)
    monkeypatch.setattr(cli_ops, "EVAL_POLL_S", 0.0)

    # Passes when thresholds satisfied
    ok = runner.invoke(
        cli.app,
        [
            "eval",
            "run",
            "--wait",
            "--revision",
            "2",
            "--min-accuracy",
            "0.7",
            "--max-fabricated",
            "1",
            "--json",
        ],
    )
    assert ok.exit_code == 0, ok.output
    assert posted_bodies[-1] == {"revision": 2}
    assert json.loads(ok.output)["gate"]["passed"] is True

    # Fails with exit code 1 when accuracy < min_accuracy
    low_acc = runner.invoke(cli.app, ["eval", "run", "--wait", "--min-accuracy", "0.9", "--json"])
    assert low_acc.exit_code == 1
    assert json.loads(low_acc.output)["gate"]["passed"] is False

    # Fails with exit code 1 when fabricated > max_fabricated
    too_fab = runner.invoke(cli.app, ["eval", "run", "--wait", "--max-fabricated", "0"])
    assert too_fab.exit_code == 1
    assert "fabricated_citations 1 > --max-fabricated 0" in too_fab.output


def test_whoami_reads_the_real_auth_me_answer(isolated_env, monkeypatch):
    """``onto whoami`` against a real service: the auth mode and whether the caller is signed
    in come from ``auth`` / ``authenticated`` (there is no ``mode`` field)."""
    settings = Settings.from_env()
    app = web_app.create_app(settings, runs=RunManager(settings, jobs=dict))
    seen = TestClient(app).get("/api/auth/me").json()
    assert "mode" not in seen and seen["auth"] == "off"

    def remote(base_url: str, token: str = "") -> httpx.Client:
        return TestClient(app, base_url=base_url)

    monkeypatch.setattr(cli_ops, "remote_http_client", remote)
    res = runner.invoke(cli.app, ["--server", "http://127.0.0.1:7800", "whoami", "--json"])
    assert res.exit_code == 0, res.output
    out = json.loads(res.output)
    assert out["auth"] == "off" and out["authenticated"] is seen["authenticated"]


@pytest.mark.parametrize(
    "command",
    [
        ["user", "list"],
        ["user", "create", "a@example.com"],
        ["user", "disable", "a@example.com"],
        ["user", "enable", "a@example.com"],
        ["user", "clearance", "a@example.com", "--set", "S"],
        ["member", "list"],
        ["member", "add", "a@example.com", "--role", "viewer"],
        ["member", "role", "a@example.com", "viewer"],
        ["member", "remove", "a@example.com"],
        ["build"],
        ["init", "--yes"],
        ["demo", "--no-open"],
        ["source", "list"],
        ["source", "rm", "x"],
        ["review", "list"],
        ["review", "accept", "al:1"],
        ["export"],
        ["provider", "status"],
        ["provider", "use", "ollama"],
        ["store", "migrate", "--to", "postgres", "--yes"],
    ],
)
@pytest.mark.parametrize("how", ["flag", "env", "login"])
def test_local_only_commands_refuse_a_remote_target(isolated_env, monkeypatch, command, how):
    """A command that opens this machine's store must not run while a remote server is the
    target: it would change the local installation instead of that server."""
    from ontology.store import db

    monkeypatch.setattr(
        db.Store, "for_settings", lambda *_a, **_k: pytest.fail("opened the local store")
    )
    args = list(command)
    if how == "flag":
        args = ["--server", "https://prod.example.com", *args]
    elif how == "env":
        monkeypatch.setenv("ONTOLOGY_SERVER", "https://prod.example.com")
    else:
        save_cli_config(server="https://prod.example.com", token="aok_saved_token")
    res = runner.invoke(cli.app, [*args, "--json"] if command[0] in ("user", "member") else args)
    assert res.exit_code == 2, res.output
    assert "https://prod.example.com" in res.output and "aok_saved_token" not in res.output
    if command[0] in ("user", "member"):
        assert json.loads(res.stdout)["error"] == "local_only"


def test_eval_gate_without_wait_and_revision_mismatch_fail(isolated_env, monkeypatch):
    posted: list[Any] = []

    def fake_http(_settings) -> httpx.Client:
        def handler(req: httpx.Request) -> httpx.Response:
            posted.append(json.loads(req.content) if req.content else None)
            # publish approval off: the server ignores the asked revision and scores the latest
            return httpx.Response(
                202, json={"run": {"id": "evr_9", "revision": 5, "status": "running", "total": 3}}
            )

        return httpx.Client(
            base_url="http://127.0.0.1:7800", transport=httpx.MockTransport(handler)
        )

    monkeypatch.setattr(cli_ops, "http_client", fake_http)
    monkeypatch.setattr(cli_ops, "EVAL_POLL_S", 0.0)

    for gate in (["--min-accuracy", "0.9"], ["--max-fabricated", "0"]):
        res = runner.invoke(cli.app, ["eval", "run", *gate, "--json"])
        assert res.exit_code == 2, res.output
        assert json.loads(res.stdout)["error"] == "gate_needs_wait"
    assert posted == []  # refused before any run was started

    for extra in ([], ["--wait", "--min-accuracy", "0.1"]):
        res = runner.invoke(cli.app, ["eval", "run", "--revision", "2", *extra, "--json"])
        assert res.exit_code == 1, res.output
        body = json.loads(res.stdout)
        assert body["error"] == "revision_mismatch"
        assert body["asked"] == 2 and body["revision"] == 5 and body["run"] == "evr_9"


def test_doctor_json_and_source_freshness_refresh_flag(isolated_env, monkeypatch):
    from ontology import doctor as doctor_mod

    monkeypatch.setattr(
        doctor_mod,
        "run_checks",
        lambda settings, skip_models=False: [
            Check(".env", "OK", "/tmp/.env"),
            Check("ollama", "WARN", "slow", "check ollama"),
        ],
    )
    ok = runner.invoke(cli.app, ["doctor", "--json"])
    assert ok.exit_code == 0, ok.output
    parsed = json.loads(ok.output)
    assert parsed["status"] == "warn" and parsed["ok"] is True
    assert len(parsed["checks"]) == 2 and parsed["checks"][0]["name"] == ".env"

    monkeypatch.setattr(
        doctor_mod,
        "run_checks",
        lambda settings, skip_models=False: [Check("postgres", "FAIL", "down", "start pg")],
    )
    bad = runner.invoke(cli.app, ["doctor", "--json"])
    assert bad.exit_code == 1
    assert json.loads(bad.output)["status"] == "fail" and json.loads(bad.output)["ok"] is False

    # Verify onto source freshness honors --refresh (False by default, True with --refresh)
    seen_refresh: list[str | None] = []

    class FakeCaller:
        def call(self, method: str, path: str, **kw):
            assert method == "GET" and path == "/sources/freshness"
            seen_refresh.append(kw.get("params", {}).get("refresh"))
            return {"sources": [], "stale": 0}

    monkeypatch.setattr(cli_ops, "_local", lambda settings=None: FakeCaller())
    assert runner.invoke(cli.app, ["source", "freshness", "--json"]).exit_code == 0
    assert runner.invoke(cli.app, ["source", "freshness", "--refresh", "--json"]).exit_code == 0
    assert seen_refresh == [False, True]


def test_bootstrap_script_supports_fast_flag():
    script = Path(__file__).resolve().parent.parent / "scripts" / "bootstrap.sh"
    help_run = subprocess.run(
        ["/bin/bash", str(script), "--help"], capture_output=True, text=True, check=False
    )
    assert help_run.returncode == 0
    assert "--fast" in help_run.stdout

    dry_run = subprocess.run(
        ["/bin/bash", str(script), "--dry-run", "--yes", "--provider", "ollama", "--fast"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry_run.returncode == 0, dry_run.stderr
    assert "onto demo --set quickstart --no-open --replace --fast" in dry_run.stdout


# --- 7. Cross-check findings: races, hostile input, fail-closed gates -----------------------


def test_lazy_profile_stores_nothing_when_files_change_while_read(
    isolated_env, monkeypatch, tmp_path
):
    """A file modified between the freshness check and the read is not stamped as built data."""
    from ontology.structured import loaders

    store, client = _grades_off_client(monkeypatch)
    src = _crm_files_source(store, tmp_path / "csvs")
    target = tmp_path / "csvs" / "customers.csv"
    real = loaders.read_tables

    def read_then_change(files, duck, *a, **kw):
        plans = real(files, duck, *a, **kw)
        later = os.stat(target).st_mtime + 3600
        target.write_text("id,tier,leak\n1,gold,x\n", encoding="utf-8")
        os.utime(target, (later, later))
        return plans

    monkeypatch.setattr(loaders, "read_tables", read_then_change)
    body = client.get("/api/sources/crm/profile").json()
    assert body["tables"] == [] and body["unavailable"] == "stale"
    assert store.get_source_profile(src.id) is None


def test_audit_actor_filter_handles_tok_emails_case_and_wildcards(isolated_env, monkeypatch):
    from ontology.web.accounts_api import actor_filter, list_audit_by_actor

    env = Env(monkeypatch)
    env.client("tok_ops@example.com", role="viewer")
    env.accounts.record("source.add", user_id=env.users["tok_ops@example.com"].id)
    env.accounts.record("agent.propose", actor="agent:tok_ab12", project_id=env.beta.id)
    env.accounts.record("agent.propose", actor="agent:x%y", project_id=env.beta.id)
    env.accounts.record("agent.propose", actor="agent:xzy", project_id=env.beta.id)
    env.accounts.record("agent.propose", actor='agent:q"한', project_id=env.beta.id)

    def actors(query: str) -> list[str]:
        resp = env.admin.get("/api/audit", params={"user": query})
        assert resp.status_code == 200
        return [e["actor"] for e in resp.json()["entries"]]

    # an e-mail address that starts with tok_ is a user, not a token id
    assert actor_filter("tok_ops@example.com") is None
    assert actors("tok_ops@example.com") == ["tok_ops@example.com"]
    # token ids are stored in lower case
    assert actors("TOK_AB12") == ["agent:tok_ab12"]
    assert actors("agent:TOK_AB12") == ["agent:tok_ab12"]
    # LIKE wildcards and JSON-escaped characters in a needle still narrow in the store
    calls = []
    real = env.accounts.list_audit

    def counted(**kw):
        calls.append(kw)
        return real(**kw)

    monkeypatch.setattr(env.accounts, "list_audit", counted)
    assert [e["actor"] for e in list_audit_by_actor(env.accounts, "agent:x%y")] == ["agent:x%y"]
    assert [e["actor"] for e in list_audit_by_actor(env.accounts, 'agent:q"한')] == ['agent:q"한']
    assert all(c["detail_like"] for c in calls)
    assert len(real(detail_like=calls[0]["detail_like"])) == 1  # % did not match "xzy"


def test_site_assets_answer_404_for_names_the_filesystem_refuses(
    isolated_env, monkeypatch, tmp_path
):
    dist = tmp_path / "site_dist"
    (dist / "_site").mkdir(parents=True)
    (dist / "index.html").write_text("<html>KO</html>", encoding="utf-8")
    (dist / "_site" / "app.css").write_text("body{}", encoding="utf-8")
    monkeypatch.setattr(web_api, "SITE_DIST", dist)
    settings = Settings.from_env()
    client = TestClient(web_app.create_app(settings, runs=RunManager(settings, jobs=dict)))
    for name in ("a" * 300, "a" * 5000, "x/" * 600 + "y", "app.css/extra", "%00", "a%0Ab", ".", ""):
        resp = client.get(f"/_site/{name}")
        assert resp.status_code == 404, (name[:20], resp.status_code)
    assert client.get("/_site/app.css").status_code == 200


def test_login_refuses_an_empty_server_and_whoami_reports_an_error_answer(
    isolated_env, monkeypatch
):
    monkeypatch.setenv("ONTOLOGY_SERVER", "https://env.example.com")
    monkeypatch.setenv("ONTOLOGY_TOKEN", "t" * 24)
    res = runner.invoke(cli.app, ["login", "--server", "", "--json"])
    assert res.exit_code == 2 and "invalid_server" in res.output
    monkeypatch.delenv("ONTOLOGY_SERVER")
    monkeypatch.delenv("ONTOLOGY_TOKEN")

    def failing(_settings) -> httpx.Client:
        return httpx.Client(
            base_url="http://127.0.0.1:7800",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(500, json={"error": "boom", "detail": "broken"})
            ),
        )

    monkeypatch.setattr(cli_ops, "http_client", failing)
    res = runner.invoke(cli.app, ["whoami", "--json"])
    assert res.exit_code == 1, res.output
    out = json.loads(res.output)
    assert out["service_running"] is True and out["error"]["status"] == 500
    text = runner.invoke(cli.app, ["whoami"])
    assert text.exit_code == 1 and "(running)" in text.output and "stopped" not in text.output

    def down(_settings) -> httpx.Client:
        def refuse(req):
            raise httpx.ConnectError("refused", request=req)

        return httpx.Client(base_url="http://127.0.0.1:7800", transport=httpx.MockTransport(refuse))

    monkeypatch.setattr(cli_ops, "http_client", down)
    res = runner.invoke(cli.app, ["whoami", "--json"])
    assert res.exit_code == 0 and json.loads(res.output)["service_running"] is False


def test_eval_gate_fails_closed_when_fabricated_metric_is_missing(isolated_env, monkeypatch):
    run = {
        "id": "evr_9",
        "revision": 1,
        "status": "succeeded",
        "done": 1,
        "total": 1,
        "metrics": {"accuracy": 1.0},
    }

    def fake_http(_settings) -> httpx.Client:
        def handler(req: httpx.Request) -> httpx.Response:
            if req.method == "POST":
                return httpx.Response(202, json={"run": run})
            return httpx.Response(200, json={"run": run, "results": []})

        return httpx.Client(
            base_url="http://127.0.0.1:7800", transport=httpx.MockTransport(handler)
        )

    monkeypatch.setattr(cli_ops, "http_client", fake_http)
    monkeypatch.setattr(cli_ops, "EVAL_POLL_S", 0.0)
    res = runner.invoke(cli.app, ["eval", "run", "--wait", "--max-fabricated", "0", "--json"])
    assert res.exit_code == 1, res.output
    gate = json.loads(res.output)["gate"]
    assert gate["passed"] is False and "missing" in gate["failures"][0]
    assert runner.invoke(cli.app, ["eval", "run", "--wait", "--min-accuracy", "0.9"]).exit_code == 0
