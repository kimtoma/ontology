# SPDX-License-Identifier: MIT
"""Publish approval, store and rules (ontology/publishing.py): migration v20, the pointer,
candidates, publish/restore refusals, creator propagation through the job path."""

from __future__ import annotations

import sqlite3
import time
from types import SimpleNamespace

import pytest

from ontology import publishing as pub
from ontology.store.accounts import Accounts
from ontology.store.db import BASE_FROM_PROJECT, MIGRATIONS, Store
from tests.test_build import env  # noqa: F401 - the build fixture
from tests.test_decisions import _apply, _no_models, ops  # noqa: F401
from tests.test_projects_api import web_env  # noqa: F401

ON = SimpleNamespace(accounts_enabled=True)
OFF = SimpleNamespace(accounts_enabled=False)


class FakeModel:
    structured_sources = ["sales"]
    documents_sources: list[str] = []

    def to_dict(self):
        return {"tag": "m"}

    def counts(self):
        return {"concepts": 1}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "ontology.db")


@pytest.fixture
def people(store):
    accounts = Accounts(store)
    return {
        "ann": accounts.create_user("ann@example.com"),
        "bob": accounts.create_user("bob@example.com"),
        "root": accounts.create_user("root@example.com", is_admin=True),
        "accounts": accounts,
    }


def _save(view, who: pub.Actor | None = None, *, base=BASE_FROM_PROJECT) -> int:
    run = view.create_run(kind="build", source_id=None)
    kw = {"created_by": who.name, "created_by_user_id": who.user_id} if who else {}
    return view.save_snapshot(run.id, FakeModel(), base_revision=base, **kw)


def ACTOR(user) -> pub.Actor:
    return pub.Actor(user.email, user.id)


@pytest.fixture
def project(store, people):
    """A project owned by ann and bob (so approval can be on), with revision 1."""
    view = store.create_project("beta", name="Beta")
    people["accounts"].add_member(view.id, people["ann"].id, "owner")
    people["accounts"].add_member(view.id, people["bob"].id, "owner")
    _save(view)
    return view


# --- migration and plain columns -------------------------------------------------------


def test_migration_v20_keeps_data_and_is_safe_to_rerun(store, tmp_path):
    view = store.project()
    _save(view)
    with sqlite3.connect(tmp_path / "ontology.db") as conn:
        conn.execute("ALTER TABLE projects DROP COLUMN publish_approval")
        conn.execute("ALTER TABLE projects DROP COLUMN published_revision")
        for col in ("created_by", "created_by_user_id", "base_revision", "published_at"):
            conn.execute(f"ALTER TABLE ontology_snapshots DROP COLUMN {col}")
        conn.execute("ALTER TABLE ontology_snapshots DROP COLUMN published_by")
        conn.execute("DELETE FROM schema_version WHERE version >= 20")
    assert MIGRATIONS[-1][0] == 22
    assert store.migrate() == 22
    assert store.migrate() == 22
    assert view.latest_revision() == 1
    assert store.get_publish_state() == (False, None)
    snap = view.get_snapshot(1)
    assert snap.created_by is None and snap.published_at is None and snap.base_revision is None


def test_off_project_is_served_latest_and_snapshots_have_null_columns(store):
    view = store.project()
    assert pub.served_revision(view) is None
    run = view.create_run(kind="build", source_id=None)
    assert view.save_snapshot(run.id, FakeModel()) == 1
    snap = view.get_snapshot(1)
    assert (
        snap.created_by,
        snap.created_by_user_id,
        snap.base_revision,
        snap.published_at,
        snap.published_by,
    ) == (None, None, None, None, None)
    assert pub.served_revision(view) is None
    st = pub.state(view)
    assert not st.approval and st.candidate is None and st.latest == 1


def test_base_revision_is_none_while_off_and_the_published_one_while_on(project, people):
    assert project.get_snapshot(1).base_revision is None
    pub.enable(project, ACTOR(people["ann"]), ON)
    assert _save(project) == 2
    assert project.get_snapshot(2).base_revision == 1


