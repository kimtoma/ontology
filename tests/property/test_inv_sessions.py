# SPDX-License-Identifier: MIT
"""Invariant 6 -- a session id signs in only while it is live.

A state machine over a temp SQLite store (``ontology/store/accounts.py``): create users,
log in (``create_session``), log out (``revoke_session``), end all of a user's sessions
(``revoke_all_for_user``, as a password change does), let time pass (the module clock
``accounts._now`` is replaced by a fake one), disable / enable users, purge expired rows.

Invariant, checked after every step for every id ever handed out and for ids never
handed out: ``lookup_session(x)`` returns the session's user iff *x* is the raw id of a
session that was created, not revoked, not expired (``expires_at`` > now) and whose user
is not disabled and was not disabled since the login (disabling ends the sessions; enabling
does not bring them back). Never for the stored hash of a live id, a prefix or
case-changed id, an unknown, empty or oversized id.
"""

from __future__ import annotations

import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from hypothesis import settings as hsettings
from hypothesis import strategies as st
from hypothesis.stateful import (
    Bundle,
    RuleBasedStateMachine,
    consumes,
    invariant,
    multiple,
    rule,
    run_state_machine_as_test,
)

from ontology.store import accounts as acc
from ontology.store.accounts import Accounts, token_hash
from ontology.store.db import Store

START = datetime(2030, 1, 1, tzinfo=timezone.utc)  # the fake clock's start (any instant)


@dataclass
class Sess:
    raw: str
    user_id: str
    expires_at: str  # as stored (``_iso``: UTC, milliseconds)
    revoked: bool = False


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


