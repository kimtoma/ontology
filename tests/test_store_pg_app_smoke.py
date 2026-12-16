# SPDX-License-Identifier: MIT
"""The whole app on the Postgres store: ``ONTOLOGY_STORE=postgres`` with the FastAPI app
driven by TestClient (sign-in, a project, sources, run/ontology/audit/user/member/eval/
playground/agent-token routes, publish approval, clearance), and the SAME scenario on the
SQLite store: every step must give the same status code and the same JSON shape."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from conftest import PG_HOST, PG_PORT, PG_UP
from fastapi.testclient import TestClient

from ontology.config import Settings
from ontology.ontology import model as merged
from ontology.store import accounts as acc
from ontology.store.backend import PostgresBackend, close_pools
from ontology.store.db import Store
from ontology.web import app as web
from ontology.web import auth as auth_mod
from ontology.web.runs import RunManager

PW = "correct horse battery"


def _shape(value: Any) -> Any:
    """The key structure of a JSON value (lists: the shape of the first item)."""
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_shape(value[0])] if value else []
    return type(value).__name__ if value is not None else "null"


def _scenario(settings: Settings, tmp_path) -> list[tuple[str, int, Any]]:
    steps: list[tuple[str, int, Any]] = []

    def note(name: str, resp, expect: int | tuple[int, ...]) -> Any:
        ok = expect if isinstance(expect, tuple) else (expect,)
        assert resp.status_code in ok, f"{name}: {resp.status_code} {resp.text[:300]}"
        try:
            body = resp.json()
        except ValueError:
            body = resp.text[:0]
        steps.append((name, resp.status_code, _shape(body)))
        return body

    store = Store.for_settings(settings)
    admin = acc.Accounts(store).create_user(
        "admin@example.com", password=PW, is_admin=True, clearance="R"
    )
    client = TestClient(web.create_app(settings, runs=RunManager(settings, jobs=dict)))
    note(
        "login",
        client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW}),
        200,
    )
    note("me", client.get("/api/auth/me"), 200)
    note(
        "bad login",
        client.post("/api/auth/login", json={"email": "admin@example.com", "password": "x" * 14}),
        401,
    )
    note("create project", client.post("/api/projects", json={"slug": "beta", "name": "Beta"}), 201)
    note("dup project", client.post("/api/projects", json={"slug": "beta"}), (400, 409))
    note("list projects", client.get("/api/projects"), 200)
    note("show project", client.get("/api/projects/beta"), 200)

    folder = tmp_path / "data"
    folder.mkdir(parents=True)
    (folder / "people.csv").write_text("id,name\n1,Kim\n2,Lee\n", encoding="utf-8")
    note(
        "add source",
        client.post(
            "/api/projects/beta/sources",
            json={"name": "people", "kind": "files", "locator": str(folder)},
        ),
        201,
    )
    note(
        "dup source",
        client.post(
            "/api/projects/beta/sources",
            json={"name": "people", "kind": "files", "locator": str(folder)},
        ),
        (400, 409),
    )
    up = client.post(
        "/api/projects/beta/sources",
        data={"name": "uploaded", "kind": "files"},
        files=[("files", ("a.csv", b"x,y\n1,2\n", "text/csv"))],
    )
    note("upload source", up, 201)
    srcs = note("list sources", client.get("/api/projects/beta/sources"), 200)
    assert sorted(s["name"] for s in srcs["sources"]) == ["people", "uploaded"]
    note("source freshness", client.get("/api/projects/beta/sources/freshness"), 200)
    note("runs", client.get("/api/projects/beta/runs"), 200)
    note("revisions", client.get("/api/projects/beta/ontology/revisions"), 200)
    note("concepts", client.get("/api/projects/beta/ontology/concepts"), (200, 404))
    note("review", client.get("/api/projects/beta/review"), 200)
    note("exports", client.get("/api/projects/beta/exports"), 200)

    note("users", client.get("/api/users"), 200)
    invited = note(
        "create user",
        client.post("/api/users", json={"email": "lee@example.com", "name": "Lee"}),
        201,
    )
    uid = invited["user"]["id"]
    note("members", client.get("/api/projects/beta/members"), 200)
    note(
        "add member",
        client.post(
            "/api/projects/beta/members", json={"email": "lee@example.com", "role": "editor"}
        ),
        201,
    )
    note(
        "member role",
        client.patch(f"/api/projects/beta/members/{uid}", json={"role": "owner"}),
        200,
    )
    note("members again", client.get("/api/projects/beta/members"), 200)
    note("audit actions", client.get("/api/audit/actions"), 200)
    note("audit", client.get("/api/audit"), 200)
    note("project audit", client.get("/api/projects/beta/audit"), (200, 404))

    note(
        "eval add",
        client.post(
            "/api/projects/beta/eval/items",
            json={"claim": "Kim is a person", "expected": "supported"},
        ),
        201,
    )
    note(
        "eval dup",
        client.post(
            "/api/projects/beta/eval/items",
            json={"claim": "Kim is a person", "expected": "supported"},
        ),
        409,
    )
    note("eval items", client.get("/api/projects/beta/eval/items"), 200)
    note("eval runs", client.get("/api/projects/beta/eval/runs"), 200)

    view = store.project("beta")
    run = view.create_run(kind="build", source_id=None)
    view.update_run(run.id, status="succeeded")
    view.save_snapshot(run.id, merged.build("beta"))
    note("playground conversations", client.get("/api/projects/beta/playground/conversations"), 200)
    note("playground checks", client.get("/api/projects/beta/playground/checks"), 200)

    made = note(
        "token create", client.post("/api/projects/beta/agent/tokens", json={"name": "bot"}), 201
    )
    note("tokens", client.get("/api/projects/beta/agent/tokens"), 200)
    note("token usage", client.get("/api/projects/beta/agent/usage"), 200)
    note(
        "token rotate",
        client.post(f"/api/projects/beta/agent/tokens/{made['record']['id']}/rotate"),
        200,
    )
    note(
        "token revoke",
        client.delete(f"/api/projects/beta/agent/tokens/{made['record']['id']}"),
        200,
    )

    note("revisions after build", client.get("/api/projects/beta/ontology/revisions"), 200)
    note("publish state", client.get("/api/projects/beta/ontology/publish"), 200)
    note("approval on", client.patch("/api/projects/beta", json={"publish_approval": True}), 200)
    note("publish state on", client.get("/api/projects/beta/ontology/publish"), 200)
    note("approval off", client.patch("/api/projects/beta", json={"publish_approval": False}), 200)

    note("clearance", client.patch(f"/api/users/{uid}", json={"clearance": "C"}), 200)
    note("user list after", client.get("/api/users"), 200)
    note("project delete refused", client.delete("/api/projects/beta"), (400, 409))
    note("archive", client.post("/api/projects/beta/archive"), 200)
    note("delete impact", client.get("/api/projects/beta/delete-impact"), 200)
    note("logout", client.post("/api/auth/logout"), (200, 204))
    assert admin.id
    return steps


def _settings(monkeypatch, tmp_path, name: str, *, postgres: str | None) -> Settings:
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / name / "home"))
    monkeypatch.setenv("ONTOLOGY_EXPORTS_DIR", str(tmp_path / name / "exports"))
    monkeypatch.setenv("ONTOLOGY_AUTH", "accounts")
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1")
    if postgres:
        monkeypatch.setenv("ONTOLOGY_STORE", "postgres")
        monkeypatch.setenv("ONTOLOGY_STORE_SCHEMA", postgres)
        monkeypatch.setenv("POSTGRES_HOST", PG_HOST)
        monkeypatch.setenv("POSTGRES_PORT", str(PG_PORT))
        monkeypatch.setenv("POSTGRES_USER", "ontology")
        monkeypatch.setenv("POSTGRES_PASSWORD", "")
        monkeypatch.setenv("POSTGRES_DATABASE", "ontology")
    else:
        monkeypatch.delenv("ONTOLOGY_STORE", raising=False)
    return Settings.from_env()


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(acc, "PBKDF2_ROUNDS", 1000)
    monkeypatch.setattr(acc, "_DUMMY_HASH", None)
    monkeypatch.setattr(auth_mod, "FAIL_DELAY_S", 0.0)


@pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")
def test_the_app_gives_the_same_answers_on_both_stores(tmp_path, monkeypatch):
    schema = f"onto_store_test_{uuid.uuid4().hex[:10]}"
    sqlite_steps = _scenario(
        _settings(monkeypatch, tmp_path, "sqlite", postgres=None), tmp_path / "s"
    )
    settings = _settings(monkeypatch, tmp_path, "pg", postgres=schema)
    try:
        pg_steps = _scenario(settings, tmp_path / "p")
        store = Store.for_settings(settings)
        assert isinstance(store._backend, PostgresBackend)
        assert not (tmp_path / "pg" / "home" / "ontology.db").exists()
    finally:
        from conftest import make_pg_backend

        make_pg_backend(schema).drop_schema()
        close_pools()
    assert [s[0] for s in sqlite_steps] == [s[0] for s in pg_steps]
    for (name, code_a, shape_a), (_, code_b, shape_b) in zip(sqlite_steps, pg_steps, strict=True):
        assert (code_a, shape_a) == (code_b, shape_b), name


def test_the_scenario_on_sqlite_alone(tmp_path, monkeypatch):
    steps = _scenario(_settings(monkeypatch, tmp_path, "sqlite", postgres=None), tmp_path / "s")
    assert len(steps) > 40