# --- enable / disable ------------------------------------------------------------------


def test_enable_refused_with_accounts_off(project, people):
    with pytest.raises(pub.PublishRefused) as exc:
        pub.enable(project, ACTOR(people["ann"]), OFF)
    assert exc.value.code == "accounts_off"
    assert pub.served_revision(project) is None


def test_enable_refused_with_one_owner(store, people):
    view = store.create_project("solo", name="Solo")
    people["accounts"].add_member(view.id, people["ann"].id, "owner")
    people["accounts"].add_member(view.id, people["bob"].id, "editor")
    # the admin counts as an owner: two distinct people
    assert pub.can_enable(store, view, ON) is None
    accounts = people["accounts"]
    accounts.disable(people["root"].id)
    refusal = pub.can_enable(store, view, ON)
    assert refusal is not None and refusal.code == "needs_two_owners"
    with pytest.raises(pub.PublishRefused) as exc:
        pub.enable(view, ACTOR(people["ann"]), ON)
    assert exc.value.code == "needs_two_owners"


def test_enable_counts_admins_as_owners(store, people):
    view = store.create_project("adm", name="Adm")
    people["accounts"].add_member(view.id, people["ann"].id, "owner")
    assert pub.can_enable(store, view, ON) is None  # ann + admin root


def test_enable_with_two_owners_publishes_latest_and_stamps_everything(project, people):
    _save(project)
    audits = []
    got = pub.enable(
        project,
        ACTOR(people["ann"]),
        ON,
        audit=lambda *a, **k: audits.append((a, k)),
    )
    assert got == 2
    assert project.get_publish_state() == (True, 2)
    assert pub.served_revision(project) == 2
    for rev in (1, 2):
        snap = project.get_snapshot(rev, with_model=False)
        assert snap.published_at and snap.published_by == "ann@example.com"
    assert audits[0][0][0] == "project.publish_approval"
    assert audits[0][1]["detail"]["published_revision"] == 2
    with pytest.raises(pub.PublishRefused) as exc:
        pub.enable(project, ACTOR(people["ann"]), ON)
    assert exc.value.code == "already_on"


def test_enable_on_an_empty_project_serves_nothing(store, people):
    view = store.create_project("empty", name="Empty")
    people["accounts"].add_member(view.id, people["ann"].id, "owner")
    people["accounts"].add_member(view.id, people["bob"].id, "owner")
    assert pub.enable(view, ACTOR(people["ann"]), ON) is None
    assert view.get_publish_state() == (True, None)
    assert pub.served_revision(view) == pub.NOTHING_SERVED
    assert view.get_snapshot(pub.NOTHING_SERVED) is None
    # the first candidate must be published before anything is served
    _save(view, ACTOR(people["ann"]))
    st = pub.state(view)
    assert st.candidate == 1 and st.published is None
    assert pub.served_revision(view) == pub.NOTHING_SERVED
    assert (
        pub.publish(view, ACTOR(people["bob"]), expected_published=None, expected_candidate=1) == 1
    )
    assert pub.served_revision(view) == 1


def test_disable_clears_the_pointer_and_stamps_all(project, people):
    pub.enable(project, ACTOR(people["ann"]), ON)
    _save(project, ACTOR(people["ann"]))  # a candidate, never published
    assert project.get_snapshot(2).published_at is None
    audits = []
    pub.disable(project, ACTOR(people["bob"]), audit=lambda *a, **k: audits.append(a))
    assert project.get_publish_state() == (False, None)
    assert pub.served_revision(project) is None
    assert all(project.get_snapshot(r, with_model=False).published_at for r in (1, 2))
    assert audits[0][0] == "project.publish_approval"
    with pytest.raises(pub.PublishRefused) as exc:
        pub.disable(project, ACTOR(people["bob"]))
    assert exc.value.code == "approval_off"