class SessionMachine(RuleBasedStateMachine):
    users = Bundle("users")
    sessions = Bundle("sessions")

    def __init__(self) -> None:
        super().__init__()
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self._tmp.name) / "ontology.db")
        self.accounts = Accounts(self.store)
        self.clock = Clock()
        # both of the module's time sources follow the fake clock (``_now`` for sessions,
        # ``now_iso`` for purge_expired / disable); restored in teardown
        self._saved = (acc._now, acc.now_iso)
        acc._now = self.clock
        acc.now_iso = lambda: acc._iso(self.clock.now)
        self.disabled: set[str] = set()
        self.all: list[Sess] = []
        self.n = 0

    def teardown(self) -> None:
        acc._now, acc.now_iso = self._saved
        self._tmp.cleanup()

    # --- the model --------------------------------------------------------------------

    def live(self, s: Sess) -> bool:
        return (
            not s.revoked
            and s.user_id not in self.disabled
            and acc._iso(self.clock.now) < s.expires_at
        )

    # --- rules ------------------------------------------------------------------------

    @rule(target=users)
    def create_user(self) -> str:
        self.n += 1
        return self.accounts.create_user(f"u{self.n}@example.com").id

    @rule(target=sessions, user=users, hours=st.floats(min_value=0.0005, max_value=48))
    def login(self, user: str, hours: float) -> Sess:
        if user in self.disabled:
            # the store refuses a disabled user a session row (defence in depth: the
            # sign-in routes check first)
            with pytest.raises(acc.AccountError) as err:
                self.accounts.create_session(user, hours=hours)
            assert err.value.code == "user_disabled"
            return multiple()
        raw, record = self.accounts.create_session(user, hours=hours)
        assert record.user_id == user
        s = Sess(raw, user, record.expires_at)
        self.all.append(s)
        return s

    @rule(s=consumes(sessions))
    def logout(self, s: Sess) -> None:
        was = self.accounts.revoke_session(s.raw)
        # the row exists unless it was revoked, purged/deleted as expired, or its user
        # was disabled -- revoke_session reports whether a row went away
        if was:
            assert not s.revoked
        s.revoked = True
        assert self.accounts.revoke_session(s.raw) is False  # idempotent

    @rule(user=users, keep=st.one_of(st.none(), sessions))
    def revoke_all(self, user: str, keep: Sess | None) -> None:
        raw = keep.raw if keep is not None else None
        self.accounts.revoke_all_for_user(user, except_raw=raw)
        for s in self.all:
            if s.user_id == user and (keep is None or s.raw != keep.raw):
                s.revoked = True

    @rule(
        seconds=st.one_of(
            st.integers(min_value=0, max_value=3600),
            st.integers(min_value=3600, max_value=72 * 3600),
        )
    )
    def advance(self, seconds: int) -> None:
        self.clock.now += timedelta(seconds=seconds)

    @rule(s=sessions, delta_ms=st.sampled_from([-1, 0, 1]))
    def advance_to_expiry(self, s: Sess, delta_ms: int) -> None:
        """The boundary: just before, at and just after ``expires_at`` (time only moves
        forward)."""
        at = datetime.fromisoformat(s.expires_at) + timedelta(milliseconds=delta_ms)
        if at > self.clock.now:
            self.clock.now = at

    @rule(user=users)
    def disable(self, user: str) -> None:
        self.accounts.disable(user)
        self.disabled.add(user)
        for s in self.all:  # disabling ends the user's sessions for good
            if s.user_id == user:
                s.revoked = True

    @rule(user=users)
    def enable(self, user: str) -> None:
        self.accounts.enable(user)
        self.disabled.discard(user)

    @rule()
    def purge(self) -> None:
        # removes expired rows (same clock as lookup): never a live session
        self.accounts.purge_expired()

    # --- the invariant ----------------------------------------------------------------

    @invariant()
    def lookup_matches_the_model(self) -> None:
        for s in self.all:
            found = self.accounts.lookup_session(s.raw)
            if self.live(s):
                assert found is not None, ("a live session was refused", s, self.clock.now)
                session, user = found
                assert user.id == s.user_id and session.user_id == s.user_id
                assert session.expires_at == s.expires_at
                assert user.disabled_at is None
            else:
                assert found is None, ("a dead session signed in", s, self.clock.now)
            # never the stored form, nor a near miss of the raw id
            for wrong in (token_hash(s.raw), s.raw[:-1], s.raw + "x", s.raw.swapcase()):
                if wrong != s.raw:
                    assert self.accounts.lookup_session(wrong) is None, wrong
        for wrong in ("", None, "x" * 201, "unknown-session-id", "%" * 43):
            assert self.accounts.lookup_session(wrong) is None

    @invariant()
    def only_hashes_are_stored(self) -> None:
        with sqlite3.connect(self.store.path) as conn:
            stored = {r[0] for r in conn.execute("SELECT id_hash FROM sessions")}
        raws = {s.raw for s in self.all}
        assert not stored & raws, "a raw session id is stored"
        assert stored <= {token_hash(r) for r in raws}


def test_session_lookup_state_machine():
    scale = max(1, hsettings.default.max_examples // 100)
    run_state_machine_as_test(
        SessionMachine,
        settings=hsettings(
            max_examples=60 * scale, stateful_step_count=20, deadline=None, database=None
        ),
    )


def test_expiry_boundary_is_exclusive(tmp_path, monkeypatch):
    """``expires_at`` itself is already expired (``expires_at <= now``), one ms before is
    live; the expired row is deleted on that lookup."""
    clock = Clock()
    monkeypatch.setattr(acc, "_now", clock)
    accounts = Accounts(Store(tmp_path / "ontology.db"))
    user = accounts.create_user("a@example.com")
    raw, record = accounts.create_session(user.id, hours=1)
    end = datetime.fromisoformat(record.expires_at)
    clock.now = end - timedelta(milliseconds=1)
    assert accounts.lookup_session(raw) is not None
    clock.now = end
    assert accounts.lookup_session(raw) is None
    clock.now = end - timedelta(milliseconds=1)  # even if the clock steps back
    assert accounts.lookup_session(raw) is None
