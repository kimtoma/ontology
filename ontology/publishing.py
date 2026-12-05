# SPDX-License-Identifier: MIT
"""Publish approval: the one place for its rules.

A project with ``publish_approval`` off serves its latest revision, as always. With it on,
consumers (the UI, agents, exports) read ``published_revision``. A *candidate* is a revision
above it that was never published; the publishable one is the project's newest revision, when
it is a candidate (a newest revision that was published before and then left by a restore is
offered for restore, not for publishing). Only it can be published, by an owner who did not
start the run that made it. Publishing and restoring only move the pointer: revisions stay
exactly ``1..n`` (docs/INVARIANTS.md #2).

Callers pass an ``audit(action, target, detail)`` callable (``ctx.audit`` on the web, the
CLI's ``_audit_to``); None writes no audit entry.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ontology.store.db import ApprovalUnchanged, ProjectStore, Store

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
class Creator:
    """Who started the run that made *revision* (a revision without a recorded creator has
    no ``Creator``)."""

    revision: int
    name: str | None
    user_id: str | None


@dataclass(frozen=True)
class PublishState:
    """The project's publication state (read fresh from the store)."""

    approval: bool
    published: int | None  # the published revision (None: off, or nothing published yet)
    latest: int | None
    candidate: (
        int | None
    )  # the project's newest revision, when above ``published`` and never published
    creator: str | None  # who started the newest candidate's run (name)
    creator_user_id: str | None
    base: int | None  # the published revision when the newest candidate was made
    #: the creators of every never-published revision in (published, candidate], oldest
    #: first: publishing the newest candidate publishes all of them for the first time (a
    #: revision that was published once, then left by a restore, was already approved)
    creators: tuple[Creator, ...] = ()


def state(view: ProjectStore) -> PublishState:
    approval, published = view.get_publish_state()
    latest = view.latest_revision()
    if not approval:
        return PublishState(False, None, latest, None, None, None, None)
    floor = published or 0
    if latest is None or latest <= floor:
        return PublishState(True, published, latest, None, None, None, None)
    unpublished = sorted(
        (s for s in view.list_snapshots(limit=latest - floor) if s.revision > floor),
        key=lambda s: s.revision,
    )
    newest = unpublished[-1]
    creators = tuple(
        Creator(s.revision, s.created_by, s.created_by_user_id)
        for s in unpublished
        if (s.created_by or s.created_by_user_id) and not s.published_at
    )
    if newest.published_at:  # published before, then left by a restore: nothing to approve
        return PublishState(True, published, latest, None, None, None, None, creators)
    return PublishState(
        True,
        published,
        latest,
        newest.revision,
        newest.created_by,
        newest.created_by_user_id,
        newest.base_revision,
        creators,
    )


def served_revision(
    view: ProjectStore, pointer: tuple[bool, int | None] | None = None
) -> int | None:
    """The revision consumers read: None while approval is off (= the latest), else the
    published revision (:data:`NOTHING_SERVED` when none is published). *pointer* is a
    ``get_publish_state()`` the caller already read (one read per request)."""
    approval, published = pointer or view.get_publish_state()
    if not approval:
        return None
    return NOTHING_SERVED if published is None else published


def served_head(view: ProjectStore, pointer: tuple[bool, int | None] | None = None) -> Any:
    """The snapshot (without model) consumers read by default: the latest while approval is
    off, the published one while on. None when there is none (an empty project, or approval
    on with nothing published, or a published pointer that names no snapshot: fail closed,
    never a candidate)."""
    served = served_revision(view, pointer)
    if served is None:
        return view.latest_snapshot(with_model=False)
    if served == NOTHING_SERVED:
        return None
    return view.get_snapshot(served, with_model=False)


def is_served(
    view: ProjectStore, revision: int, pointer: tuple[bool, int | None] | None = None
) -> bool:
    """A consumer may be told about *revision*: with approval off always (nothing is
    hidden and nothing is queried: whether the revision exists is the caller's business,
    as before), else only a revision that exists and was published once (``published_at``
    set). *pointer*: a ``get_publish_state()`` the caller already read."""
    if not (pointer or view.get_publish_state())[0]:
        return True
    snap = view.get_snapshot(revision, with_model=False)
    return snap is not None and bool(snap.published_at)


def served_revisions(view: ProjectStore) -> set[int] | None:
    """The revisions a consumer may be told about (None: every one, approval off)."""
    if not view.get_publish_state()[0]:
        return None
    latest = view.latest_revision() or 0
    return {s.revision for s in view.list_snapshots(limit=max(latest, 1)) if s.published_at}


def _made(creator: Creator, actor: Actor) -> bool:
    if creator.user_id:
        return actor.user_id is not None and actor.user_id == creator.user_id
    return bool(creator.name) and creator.name == actor.name


def _own(st: PublishState, actor: Actor) -> bool:
    """*actor* started the run of any never-published revision that publishing would publish."""
    return any(_made(c, actor) for c in st.creators)


