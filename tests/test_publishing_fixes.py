# SPDX-License-Identifier: MIT
# ruff: noqa: F811, F401
"""Final-review fixes of publish approval (items 1-11 of the fix brief)."""

from __future__ import annotations

from tests.test_publishing_api import BETA, _cli, _error, _save, world


def _on(w):
    w.own("b")
    assert w.client("a").patch(BETA, json={"publish_approval": True}).status_code == 200


# --- 1: switching off may not launder one's own candidate -----------------------------


def test_switching_off_refuses_the_creator_of_an_unpublished_revision(world):
    w = world
    _on(w)
    a, b = w.client("a"), w.client("b")
    r2 = w.apply("a")
    st = w.state("a")
    assert st["can_disable"] is False and st["disable_refusal"] == "own_candidate"
    assert w.state("b")["can_disable"] is True
    _error(a.patch(BETA, json={"publish_approval": False}), 403, "own_candidate")
    assert w.view.get_publish_state() == (True, 1)  # nothing changed
    assert a.get(f"{BETA}/ontology").json()["revision"] == 1
    # another owner may switch off; nothing unpublished: the creator may too
    assert b.patch(BETA, json={"publish_approval": False}).status_code == 200
    assert a.get(f"{BETA}/ontology").json()["revision"] == r2


def test_nothing_unpublished_the_creator_may_switch_off(world):
    w = world
    _on(w)
    a = w.client("a")
    r2 = w.apply("a")
    assert w.publish("b", 1, r2).status_code == 200
    assert w.state("a")["can_disable"] is True
    assert a.patch(BETA, json={"publish_approval": False}).status_code == 200


def test_the_machine_administrator_may_still_switch_off(world):
    w = world
    _on(w)
    w.apply("a")
    _cli("project", "approval", "beta", "off")
    assert w.view.get_publish_state() == (False, None)


# --- 2: two owners who both made candidates -------------------------------------------


def test_the_refusal_says_who_may_publish_and_the_state_warns(world):
    w = world
    _on(w)
    w.apply("a")
    r3 = w.apply("b")
    resp = w.publish("a", 1, r3)
    _error(resp, 403, "own_candidate")
    detail = resp.json()["detail"]
    assert "r2 by a@example.com" in detail and "r3 by b@example.com" in detail
    assert "another owner who made none of these revisions" in detail
    assert "onto ontology publish" in detail
    st = w.state("a")
    assert "no_eligible_publisher" in [x["code"] for x in st["warnings"]]
    # a third owner makes a publisher eligible: the warning goes away
    w.own("d")
    assert "no_eligible_publisher" not in [x["code"] for x in w.state("a")["warnings"]]
    assert w.publish("d", 1, r3).status_code == 200
    # no candidate: no such warning
    assert "no_eligible_publisher" not in [x["code"] for x in w.state("a")["warnings"]]


# --- 3: agent basis ---------------------------------------------------------------------


def test_basis_of_the_published_revision_ignores_candidates(world):
    import time

    from ontology.web.agent_api import compute_basis

    w = world
    _on(w)
    row = {"name": "x", "stale": False, "last_built_at": w.view.get_snapshot(1).created_at}
    w.api.freshness = lambda project=None, **kw: ([row], 1.0)
    before = compute_basis(w.api, w.view, 1)
    time.sleep(0.01)
    w.apply("a")  # candidate r2; the sources are untouched
    after = compute_basis(w.api, w.view, 1)
    assert before == after
    assert "2" not in {str(v) for v in after.values()}
    # a source rebuilt since the published revision was made: stale, as with approval off
    built = w.view.get_snapshot(2, with_model=False).created_at
    row["last_built_at"] = built
    on = compute_basis(w.api, w.view, 1)
    assert on["stale"] is True and on["stale_sources"] == ["x"]
    w.client("b").patch(BETA, json={"publish_approval": False})
    assert compute_basis(w.api, w.view, 1) == on


# --- 4: candidate = a never-published revision above the published one -------------------


def _published_then_restored(w):
    """r2 (by a) and r3 (by a) published by b, then r1 restored."""
    _on(w)
    r2 = w.apply("a")
    assert w.publish("b", 1, r2).status_code == 200
    r3 = w.apply("a")
    assert w.publish("b", r2, r3).status_code == 200
    assert w.client("b").post(f"{BETA}/ontology/restore", json={"revision": 1}).status_code == 200
    return r2, r3


