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
