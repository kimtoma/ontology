# SPDX-License-Identifier: MIT
"""Confirmed knowledge weighs more: the rank boost of chat retrieval
(``ONTOLOGY_VERIFIED_BOOST``) and the claim check's confirmed-first evidence."""

from __future__ import annotations

import pytest

from ontology.ontology import trust, verify
from ontology.playground import service
from ontology.playground.elements import Element
from ontology.playground.index import ElementIndex
from ontology.unstructured import prompts
from ontology.web.concepts import concept_index
from tests.test_verify import NOT_STALE, Judge, _ids, _model, _say

MARK = {"by": None, "by_name": None, "at": "2026-12-30T00:00:00+00:00", "expert": False}


def _element(eid: str) -> Element:
    return Element(eid, "concept", eid, eid, "", "", nodes=[eid])


def _index() -> ElementIndex:
    els = [_element("a"), _element("b"), _element("c")]
    vectors = [[1.0, 0.0], [0.97, 0.243], [0.0, 1.0]]
    return ElementIndex(els, vectors, model="fake", revision=1)


def test_boost_lifts_a_confirmed_element_over_a_slightly_closer_one():
    idx = _index()
    plain = idx.search([1.0, 0.0], top_k=2)
    assert [h.element.id for h in plain] == ["a", "b"]
    boosted = idx.search([1.0, 0.0], top_k=2, confirmed=frozenset({"b"}), boost=0.05)
    assert [h.element.id for h in boosted] == ["b", "a"]
    # the reported score stays the cosine
    assert boosted[0].score == plain[1].score
    # no boost, or nothing confirmed: the order is the cosine order
    assert [h.element.id for h in idx.search([1.0, 0.0], 2, confirmed=frozenset({"b"}))] == [
        "a",
        "b",
    ]
    assert [h.element.id for h in idx.search([1.0, 0.0], 2, boost=0.05)] == ["a", "b"]


def test_boost_never_brings_in_something_far_away():
    idx = _index()
    hits = idx.search([1.0, 0.0], top_k=2, confirmed=frozenset({"c"}), boost=0.5)
    assert [h.element.id for h in hits] == ["a", "b"]


