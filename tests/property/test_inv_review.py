# SPDX-License-Identifier: MIT
"""Invariant 3 -- a review decision is undoable, and both are audited exactly once.

Over a random sequence of decide / undo / decide-then-undo on a small inbox (one item
of every decidable category: ``al:``, ``ax:``, ``fold:``, ``un:``, ``alias:``), checked after every step against a model of which items hold a decision:

* :func:`~ontology.web.review.undo_item` returns True iff the item holds a decision;
  False writes no audit row and changes nothing;
* every successful :func:`~ontology.web.review.decide_item` / ``undo_item`` writes
  exactly one ``audit_log`` row; a refused decide (``ReviewError``) writes none and
  leaves the listing as it was;
* deciding an undecided item and undoing it restores the pre-decide listing exactly.

Everything runs on a temp SQLite store per example (never Postgres).
"""

from __future__ import annotations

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
from ontology.ontology import model as merged
from ontology.ontology.model import MergedOntology
from ontology.store.alignments import AlignmentRecord, AlignmentStore
from ontology.store.db import Store
from ontology.structured.semantic import StructuredSnapshot
from ontology.unstructured.align import TermInfo
from ontology.web import projects
from ontology.web.review import Inbox, ReviewError, decide_item, undo_item

DECISIONS = ("accept", "reject", "acknowledge", "maybe")
ACCEPT_RELATIONS = (None, "same", "related", "broader", "narrower", "none")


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
    view = store.project()
    run = view.create_run(kind="build", source_id=None)
    terms = [
        TermInfo("t-con", "계약", "계약 정보"),
        TermInfo("t-cus", "고객", "고객"),
    ]
    snapshot = StructuredSnapshot("quickstart", "db1", "ontology_src_quickstart", terms, [])
    view.save_snapshot(run.id, merged.build("default", structured=[snapshot]))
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
            assert listing(self.view, self.model) == before

    @invariant()
    def listing_matches_model(self) -> None:
        now = decided(listing(self.view, self.model))
        for item_id in self.items:
            assert now.get(item_id) == self.holds.get(item_id), (item_id, now, self.holds)


def test_review_decide_undo_state_machine():
    scale = max(1, hsettings.default.max_examples // 100)
    run_state_machine_as_test(
        ReviewMachine,
        settings=hsettings(
            max_examples=20 * scale, stateful_step_count=12, deadline=None, database=None
        ),
    )


def test_every_category_is_in_the_harness(tmp_path):
    """The seeded inbox holds one item of every decidable category (else the machine
    would silently skip one)."""
    view, model = seed(tmp_path)
    cats = {i["category"] for p in listing(view, model).values() for i in p["items"]}
    assert cats == {"proposals", "axioms", "folds", "unaligned", "aliases"}


def test_undo_without_decision_writes_nothing(tmp_path):
    view, model = seed(tmp_path)
    calls: list[str] = []
    for item_id in decided(listing(view, model)):
        before = listing(view, model)
        assert (
            undo_item(Inbox(view, model), item_id, audit=lambda a, **kw: calls.append(a)) is False
        )
        assert listing(view, model) == before
    assert calls == [] and audit_rows(view.store) == 0


def test_decide_then_undo_each_category(tmp_path):
    """Deterministic coverage of every category's accept/reject/acknowledge + undo: the
    listing comes back exactly."""
    view, model = seed(tmp_path)
    settings = Settings.from_env()
    calls: list[str] = []

    def audit(action: str, **kw: Any) -> None:
        calls.append(action)

    for item_id, decision in (
        ("al:c1", "accept"),
        ("ax:c2", "reject"),
        ("fold:c3", "reject"),
        ("un:c4", "acknowledge"),
        ("alias:t-con|홍길동", "accept"),
    ):
        before = listing(view, model)
        decide_item(Inbox(view, model), settings, item_id, decision=decision, audit=audit)
        assert undo_item(Inbox(view, model), item_id, audit=audit)
        assert listing(view, model) == before, item_id
    assert len(calls) == 2 * 5 and audit_rows(view.store) == 0  # the callable, not the log
