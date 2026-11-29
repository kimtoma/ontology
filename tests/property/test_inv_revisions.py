# SPDX-License-Identifier: MIT
"""Invariant 2: a project's revisions are exactly 1..n with no gap or duplicate, whatever
the order of saves across projects, also when saves race in threads."""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from ontology.store.db import Store

SLUGS = ("alpha", "beta")


class FakeModel:
    structured_sources = ["sales"]
    documents_sources: list[str] = []

    def to_dict(self):
        return {"tag": "m"}

    def counts(self):
        return {"concepts": 1}


class Revisions(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self._tmp.name) / "ontology.db")
        self.views = {None: self.store.project()}
        for slug in SLUGS:
            self.views[slug] = self.store.create_project(slug, name=slug)
        self.saved = dict.fromkeys(self.views, 0)

    def teardown(self) -> None:
        self._tmp.cleanup()

    def _save(self, key) -> int:
        view = self.views[key]
        run = view.create_run(kind="build", source_id=None)
        return view.save_snapshot(run.id, FakeModel())

    @rule(key=st.sampled_from([None, *SLUGS]))
    def save(self, key):
        revision = self._save(key)
        self.saved[key] += 1
        assert revision == self.saved[key]

    @precondition(lambda self: sum(self.saved.values()) < 60)
    @rule(keys=st.lists(st.sampled_from([None, *SLUGS]), min_size=2, max_size=6))
    def concurrent_saves(self, keys):
        got: list[tuple[object, int]] = []
        errors: list[BaseException] = []
        lock = threading.Lock()
        barrier = threading.Barrier(len(keys))

        def worker(key):
            try:
                barrier.wait(5)
                rev = self._save(key)
                with lock:
                    got.append((key, rev))
            except BaseException as exc:  # noqa: BLE001 - re-raised below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(k,)) for k in keys]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert not errors, errors
        for key in set(keys):
            mine = sorted(rev for k, rev in got if k == key)
            start = self.saved[key]
            assert mine == list(range(start + 1, start + 1 + keys.count(key)))
            self.saved[key] += keys.count(key)

    @invariant()
    def revisions_are_one_to_n(self):
        for key, view in self.views.items():
            revs = sorted(s.revision for s in view.list_snapshots(limit=1000))
            assert revs == list(range(1, self.saved[key] + 1)), (key, revs)
            assert view.latest_revision() == (self.saved[key] or None)


Revisions.TestCase.settings = settings(
    max_examples=max(10, settings.default.max_examples // 5),
    stateful_step_count=12,
    deadline=None,
)
TestRevisions = Revisions.TestCase
