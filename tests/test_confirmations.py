# SPDX-License-Identifier: MIT
"""Human confirmations: the append-only history (``store/confirmations.py``) and the mark
derived from it and from the review decisions (``ontology/verified.py``)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from ontology.ontology import model as merged
from ontology.ontology import verified
from ontology.store.confirmations import (
    DEFAULT_EXPERT_THRESHOLD,
    Confirmation,
    Confirmations,
    Feedback,
)
from ontology.store.db import Store, scoped
from ontology.store.decisions import Decision
from tests.test_trust import _model


@pytest.fixture
def view(tmp_path):
    return scoped(Store(tmp_path / "store.db"))


def test_history_is_append_only_and_the_newest_row_wins(view):
    conf = view.confirmations()
    first = conf.record(Confirmation("concept", "concept-good", actor="a@example.com"))
    assert first.id and first.at and first.action == "confirm"
    conf.record(Confirmation("concept", "concept-good", action="revoke", actor="b@example.com"))
    conf.record(Confirmation("term", "term-t", actor="a@example.com", agent_assisted=True))
    assert [r.action for r in conf.history("concept", "concept-good")] == ["confirm", "revoke"]
    assert len(conf.all()) == 3
    latest = conf.latest()
    assert latest[("concept", "concept-good")].action == "revoke"
    assert latest[("term", "term-t")].agent_assisted is True
    assert conf.latest_of("relation", "nope") is None
    assert first.to_dict()["by"] == "a@example.com"


def test_record_refuses_unknown_kinds_and_actions(view):
    conf = view.confirmations()
    with pytest.raises(ValueError):
        conf.record(Confirmation("document", "x"))
    with pytest.raises(ValueError):
        conf.record(Confirmation("concept", "x", action="delete"))
    with pytest.raises(ValueError):
        conf.record(Confirmation("concept", "x", origin="guess"))
    assert conf.all() == []


def test_history_is_per_project(tmp_path):
    store = Store(tmp_path / "store.db")
    other = store.create_project("beta", name="Beta")
    scoped(store).confirmations().record(Confirmation("concept", "concept-good"))
    assert Confirmations(store, other.id).all() == []
    assert len(scoped(store).confirmations().all()) == 1


def test_threshold_and_experts(view):
    conf = view.confirmations()
    assert conf.expert_threshold() == DEFAULT_EXPERT_THRESHOLD == 20
    assert conf.set_expert_threshold(3) == 3 and conf.expert_threshold() == 3
    with pytest.raises(ValueError):
        conf.set_expert_threshold(0)
    assert conf.designate("docs", "a@example.com", by="owner@example.com") is True
    assert conf.designate("docs", "a@example.com", by="owner@example.com") is False
    assert conf.expert_pairs() == {("docs", "a@example.com")}
    assert conf.experts()[0]["designated_by"] == "owner@example.com"
    assert conf.undesignate("docs", "a@example.com") is True
    assert conf.undesignate("docs", "a@example.com") is False
    assert conf.expert_pairs() == frozenset()


def test_feedback_wrong_waits_and_right_is_only_noted(view):
    conf = view.confirmations()
    wrong = conf.add_feedback(
        Feedback("wrong", question="q", answer="a", evidence=[{"concept_id": "concept-good"}])
    )
    right = conf.add_feedback(Feedback("right", question="q", answer="a"))
    assert wrong.id.startswith("fb_") and wrong.status == "pending"
    assert right.status == "noted"
    assert [f.id for f in conf.list_feedback("wrong")] == [wrong.id]
    assert conf.decide_feedback(wrong.id, "resolved", decided_by="r@example.com", note="n")
    assert not conf.decide_feedback(wrong.id, "dismissed", decided_by="r@example.com", note="")
    got = conf.get_feedback(wrong.id)
    assert (got.status, got.decided_by, got.decision_note) == ("resolved", "r@example.com", "n")
    assert conf.reopen_feedback(wrong.id) and conf.get_feedback(wrong.id).status == "pending"
    # nothing about feedback marks a subject
    assert conf.all() == []


# --- the mark ------------------------------------------------------------------------------


def _state(model, rows=(), decisions=(), revision=3, **kw):
    latest = {}
    for r in rows:
        latest[(r.subject_kind, r.subject_key)] = r
    return verified.VerifiedState(
        model, decisions=list(decisions), revision=revision, latest=latest, **kw
    )


def _history(model, rows, decisions=(), revision=3, **kw):
    """The state of a whole history (*rows* oldest first, numbered in that order)."""
    for n, r in enumerate(rows, 1):
        r.id = n
    return verified.VerifiedState(
        model, decisions=list(decisions), revision=revision, rows=list(rows), **kw
    )


KEY = verified.person_key


def _confirm(model, kind, key, **kw):
    info = verified.describe(model, kind, key)
    return Confirmation(
        kind,
        key,
        actor=kw.pop("actor", "a@example.com"),
        at=kw.pop("at", "2026-12-30T01:00:00+00:00"),
        fingerprint=info["fingerprint"],
        area=info["area"],
        **kw,
    )


def test_mark_is_independent_of_the_trust_tier():
    m = _model()
    state = _state(m, [_confirm(m, "term", "term-t"), _confirm(m, "concept", "concept-good")])
    term = state.of_local("term-t")
    # a person is an opaque id and a display name, never the sign-in address
    assert term["by"] == KEY("a@example.com") and "@" not in term["by"]
    assert term["by_name"] == "a" and term["stale"] is False and term["expert"] is False
    assert state.of("concept", "concept-good")["origin"] == "explicit"
    assert state.of_local("concept-bare") is None
    assert state.counts(["term-t", "concept-good", "concept-bare"])["verified"] == 2


def test_a_review_decision_marks_the_concept_once_applied():
    m = _model()
    rows = [
        Decision(
            "alignment",
            "mixed",
            "accept",
            decided_by="r@example.com",
            decided_at="2026-12-29T00:00:00+00:00",
            applied_revision=2,
        ),
        Decision("definition", "bare", "accept", decided_by="r@example.com", applied_revision=None),
        Decision("alignment", "good", "reject", decided_by="r@example.com", applied_revision=1),
    ]
    state = _state(m, decisions=rows, revision=2)
    mark = state.of_local("concept-mixed")
    assert (mark["by"], mark["at"], mark["origin"]) == (
        KEY("r@example.com"),
        "2026-12-29T00:00:00+00:00",
        "decision",
    )
    assert state.of_local("concept-bare") is None  # not applied yet
    assert state.of_local("concept-good") is None  # a rejection confirms nothing
    assert _state(m, decisions=rows, revision=1).of_local("concept-mixed") is None


def test_revoke_removes_the_mark_and_a_later_revision_is_not_shown_earlier():
    m = _model()
    row = _confirm(m, "concept", "concept-good", revision=5)
    assert _state(m, [row], revision=5).of_local("concept-good") is not None
    assert _state(m, [row], revision=4).of_local("concept-good") is None
    revoked = Confirmation("concept", "concept-good", action="revoke")
    assert _state(m, [revoked], revision=5).of_local("concept-good") is None


def test_changed_content_makes_the_confirmation_stale():
    m = _model()
    row = _confirm(m, "concept", "concept-good")
    term = _confirm(m, "term", "term-t")
    m.evidence["ev-ok"] = merged.OEvidence("ev-ok", "doc-1", "another sentence", 2, True)
    m.classes["term-t"].tables = ["public.contracts_v2"]
    state = _state(m, [row, term])
    assert state.of_local("concept-good")["stale"] is True
    assert state.of_local("term-t")["stale"] is True
    assert state.weight("concept-good") is False
    assert state.counts(["concept-good", "term-t"]) == {
        "verified": 0,
        "stale": 2,
        "relations": 0,
    }
    # a history row without a fingerprint (backfilled) never goes stale; alone (its
    # decision is gone) it marks nothing
    old = Confirmation("concept", "concept-good", origin="backfill", actor="a@example.com")
    assert _state(m, [old]).of_local("concept-good") is None
    held = Decision(
        "concept", "good", "acknowledge", decided_by="a@example.com", applied_revision=1
    )
    assert _state(m, [old], decisions=[held]).of_local("concept-good")["stale"] is False


def test_expert_and_names_and_accounts_off():
    m = _model()
    row = _confirm(m, "concept", "concept-good", actor="A@Example.com")
    area = verified.describe(m, "concept", "concept-good")["area"]
    state = _state(
        m,
        [row],
        experts=frozenset({(area, "a@example.com")}),
        names={"a@example.com": "김하늘"},
    )
    mark = state.of_local("concept-good")
    assert mark["expert"] is True and mark["by_name"] == "김하늘"
    off = _state(m, [row], experts=frozenset({(area, "a@example.com")}))
    off.anonymous = True
    anon = off.of_local("concept-good")
    assert anon["by"] is None and anon["by_name"] is None and anon["expert"] is False
    # the local actor of accounts-off mode is never a name
    local = _state(m, [_confirm(m, "concept", "concept-good", actor="local")])
    assert local.of_local("concept-good")["by"] is None


def test_relations_are_confirmed_by_id():
    m = _model()
    m.properties["rel-a"] = merged.OProperty(
        "rel-a", "object", "governs", "concept-good", "concept-mixed", "document"
    )
    rels = verified.relations(m)
    assert "rel-a" in rels
    row = _confirm(m, "relation", "rel-a")
    state = _state(m, [row])
    assert state.of("relation", "rel-a")["stale"] is False
    # a relation's own quote is confirmed with it (its fingerprint covers the quote)
    m.evidence["ev-rel"] = merged.OEvidence("ev-rel", "doc-1", "A governs B", 1, True)
    m.properties["rel-a"].derived_from = ["ev-rel"]
    held = _state(m, [_confirm(m, "relation", "rel-a")])
    assert held.of_quote("ev-rel")["stale"] is False
    # confirmed before it had that quote: the mark needs another look
    assert _state(m, [row]).of_quote("ev-rel")["stale"] is True
    assert state.of("relation", "rel-missing") is None
    # a confirmed subject a later build dropped has no mark in that revision
    gone = Confirmation("concept", "concept-dropped", actor="a@example.com")
    assert _state(m, [row, gone]).of("concept", "concept-dropped") is None
    assert verified.describe(m, "relation", "rel-missing") is None
    assert verified.describe(m, "term", "concept-good") is None


# --- decisions into the history --------------------------------------------------------------


def test_record_decision_writes_confirm_and_revoke(view):
    m = _model()
    decisions = view.decisions()
    decisions.put(Decision("concept", "mixed", "acknowledge", decided_by="r@example.com"))
    row = verified.record_decision(
        view,
        m,
        1,
        kind="concept",
        subject_key="mixed",
        confirms=True,
        actor="r@example.com",
        agent_assisted=True,
    )
    assert (row.origin, row.subject_key, row.agent_assisted) == ("decision", "concept-mixed", True)
    assert row.fingerprint and row.label == "Mixed"
    # an undo: the decision is gone, the history gets a revoke
    decisions.delete("concept", "mixed")
    gone = verified.record_decision(
        view, m, 1, kind="concept", subject_key="mixed", confirms=False, actor="r@example.com"
    )
    assert gone.action == "revoke"
    conf = view.confirmations()
    assert [r.action for r in conf.history("concept", "concept-mixed")] == ["confirm", "revoke"]
    # a rejection of something never confirmed writes nothing
    assert (
        verified.record_decision(
            view, m, 1, kind="alignment", subject_key="good", confirms=False, actor="r"
        )
        is None
    )
    assert (
        verified.record_decision(
            view, m, 1, kind="alias", subject_key="x", confirms=True, actor="r"
        )
        is None
    )


def test_backfill_copies_earlier_confirming_decisions_once(view):
    decisions = view.decisions()
    decisions.put(
        Decision(
            "concept",
            "mixed",
            "acknowledge",
            decided_by="r@example.com",
            decided_at="2026-11-01T00:00:00+00:00",
        )
    )
    decisions.put(Decision("alignment", "good", "reject", decided_by="r@example.com"))
    assert verified.backfill(view) == 1
    assert verified.backfill(view) == 0
    [row] = view.confirmations().all()
    assert (row.origin, row.actor, row.at, row.fingerprint) == (
        "backfill",
        "r@example.com",
        "2026-11-01T00:00:00+00:00",
        "",
    )


# --- contributors ----------------------------------------------------------------------------


def test_contributors_count_standing_confirmations_per_area():
    now = datetime(2026, 12, 31, tzinfo=timezone.utc)
    rows = [
        Confirmation("concept", "c1", actor="a@x", area="docs", at="2026-12-30T00:00:00+00:00"),
        Confirmation("concept", "c2", actor="a@x", area="docs", at="2026-12-01T00:00:00+00:00"),
        Confirmation("term", "t1", actor="a@x", area="crm", at="2026-12-30T00:00:00+00:00"),
        Confirmation("concept", "c3", actor="b@x", area="docs", at="2026-12-30T00:00:00+00:00"),
        # b's confirmation of c2 replaces a's; then somebody takes c3 back
        Confirmation("concept", "c2", actor="b@x", area="docs", at="2026-12-30T00:00:00+00:00"),
        Confirmation("concept", "c3", action="revoke", actor="a@x", area="docs"),
        Confirmation("concept", "c9", actor="local", area="docs", at="2026-12-30T00:00:00+00:00"),
        # taking back one's own confirmation is not being overturned
        Confirmation("concept", "c7", actor="b@x", area="docs", at="2026-12-30T00:00:00+00:00"),
        Confirmation("concept", "c7", action="revoke", actor="B@x", area="docs"),
    ]
    body = verified.contributors(
        rows,
        experts=frozenset({("docs", "a@x")}),
        threshold=1,
        area_of=lambda kind, key: "",
        names={"a@x": "김하늘"},
        now=now,
        with_overturned=True,
    )
    assert (body["total"], body["week"], body["threshold"]) == (4, 6, 1)
    assert all("email" not in p for p in body["people"])
    people = {p["actor"]: p for p in body["people"]}
    assert set(people) == {KEY("a@x"), KEY("b@x")}  # the local actor is nobody
    people = {"a@x": people[KEY("a@x")], "b@x": people[KEY("b@x")]}
    a = people["a@x"]
    assert (a["total"], a["name"], a["expert"], a["overturned"]) == (2, "김하늘", True, 0)
    assert a["areas"] == [
        {"area": "crm", "count": 1, "eligible": True, "expert": False},
        {"area": "docs", "count": 1, "eligible": True, "expert": True},
    ]
    assert people["b@x"]["overturned"] == 1 and people["b@x"]["total"] == 1
    docs = next(x for x in body["areas"] if x["area"] == "docs")
    assert docs["confirmed"] == 3 and docs["experts"] == [KEY("a@x")]
    assert [p["actor"] for p in docs["people"]] == [KEY("a@x"), KEY("b@x")]


def test_contributors_without_names_or_overturned():
    rows = [Confirmation("concept", "c1", actor="a@x", area="docs", at="2026-12-30T00:00:00")]
    body = verified.contributors(
        rows, experts=frozenset(), threshold=20, area_of=lambda k, key: "", with_names=False
    )
    assert body["people"] == [] and body["total"] == 1
    assert body["areas"] == [{"area": "docs", "confirmed": 1, "experts": [], "people": []}]
    named = verified.contributors(
        rows, experts=frozenset(), threshold=20, area_of=lambda k, key: ""
    )
    assert "overturned" not in named["people"][0]
    assert named["people"][0]["areas"][0]["eligible"] is False


# --- two tracks: an explicit confirmation and a review decision -------------------------------


def _decision(subject="good", by="r@example.com", at="2026-12-30T02:00:00+00:00", applied=1):
    return Decision(
        "concept", subject, "acknowledge", decided_by=by, decided_at=at, applied_revision=applied
    )


def test_a_review_decision_and_its_undo_leave_an_explicit_confirmation():
    """Finding 1: A confirms explicitly, B's review decision confirms too, B undoes it.
    A's confirmation still stands."""
    m = _model()
    a = _confirm(m, "concept", "concept-good", actor="a@example.com")
    b = _confirm(
        m, "concept", "concept-good", actor="r@example.com", origin="decision",
        at="2026-12-30T02:00:00+00:00",
    )  # fmt: skip
    both = _history(m, [a, b], decisions=[_decision()])
    assert both.of_local("concept-good")["origin"] == "decision"  # both hold: the newer
    undone = Confirmation(
        "concept", "concept-good", action="revoke", origin="decision", actor="r@example.com"
    )
    state = _history(m, [a, b, undone])
    mark = state.of_local("concept-good")
    assert (mark["origin"], mark["by"]) == ("explicit", KEY("a@example.com"))
    # and the other way round: taking the explicit one back leaves the decision's mark
    back = Confirmation("concept", "concept-good", action="revoke", actor="a@example.com")
    left = _history(m, [a, b, back], decisions=[_decision()]).of_local("concept-good")
    assert (left["origin"], left["by"]) == ("decision", KEY("r@example.com"))