# --- publish ---------------------------------------------------------------------------


def test_publish_refusals_and_success(project, people):
    ann, bob, root = ACTOR(people["ann"]), ACTOR(people["bob"]), ACTOR(people["root"])
    with pytest.raises(pub.PublishRefused) as exc:
        pub.publish(project, bob, expected_published=None, expected_candidate=1)
    assert exc.value.code == "approval_off"
    pub.enable(project, ann, ON)
    assert pub.check_publish(project, bob).code == "no_candidate"
    with pytest.raises(pub.PublishRefused) as exc:
        pub.publish(project, bob, expected_published=1, expected_candidate=2)
    assert exc.value.code == "no_candidate"

    _save(project, ann)
    st = pub.state(project)
    assert st.candidate == 2 and st.creator == ann.name and st.creator_user_id == ann.user_id
    assert pub.served_revision(project) == 1  # a candidate is not served
    assert pub.check_publish(project, ann).code == "own_candidate"
    assert pub.check_publish(project, bob) is None
    assert pub.check_publish(project, root) is None

    audits = []
    got = pub.publish(
        project,
        bob,
        expected_published=1,
        expected_candidate=2,
        audit=lambda *a, **k: audits.append((a, k)),
    )
    assert got == 2 and pub.served_revision(project) == 2
    first = project.get_snapshot(2, with_model=False)
    assert first.published_by == bob.name and first.published_at
    assert audits[0][0][0] == "revision.publish"
    assert audits[0][1]["detail"] == {"from": 1, "to": 2, "creator": ann.name}


def test_own_candidate_applies_to_admins_and_falls_back_to_the_name(project, people):
    root = ACTOR(people["root"])
    pub.enable(project, ACTOR(people["ann"]), ON)
    _save(project, root)
    assert pub.check_publish(project, root).code == "own_candidate"  # admins not exempt
    # no user id on the candidate: the names are compared
    _save(project, pub.Actor("cli"))
    assert pub.check_publish(project, pub.Actor("cli")).code == "own_candidate"
    assert pub.check_publish(project, root).code == "own_candidate"  # r2 is still unpublished
    assert pub.check_publish(project, pub.Actor("cli", "usr_x")).code == "own_candidate"
    assert pub.check_publish(project, pub.Actor("someone", "usr_x")) is None


def test_publish_refuses_a_candidate_made_before_a_restore(project, people):
    ann, bob = ACTOR(people["ann"]), ACTOR(people["bob"])
    pub.enable(project, ann, ON)  # published r1
    _save(project, ann)  # r2 candidate (base 1)
    pub.publish(project, bob, expected_published=1, expected_candidate=2)  # published r2
    _save(project, ann)  # r3 candidate on published r2 (base 2)
    pub.restore(project, 1, bob)  # back to r1
    assert pub.state(project).candidate == 3
    assert pub.check_publish(project, bob).code == "base_changed"
    with pytest.raises(pub.PublishRefused) as exc:
        pub.publish(project, bob, expected_published=1, expected_candidate=3)
    assert exc.value.code == "base_changed"
    # a new build makes a new candidate that can be published
    _save(project, ann)
    assert pub.publish(project, bob, expected_published=1, expected_candidate=4) == 4


def test_publish_conflict_when_the_pointer_moved(project, people):
    ann, bob = ACTOR(people["ann"]), ACTOR(people["bob"])
    pub.enable(project, ann, ON)
    _save(project, ann)
    with pytest.raises(pub.PublishRefused) as exc:
        pub.publish(project, bob, expected_published=None, expected_candidate=2)  # stale pointer
    assert exc.value.code == "conflict"
    assert project.get_publish_state() == (True, 1)
    # the store's compare-and-set itself
    assert project.set_published_revision(2, expected=5, by="x") is False
    assert project.set_published_revision(2, expected=1, by="x") is True
    with pytest.raises(ValueError):
        project.set_published_revision(9, expected=2, by="x")


