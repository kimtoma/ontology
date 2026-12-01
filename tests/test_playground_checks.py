# SPDX-License-Identifier: MIT
"""Check questions: stored answers asked again on a later revision."""

from __future__ import annotations

import pytest

from ontology.ontology.model import MergedOntology, OClass
from ontology.playground import checks
from ontology.playground.checks import CheckError, compare_chat, compare_sparql, expectation
from tests.test_permissions import BETA, Env, _fast  # noqa: F401 - the autouse fixture

PG = f"{BETA}/playground"
QUERY = "SELECT ?label WHERE { ?c a owl:Class ; rdfs:label ?label } ORDER BY ?label"


def _model(*labels):
    model = MergedOntology(name="beta", base="https://example.org/onto/")
    for n, label in enumerate(labels, start=1):
        model.classes[f"c-{n}"] = OClass(f"c-{n}", label, "document", kind="entity")
    return model


@pytest.fixture
def env(isolated_env, monkeypatch):
    e = Env(monkeypatch)
    e.beta.save_snapshot("r1", _model("계약"))
    return e


def _sparql_turn(client):
    result = client.post(f"{PG}/sparql", json={"query": QUERY})
    assert result.status_code == 200, result.text
    body = result.json()
    payload = {k: body[k] for k in ("type", "columns", "rows", "total", "truncated")}
    saved = client.post(
        f"{PG}/conversations/turns", json={"mode": "sparql", "question": QUERY, "payload": payload}
    )
    assert saved.status_code == 201, saved.text
    return saved.json()


def test_expectation_of_a_stored_turn():
    msgs = [
        {"id": 1, "role": "user", "content": "Q", "mode": "sparql"},
        {
            "id": 2,
            "role": "assistant",
            "mode": "sparql",
            "payload": {"type": "SELECT", "columns": ["a"], "rows": [[1]], "total": 1},
        },
        {"id": 3, "role": "user", "content": "뜻은?", "mode": "chat"},
        {
            "id": 4,
            "role": "assistant",
            "mode": "chat",
            "citations": {
                "E1": {"id": "concept-a", "label": "계약", "type": "class"},
                "E2": {"id": "ev-12", "label": "계약", "type": "evidence"},
                "E3": {"id": "concept-a", "label": "계약", "type": "class"},
            },
        },
        {"id": 5, "role": "user", "content": "몇 건?", "mode": "sql"},
        {"id": 6, "role": "assistant", "mode": "sql", "payload": {}},
        {"id": 7, "role": "user", "content": "뜻?", "mode": "chat"},
        {"id": 8, "role": "assistant", "mode": "chat", "citations": {}},
        {"id": 9, "role": "user", "content": "Q2", "mode": "sparql"},
        {
            "id": 10,
            "role": "assistant",
            "mode": "sparql",
            "payload": {"type": "SELECT", "columns": ["a"], "rows": [[1]], "total": 900},
        },
    ]
    assert expectation(msgs, 2) == ("sparql", "Q", {"columns": ["a"], "rows": [[1]]})
    assert expectation(msgs, 4) == (
        "chat",
        "뜻은?",
        {"cited": [{"id": "concept-a", "label": "계약"}]},
    )
    for mid, status in ((1, 404), (99, 404), (6, 400), (8, 400), (10, 400)):
        with pytest.raises(CheckError) as err:
            expectation(msgs, mid)
        assert err.value.status == status


def test_compare():
    expect = {"columns": ["a"], "rows": [[1], [2]]}
    assert compare_sparql(expect, {"columns": ["a"], "rows": [[2], [1]]})["status"] == "pass"
    diff = compare_sparql(expect, {"columns": ["a"], "rows": [[1], [3]]})
    assert (diff["status"], diff["missing"], diff["added"]) == ("fail", [[2]], [[3]])
    assert compare_sparql(expect, {"columns": ["b"], "rows": []})["reason"] == "columns"
    cited = {"cited": [{"id": "x", "label": "X"}, {"id": "y", "label": "Y"}]}
    assert compare_chat(cited, {"x", "y", "z"}, {"x", "y", "z"})["status"] == "pass"
    lost = compare_chat(cited, {"x"}, {"x", "y"})
    assert lost["status"] == "fail" and lost["not_found"] == [{"id": "y", "label": "Y"}]
    assert compare_chat(cited, {"x"}, {"x"})["gone"] == [{"id": "y", "label": "Y"}]


