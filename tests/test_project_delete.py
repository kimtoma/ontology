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