def test_after_a_restore_the_published_newer_revisions_are_not_candidates(world):
    w = world
    r2, r3 = _published_then_restored(w)
    st = w.state("b")
    assert st["candidate"] is None and st["creators"] == []
    assert st["can_publish"] is False and st["publish_refusal"] == "no_candidate"
    assert [r["revision"] for r in st["restorable"]] == [r3, r2]
    rows = {
        r["revision"]: r
        for r in w.client("b").get(f"{BETA}/ontology/revisions").json()["revisions"]
    }
    for rev in (r2, r3):
        assert rows[rev]["candidate"] is False and rows[rev]["was_published"] is True
    project = w.client("b").get(BETA).json()
    assert project["published_revision"] == 1 and project["candidate_revision"] is None
    assert "no_eligible_publisher" not in [x["code"] for x in st["warnings"]]
    _error(w.publish("b", 1, r3), 409, "no_candidate")
    # forward again
    resp = w.client("b").post(f"{BETA}/ontology/restore", json={"revision": r3})
    assert resp.status_code == 200 and w.view.get_publish_state() == (True, r3)


def test_a_never_published_revision_made_before_a_restore_is_still_refused(world):
    w = world
    _on(w)
    w.own("d")
    r2 = w.apply("a")
    assert w.publish("b", 1, r2).status_code == 200
    r3 = w.apply("a")  # never published, base r2
    assert w.client("b").post(f"{BETA}/ontology/restore", json={"revision": 1}).status_code == 200
    st = w.state("d")
    assert st["candidate"]["revision"] == r3 and st["publish_refusal"] == "base_changed"
    _error(w.publish("d", 1, r3), 409, "base_changed")
    r4 = w.apply("a")  # a new candidate after the restore: base r1
    assert w.publish("d", 1, r4).status_code == 200
    assert w.view.get_snapshot(r3).published_at is None  # r3 stays unpublished history


def test_a_published_newest_revision_leaves_no_candidate_in_the_cli_and_eval(world):
    w = world
    _published_then_restored(w)
    out = _cli("-p", "beta", "ontology", "revisions").output
    assert "was published" in out and "candidate" not in out
    from ontology.publishing import state

    assert state(w.view).candidate is None


# --- 5: PATCH validates everything before any switch ------------------------------------


def test_a_patch_with_a_bad_slug_or_name_switches_nothing(world):
    w = world
    w.own("b")
    a = w.client("a")
    _error(a.patch(BETA, json={"publish_approval": True, "slug": "Bad Slug!"}), 400, "invalid_slug")
    _error(a.patch(BETA, json={"publish_approval": True, "name": "  "}), 400, "invalid_request")
    assert w.view.get_publish_state() == (False, None)
    # the other way round: a refused switch renames nothing
    w.accounts.remove_member(w.view.id, w.users["b"].id)
    _error(
        a.patch(BETA, json={"publish_approval": True, "name": "Renamed"}), 409, "needs_two_owners"
    )
    assert a.get(BETA).json()["name"] != "Renamed"
    w.own("b")
    body = a.patch(BETA, json={"publish_approval": True, "name": "Renamed"}).json()
    assert body["name"] == "Renamed" and body["publish_approval"] is True


# --- 9: an empty PATCH writes the audit row it always did -------------------------------


def test_an_empty_patch_still_writes_the_rename_audit_row(world):
    w = world
    assert w.client("a").patch(BETA, json={}).status_code == 200
    rows = [
        e for e in w.accounts.list_audit(project_id=w.view.id) if e["action"] == "project.rename"
    ]
    assert len(rows) == 1 and rows[0]["detail"] == {}


# --- 8: the switch is a conditional update inside the write lock ------------------------


def test_a_stale_switch_changes_nothing(world, monkeypatch):
    import pytest

    from ontology import publishing
    from ontology.store.db import ApprovalUnchanged

    w = world
    _on(w)
    r2 = w.apply("a")
    assert w.publish("b", 1, r2).status_code == 200
    stamp = w.view.get_snapshot(1).published_at
    with pytest.raises(ApprovalUnchanged):
        w.view.set_publish_approval(True, by="x")
    assert w.view.get_publish_state() == (True, r2)  # the pointer was not reset to the latest
    # enable() read "off" a moment before another request switched it on
    actor = publishing.Actor("a@example.com", w.users["a"].id)
    monkeypatch.setattr(w.view, "get_publish_state", lambda *a, **k: (False, None))
    with pytest.raises(publishing.PublishRefused) as exc:
        publishing.enable(w.view, actor, w.settings)
    assert exc.value.code == "already_on"
    monkeypatch.undo()
    w.view.set_publish_approval(False, by="x")
    monkeypatch.setattr(w.view, "get_publish_state", lambda *a, **k: (True, 1))
    with pytest.raises(publishing.PublishRefused) as exc:
        publishing.disable(w.view, actor)
    assert exc.value.code == "approval_off"
    monkeypatch.undo()
    assert w.view.get_snapshot(1).published_at == stamp


# --- 7 / 9: consumers' reads (shared fixture of the consumers tests) --------------------

from tests.test_agent_api import _tool  # noqa: E402
from tests.test_publishing_consumers import _data, _err, _off, _ok, env  # noqa: E402

