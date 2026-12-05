# SPDX-License-Identifier: MIT
"""Acceptance proof for publish approval and restore: apply -> evaluation comparison ->
publish -> restore, in one go through the real service app (accounts on, three people, an
agent token), with every action in the audit log and a second project left untouched."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ontology.engine import export_job
from ontology.ontology import model as merged
from ontology.store.decisions import Decision
from ontology.structured.semantic import TermInfo
from ontology.web.eval_api import wait_runs
from tests import test_publishing_api as base
from tests.test_agent_api import _tool
from tests.test_publishing_api import BETA, World, _error
from tests.test_web_api import _snapshot

MARK = "ProofMarker"
GAMMA = f"{base.API}/projects/gamma"


@pytest.fixture
def world(isolated_env, monkeypatch):
    """The two-owner World, but every apply after r1 also adds the concept ProofMarker, so
    a candidate is told apart from the published revision by its content."""
    marked = {"on": False}

    def model(settings):
        snap = _snapshot()
        if marked["on"]:
            snap.terms.append(TermInfo("t-proof", MARK, "증명", tables=[], attributes=[]))
        return merged.build(settings.workspace, structured=[snap])

    monkeypatch.setattr(base, "_model", model)
    w = World(monkeypatch)
    marked["on"] = True
    return w


def _agent(w: World, token: str) -> dict:
    """What the agent answers: summary revision, a search for the marker, the revision list."""
    c = TestClient(w.app)
    summary = _tool(c, token, "get_ontology_summary")["structuredContent"]
    found = _tool(c, token, "search_concepts", {"query": MARK})["structuredContent"]
    listed = _tool(c, token, "list_revisions")["structuredContent"]["revisions"]
    return {
        "revision": summary["revision"],
        "marker_hits": found["total"],
        "revisions": [r["revision"] for r in listed],
    }


def _served(w: World, token: str, monkeypatch) -> dict:
    """The revision every kind of consumer sees right now."""
    seen: list[int] = []
    monkeypatch.setattr(
        export_job, "_run_export_held", lambda **kw: seen.append(kw["snapshot"].revision)
    )
    export_job.run_export(w.store.project("beta"), w.settings)
    out = {
        "agent": _agent(w, token)["revision"],
        "playground": w.api.latest_model(project=w.store.project("beta"))[0],
        "export": seen[0],
        "summary": w.client("c").get(BETA + "/ontology").json()["revision"],
    }
    return out


def test_apply_compare_publish_restore_in_one_go(world, monkeypatch):
    w = world
    a, b, c = w.client("a"), w.client("b"), w.client("c")
    w.own("b")

    # a second project with approval off, watched from before to after
    gamma = w.store.create_project("gamma")
    w.accounts.add_member(gamma.id, w.users["a"].id, "owner")
    base._save(gamma, w.settings)
    g_token = a.post(f"{GAMMA}/agent/tokens", json={"name": "g"}).json()["token"]
    g_before = _agent(w, g_token)

    # 1. approval off: the agent reads the latest revision; A turns approval on
    token = a.post(f"{BETA}/agent/tokens", json={"name": "t"}).json()["token"]
    assert _agent(w, token)["revision"] == 1
    resp = a.patch(BETA, json={"publish_approval": True})
    assert resp.status_code == 200 and resp.json()["published_revision"] == 1

    # evaluation questions, so a finished apply scores its candidate
    for claim in ("계약은 고객과 맺는 약정이다", "전혀 없는 주장"):
        resp = a.post(f"{BETA}/eval/items", json={"claim": claim, "expected": "not_found"})
        assert resp.status_code == 201, resp.text

    # 2. A decides a review item and applies: r2 is a candidate made by A
    w.view.decisions().put(
        Decision("alias", "t-c|계약서", "accept", {}, note="ok", decided_by="a@example.com")
    )
    assert w.apply("a") == 2
    assert wait_runs(w.api, 30)
    assert w.view.get_snapshot(2).created_by == "a@example.com"
    # consumers still serve r1 and cannot see the candidate's content
    assert _served(w, token, monkeypatch) == {
        "agent": 1,
        "playground": 1,
        "export": 1,
        "summary": 1,
    }
    assert _agent(w, token) == {"revision": 1, "marker_hits": 0, "revisions": [1]}
    # people see r2: the review inbox, an explicit revision
    assert c.get(f"{BETA}/review").json()["revision"] == 2
    assert c.get(f"{BETA}/ontology", params={"revision": 2}).json()["revision"] == 2
    assert [r["revision"] for r in c.get(f"{BETA}/ontology/revisions").json()["revisions"]] == [
        2,
        1,
    ]

    # 3. the candidate was evaluated automatically, and so was the published revision
    ev = w.state("b")["evaluation"]
    assert ev["no_items"] is False
    for side in ("candidate", "published"):
        assert ev[side]["succeeded"]["run_id"], ev
        assert ev[side]["running"] is None
    runs = c.get(f"{BETA}/eval/runs").json()["runs"]
    assert sorted(r["revision"] for r in runs) == [1, 2]

    # 4. A may not publish her own candidate; B with a stale view gets a conflict; B publishes
    _error(w.publish("a", 1, 2), 403, "own_candidate")
    _error(w.publish("b", 1, 7), 409, "conflict")
    assert _served(w, token, monkeypatch)["agent"] == 1
    resp = w.publish("b", 1, 2)
    assert resp.status_code == 200 and resp.json() == {"published_revision": 2}
    assert _served(w, token, monkeypatch) == {
        "agent": 2,
        "playground": 2,
        "export": 2,
        "summary": 2,
    }
    assert _agent(w, token) == {"revision": 2, "marker_hits": 1, "revisions": [2, 1]}

    # 5. C (promoted to owner) restores r1: consumers read r1 again; r2 stays listed as history
    #    (an agent may still list or pin a revision that was published once)
    _error(c.post(f"{BETA}/ontology/restore", json={"revision": 1}), 403, "forbidden")
    w.accounts.set_role(w.view.id, w.users["c"].id, "owner")
    resp = w.client("c").post(f"{BETA}/ontology/restore", json={"revision": 1})
    assert resp.status_code == 200 and resp.json() == {"published_revision": 1}
    assert _served(w, token, monkeypatch) == {
        "agent": 1,
        "playground": 1,
        "export": 1,
        "summary": 1,
    }
    assert _agent(w, token) == {"revision": 1, "marker_hits": 0, "revisions": [2, 1]}
    rows = {r["revision"]: r for r in b.get(f"{BETA}/ontology/revisions").json()["revisions"]}
    assert rows[2]["was_published"] is True and rows[2]["published"] is False
    assert [r["revision"] for r in w.state("b")["restorable"]] == [2]

    # 6. the audit log, oldest first, with who did it
    kinds = {"project.publish_approval", "revision.publish", "revision.restore"}
    entries = [
        e
        for e in reversed(w.accounts.list_audit(project_id=w.view.id))
        if e["action"] in kinds
        or (e["action"] == "run.start" and e["detail"].get("kind") == "apply")
    ]
    assert [(e["action"], e["actor"]) for e in entries] == [
        ("project.publish_approval", "a@example.com"),
        ("run.start", "a@example.com"),
        ("revision.publish", "b@example.com"),
        ("revision.restore", "c@example.com"),
    ]
    assert entries[2]["detail"] == {"from": 1, "to": 2, "creator": "a@example.com"}
    assert entries[3]["detail"] == {"from": 2, "to": 1}

    # 7. the project with approval off is exactly as before, and has no publish state
    assert _agent(w, g_token) == g_before
    assert "publish_approval" not in a.get(GAMMA).json()
    _error(
        a.post(
            f"{GAMMA}/ontology/publish", json={"expected_published": None, "expected_candidate": 1}
        ),
        409,
        "approval_off",
    )
    assert not [e for e in w.accounts.list_audit(project_id=gamma.id) if e["action"] in kinds]