def test_a_feedback_revoke_takes_back_a_decision_confirmation_too():
    """Finding 2: a reviewer found the evidence wrong: whatever stands is taken back."""
    m = _model()
    b = _confirm(m, "concept", "concept-good", actor="r@example.com", origin="decision")
    a = _confirm(m, "concept", "concept-good", actor="a@example.com")
    gone = Confirmation(
        "concept", "concept-good", action="revoke", origin="feedback", actor="o@example.com"
    )
    state = _history(m, [b, a, gone], decisions=[_decision()])
    assert state.of_local("concept-good") is None
    assert state.withdrawn() == {"concept-good"}
    # a decision without a history row (made before v27): judged by time
    late = Confirmation(
        "concept", "concept-good", action="revoke", origin="feedback",
        at="2026-12-31T00:00:00+00:00",
    )  # fmt: skip
    assert _history(m, [late], decisions=[_decision()]).of_local("concept-good") is None
    # deciding again afterwards confirms again
    again = _confirm(m, "concept", "concept-good", actor="r@example.com", origin="decision")
    assert _history(m, [b, gone, again], decisions=[_decision()]).of_local("concept-good")


def test_staleness_is_judged_per_track_whatever_row_came_last():
    """Finding 3: a decision's mark goes stale when the content changed, also when the
    newest row of the subject is somebody's explicit revoke."""
    m = _model()
    b = _confirm(m, "concept", "concept-good", actor="r@example.com", origin="decision")
    a = _confirm(m, "concept", "concept-good", actor="a@example.com")
    back = Confirmation("concept", "concept-good", action="revoke", actor="a@example.com")
    m.evidence["ev-ok"] = merged.OEvidence("ev-ok", "doc-1", "another sentence", 2, True)
    state = _history(m, [b, a, back], decisions=[_decision()])
    assert state.of_local("concept-good")["stale"] is True
    # one that holds wins over one that is stale
    fresh = _confirm(m, "concept", "concept-good", actor="c@example.com")
    held = _history(m, [b, fresh], decisions=[_decision()]).of_local("concept-good")
    assert (held["stale"], held["origin"]) == (False, "explicit")


