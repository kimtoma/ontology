# SPDX-License-Identifier: MIT
"""Invariant 3 -- a review decision is undoable, and both are audited exactly once.

Over a random sequence of decide / undo / decide-then-undo on a small inbox (one item
of every decidable category: ``al:``, ``ax:``, ``fold:``, ``un:``, ``alias:``, ``ob:``,
``lg:``), checked after every step against a model of which items hold a decision:

* :func:`~ontology.web.review.undo_item` returns True iff the item holds a decision;
  False writes no audit row and changes nothing;
* every successful :func:`~ontology.web.review.decide_item` / ``undo_item`` writes
  exactly one ``audit_log`` row; a refused decide (``ReviewError``) writes none and
  leaves the listing as it was;
* deciding an undecided item and undoing it restores the pre-decide listing exactly,
  except for the documented side effects in :data:`UNDO_DRIFT`.

Everything runs on a temp SQLite store per example; object types are verified against
the in-memory ``FakeBackend`` of ``tests/logic_fixtures.py`` (never Postgres).
"""

from __future__ import annotations

import copy
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import settings as hsettings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    rule,
    run_state_machine_as_test,
)

from ontology.config import Settings
from ontology.ontology.model import MergedOntology
from ontology.store.alignments import AlignmentRecord, AlignmentStore
from ontology.store.db import Store
from ontology.store.logic_candidates import LogicCandidate
from ontology.web import projects
from ontology.web.review import Inbox, ReviewError, decide_item, undo_item
from tests import logic_fixtures as fx

#: The fields that legitimately differ after decide + undo (side effects that undo
#: deliberately keeps, measured by ``test_decide_then_undo_each_category``): an object
#: type's ``updated_at`` (``set_status`` stamps it) and what accepting verified on the
#: source (``bind``: ``key_checked`` and the ``columns`` as read, in table order); a logic
#: accept saves a draft definition that undo *retires* (``candidates.undo``), so the
#: candidate's ``existing`` then names that retired definition instead of None.
UNDO_DRIFT: dict[str, tuple[str, ...]] = {
    "objects": ("updated_at", "key_checked", "columns"),
    "logic": ("existing",),
}

DECISIONS = ("accept", "reject", "acknowledge", "maybe")
ACCEPT_RELATIONS = (None, "same", "related", "broader", "narrower", "none")

FN_UNPAID = {
    "kind": "function",
    "name": "미수금",
    "label": "미수금",
    "object_type": "청구",
    "returns": "number",
    "expr": "청구금액 - coalesce(수납금액, 0)",
}


def _concept(store: Store, source_id: str, cid: str, name: str) -> None:
    with store._conn() as conn:
        conn.execute(
            "INSERT INTO concepts (id, source_id, name, name_en, kind, definition, "
            "created_at) VALUES (?, ?, ?, '', 'entity', '', 'x')",
            (cid, source_id, name),
        )


def seed(home: Path) -> tuple[Any, MergedOntology]:
    """A store with one review item per decidable category; returns (view, model)."""
    store = Store(home / "ontology.db")
    view = fx.seed(store, activate=())  # three proposed object types: ob:term-t-{con,cus,inv}
    src = view.add_source(name="docs", kind="documents", locator="{}")
    for cid, name in (("c1", "수납"), ("c2", "청구서"), ("c3", "계약"), ("c4", "고객사")):
        _concept(store, src.id, cid, name)
    _concept(store, src.id, "c5", "홍길동")
    aligns = AlignmentStore(view)
    cands = [{"term_id": "t-cus", "term_name": "고객", "similarity": 0.8}]
    # al:c1 -- a refused `same` (stored as related with the proposal)
    aligns.put(
        AlignmentRecord(
            src.id,
            "c1",
            "수납",
            "related",
            "r",
            term_id="t-cus",
            term_name="고객",
            confidence=0.5,
            candidates=cands,
            proposal={"relation": "same", "term_id": "t-cus", "term_name": "고객"},
        )
    )
    # ax:c2 -- a confident related verdict
    aligns.put(
        AlignmentRecord(
            src.id,
            "c2",
            "청구서",
            "related",
            "r",
            term_id="t-con",
            term_name="계약",
            confidence=0.8,
            candidates=cands,
        )
    )
    # fold:c3 -- an accepted same
    aligns.put(
        AlignmentRecord(
            src.id,
            "c3",
            "계약",
            "same",
            "r",
            term_id="t-con",
            term_name="계약",
            confidence=0.95,
            accepted=True,
        )
    )
    model = MergedOntology.from_dict(view.latest_snapshot().model)
    # un:c4 -- unaligned in the snapshot; alias:t-con|홍길동 -- a rejected alias
    model.unaligned = [{"source": "docs", "name": "고객사", "relation": "unaligned"}]
    cls = model.classes["term-t-con"]
    cls.documents_source = "docs"
    cls.rejected_aliases = [{"alias": "홍길동", "reason": "instance", "concept": "홍길동"}]
    # lg: -- one logic candidate (valid only once 청구 is an active object type)
    view.logic_candidates().add(LogicCandidate(kind="function", name="미수금", spec=FN_UNPAID))
    return view, model