def test_first_publication_is_stamped_once(project, people):
    ann, bob = ACTOR(people["ann"]), ACTOR(people["bob"])
    pub.enable(project, ann, ON)
    _save(project, ann)
    pub.publish(project, bob, expected_published=1, expected_candidate=2)
    stamped = project.get_snapshot(2, with_model=False)
    pub.restore(project, 1, ann)
    pub.restore(project, 2, ann)  # re-published by a restore: not a first publication
    again = project.get_snapshot(2, with_model=False)
    assert (again.published_at, again.published_by) == (stamped.published_at, stamped.published_by)


# --- restore ---------------------------------------------------------------------------


def test_restore_rules(project, people):
    ann, bob = ACTOR(people["ann"]), ACTOR(people["bob"])
    with pytest.raises(pub.PublishRefused) as exc:
        pub.restore(project, 1, bob)
    assert exc.value.code == "approval_off"
    pub.enable(project, ann, ON)
    _save(project, ann)
    _save(project, ann)
    pub.publish(
        project, bob, expected_published=1, expected_candidate=3
    )  # r3 published; r2 was never published
    for target, code in ((3, "already_published"), (2, "not_restorable"), (9, "not_restorable")):
        with pytest.raises(pub.PublishRefused) as exc:
            pub.restore(project, target, bob)
        assert exc.value.code == code
    audits = []
    # the creator may restore (no own-candidate rule)
    assert pub.restore(project, 1, ann, audit=lambda *a, **k: audits.append((a, k))) == 1
    assert project.get_publish_state() == (True, 1)
    assert audits[0][0][0] == "revision.restore" and audits[0][1]["detail"] == {"from": 3, "to": 1}
    assert [project.get_snapshot(r, with_model=False).revision for r in (1, 2, 3)] == [1, 2, 3]


# --- creator propagation through the job paths ----------------------------------------


def test_build_and_apply_record_creator_and_base_revision(ops, monkeypatch):  # noqa: F811
    from tests import test_build as tb

    store = ops["store"]
    first = store.get_snapshot(1)
    assert first.created_by is None and first.base_revision is None

    result = tb.run(ops, created_by="ann@example.com", created_by_user_id="usr_ann")
    assert result.status == "succeeded", result.problems
    snap = store.get_snapshot(result.revision)
    assert (snap.created_by, snap.created_by_user_id) == ("ann@example.com", "usr_ann")
    assert snap.base_revision is None  # approval was off

    store.set_publish_approval(True, by="ann@example.com")
    published = store.latest_revision()
    _no_models(monkeypatch)
    applied = _apply(ops, force=True, created_by="bob@example.com", created_by_user_id="usr_bob")
    snap = store.get_snapshot(applied.revision)
    assert applied.revision == published + 1
    assert (snap.created_by, snap.created_by_user_id) == ("bob@example.com", "usr_bob")
    assert snap.base_revision == published


def test_web_run_passes_the_requesting_actor_to_the_job(web_env):  # noqa: F811
    c, fake = web_env["c"], web_env["fake"]
    src = web_env["settings"].home.parent / "d"
    src.mkdir()
    (src / "a.md").write_text("# a\n", encoding="utf-8")
    resp = c.post(
        "/api/projects/beta/sources",
        json={"name": "docs", "kind": "documents", "locator": str(src)},
    )
    assert resp.status_code == 201, resp.text
    assert c.post("/api/projects/beta/runs", json={"kind": "build"}).status_code == 202
    deadline = time.monotonic() + 5
    while not fake.calls and time.monotonic() < deadline:
        time.sleep(0.01)
    kind, kw = fake.calls[0]
    assert kind == "build"
    assert kw["created_by"] == "local" and kw["created_by_user_id"] is None