def test_contributors_count_each_track():
    rows = [
        Confirmation("concept", "c1", actor="a@x", area="docs", at="2026-12-30T00:00:00"),
        Confirmation("concept", "c1", actor="b@x", area="docs", origin="decision"),
        Confirmation("concept", "c2", actor="b@x", area="docs", origin="decision"),
        Confirmation("concept", "c2", action="revoke", origin="feedback", actor="o@x"),
        Confirmation("concept", "c3", actor="cli", area="docs"),
    ]
    body = verified.contributors(
        rows,
        experts=frozenset(),
        threshold=1,
        area_of=lambda k, key: "",
        with_overturned=True,
        with_emails=True,
    )
    people = {p["email"]: p for p in body["people"]}
    assert set(people) == {"a@x", "b@x"}  # the CLI without --as is nobody
    assert (people["a@x"]["total"], people["b@x"]["total"]) == (1, 1)  # c1 counts for both
    assert people["b@x"]["overturned"] == 1 and body["total"] == 2
    # undoing the decision leaves a's count
    rows.append(Confirmation("concept", "c1", action="revoke", origin="decision", actor="b@x"))
    after = verified.contributors(
        rows, experts=frozenset(), threshold=1, area_of=lambda k, key: "", with_emails=True
    )
    assert {p["email"]: p["total"] for p in after["people"]} == {"a@x": 1}