@pytest.mark.parametrize(
    ("raw", "want"),
    [(None, 0.05), ("", 0.05), ("0", 0.0), ("0.2", 0.2), ("9", 0.5), ("-1", 0.0), ("x", 0.05)],
)
def test_boost_setting(monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv("ONTOLOGY_VERIFIED_BOOST", raising=False)
    else:
        monkeypatch.setenv("ONTOLOGY_VERIFIED_BOOST", raw)
    assert service.verified_boost() == want


def test_chat_prompt_marks_confirmed_elements_only_when_there_are_some():
    from ontology.playground import prompts as chat
    from ontology.playground.index import Hit

    hits = [Hit(_element("a"), 0.9), Hit(_element("b"), 0.8)]
    plain = chat.chat_messages("q", hits)
    assert chat.chat_messages("q", hits, (), frozenset()) == plain
    assert chat.chat_messages("q", hits, (), frozenset({"zzz"})) == plain  # not in the context
    marked = chat.chat_messages("q", hits, (), frozenset({"b"}))[-1]["content"]
    assert f"[E2] (concept, {chat.CONFIRMED_TAG}) b" in marked and "[E1] (concept) a" in marked
    assert marked.endswith(chat.CONFIRMED_NOTE)
    assert chat.CONFIRMED_NOTE not in plain[-1]["content"]


def test_a_quote_is_confirmed_with_the_concept_it_supports(monkeypatch):
    """Citation marks: an evidence quote carries its concept's confirmation; a relation
    only its own, never one of an end's."""
    from types import SimpleNamespace as NS

    from ontology.ontology import verified
    from ontology.playground.service import Playground

    mark = {"by": "a@x", "by_name": "A", "at": "t", "expert": False, "stale": False,
            "agent_assisted": False, "origin": "explicit"}  # fmt: skip
    state = NS(
        of_local=lambda local: mark if local in ("c1", "t1") else None,
        # a quote by the concept that lists it: ev-4 hangs under the confirmed Term t1,
        # which does not cover it
        of_quote=lambda evidence: mark if evidence == "ev-1" else None,
        of=lambda kind, key: None,
    )
    monkeypatch.setattr(verified, "load_state", lambda *a, **k: state)
    me = NS(view=lambda project: None, named=lambda: True)
    elements = [
        NS(id="c1", type="concept", nodes=["c1"]),
        NS(id="ev-1", type="evidence", nodes=["c1"]),
        NS(id="ev-2", type="evidence", nodes=["c2"]),
        NS(id="ev-3", type="evidence", nodes=[]),
        NS(id="ev-4", type="evidence", nodes=["t1"]),
        NS(id="rel-1", type="relation", nodes=["c1"]),
        NS(id="rel-2", type="relation", nodes=["c1", "c2"]),
    ]
    scope = NS(project_id="p", model=None, revision=1)
    out = Playground.marks(me, scope, elements)
    assert set(out) == {"c1", "ev-1"}
    assert "origin" not in out["ev-1"] and out["ev-1"]["by_name"] == "A"


# --- the claim check -----------------------------------------------------------------------

CLAIM = "계약기간과 승인 절차"


def _check(judge, marks=None, weigh=True, quote_marks=...):
    m = _model()
    if quote_marks is ...:
        quote_marks = None
        if marks is not None:  # a quote by the concept that lists it
            owner = {
                ev: local
                for local in [*m.classes, *m.individuals]
                for ev in trust.grounds(m, local)
            }
            quote_marks = lambda ev: marks(owner.get(ev, ""))  # noqa: E731
    return verify.check_claim(
        m,
        concept_index(m),
        frozenset(),
        NOT_STALE,
        CLAIM,
        [],
        judge,
        revision=1,
        marks=marks,
        weigh=weigh,
        quote_marks=quote_marks,
    )


def test_prompt_is_unchanged_without_a_confirmed_quote():
    plain, none = Judge(_say("not_found")), Judge(_say("not_found"))
    _check(plain)
    _check(none, marks=lambda local: None)
    stale = Judge(_say("not_found"))
    _check(stale, marks=lambda local: {**MARK, "stale": True})
    off = Judge(_say("not_found"))
    _check(off, marks=lambda local: {**MARK, "stale": False}, weigh=False)
    assert plain.calls == none.calls == stale.calls == off.calls
    assert "confirmed_by_person" not in plain.calls[0][-1]["content"]


def test_confirmed_evidence_comes_first_and_the_judge_is_told():
    plain = Judge(_say("not_found"))
    _check(plain)
    judge = Judge(lambda messages: _say("supported", *_ids(messages)))
    out = _check(
        judge,
        marks=lambda local: {**MARK, "stale": False} if local == "concept-approve" else None,
    )
    text = judge.calls[0][-1]["content"]
    assert text.endswith(prompts.VERIFY_CONFIRMED_NOTE)
    body = text[: -len(prompts.VERIFY_CONFIRMED_NOTE)]
    assert body.count('"confirmed_by_person": true') == 1
    # the confirmed concept's quote is E1 now
    assert out["citations"][0]["concept"] == "승인 절차"
    assert out["citations"][0]["human_verified"]["stale"] is False
    assert all(c["human_verified"] is None for c in out["citations"][1:])
    assert out["evidence_basis"] == {
        "total": len(out["citations"]),
        "confirmed": 1,
        "basis": "mixed",
    }
    marked = {c["label"]: c["human_verified"] for c in out["concepts"]}
    assert marked["승인 절차"] is not None and marked["계약기간"] is None
    assert plain.calls[0][-1]["content"] != text


def test_evidence_basis_is_confirmed_only_when_every_citation_is():
    judge = Judge(lambda messages: _say("supported", "E1"))
    out = _check(judge, marks=lambda local: {**MARK, "stale": False})
    assert out["evidence_basis"] == {"total": 1, "confirmed": 1, "basis": "confirmed"}
    none = _check(Judge(lambda messages: _say("supported", "E1")))
    assert none["evidence_basis"] == {"total": 1, "confirmed": 0, "basis": "model"}
    assert none["citations"][0]["human_verified"] is None


def test_weighting_off_is_the_unweighted_check_with_the_marks_reported():
    """Finding 11: with the boost at 0 nothing is reordered -- the citations, the prompt
    and the retrieval are the unweighted ones; the marks are still reported."""
    m = _model()
    last = verify.retrieve(m, concept_index(m), frozenset(), CLAIM).concepts[-1]["id"]
    marks = lambda local: {**MARK, "stale": False} if local == last else None  # noqa: E731
    say = lambda messages: _say("supported", *_ids(messages))  # noqa: E731
    plain, off, on = Judge(say), Judge(say), Judge(say)
    base = _check(plain)
    unweighted = _check(off, marks=marks, weigh=False)
    weighted = _check(on, marks=marks)
    order = lambda out: [(c["concept"], c["quote"]) for c in out["citations"]]  # noqa: E731
    assert order(unweighted) == order(base) and plain.calls == off.calls
    assert order(weighted) != order(base)  # the test means something
    assert any(c["human_verified"] for c in unweighted["citations"])
    assert unweighted["evidence_basis"]["confirmed"] == weighted["evidence_basis"]["confirmed"]


def test_a_confirmed_concept_takes_no_slot_from_the_others():
    """Finding 11: the preference is bounded -- the concepts and the relations are listed
    as without it; only the order of the quotes changes."""
    m = _model()
    index = concept_index(m)
    plain = verify.retrieve(m, index, frozenset(), CLAIM)
    marks = lambda local: {**MARK, "stale": False} if local == "concept-approve" else None  # noqa: E731
    weighted = verify.retrieve(m, index, frozenset(), CLAIM, (), marks)
    assert weighted.concepts == plain.concepts and weighted.relations == plain.relations
    assert sorted(e.quote for e in weighted.evidence) == sorted(e.quote for e in plain.evidence)


def test_a_term_mark_alone_confirms_no_quote():
    """Finding 10: without a mark for the evidence row itself, no quote is confirmed."""
    judge = Judge(lambda messages: _say("supported", "E1"))
    out = _check(judge, marks=lambda local: {**MARK, "stale": False}, quote_marks=lambda ev: None)
    assert out["evidence_basis"]["basis"] == "model"
    assert "confirmed_by_person" not in judge.calls[0][-1]["content"]
    assert all(c["human_verified"] for c in out["concepts"])
