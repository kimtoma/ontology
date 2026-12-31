# SPDX-License-Identifier: MIT
"""Deleting an archived project for good: the store (every project-scoped row in one
transaction, the audit log kept, the slug free again), the API (admins only, archived
projects only, nothing active, sources removed first and a failure keeps the project, the
project's files removed afterwards) and the CLI (a typed confirmation)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from ontology.ontology import model as merged
from ontology.playground.checks import CheckStore
from ontology.playground.store import IndexRow
from ontology.store import db as store_db
from ontology.store.accounts import Accounts
from ontology.store.agent_proposals import Proposal
from ontology.store.db import ProjectStore, Store
from ontology.store.decisions import Decision
from ontology.store.documents import DocumentStore

# --- store ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Chunk:
    index: int
    section_path: str
    page: int | None
    kind: str
    text: str
    tokens: int


def _v10_rows(conn: sqlite3.Connection, pid: str) -> None:
    """One row in each of the unused v10 tables (only their NOT NULL columns)."""
    now = "2026-01-01T00:00:00Z"
    tag = pid[-6:]
    conn.execute(
        "INSERT INTO object_types (project_id, id, class_local, created_at, updated_at) "
        "VALUES (?, ?, 'C', ?, ?)",
        (pid, f"ot_{tag}", now, now),
    )
    conn.execute(
        "INSERT INTO logic_defs (project_id, id, kind, name, created_at, updated_at) "
        "VALUES (?, ?, 'function', 'f', ?, ?)",
        (pid, f"ld_{tag}", now, now),
    )
    conn.execute(
        "INSERT INTO logic_def_history (project_id, def_id, version, spec_json, status, "
        "changed_at) VALUES (?, ?, 1, '{}', 'draft', ?)",
        (pid, f"ld_{tag}", now),
    )
    conn.execute(
        "INSERT INTO logic_candidates (project_id, id, kind, name, created_at) "
        "VALUES (?, ?, 'function', 'f', ?)",
        (pid, f"lc_{tag}", now),
    )
    conn.execute(
        "INSERT INTO action_runs (project_id, id, action_name, status, created_at) "
        "VALUES (?, ?, 'a', 'previewed', ?)",
        (pid, f"ar_{tag}", now),
    )
    conn.execute(
        "INSERT INTO object_edits (project_id, object_type, object_key, property, edited_at) "
        "VALUES (?, 'C', 'k', 'p', ?)",
        (pid, now),
    )
    conn.execute(
        "INSERT INTO workflow_runs (project_id, id, workflow_name, trigger, fire_slot, status, "
        "started_at) VALUES (?, ?, 'w', 'manual', 's', 'succeeded', ?)",
        (pid, f"wr_{tag}", now),
    )


def _populate(store: Store, slug: str) -> dict[str, str]:
    """A project with rows in every project-scoped table a test can reasonably fill; returns
    the ids of the rows that live in tables without a ``project_id`` column."""
    view = store.create_project(slug)
    src = view.add_source(name="docs", kind="documents", locator=json.dumps({"path": "/x"}))
    DocumentStore(view).replace_document(
        source_id=src.id,
        path="a.md",
        title="a",
        mime="text/markdown",
        engine="md",
        sha256="0" * 64,
        size=1,
        pages=None,
        chunks=[_Chunk(0, "a", None, "text", "본문", 1)],
    )
    source_run = view.create_run(kind="extract", source_id=src.id)
    view.start_step(source_run.id, "extract")
    view.update_run(source_run.id, status="succeeded")
    build = view.create_run(kind="build", source_id=None)  # project-wide: no source
    view.start_step(build.id, "merge")
    view.update_run(build.id, status="succeeded")
    view.save_snapshot(build.id, merged.build(slug))
    view.decisions().put(Decision("alignment", "concept-x", "reject", {"relation": "none"}))
    _raw, token = view.agent_tokens().create("agent")
    view.agent_tokens().record_call(token.id, "rest", "concepts", True, 3)
    view.agent_proposals().add(
        Proposal(kind="synonym", concept_id="c1", token_id=token.id, fingerprint=f"fp-{slug}")
    )
    pg = view.playground()
    cid = pg.create_conversation("scope", "질문")
    pg.add_message(cid, "user", "질문")
    pg.replace_index("scope", [IndexRow("e1", "class", "sha", None, "m")], revision=1, model="m")
    CheckStore(store, view.id).put("sparql", "ASK {}", {}, "local")
    evals = view.evaluation()
    item = evals.add_item(f"{slug} claim", "supported")
    item_id = item["id"] if "id" in item else evals.list_items()[0]["id"]
    eval_run = evals.start_run(1, 1)
    evals.record_result(
        eval_run["id"],
        {"item_id": item_id, "claim": "c", "expected": "supported", "verdict": "supported"},
    )
    evals.finish_run(eval_run["id"], "succeeded", metrics={})
    view.acquire_leases(["docs"], "test")
    from ontology.store.confirmations import Confirmation, Feedback

    conf = view.confirmations()
    conf.record(Confirmation("concept", "concept-x", actor=f"{slug}@example.com", area="docs"))
    conf.designate("docs", f"{slug}@example.com", by="local")
    conf.add_feedback(Feedback("wrong", question="q", answer="a"))
    accounts = Accounts(store)
    user = accounts.by_email(f"{slug}@example.com") or accounts.create_user(f"{slug}@example.com")
    accounts.add_member(view.id, user.id, "editor")
    accounts.record("project.create", actor="local", project_id=view.id, target=slug)
    with sqlite3.connect(store.path) as conn:
        _v10_rows(conn, view.id)
    return {
        "id": view.id,
        "source": src.id,
        "source_run": source_run.id,
        "build": build.id,
        "token": token.id,
        "conversation": cid,
        "eval_run": eval_run["id"],
    }


def _project_tables(conn: sqlite3.Connection) -> list[str]:
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return sorted(
        t for t in tables if "project_id" in {c[1] for c in conn.execute(f"PRAGMA table_info({t})")}
    )


def _rows_of(conn: sqlite3.Connection, ids: dict[str, str]) -> dict[str, int]:
    """Row counts of one project in every project-scoped table (and the child tables
    without a ``project_id`` column)."""
    pid = ids["id"]
    out = {
        t: conn.execute(f"SELECT count(*) FROM {t} WHERE project_id = ?", (pid,)).fetchone()[0]
        for t in _project_tables(conn)
    }
    children = {
        "documents": ("SELECT count(*) FROM documents WHERE source_id = ?", ids["source"]),
        "steps": (
            "SELECT count(*) FROM steps WHERE run_id IN (?, ?)",
            (ids["source_run"], ids["build"]),
        ),
        "agent_calls": ("SELECT count(*) FROM agent_calls WHERE token_id = ?", ids["token"]),
        "playground_messages": (
            "SELECT count(*) FROM playground_messages WHERE conversation_id = ?",
            ids["conversation"],
        ),
        "eval_results": ("SELECT count(*) FROM eval_results WHERE run_id = ?", ids["eval_run"]),
        "projects": ("SELECT count(*) FROM projects WHERE id = ?", pid),
    }
    for name, (sql, args) in children.items():
        params = args if isinstance(args, tuple) else (args,)
        out[f"~{name}"] = conn.execute(sql, params).fetchone()[0]
    return out


def test_delete_project_removes_every_project_scoped_row(isolated_env):
    store = Store.for_home(Path(isolated_env) / "home")
    gone = _populate(store, "gone")
    kept = _populate(store, "kept")
    with sqlite3.connect(store.path) as conn:
        before_gone = _rows_of(conn, gone)
        before_kept = _rows_of(conn, kept)
    # every table the test fills has a row (the test really covers it)
    assert {t for t, n in before_gone.items() if n == 0} == set(), before_gone

    store.archive_project("gone")
    counts = store.delete_project("gone")

    assert counts["revisions"] == 1 and counts["sources"] == 1
    with sqlite3.connect(store.path) as conn:
        after_gone = _rows_of(conn, gone)
        after_kept = _rows_of(conn, kept)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # the audit log outlives projects by design; nothing else of the project is left
    assert {t: n for t, n in after_gone.items() if n} == {"audit_log": 1}
    assert after_kept == before_kept  # another project's rows are untouched
    assert store.get_project("gone") is None
    assert (
        Accounts(store).role_of(gone["id"], Accounts(store).by_email("gone@example.com").id) is None
    )
    # the slug is free again, as a new project with no data
    again = store.create_project("gone")
    assert again.id != gone["id"] and again.list_sources() == [] and again.latest_revision() is None


def test_delete_project_covers_every_table_with_a_project_id(isolated_env):
    """A new per-project table must be added to the delete order (or kept on purpose)."""
    store = Store.for_home(Path(isolated_env) / "home")
    with sqlite3.connect(store.path) as conn:
        tables = set(_project_tables(conn))
    assert tables - set(store_db.PROJECT_DELETE_TABLES) == store_db.PROJECT_TABLES_KEPT


def test_delete_project_refuses_the_default_project(isolated_env):
    store = Store.for_home(Path(isolated_env) / "home")
    with pytest.raises(ValueError, match="default project"):
        store.delete_project(store.default_project_id)
    with pytest.raises(ValueError, match="default project"):
        store.delete_project(store.default_project().slug)
    assert store.get_project(store.default_project_id) is not None
    with pytest.raises(store_db.ProjectNotFound):
        store.delete_project("nope")


def test_project_view_has_no_self_scoped_delete(isolated_env):
    """``delete_project`` takes no ``project_id`` keyword: a project view never forwards
    its own id into it by accident."""
    store = Store.for_home(Path(isolated_env) / "home")
    assert "delete_project" not in store_db._project_scoped_methods(Store)
    view = store.create_project("beta")
    assert isinstance(view, ProjectStore)


def test_delete_project_refuses_a_project_that_is_not_archived(isolated_env):
    store = Store.for_home(Path(isolated_env) / "home")
    store.create_project("live")
    with pytest.raises(store_db.ProjectNotArchived):
        store.delete_project("live")
    assert store.get_project("live") is not None
    store.archive_project("live")
    store.delete_project("live")
    assert store.get_project("live") is None


# --- API -----------------------------------------------------------------------------------

API = "/api"
BETA = f"{API}/projects/beta"


@pytest.fixture
def web_env(isolated_env, monkeypatch):
    """The service app over a temp home (fake jobs) with project beta."""
    from fastapi.testclient import TestClient

    from ontology.config import Settings
    from ontology.web import app as web
    from ontology.web.runs import RunManager
    from tests.test_web_api import FakeJobs

    settings = Settings.from_env()
    c = TestClient(web.create_app(settings, runs=RunManager(settings, jobs=FakeJobs().table)))
    assert c.post(f"{API}/projects", json={"slug": "beta", "name": "Beta"}).status_code == 201
    return {"c": c, "settings": settings, "store": Store.for_home(settings.home)}


def _docs(root: Path) -> Path:
    d = root / "docs-src"
    d.mkdir(parents=True, exist_ok=True)
    (d / "a.md").write_text("# a\n본문\n", encoding="utf-8")
    return d


def _snapshot(view: ProjectStore) -> str:
    run = view.create_run(kind="build", source_id=None)
    view.update_run(run.id, status="succeeded")
    view.save_snapshot(run.id, merged.build(view.slug))
    return run.id


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_delete_refuses_default_and_unarchived_projects(web_env):
    c = web_env["c"]
    resp = c.delete(BETA)
    assert resp.status_code == 409 and resp.json()["error"] == "project_not_archived"
    default = web_env["store"].default_project().slug
    resp = c.delete(f"{API}/projects/{default}")
    assert resp.status_code == 409 and resp.json()["error"] == "default_project"
    resp = c.delete(f"{API}/projects/nope")
    assert resp.status_code == 404 and resp.json()["error"] == "unknown_project"
    assert web_env["store"].get_project("beta") is not None


def test_delete_archived_project_removes_it_and_its_files(web_env, isolated_env):
    c, settings, store = web_env["c"], web_env["settings"], web_env["store"]
    beta = store.project("beta")
    resp = c.post(
        f"{BETA}/sources",
        json={"name": "docs", "kind": "documents", "locator": str(_docs(Path(isolated_env)))},
    )
    assert resp.status_code == 201, resp.text
    src = beta.get_source("docs")
    src_run = beta.create_run(kind="extract", source_id=src.id)
    beta.update_run(src_run.id, status="succeeded")
    build_id = _snapshot(beta)
    made = c.post(f"{BETA}/agent/tokens", json={"name": "a"}).json()
    agent = {"Authorization": f"Bearer {made['token']}"}
    assert c.get("/agent/v1/revisions", headers=agent).status_code == 200
    # the project's files, and look-alikes of another project that must stay
    home, exports = Path(settings.home), Path(settings.exports_dir)
    other = store.create_project("other")
    mine = [
        _write(home / "uploads" / ".projects" / beta.id / "up" / "a.md"),
        _write(exports / "beta" / "r0001" / "export.json", json.dumps({"project": beta.id})),
        _write(exports / "beta" / ".r0002.x.tmp" / "f.ttl"),
        _write(home / "cache" / f"ontology-{beta.id}-r1-abc123.ttl"),
        _write(home / "logs" / "runs" / f"{build_id}.log"),
        _write(home / "logs" / "runs" / f"{src_run.id}.log"),
        _write(exports / "docs" / src_run.id / "report.md"),
    ]
    theirs = [
        _write(home / "uploads" / ".projects" / other.id / "up" / "a.md"),
        _write(exports / "beta" / "r0003" / "export.json", json.dumps({"project": other.id})),
        _write(home / "cache" / f"ontology-{other.id}-r1-abc123.ttl"),
        _write(exports / "docs" / "20260101T000000Z-abcdef" / "report.md"),
        _write(home / "reports" / "align" / "docs" / "x.md"),
    ]
    assert c.post(f"{BETA}/archive").status_code == 200

    resp = c.delete(BETA)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["slug"], body["sources"], body["revisions"]) == ("beta", 1, 1)
    assert store.get_project("beta") is None
    assert "beta" not in [p["slug"] for p in c.get(f"{API}/projects").json()["projects"]]
    assert c.get(BETA).json()["error"] == "unknown_project"
    assert c.get("/agent/v1/revisions", headers=agent).status_code == 401
    assert [p for p in mine if p.exists()] == []
    assert [p for p in theirs if not p.exists()] == []
    assert not (home / "uploads" / ".projects" / beta.id).exists()
    assert (exports / "beta").is_dir()  # another project's revision is still in it
    entry = Accounts(store).list_audit(action="project.delete")[0]
    assert entry["project_id"] == beta.id and entry["target"] == "beta"
    assert entry["detail"]["name"] == "Beta" and entry["detail"]["sources"] == 1
    # the slug can be taken again
    again = c.post(f"{API}/projects", json={"slug": "beta"})
    assert again.status_code == 201 and again.json()["id"] != beta.id
    assert again.json()["sources"] == 0 and again.json()["latest_revision"] is None


def test_delete_removes_documents_sources_first_and_drops_only_files_databases(
    web_env, monkeypatch
):
    from ontology.structured import remove

    c, store = web_env["c"], web_env["store"]
    beta = store.project("beta")
    beta.add_source(name="a-db", kind="database", locator=json.dumps({"dsn": "postgresql://h/x"}))
    beta.add_source(
        name="b-files",
        kind="files",
        locator=json.dumps({"path": "/x"}),
        pg_database="ontology_src_b_files",
    )
    beta.add_source(name="z-docs", kind="documents", locator=json.dumps({"path": "/y"}))
    calls = []

    def fake(settings, view, src, *, drop_db=False, force=False, notify=None, **_kw):
        calls.append((src.name, drop_db, force))
        view.delete_source(src.id)

    monkeypatch.setattr(remove, "remove_source", fake)
    assert c.post(f"{BETA}/archive").status_code == 200
    resp = c.delete(BETA, params={"force": "true"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["sources"] == 3
    assert calls == [("z-docs", False, True), ("a-db", False, True), ("b-files", True, True)]


def test_a_failed_source_removal_keeps_the_project_and_a_retry_continues(web_env, monkeypatch):
    from ontology.structured import remove

    c, store = web_env["c"], web_env["store"]
    beta = store.project("beta")
    beta.add_source(name="docs", kind="documents", locator=json.dumps({"path": "/y"}))
    beta.add_source(
        name="files",
        kind="files",
        locator=json.dumps({"path": "/x"}),
        pg_database="ontology_src_files",
    )
    _snapshot(beta)
    fail = {"on": "files"}

    def fake(settings, view, src, *, drop_db=False, force=False, notify=None, **_kw):
        if src.name == fail["on"]:
            raise remove.RemoveError("backend down: start the services")
        view.delete_source(src.id)

    monkeypatch.setattr(remove, "remove_source", fake)
    assert c.post(f"{BETA}/archive").status_code == 200
    resp = c.delete(BETA)
    assert resp.status_code == 409 and resp.json()["error"] == "remove_failed"
    assert "backend down" in resp.json()["detail"]
    kept = store.get_project("beta")
    assert kept is not None and kept.archived
    assert [s.name for s in store.project("beta").list_sources()] == ["files"]
    assert store.project("beta").latest_revision() == 1
    assert Accounts(store).list_audit(action="project.delete") == []
    fail["on"] = None
    resp = c.delete(BETA)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["sources"], resp.json()["revisions"]) == (1, 1)
    assert store.get_project("beta") is None


def test_delete_refuses_while_a_run_or_evaluation_is_active(web_env):
    from ontology.web import eval_api

    c, store = web_env["c"], web_env["store"]
    beta = store.project("beta")
    assert c.post(f"{BETA}/archive").status_code == 200
    # a run left 'running' by a dead process is reaped, it does not block
    dead = beta.create_run(
        kind="build", source_id=None, params={"pid": 2**22 + 7}, status="running"
    )
    live = beta.create_run(kind="build", source_id=None, status="running")
    resp = c.delete(BETA)
    assert resp.status_code == 409 and resp.json()["error"] == "run_active", resp.text
    assert store.get_run(dead.id).status == "failed"
    beta.update_run(live.id, status="succeeded")
    # the workspace lease held by another operation (a CLI build)
    token = beta.acquire_leases(["*workspace*"], "build")
    try:
        resp = c.delete(BETA)
        assert resp.status_code == 409 and resp.json()["error"] == "run_active"
    finally:
        store.release_lease(token)
    # an evaluation run this service works on
    api = c.app.state.api
    run = beta.evaluation().start_run(1, 1)
    jobs = eval_api.jobs_of(api)
    jobs.live[run["id"]] = (None, None)
    try:
        resp = c.delete(BETA)
        assert resp.status_code == 409 and resp.json()["error"] == "run_active"
    finally:
        jobs.live.pop(run["id"], None)
    assert store.get_project("beta") is not None
    # an evaluation row no job works on (a restarted service) is closed, then deleted
    resp = c.delete(BETA)
    assert resp.status_code == 200, resp.text
    assert api.runs.busy() is None  # the claim was released


def test_delete_needs_an_admin_with_accounts(isolated_env, monkeypatch):
    from tests.test_permissions import Env

    env = Env(monkeypatch)
    assert env.admin.post(f"{BETA}/archive").status_code == 200
    resp = env.client(None).delete(BETA)
    assert resp.status_code == 401 and resp.json()["error"] == "login_required"
    owner = env.client("owner@example.com", role="owner")
    resp = owner.delete(BETA)
    assert resp.status_code == 403 and resp.json()["permission"] == "project.delete"
    resp = env.client("stranger@example.com").delete(BETA)
    assert resp.status_code == 404 and resp.json()["error"] == "unknown_project"
    assert "project.delete" in env.admin.get(f"{API}/auth/me").json()["installation_permissions"]
    assert "project.delete" not in owner.get(f"{API}/auth/me").json()["installation_permissions"]
    resp = env.admin.delete(BETA)
    assert resp.status_code == 200, resp.text
    entry = env.accounts.list_audit(action="project.delete")[0]
    assert entry["actor"] == "admin@example.com" and entry["project_id"] == env.beta.id


# --- CLI -----------------------------------------------------------------------------------


@pytest.fixture
def cli_env(isolated_env, monkeypatch):
    from ontology import cli_ops
    from ontology.config import Settings
    from tests.test_projects_api import _down

    monkeypatch.setattr(cli_ops, "http_client", _down)
    monkeypatch.delenv("ONTOLOGY_PROJECT", raising=False)
    settings = Settings.from_env()
    store = Store.for_home(settings.home, default_project_slug=settings.workspace)
    store.create_project("beta", name="Beta")
    store.archive_project("beta")
    return {"settings": settings, "store": store}


def test_cli_project_delete_asks_for_the_slug(cli_env):
    from typer.testing import CliRunner

    from ontology.cli import app as cli_app

    runner, store = CliRunner(), cli_env["store"]
    res = runner.invoke(cli_app, ["project", "delete", "beta"])  # no terminal, no --yes
    assert res.exit_code == 2, res.output
    assert "--yes" in res.output
    res = runner.invoke(cli_app, ["project", "delete", "beta"], input="Beta\n")
    assert res.exit_code == 1, res.output
    assert store.get_project("beta") is not None
    res = runner.invoke(cli_app, ["project", "delete", "beta"], input="beta\n")
    assert res.exit_code == 0, res.output
    assert "deleted project beta" in res.output
    assert store.get_project("beta") is None


def test_cli_project_delete_with_yes(cli_env):
    from typer.testing import CliRunner

    from ontology.cli import app as cli_app

    runner, store = CliRunner(), cli_env["store"]
    store.create_project("gamma")
    res = runner.invoke(cli_app, ["project", "delete", "gamma", "--yes", "--json"])
    assert res.exit_code == 1 and json.loads(res.stdout)["error"] == "project_not_archived"
    res = runner.invoke(cli_app, ["project", "delete", "beta", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout) | {"messages": []} == {
        "slug": "beta",
        "sources": 0,
        "revisions": 0,
        "messages": [],
    }
    assert store.get_project("beta") is None
    res = runner.invoke(cli_app, ["project", "delete", "default", "--yes"])
    assert res.exit_code == 1


def test_an_unexpected_error_while_removing_a_source_keeps_the_project(web_env, monkeypatch):
    from ontology.structured import remove

    c, store = web_env["c"], web_env["store"]
    store.project("beta").add_source(name="docs", kind="documents", locator='{"path": "/y"}')

    def broken(*_a, **_kw):
        raise OSError("disk went away")

    monkeypatch.setattr(remove, "remove_source", broken)
    assert c.post(f"{BETA}/archive").status_code == 200
    resp = c.delete(BETA)
    assert resp.status_code == 409 and resp.json()["error"] == "remove_failed"
    assert "disk went away" in resp.json()["detail"]
    assert [s.name for s in store.project("beta").list_sources()] == ["docs"]


def test_delete_rechecks_the_archive_state_before_removing_any_source(web_env, monkeypatch):
    from ontology.structured import remove
    from ontology.web import projects

    c, store = web_env["c"], web_env["store"]
    store.project("beta").add_source(
        name="docs", kind="documents", locator=json.dumps({"path": "/y"})
    )
    assert c.post(f"{BETA}/archive").status_code == 200
    removed = []
    monkeypatch.setattr(remove, "remove_source", lambda *a, **kw: removed.append(a))
    real = projects._refuse_if_busy

    def unarchive_after(api, ctx):
        real(api, ctx)
        store.unarchive_project("beta")  # an owner unarchives mid-delete

    monkeypatch.setattr(projects, "_refuse_if_busy", unarchive_after)
    resp = c.delete(BETA)
    assert resp.status_code == 409 and resp.json()["error"] == "project_not_archived", resp.text
    assert removed == [] and store.get_project("beta") is not None


def test_unarchive_is_refused_while_the_workspace_is_claimed(web_env):
    from ontology.web.runs import WORKSPACE

    c, store = web_env["c"], web_env["store"]
    assert c.post(f"{BETA}/archive").status_code == 200
    api = c.app.state.api
    api.runs.claim(WORKSPACE, "delete", project=store.get_project("beta").id)
    try:
        resp = c.post(f"{BETA}/unarchive")
        assert resp.status_code == 409 and resp.json()["error"] == "run_active", resp.text
        assert store.get_project("beta").archived
    finally:
        api.runs.release(WORKSPACE, project=store.get_project("beta").id)
    assert c.post(f"{BETA}/unarchive").status_code == 200


# --- delete impact -----------------------------------------------------------------------------


def test_delete_impact_counts_what_delete_project_removes(isolated_env):
    store = Store.for_home(Path(isolated_env) / "home")
    gone = _populate(store, "gone")
    _populate(store, "kept")
    impact = store.project_delete_impact("gone")
    with sqlite3.connect(store.path) as conn:
        rows = _rows_of(conn, gone)
    assert impact == {
        "revisions": rows["ontology_snapshots"],
        "review_decisions": rows["review_decisions"],
        "playground_conversations": rows["playground_conversations"],
        "eval_items": rows["eval_items"],
        "agent_proposals": rows["agent_proposals"],
        "members": rows["memberships"],
    }
    assert all(n == 1 for n in impact.values()), impact
    # never a self-scoped call through a project view
    assert "project_delete_impact" not in store_db._project_scoped_methods(Store)
    assert set(store_db.PROJECT_IMPACT_TABLES.values()) <= set(store_db.PROJECT_DELETE_TABLES)
    store.archive_project("gone")
    assert store.delete_project("gone")["revisions"] == impact["revisions"]


def _impact_project(store: Store) -> ProjectStore:
    """Project beta with active, revoked and expired tokens and one source of each kind."""
    beta = store.project("beta")
    tokens = beta.agent_tokens()
    _raw, busy = tokens.create("claude-desktop", scopes=("read", "propose"))
    tokens.record_call(busy.id, "mcp", "concepts", True, 3)
    tokens.record_call(busy.id, "rest", "search", True, 4)
    tokens.touch(busy.id)
    _raw, idle = tokens.create("idle-agent", expires_days=30)
    _raw, revoked = tokens.create("old")
    tokens.record_call(revoked.id, "rest", "search", True, 4)
    tokens.revoke(revoked.id)
    _raw, expired = tokens.create("expired", expires_days=1)
    with sqlite3.connect(store.path) as conn:
        conn.execute(
            "UPDATE agent_tokens SET expires_at = '2020-01-01T00:00:00.000+00:00' WHERE id = ?",
            (expired.id,),
        )
    beta.add_source(
        name="crm",
        kind="database",
        locator="postgresql://reader:s3cret-pw@db.example.com:5432/crm",
    )
    beta.add_source(
        name="sheets",
        kind="files",
        locator=json.dumps({"path": "/data/sheets"}),
        pg_database="ontology_src_sheets",
    )
    beta.add_source(name="manuals", kind="documents", locator=json.dumps({"path": "/y"}))
    beta.add_source(name="memos", kind="documents", locator=json.dumps({"path": "/z"}))
    return beta


def test_delete_impact_lists_tokens_sources_and_counts(web_env, monkeypatch):
    from ontology.engine.export_job import project_exports_dir
    from ontology.structured import remove

    c, settings, store = web_env["c"], web_env["settings"], web_env["store"]
    beta = _impact_project(store)
    _snapshot(beta)
    _write(project_exports_dir(settings, beta) / "r0001" / "ontology.ttl")
    _write(project_exports_dir(settings, beta) / "r0002" / "ontology.ttl")
    assert c.post(f"{BETA}/archive").status_code == 200

    resp = c.get(f"{BETA}/delete-impact")
    assert resp.status_code == 200, resp.text
    assert "s3cret-pw" not in resp.text
    body = resp.json()
    active = {t["name"]: t for t in body["tokens"]["active"]}
    assert set(active) == {"claude-desktop", "idle-agent"}
    assert body["tokens"]["inactive"] == 2
    busy = active["claude-desktop"]
    assert busy["calls_30d"] == 2 and busy["last_used_at"] and busy["expires_at"] is None
    assert busy["scopes"] == ["read", "propose"] and busy["id"].startswith("tok_")
    idle = active["idle-agent"]
    assert idle["calls_30d"] == 0 and idle["last_used_at"] is None and idle["expires_at"]
    assert set(busy) == {"id", "name", "scopes", "last_used_at", "expires_at", "calls_30d"}
    assert body["sources"]["files"] == [{"name": "sheets", "database": "ontology_src_sheets"}]
    [db] = body["sources"]["database"]
    assert db["name"] == "crm" and "db.example.com" in db["locator"]
    assert "***" in db["locator"]
    assert body["sources"]["documents"] == 2
    counts = body["counts"]
    assert counts["revisions"] == 1 and counts["exported_revisions"] == 2
    assert counts == {
        "revisions": 1,
        "exported_revisions": 2,
        "review_decisions": 0,
        "playground_conversations": 0,
        "eval_items": 0,
        "agent_proposals": 0,
        "members": 0,
    }

    def fake(settings, view, src, *, drop_db=False, force=False, notify=None, **_kw):
        view.delete_source(src.id)

    monkeypatch.setattr(remove, "remove_source", fake)
    deleted = c.delete(BETA).json()
    assert deleted["revisions"] == counts["revisions"]
    assert deleted["sources"] == 4  # files + database + documents


def test_delete_impact_of_an_empty_project(web_env):
    c = web_env["c"]
    body = c.get(f"{BETA}/delete-impact").json()  # active projects answer too
    assert body["tokens"] == {"active": [], "inactive": 0}
    assert body["sources"] == {"files": [], "database": [], "documents": 0}
    assert set(body["counts"].values()) == {0}
    assert c.get(f"{API}/projects/nope/delete-impact").status_code == 404


def test_delete_impact_needs_an_admin_with_accounts(isolated_env, monkeypatch):
    from tests.test_permissions import Env

    env = Env(monkeypatch)
    assert env.admin.post(f"{BETA}/archive").status_code == 200
    resp = env.client(None).get(f"{BETA}/delete-impact")
    assert resp.status_code == 401 and resp.json()["error"] == "login_required"
    owner = env.client("owner@example.com", role="owner")
    resp = owner.get(f"{BETA}/delete-impact")
    assert resp.status_code == 403 and resp.json()["permission"] == "project.delete"
    resp = env.client("stranger@example.com").get(f"{BETA}/delete-impact")
    assert resp.status_code == 404 and resp.json()["error"] == "unknown_project"
    resp = env.admin.get(f"{BETA}/delete-impact")
    assert resp.status_code == 200, resp.text
    # the owner and the admin are members of beta
    assert resp.json()["counts"]["members"] == 2


def test_delete_project_leaves_no_source_grades(isolated_env):
    store = Store.for_home(Path(isolated_env) / "home")
    gone = _populate(store, "gone")
    kept = _populate(store, "kept")
    store.set_detected_grade(gone["source"], "C", {"k": "v"})
    store.confirm_source_grades({kept["source"]: "C"}, by="owner")
    store.archive_project("gone")
    store.delete_project("gone")
    with sqlite3.connect(store.path) as conn:
        ids = [r[0] for r in conn.execute("SELECT source_id FROM source_grades")]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert ids == [kept["source"]]