def test_a_term_confirmation_does_not_mark_the_quotes_folded_into_it():
    """Finding 10: a Term's confirmation covers its tables and columns. A quote is marked
    by the document concept that lists it, and goes stale with that concept."""
    m = _model()
    state = _state(m, [_confirm(m, "term", "term-t")])
    assert state.of_quotes("term-t") is None
    quote = m.classes["concept-good"].derived_from[0]
    assert state.of_quote(quote) is None
    held = _state(m, [_confirm(m, "concept", "concept-good")])
    assert held.of_quote(quote)["stale"] is False
    assert held.of_quote("ev-unknown") is None
    assert held.of_quote(quote, under=["concept-mixed"]) is None


def test_backfill_is_atomic_and_runs_once(view):
    """Finding 12: the rows and the done marker are one transaction; a second run (another
    worker) writes nothing, and a subject with a history is not copied."""
    decisions = view.decisions()
    decisions.put(Decision("concept", "mixed", "acknowledge", decided_by="r@example.com"))
    decisions.put(Decision("concept", "good", "acknowledge", decided_by="r@example.com"))
    conf = view.confirmations()
    conf.record(Confirmation("concept", "concept-good", actor="a@example.com"))
    row = Confirmation("concept", "concept-mixed", origin="backfill", actor="r@example.com")
    assert conf.backfill_rows([row, row]) == 1
    assert conf.backfilled() and conf.backfill_rows([row]) == 0
    assert verified.backfill(view) == 0
    assert len(conf.all()) == 2


