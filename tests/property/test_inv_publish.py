# SPDX-License-Identifier: MIT
"""Invariant 14: with publish approval on, the published pointer is NULL or names an existing
revision that has ``published_at``; publish and restore never delete or renumber revisions."""

from __future__ import annotations

import contextlib
import tempfile
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from ontology import publishing
from ontology.store.db import BASE_FROM_PROJECT, ApprovalUnchanged, Store
from tests.property.test_inv_revisions import FakeModel

MAKER = publishing.Actor("maker", "usr_maker")
PUBLISHER = publishing.Actor("publisher", "usr_publisher")


class Publishing(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self._tmp.name) / "ontology.db")
        self.view = self.store.project()
        self.saved = 0

    def teardown(self) -> None:
        self._tmp.cleanup()

    @rule()
    def save(self):
        run = self.view.create_run(kind="apply", source_id=None)
        self.view.save_snapshot(
            run.id,
            FakeModel(),
            created_by=MAKER.name,
            created_by_user_id=MAKER.user_id,
            base_revision=BASE_FROM_PROJECT,
        )
        self.saved += 1

    @rule()
    def switch_on(self):
        with contextlib.suppress(ApprovalUnchanged):  # already on: nothing written
            self.store.set_publish_approval(True, by="root")

    @rule()
    def switch_off(self):
        with contextlib.suppress(ApprovalUnchanged):  # already off: nothing written
            self.store.set_publish_approval(False, by="root")

    @rule()
    def publish(self):
        st_ = publishing.state(self.view)
        if st_.candidate is None:
            return
        try:
            publishing.publish(
                self.view,
                PUBLISHER,
                expected_published=st_.published,
                expected_candidate=st_.candidate,
            )
        except publishing.PublishRefused:
            pass

    @rule(revision=st.integers(min_value=0, max_value=12))
    def restore(self, revision):
        try:
            publishing.restore(self.view, revision, PUBLISHER)
        except (publishing.PublishRefused, ValueError):
            pass

    @invariant()
    def pointer_names_a_published_revision(self):
        approval, pointer = self.store.get_publish_state(project_id=self.view.id)
        revs = sorted(s.revision for s in self.view.list_snapshots(limit=1000))
        assert revs == list(range(1, self.saved + 1))  # never deleted or renumbered
        if not approval:
            assert pointer is None
        elif pointer is not None:
            snap = self.view.get_snapshot(pointer, with_model=False)
            assert snap is not None and snap.published_at


Publishing.TestCase.settings = settings(
    max_examples=max(10, settings.default.max_examples // 5),
    stateful_step_count=20,
    deadline=None,
)
TestPublishing = Publishing.TestCase