def test_a_sparql_check_passes_until_the_ontology_changes(env):
    editor = env.client("lee@example.com", role="editor")
    viewer = env.client("kim@example.com", role="viewer")
    turn = _sparql_turn(editor)
    body = {"conversation_id": turn["conversation_id"], "message_id": turn["message_id"]}
    # a private conversation of somebody else is unknown; a viewer cannot add checks
    assert viewer.post(f"{PG}/checks", json=body).status_code == 403
    assert env.admin.post(f"{PG}/checks", json=body).status_code == 404
    made = editor.post(f"{PG}/checks", json=body)
    assert made.status_code == 201, made.text
    check = made.json()
    assert check["mode"] == "sparql" and check["question"] == QUERY and check["last"] is None
    assert editor.post(f"{PG}/checks", json=body).json()["id"] == check["id"]  # replaced
    listing = viewer.get(f"{PG}/checks").json()
    assert listing["revision"] == 1 and listing["counts"]["stale"] == 1
    assert [c["id"] for c in listing["checks"]] == [check["id"]]
    assert viewer.post(f"{PG}/checks/run").status_code == 403

    ran = editor.post(f"{PG}/checks/run")
    assert ran.status_code == 200, ran.text
    only = ran.json()["checks"][0]
    assert only["last"]["status"] == "pass" and only["last"]["revision"] == 1
    assert not only["stale"] and ran.json()["counts"] == {
        "pass": 1,
        "fail": 0,
        "error": 0,
        "stale": 0,
    }
    # a new revision: the result is stale until asked again, and then it differs
    env.beta.save_snapshot("r2", _model("계약", "청구"))
    assert editor.get(f"{PG}/checks").json()["checks"][0]["stale"]
    again = editor.post(f"{PG}/checks/run").json()["checks"][0]
    assert again["last"]["status"] == "fail" and again["last"]["revision"] == 2
    assert again["last"]["detail"]["added_count"] == 1 and not again["stale"]

    assert viewer.delete(f"{PG}/checks/{check['id']}").status_code == 403
    assert editor.delete(f"{PG}/checks/{check['id']}").status_code == 200
    assert editor.delete(f"{PG}/checks/{check['id']}").status_code == 404
    assert editor.get(f"{PG}/checks").json()["checks"] == []


def test_a_chat_check_asks_retrieval_only(env, monkeypatch):
    from ontology.playground.service import Playground, PlaygroundError
    from ontology.playground.store import PlaygroundStore

    editor = env.client("lee@example.com", role="editor")
    turn = _sparql_turn(editor)
    pg = PlaygroundStore(env.store, env.beta.id)
    pg.add_message(turn["conversation_id"], "user", "계약의 뜻은?")
    mid = pg.add_message(
        turn["conversation_id"],
        "assistant",
        "계약은 ... [E1]",
        citations={"E1": {"id": "concept-1", "label": "계약", "type": "class"}},
    )
    made = editor.post(
        f"{PG}/checks", json={"conversation_id": turn["conversation_id"], "message_id": mid}
    )
    assert made.status_code == 201 and made.json()["expect"] == {
        "cited": [{"id": "concept-1", "label": "계약"}]
    }

    class Hit:
        def __init__(self, eid):
            self.element = type("E", (), {"id": eid})()

    class Idx:
        by_id = {"concept-1": 1, "c-2": 2}

    found = ["concept-1"]

    def retrieve(self, scope, question, top_k):
        if not found:
            raise PlaygroundError(502, "embed_failed", "no embedder")
        return Idx(), [Hit(i) for i in found]

    monkeypatch.setattr(Playground, "retrieve", retrieve)
    assert editor.post(f"{PG}/checks/run").json()["checks"][0]["last"]["status"] == "pass"
    found[:] = ["c-2"]
    last = editor.post(f"{PG}/checks/run").json()["checks"][0]["last"]
    assert last["status"] == "fail" and last["detail"]["not_found"][0]["label"] == "계약"
    found.clear()
    last = editor.post(f"{PG}/checks/run").json()["checks"][0]["last"]
    assert last["status"] == "error" and "no embedder" in last["detail"]["message"]


def test_checks_are_capped(env, monkeypatch):
    monkeypatch.setattr(checks, "MAX_CHECKS", 1)
    store = checks.CheckStore(env.store, env.beta.id)
    store.put("sparql", "Q1", {}, "a")
    store.put("sparql", "Q1", {"columns": []}, "a")
    with pytest.raises(CheckError) as err:
        store.put("sparql", "Q2", {}, "a")
    assert err.value.code == "too_many_checks"
