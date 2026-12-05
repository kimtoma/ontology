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