def test_cli_creator_is_cli_or_the_as_user(store, people, monkeypatch):
    from ontology import cli

    view = store.project()
    assert cli._creator(view) == {"created_by": "cli", "created_by_user_id": None}
    monkeypatch.setattr(cli, "_as_ref", "ann@example.com")
    assert cli._creator(view) == {
        "created_by": "ann@example.com",
        "created_by_user_id": people["ann"].id,
    }
    monkeypatch.setattr(cli, "_as_ref", "ghost@example.com")
    assert cli._creator(view)["created_by"] == "cli"


# --- own-candidate covers every unpublished revision; publish decides on one state ------


def test_a_creator_of_any_unpublished_revision_may_not_publish(project, people, store):
    ann, bob = ACTOR(people["ann"]), ACTOR(people["bob"])
    carol = people["accounts"].create_user("carol@example.com")
    people["accounts"].add_member(project.id, carol.id, "owner")
    pub.enable(project, ann, ON)  # published r1
    _save(project, ann)  # r2 by ann
    _save(project, bob)  # r3 by bob
    st = pub.state(project)
    assert st.candidate == 3 and st.creator == bob.name
    assert [(c.revision, c.user_id) for c in st.creators] == [(2, ann.user_id), (3, bob.user_id)]
    assert pub.check_publish(project, ann).code == "own_candidate"  # r2 is hers
    assert pub.check_publish(project, bob).code == "own_candidate"
    assert pub.check_publish(project, ACTOR(carol)) is None
    got = pub.publish(project, ACTOR(carol), expected_published=1, expected_candidate=3)
    assert got == 3


def test_only_never_published_revisions_block_after_a_restore(project, people):
    ann, bob = ACTOR(people["ann"]), ACTOR(people["bob"])
    carol = people["accounts"].create_user("carol@example.com")
    people["accounts"].add_member(project.id, carol.id, "owner")
    pub.enable(project, carol, ON)  # published r1
    _save(project, ann)  # r2
    pub.publish(project, bob, expected_published=1, expected_candidate=2)
    _save(project, bob)  # r3
    pub.publish(project, ann, expected_published=2, expected_candidate=3)
    pub.restore(project, 1, carol)  # published r1; r2 (ann) and r3 (bob) were published once
    assert pub.state(project).creators == ()
    _save(project, ann)  # r4, base r1
    st = pub.state(project)
    assert [(c.revision, c.user_id) for c in st.creators] == [(4, ann.user_id)]
    assert pub.check_publish(project, ann).code == "own_candidate"
    assert pub.check_publish(project, bob) is None  # bob made r3, already published once
    assert pub.publish(project, bob, expected_published=1, expected_candidate=4) == 4


def test_revisions_without_a_creator_block_nobody(project, people):
    ann, bob = ACTOR(people["ann"]), ACTOR(people["bob"])
    pub.enable(project, ann, ON)
    _save(project)  # r2, no creator recorded
    _save(project, bob)  # r3
    assert [c.revision for c in pub.state(project).creators] == [3]
    assert pub.check_publish(project, ann) is None
    assert pub.check_publish(project, bob).code == "own_candidate"


def test_publish_refuses_when_a_newer_candidate_appeared(project, people):
    ann, bob = ACTOR(people["ann"]), ACTOR(people["bob"])
    pub.enable(project, ann, ON)
    _save(project, ann)  # r2: what bob reviewed
    _save(project, ann)  # r3 appeared after he looked
    with pytest.raises(pub.PublishRefused) as exc:
        pub.publish(project, bob, expected_published=1, expected_candidate=2)
    assert exc.value.code == "conflict"
    assert project.get_publish_state() == (True, 1)


def test_the_store_publish_refuses_a_revision_that_is_no_longer_the_latest(project, people):
    pub.enable(project, ACTOR(people["ann"]), ON)
    _save(project)
    _save(project)
    assert project.set_published_revision(2, expected=1, by="x", require_latest=True) is False
    assert project.get_publish_state() == (True, 1)
    assert project.set_published_revision(3, expected=1, by="x", require_latest=True) is True
    # a restore does not need the latest
    assert project.set_published_revision(1, expected=3, by="x") is True
