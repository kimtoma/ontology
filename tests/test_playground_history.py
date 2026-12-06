# SPDX-License-Identifier: MIT
"""Playground conversations belong to the user who started them, can be shared with the
project, and keep data questions and queries next to the chat turns."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ontology.config import Settings
from ontology.ontology.model import MergedOntology, OClass
from ontology.playground import store as pstore
from ontology.store.db import MIGRATIONS, Store
from ontology.web import app as web
from tests.test_permissions import BETA, Env, _fast  # noqa: F401 - the autouse fixture

PG = f"{BETA}/playground"
TURN = {
    "mode": "sparql",
    "question": "SELECT ?c WHERE { ?c a owl:Class }",
    "payload": {"type": "SELECT", "columns": ["c"], "rows": [["onto:c-1"]], "total": 1},
}


@pytest.fixture
def env(isolated_env, monkeypatch):
    e = Env(monkeypatch)
    model = MergedOntology(name="beta", base="https://example.org/onto/")
    model.classes["c-1"] = OClass("c-1", "계약", "document", kind="entity")
    e.beta.save_snapshot("r1", model)
    return e


def _record(client, **extra):
    resp = client.post(f"{PG}/conversations/turns", json={**TURN, **extra})
    assert resp.status_code == 201, resp.text
    return resp.json()["conversation_id"]


def _listed(client):
    return {c["id"]: c for c in client.get(f"{PG}/conversations").json()["conversations"]}


def test_a_conversation_is_private_to_its_owner_until_shared(env):
    kim = env.client("kim@example.com", role="viewer")
    lee = env.client("lee@example.com", role="editor")
    cid = _record(kim)
    mine = _listed(kim)[cid]
    assert mine["mine"] and mine["can_write"] and mine["visibility"] == "private"
    assert mine["owner"] == "kim@example.com" and mine["title"].startswith("SELECT ?c")
    assert mine["messages"] == 2 and mine["modes"] == ["sparql"]
    # nobody else sees it, reads it, continues it or learns that it exists
    assert cid not in _listed(lee)
    assert lee.get(f"{PG}/conversations/{cid}").status_code == 404
    assert (
        lee.post(f"{PG}/conversations/turns", json={**TURN, "conversation_id": cid}).status_code
        == 404
    )
    assert lee.patch(f"{PG}/conversations/{cid}", json={"title": "x"}).status_code == 404
    assert lee.delete(f"{PG}/conversations/{cid}").status_code == 404
    assert cid not in _listed(env.admin)  # an admin's list is their own too

    shared = kim.patch(
        f"{PG}/conversations/{cid}", json={"visibility": "project", "title": "클래스 목록"}
    )
    assert shared.status_code == 200 and shared.json()["visibility"] == "project"
    seen = _listed(lee)[cid]
    assert not seen["mine"] and not seen["can_write"] and seen["title"] == "클래스 목록"
    assert seen["owner"] == "kim@example.com"
    body = lee.get(f"{PG}/conversations/{cid}").json()
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"]
    assert body["messages"][1]["mode"] == "sparql"
    assert body["messages"][1]["payload"]["rows"] == [["onto:c-1"]]
    # read-only for the others: they neither continue nor rename nor unshare it
    cont = lee.post(f"{PG}/conversations/turns", json={**TURN, "conversation_id": cid})
    assert cont.status_code == 403 and cont.json()["error"] == "conversation_read_only"
    assert lee.patch(f"{PG}/conversations/{cid}", json={"visibility": "private"}).status_code == 403
    assert lee.post(f"{PG}/chat", json={"question": "q", "conversation_id": cid}).status_code == 403
    # sharing is audited
    audit = env.admin.get("/api/audit", params={"project": "beta"}).json()
    assert any(a["action"] == "playground.conversation.share" for a in audit["entries"])

    assert kim.patch(f"{PG}/conversations/{cid}", json={"visibility": "private"}).status_code == 200
    assert cid not in _listed(lee)


def test_delete_own_or_with_manage(env):
    viewer = env.client("v@example.com", role="viewer")
    other = env.client("o@example.com", role="viewer")
    editor = env.client("e@example.com", role="editor")
    own = _record(viewer)
    assert viewer.delete(f"{PG}/conversations/{own}").json() == {"deleted": own}
    shared = _record(viewer)
    viewer.patch(f"{PG}/conversations/{shared}", json={"visibility": "project"})
    assert other.delete(f"{PG}/conversations/{shared}").status_code == 403  # a viewer, not theirs
    assert editor.delete(f"{PG}/conversations/{shared}").status_code == 200  # playground.manage
    private = _record(viewer)
    assert editor.delete(f"{PG}/conversations/{private}").status_code == 404  # never revealed


def test_a_turn_continues_the_same_conversation_and_is_capped(env):
    kim = env.client("kim@example.com", role="viewer")
    cid = _record(kim)
    again = _record(kim, conversation_id=cid, mode="sql", answer="40건입니다.")
    assert again == cid
    body = kim.get(f"{PG}/conversations/{cid}").json()
    assert [m["mode"] for m in body["messages"]] == ["sparql", "sparql", "sql", "sql"]
    assert body["messages"][3]["content"] == "40건입니다."
    assert _listed(kim)[cid]["modes"] == ["sparql", "sql"]
    big = {"rows": ["x" * 1000] * 300}
    resp = kim.post(f"{PG}/conversations/turns", json={**TURN, "payload": big})
    assert resp.status_code == 413 and resp.json()["error"] == "too_large"
    bad = kim.post(f"{PG}/conversations/turns", json={**TURN, "mode": "chat"})
    assert bad.status_code == 400


def test_without_accounts_every_conversation_is_the_local_callers(isolated_env):
    settings = Settings.from_env()
    store = Store.for_home(settings.home)
    model = MergedOntology(name="x", base="https://example.org/onto/")
    model.classes["c-1"] = OClass("c-1", "계약", "document", kind="entity")
    store.save_snapshot("r1", model)
    c = TestClient(web.create_app(settings))
    resp = c.post("/api/playground/conversations/turns", json=TURN)
    assert resp.status_code == 201, resp.text
    (conv,) = c.get("/api/playground/conversations").json()["conversations"]
    assert conv["mine"] and conv["can_write"] and conv["owner"] == ""
    assert conv["visibility"] == "project"  # nobody to keep it private from
    assert (
        c.patch(f"/api/playground/conversations/{conv['id']}", json={"title": "t"}).status_code
        == 200
    )


def test_v14_keeps_earlier_conversations_readable_by_the_project(isolated_env):
    settings = Settings.from_env()
    store = Store.for_home(settings.home)
    with store._conn() as conn:  # a conversation from before owners: no owner, private by default
        conn.execute(
            "INSERT INTO playground_conversations (id, project_id, scope, title, created_at, "
            "updated_at) VALUES ('a' || hex(zeroblob(15)) || 'b', ?, 's', 'old', 't', 't')",
            (store.default_project_id,),
        )
        conn.execute("UPDATE playground_conversations SET visibility = 'private'")
        conn.execute("ALTER TABLE playground_conversations DROP COLUMN visibility")
        conn.execute("DELETE FROM schema_version WHERE version >= 14")
    assert store.migrate() == MIGRATIONS[-1][0] == 22
    rows = pstore.PlaygroundStore(store).list_conversations("s", viewer="usr_someone")
    assert [(r["title"], r["visibility"], r["owner_id"]) for r in rows] == [
        ("old", "project", None)
    ]


def test_the_owners_oldest_conversations_are_pruned_per_owner(isolated_env, monkeypatch):
    monkeypatch.setattr(pstore, "MAX_CONVERSATIONS", 2)
    store = Store.for_home(Settings.from_env().home)
    kim, lee = pstore.PlaygroundStore(store), pstore.PlaygroundStore(store)
    kim.owner, lee.owner = ("usr_kim", "kim"), ("usr_lee", "lee")
    kept = lee.create_conversation("s", "lee 1")
    ids = [kim.create_conversation("s", f"kim {n}") for n in range(3)]
    mine = {r["id"] for r in kim.list_conversations("s", viewer="usr_kim")}
    assert mine == set(ids[1:])  # the oldest of kim's went; lee's is untouched
    assert kept in {r["id"] for r in lee.list_conversations("s", viewer="usr_lee")}
