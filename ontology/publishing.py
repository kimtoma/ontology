# SPDX-License-Identifier: MIT
"""Publish approval: the one place for its rules.

A project with ``publish_approval`` off serves its latest revision, as always. With it on,
consumers (the UI, agents, exports) read ``published_revision``; every revision newer than it
is a *candidate*, and only the newest candidate can be published, by an owner who did not
start the run that made it. Publishing and restoring only move the pointer: revisions stay
exactly ``1..n`` (docs/INVARIANTS.md #2).

Callers pass an ``audit(action, target, detail)`` callable (``ctx.audit`` on the web, the
CLI's ``_audit_to``); None writes no audit entry.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ontology.store.db import ProjectStore, Snapshot, Store

#: ``served_revision`` while approval is on and nothing is published yet: no revision has the
#: number 0, so a consumer that reads it finds nothing, like an empty project.
NOTHING_SERVED = 0

Audit = Callable[..., None]


@dataclass(frozen=True)
class Actor:
    """Who publishes: the display name (email, ``cli``) and the user id (None: the CLI
    without ``--as``, accounts off)."""

    name: str
    user_id: str | None = None


@dataclass(frozen=True)
class Refusal:
    """A stable *code* (``approval_off``, ``no_candidate``, ``own_candidate``,
    ``base_changed``, ``conflict``, ...) and an English *message*."""

    code: str
    message: str


class PublishRefused(Exception):
    """Raised by :func:`publish`, :func:`restore`, :func:`enable`, :func:`disable`."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.message)
        self.refusal = refusal
        self.code = refusal.code


@dataclass(frozen=True)
class PublishState:
    """The project's publication state (read fresh from the store)."""

    approval: bool
    published: int | None  # the published revision (None: off, or nothing published yet)
    latest: int | None
    candidate: int | None  # the newest revision above ``published`` (approval on only)
    creator: str | None  # who started the candidate's run (name)
    creator_user_id: str | None
    base: int | None  # the published revision when the candidate was made


def state(view: ProjectStore) -> PublishState:
    approval, published = view.get_publish_state()
    latest = view.latest_revision()
    if not approval:
        return PublishState(False, None, latest, None, None, None, None)
    candidate = latest if latest is not None and latest > (published or 0) else None
    snap: Snapshot | None = (
        view.get_snapshot(candidate, with_model=False) if candidate is not None else None
    )
    return PublishState(
        True,
        published,
        latest,
        candidate,
        snap.created_by if snap else None,
        snap.created_by_user_id if snap else None,
        snap.base_revision if snap else None,
    )


def served_revision(view: ProjectStore) -> int | None:
    """The revision consumers read: None while approval is off (= the latest), else the
    published revision (:data:`NOTHING_SERVED` when none is published)."""
    approval, published = view.get_publish_state()
    if not approval:
        return None
    return NOTHING_SERVED if published is None else published


def _own(snap: PublishState, actor: Actor) -> bool:
    if snap.creator_user_id:
        return actor.user_id is not None and actor.user_id == snap.creator_user_id
    return bool(snap.creator) and snap.creator == actor.name


def check_publish(view: ProjectStore, actor: Actor) -> Refusal | None:
    """Why *actor* may not publish the newest candidate now (None: may)."""
    st = state(view)
    if not st.approval:
        return Refusal("approval_off", "publish approval is off for this project")
    if st.candidate is None:
        return Refusal("no_candidate", "there is no newer revision to publish")
    if _own(st, actor):
        return Refusal(
            "own_candidate",
            "you started the run that made this revision: another owner must publish it",
        )
    if st.base is not None and st.base > (st.published or 0):
        return Refusal(
            "base_changed",
            "this revision was made before a restore: run a new build or apply to make a "
            "new candidate",
        )
    return None


def publish(
    view: ProjectStore,
    actor: Actor,
    *,
    expected_published: int | None,
    audit: Audit | None = None,
) -> int:
    """Publish the newest candidate: *expected_published* is the published revision the
    caller saw (None: nothing published). Returns the new published revision; raises
    :class:`PublishRefused` (``conflict`` when the pointer moved since the caller looked)."""
    refusal = check_publish(view, actor)
    if refusal is not None:
        raise PublishRefused(refusal)
    st = state(view)
    assert st.candidate is not None
    if not view.set_published_revision(st.candidate, expected=expected_published, by=actor.name):
        raise PublishRefused(
            Refusal("conflict", "the published revision changed meanwhile: reload and retry")
        )
    if audit is not None:
        audit(
            "revision.publish",
            target=str(st.candidate),
            detail={"from": expected_published, "to": st.candidate, "creator": st.creator},
        )
    return st.candidate


def restore(view: ProjectStore, revision: int, actor: Actor, *, audit: Audit | None = None) -> int:
    """Make *revision* (one that was published before) the published one again. Immediate:
    the own-candidate rule does not apply. Raises :class:`PublishRefused`."""
    st = state(view)
    if not st.approval:
        raise PublishRefused(Refusal("approval_off", "publish approval is off for this project"))
    snap = view.get_snapshot(revision, with_model=False)
    if snap is None or not snap.published_at:
        raise PublishRefused(
            Refusal("not_restorable", "only a revision that was published can be restored")
        )
    if st.published == revision:
        raise PublishRefused(Refusal("already_published", "this revision is already published"))
    if not view.set_published_revision(revision, expected=st.published, by=actor.name):
        raise PublishRefused(
            Refusal("conflict", "the published revision changed meanwhile: reload and retry")
        )
    if audit is not None:
        audit(
            "revision.restore",
            target=str(revision),
            detail={"from": st.published, "to": revision},
        )
    return revision


def can_enable(store: Store, project: Any, settings: Any) -> Refusal | None:
    """Why publish approval cannot be switched on (None: it can): accounts must be on and
    at least two distinct active people must own the project (members with the role owner,
    plus administrators, who are owners of every project). *project* has an ``id``."""
    from ontology.store.accounts import Accounts

    if not settings.accounts_enabled:
        return Refusal("accounts_off", "publish approval needs accounts (ONTOLOGY_AUTH=accounts)")
    accounts = Accounts(store)
    owners = {u.id for u in accounts.list_users() if u.is_admin and u.active}
    for member in accounts.list_members(project.id):
        user = accounts.get(member["id"])
        if member["role"] == "owner" and user is not None and user.active:
            owners.add(user.id)
    if len(owners) < 2:
        return Refusal(
            "needs_two_owners",
            "publish approval needs at least two people who own the project",
        )
    return None


def enable(
    view: ProjectStore, actor: Actor, settings: Any, *, audit: Audit | None = None
) -> int | None:
    """Switch approval on: the latest revision becomes the published one (None: the project
    has no revision yet), and every revision so far counts as published history."""
    if view.get_publish_state()[0]:
        raise PublishRefused(Refusal("already_on", "publish approval is already on"))
    refusal = can_enable(view.store, view, settings)
    if refusal is not None:
        raise PublishRefused(refusal)
    published = view.set_publish_approval(True, by=actor.name)
    if audit is not None:
        audit(
            "project.publish_approval",
            target="on",
            detail={"enabled": True, "published_revision": published},
        )
    return published


def disable(view: ProjectStore, actor: Actor, *, audit: Audit | None = None) -> None:
    """Switch approval off: consumers read the latest revision again."""
    if not view.get_publish_state()[0]:
        raise PublishRefused(Refusal("approval_off", "publish approval is already off"))
    view.set_publish_approval(False, by=actor.name)
    if audit is not None:
        audit(
            "project.publish_approval",
            target="off",
            detail={"enabled": False, "published_revision": None},
        )