def audit_rows(store: Store) -> int:
    with sqlite3.connect(store.path) as conn:
        return conn.execute("SELECT count(*) FROM audit_log").fetchone()[0]


def listing(view: Any, model: MergedOntology) -> dict[str, Any]:
    inbox = Inbox(view, model)
    return {
        "all": inbox.listing(category=None, status="all", page=1, size=1000),
        "folds": inbox.listing(category="folds", status="all", page=1, size=1000),
    }


def without_drift(snapshot: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(snapshot)
    for part in out.values():
        for item in part["items"]:
            for name in UNDO_DRIFT.get(item["category"], ()):
                (item.get("object_type") or {}).pop(name, None)
                (item.get("logic") or {}).pop(name, None)
    return out


def decided(snapshot: dict[str, Any]) -> dict[str, str | None]:
    """item id -> its decision (None: undecided), over both listings."""
    out: dict[str, str | None] = {}
    for part in snapshot.values():
        for item in part["items"]:
            out[item["id"]] = (item["decision"] or {}).get("decision")
    return out


class ReviewMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self._tmp = tempfile.TemporaryDirectory()
        self.view, self.model = seed(Path(self._tmp.name))
        self.store = self.view.store
        self.settings = Settings.from_env()
        first = listing(self.view, self.model)
        self.items = sorted(decided(first))
        #: the model: item id -> decision held (absent: none)
        self.holds: dict[str, str] = {}

    def teardown(self) -> None:
        self._tmp.cleanup()

    def _audit(self, action: str, target: str = "", detail: dict | None = None) -> None:
        projects.audit(
            self.store,
            action,
            "tester",
            None,
            project_id=self.view.id,
            target=target,
            detail=detail,
        )

    def _decide(self, item_id: str, decision: str, relation: str | None) -> bool:
        before, rows = listing(self.view, self.model), audit_rows(self.store)
        try:
            recorded = decide_item(
                Inbox(self.view, self.model),
                self.settings,
                item_id,
                decision=decision,
                relation=relation,
                audit=self._audit,
                decided_by="tester",
            )
        except ReviewError:
            assert audit_rows(self.store) == rows, "a refused decide wrote an audit row"
            assert listing(self.view, self.model) == before, "a refused decide changed the inbox"
            return False
        assert recorded.decision == decision
        assert audit_rows(self.store) == rows + 1, "a decide is audited exactly once"
        self.holds[item_id] = decision
        return True

    def _undo(self, item_id: str) -> bool:
        rows = audit_rows(self.store)
        before = listing(self.view, self.model)
        done = undo_item(Inbox(self.view, self.model), item_id, audit=self._audit, actor="tester")
        assert done == (item_id in self.holds), (item_id, done, self.holds)
        if done:
            assert audit_rows(self.store) == rows + 1, "an undo is audited exactly once"
            del self.holds[item_id]
        else:
            assert audit_rows(self.store) == rows, "an undo of nothing wrote an audit row"
            assert listing(self.view, self.model) == before, "an undo of nothing changed state"
        return done

    @initialize()
    def start(self) -> None:
        assert audit_rows(self.store) == 0

    @rule(
        data=st.data(),
        decision=st.sampled_from(DECISIONS),
        relation=st.sampled_from(ACCEPT_RELATIONS),
    )
    def decide(self, data, decision, relation) -> None:
        item_id = data.draw(st.sampled_from(self.items), label="item")
        self._decide(item_id, decision, relation)

    @rule(data=st.data())
    def undo(self, data) -> None:
        self._undo(data.draw(st.sampled_from(self.items), label="item"))

    @rule(
        data=st.data(),
        decision=st.sampled_from(DECISIONS),
        relation=st.sampled_from(ACCEPT_RELATIONS),
    )
    def decide_then_undo(self, data, decision, relation) -> None:
        free = [i for i in self.items if i not in self.holds]
        if not free:
            return
        item_id = data.draw(st.sampled_from(free), label="item")
        before = listing(self.view, self.model)
        if self._decide(item_id, decision, relation):
            assert self._undo(item_id)
            assert without_drift(listing(self.view, self.model)) == without_drift(before)

    @invariant()
    def listing_matches_model(self) -> None:
        now = decided(listing(self.view, self.model))
        for item_id in self.items:
            assert now.get(item_id) == self.holds.get(item_id), (item_id, now, self.holds)


def test_review_decide_undo_state_machine(monkeypatch):
    fx.install_backend(monkeypatch)  # object types verify against the in-memory tables
    scale = max(1, hsettings.default.max_examples // 100)
    run_state_machine_as_test(
        ReviewMachine,
        settings=hsettings(
            max_examples=20 * scale, stateful_step_count=12, deadline=None, database=None
        ),
    )


def test_every_category_is_in_the_harness(monkeypatch, tmp_path):
    """The seeded inbox holds one item of every decidable category (else the machine
    would silently skip one)."""
    fx.install_backend(monkeypatch)
    view, model = seed(tmp_path)
    cats = {i["category"] for p in listing(view, model).values() for i in p["items"]}
    assert cats == {"proposals", "axioms", "folds", "unaligned", "aliases", "objects", "logic"}


def test_undo_without_decision_writes_nothing(monkeypatch, tmp_path):
    fx.install_backend(monkeypatch)
    view, model = seed(tmp_path)
    calls: list[str] = []
    for item_id in decided(listing(view, model)):
        before = listing(view, model)
        assert (
            undo_item(Inbox(view, model), item_id, audit=lambda a, **kw: calls.append(a)) is False
        )
        assert listing(view, model) == before
    assert calls == [] and audit_rows(view.store) == 0


def _changed(a: Any, b: Any, path: str = "") -> set[str]:
    """The names of the fields that differ between two listings (lists compared
    element-wise when equally long; ``columns`` counts as one field)."""
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return set().union(*(_changed(x, y, path) for x, y in zip(a, b, strict=True)))
    if isinstance(a, dict) and isinstance(b, dict):
        out: set[str] = set()
        for k in set(a) | set(b):
            if a.get(k) != b.get(k):
                out |= {k} if k == "columns" else _changed(a.get(k), b.get(k), k)
        return out
    return {path} if a != b else set()


def test_decide_then_undo_each_category(monkeypatch, tmp_path):
    """Deterministic coverage of every category's accept/acknowledge + undo (the machine
    reaches a logic accept only after it happened to accept ob:term-t-inv): the listing
    comes back exactly, apart from :data:`UNDO_DRIFT`, which is pinned here as it is."""
    fx.install_backend(monkeypatch)
    view, model = seed(tmp_path)
    settings = Settings.from_env()
    calls: list[str] = []

    def audit(action: str, **kw: Any) -> None:
        calls.append(action)

    def round_trip(item_id: str, decision: str) -> set[str]:
        before = listing(view, model)
        decide_item(Inbox(view, model), settings, item_id, decision=decision, audit=audit)
        assert undo_item(Inbox(view, model), item_id, audit=audit)
        after = listing(view, model)
        assert without_drift(after) == without_drift(before), item_id
        return _changed(before, after)

    assert round_trip("ob:term-t-inv", "accept") <= {"updated_at", "key_checked", "columns"}
    assert round_trip("ob:term-t-cus", "reject") <= {"updated_at"}
    for item_id, decision in (
        ("al:c1", "accept"),
        ("ax:c2", "reject"),
        ("fold:c3", "reject"),
        ("un:c4", "acknowledge"),
        ("alias:t-con|홍길동", "accept"),
    ):
        assert round_trip(item_id, decision) == set(), item_id
    lg = next(i for i in decided(listing(view, model)) if i.startswith("lg:"))
    assert round_trip(lg, "reject") == set()
    try:  # 청구 is no object type yet: the spec does not validate
        decide_item(Inbox(view, model), settings, lg, decision="accept", audit=audit)
    except ReviewError as exc:
        assert exc.status == 409
    else:
        raise AssertionError("a logic accept on an inactive object type was recorded")
    decide_item(Inbox(view, model), settings, "ob:term-t-inv", decision="accept", audit=audit)
    assert round_trip(lg, "accept") == {"existing"}
    assert len(calls) == 2 * 9 + 1 and audit_rows(view.store) == 0  # the callable, not the log