def test_backfill_writes_nothing_when_it_fails(view, monkeypatch):
    conf = view.confirmations()
    bad = Confirmation("concept", "concept-x", origin="backfill", actor="r@example.com")
    bad.label = object()  # not text: the insert fails
    good = Confirmation("concept", "concept-mixed", origin="backfill", actor="r@example.com")
    with pytest.raises(Exception):  # noqa: B017, PT011 - whatever the driver raises
        conf.backfill_rows([good, bad])
    assert conf.all() == [] and not conf.backfilled()


def test_feedback_lookup_and_count(view):
    conf = view.confirmations()
    one = conf.add_feedback(
        Feedback(verdict="wrong", conversation_id="c", message_id="7", created_by="a@x",
                 user_id="u1", answer="x" * 9000)
    )  # fmt: skip
    assert len(conf.get_feedback(one.id).answer) == 8000
    who = {"created_by": "a@x", "user_id": "u1"}
    assert conf.find_feedback(**who, conversation_id="c", message_id="7").id == one.id
    assert conf.find_feedback(**who, conversation_id="c", message_id="8") is None
    other = {"created_by": "b@x", "user_id": "u2"}
    assert conf.find_feedback(**other, conversation_id="c", message_id="7") is None
    assert conf.count_feedback_since(**who, since="2000-01-01") == 1
    assert conf.count_feedback_since(**who, since="2999-01-01") == 0
    assert conf.count_feedback_since(**other, since="2000-01-01") == 0