API = "/api"


def test_a_decision_applied_later_shows_as_pending_to_consumers(env):
    c, _, store, t = env
    from ontology.store.decisions import Decision, DecisionStore

    ds = DecisionStore(store.project())
    for key in ("t-c|a", "t-c|b", "t-c|c"):
        ds.put(Decision("alias", key, "accept", decided_at="2026-01-01T00:00:00+00:00"))
    by_key = {d.subject_key: d for d in ds.list("alias")}
    ds.mark_applied([by_key["t-c|b"]], 1)
    ds.mark_applied([by_key["t-c|c"]], 2)
    for body in (
        _data(_tool(c, t, "get_concept", {"id": "term-t-c"})),
        _ok(c, "/ontology/concepts/term-t-c"),
    ):
        rows = {d["alias"]: d["applied_revision"] for d in body["decisions"]}
        assert rows == {"a": None, "b": 1, "c": None}  # c looks pending, not applied into r2
    people = _ok(c, "/ontology/concepts/term-t-c", revision=2)
    assert {d["alias"]: d["applied_revision"] for d in people["decisions"]}["c"] == 2


def test_an_invalid_concept_id_beats_an_unknown_or_unpublished_revision(env):
    c, _, store, t = env
    for revision in (2, 99):  # r2 is an unpublished candidate
        res = _err(_tool(c, t, "get_concept", {"id": "bad id!", "revision": revision}))
        assert res["error"] == "invalid_concept_id", res
    _off(store)
    res = _err(_tool(c, t, "get_concept", {"id": "bad id!", "revision": 99}))
    assert res["error"] == "invalid_concept_id", res


def test_with_approval_off_no_snapshot_lookup_is_made_to_decide_what_is_served(env, monkeypatch):
    from ontology import publishing

    _, _, store, _ = env
    _off(store)
    view = store.project()
    monkeypatch.setattr(
        view, "get_snapshot", lambda *a, **k: (_ for _ in ()).throw(AssertionError("queried"))
    )
    assert publishing.is_served(view, 2) is True
    assert publishing.is_served(view, 99) is True  # existence is the caller's business


def test_a_pin_to_a_missing_revision_is_still_unknown_with_approval_off(env):
    c, _, store, _ = env
    _off(store)
    resp = c.post(f"{API}/agent/tokens", json={"name": "p", "revision_pin": 99})
    assert resp.status_code == 404 and resp.json()["error"] == "unknown_revision"
    assert c.post(f"{API}/agent/tokens", json={"name": "p", "revision_pin": 2}).status_code in (
        200,
        201,
    )


def test_a_manual_eval_run_ignores_the_revision_field_with_approval_off(world):
    w = world
    r2 = w.apply("a")
    a = w.client("a")
    a.post(f"{BETA}/eval/items/import", json={"items": [{"claim": "x", "expected": "supported"}]})
    resp = a.post(f"{BETA}/eval/runs", json={"revision": 1})
    assert resp.status_code != 400 or resp.json()["error"] != "invalid_revision", resp.text
    if resp.status_code == 202:
        assert resp.json()["run"]["revision"] == r2  # the latest, the field was ignored


# --- 10: accounts switched off while approval is on: fail closed ------------------------


def test_with_accounts_switched_off_the_web_cannot_publish_restore_or_toggle(world, monkeypatch):
    from fastapi.testclient import TestClient

    from ontology.config import Settings
    from ontology.web import app as web

    w = world
    _on(w)
    r2 = w.apply("a")
    monkeypatch.setenv("ONTOLOGY_AUTH", "off")
    c = TestClient(web.create_app(Settings.from_env()))
    # consumers keep reading the published revision, not the candidate
    assert c.get(f"{BETA}/ontology").json()["revision"] == 1
    st = c.get(f"{BETA}/ontology/publish").json()
    assert st["approval"] is True and st["can_publish"] is False
    assert st["publish_refusal"] == "accounts_off" and st["disable_refusal"] == "accounts_off"
    assert "accounts_off" in [x["code"] for x in st["warnings"]]
    _error(
        c.post(
            f"{BETA}/ontology/publish", json={"expected_published": 1, "expected_candidate": r2}
        ),
        409,
        "accounts_off",
    )
    _error(c.post(f"{BETA}/ontology/restore", json={"revision": 1}), 409, "accounts_off")
    _error(c.patch(BETA, json={"publish_approval": False}), 409, "accounts_off")
    assert w.view.get_publish_state() == (True, 1)
    # the machine administrator can, from the terminal
    res = _cli("-p", "beta", "ontology", "publish", "--json")
    assert '"published_revision": 2' in res.output
    _cli("project", "approval", "beta", "off")
    assert w.view.get_publish_state() == (False, None)