def _own_refusal(st: PublishState) -> Refusal:
    made = ", ".join(f"r{c.revision} by {c.name or 'an unknown person'}" for c in st.creators)
    return Refusal(
        "own_candidate",
        "you started the run that made a revision waiting to be published: it can be "
        "published by another owner who made none of these revisions "
        f"({made}), or by the machine administrator from the terminal "
        "(`onto ontology publish`)",
    )


def check_disable(
    view: ProjectStore, actor: Actor, st: PublishState | None = None
) -> Refusal | None:
    """Why *actor* may not switch approval off now (None: may). Switching off serves the
    latest revision at once, so a person who started the run of a never-published revision
    could launder it past the own-candidate rule: refused. The machine administrator (no
    user id: the CLI without ``--as``) may always switch off."""
    st = st or state(view)
    if not st.approval:
        return Refusal("approval_off", "publish approval is already off")
    if actor.user_id is not None and _own(st, actor):
        refusal = _own_refusal(st)
        return Refusal(
            refusal.code,
            "you started the run that made a revision waiting to be published: switching "
            "approval off would serve it without another owner's approval; another owner "
            "must switch it off or publish it",
        )
    return None


def check_publish(
    view: ProjectStore, actor: Actor, st: PublishState | None = None
) -> Refusal | None:
    """Why *actor* may not publish the newest candidate now (None: may). *st* is a state
    the caller already read."""
    st = st or state(view)
    if not st.approval:
        return Refusal("approval_off", "publish approval is off for this project")
    if st.candidate is None:
        return Refusal("no_candidate", "there is no newer revision to publish")
    if _own(st, actor):
        return _own_refusal(st)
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
    expected_candidate: int,
    audit: Audit | None = None,
) -> int:
    """Publish the newest candidate. The caller names what it reviewed: the published
    revision it saw (*expected_published*, None: nothing published) and the candidate
    (*expected_candidate*); one state read decides everything, and the store re-checks
    inside its write lock that the pointer is unchanged and the candidate is still the
    project's latest revision. Returns the new published revision; raises
    :class:`PublishRefused` (``conflict`` when anything moved since the caller looked)."""
    st = state(view)
    if not st.approval:
        raise PublishRefused(Refusal("approval_off", "publish approval is off for this project"))
    if st.candidate is None:
        raise PublishRefused(Refusal("no_candidate", "there is no newer revision to publish"))
    conflict = Refusal("conflict", "the project changed meanwhile: reload and retry")
    if st.candidate != expected_candidate or st.published != expected_published:
        raise PublishRefused(conflict)
    refusal = check_publish(view, actor, st)
    if refusal is not None:
        raise PublishRefused(refusal)
    if not view.set_published_revision(
        st.candidate, expected=expected_published, by=actor.name, require_latest=True
    ):
        raise PublishRefused(conflict)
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
    if not settings.accounts_enabled:
        return Refusal("accounts_off", "publish approval needs accounts (ONTOLOGY_AUTH=accounts)")
    if len(owners(store, project)) < 2:
        return Refusal(
            "needs_two_owners",
            "publish approval needs at least two people who own the project",
        )
    return None


def owner_actors(store: Store, project: Any) -> list[Actor]:
    """The active people who own *project* as actors (display name = email): members with
    the role owner, plus administrators (owners of every project)."""
    from ontology.store.accounts import Accounts

    accounts = Accounts(store)
    found = {u.id: u for u in accounts.list_users() if u.is_admin and u.active}
    for member in accounts.list_members(project.id):
        user = accounts.get(member["id"])
        if member["role"] == "owner" and user is not None and user.active:
            found[user.id] = user
    return [Actor(u.email, u.id) for u in found.values()]


def owners(store: Store, project: Any) -> set[str]:
    """The ids of the active people who own *project*."""
    return {a.user_id for a in owner_actors(store, project) if a.user_id}


def has_eligible_publisher(view: ProjectStore, st: PublishState | None = None) -> bool:
    """Some active owner of the project may publish the current candidate."""
    st = st or state(view)
    return any(check_publish(view, a, st) is None for a in owner_actors(view.store, view))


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
    try:
        published = view.set_publish_approval(True, by=actor.name)
    except ApprovalUnchanged:
        raise PublishRefused(Refusal("already_on", "publish approval is already on")) from None
    if audit is not None:
        audit(
            "project.publish_approval",
            target="on",
            detail={"enabled": True, "published_revision": published},
        )
    return published


def disable(view: ProjectStore, actor: Actor, *, audit: Audit | None = None) -> None:
    """Switch approval off: consumers read the latest revision again."""
    refusal = check_disable(view, actor)
    if refusal is not None:
        raise PublishRefused(refusal)
    try:
        view.set_publish_approval(False, by=actor.name)
    except ApprovalUnchanged:
        raise PublishRefused(Refusal("approval_off", "publish approval is already off")) from None
    if audit is not None:
        audit(
            "project.publish_approval",
            target="off",
            detail={"enabled": False, "published_revision": None},
        )
