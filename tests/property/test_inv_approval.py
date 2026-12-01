# SPDX-License-Identifier: MIT
"""Invariant 12 -- an approval applies exactly what was submitted, or nothing.

A run that waits for approval (``ontology/logic/actions.py`` ``submit`` ->
``pending_approval``) is approved only while the action is the version it was submitted
with and the functions it uses are the versions pinned at submit. Hypothesis draws a
sequence of changes made between submit and approve:

* changes that must fail the approval (``FAILING``): a new active version of the action,
  a new draft of it, retiring it, an edited function the action uses (re-activated by an
  owner, or left so the action falls back to draft), the activation pins tampered with,
  a function edited and restored (a new version even with the old text);
* changes that must not (``HARMLESS``): nothing, an edit to a function the action does
  not use, another invoice's data.

Failing: the run ends ``failed`` (``result.failure`` one of the expected codes), no edit
is written, the object's operational values are unchanged, the audit has
``action.fail`` and no ``action.apply``. Harmless only: ``applied`` with the submitted
parameters' effects, audited ``action.approve`` + ``action.apply``.

Runs on a temp SQLite store per example with the sources faked
(``tests/logic_fixtures.py``: ``FakeBackend``); nothing reaches Postgres.
"""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import settings as hsettings
from hypothesis import strategies as st

from ontology.config import Settings
from ontology.logic import actions, functions, registry
from ontology.logic.actions import Caller
from ontology.objects import service
from ontology.objects.reader import ObjectError
from ontology.store.db import Store
from tests import logic_fixtures as fx
from tests.logic_fixtures import INV
from tests.test_actions import ACTION, sample_specs
from tests.test_logic import TODAY

EDITOR = Caller("ed@x", role="editor", four_eyes=True)
OWNER = Caller("owner@x", role="owner", four_eyes=True)
KEY = "INV-2"  # overdue and unpaid: the approval rule holds, the precondition too

#: change -> the failure codes it may cause (several changes: the first that bites)
FAILING: dict[str, set[str]] = {
    "action_new_version_active": {"action_changed"},
    "action_new_version_draft": {"action_not_active"},
    "action_retired": {"unknown_action"},  # a retired action is not listed any more
    "used_function_edited_and_reactivated": {"function_changed"},
    "used_function_edited_only": {"action_not_active"},
    "pins_tampered": {"function_changed"},
    "used_function_roundtrip_reactivated": {"function_changed"},
}
HARMLESS = ("nothing", "unused_function_edited", "other_invoice_data")
CHANGES = (*FAILING, *HARMLESS)


def _action_doc() -> dict:
    """The sample action, approval by an owner whenever the invoice is overdue (so the
    approval rule itself uses a function: 연체여부 -> 연체일수)."""
    a = sample_specs("actions.yaml")[0]
    return {**a, "approval": {"role": "owner", "when": "연체여부()"}}


def _function(name: str) -> dict:
    return next(d for d in sample_specs("functions.yaml") if d["name"] == name)


def _activate_all(view) -> None:
    for doc in sample_specs("functions.yaml"):
        registry.save(view, doc)
        registry.set_status(view, "function", doc["name"], "active")
    registry.save(view, _action_doc())
    registry.set_status(view, "action", ACTION, "active", actor="owner@x")


def _apply_change(change: str, view, backend, n: int) -> None:
    if change == "nothing":
        return
    if change == "action_new_version_active":
        registry.save(view, {**_action_doc(), "label": f"독촉 v{n}"})
        registry.set_status(view, "action", ACTION, "active", actor="owner@x")
    elif change == "action_new_version_draft":
        registry.save(view, {**_action_doc(), "label": f"독촉 draft {n}"})
    elif change == "action_retired":
        registry.set_status(view, "action", ACTION, "retired", actor="owner@x")
    elif change in ("used_function_edited_and_reactivated", "used_function_edited_only"):
        registry.save(view, {**_function("연체여부"), "expr": f"연체일수() > {n % 3}"})
        registry.set_status(view, "function", "연체여부", "active", actor="ed@x")
        if change == "used_function_edited_and_reactivated":
            _reactivate(view)
    elif change == "used_function_roundtrip_reactivated":
        registry.save(view, {**_function("미수금"), "expr": "청구금액"})
        registry.set_status(view, "function", "미수금", "active", actor="ed@x")
        registry.save(view, _function("미수금"))  # the old text again: still a new version
        registry.set_status(view, "function", "미수금", "active", actor="ed@x")
        _reactivate(view)
    elif change == "pins_tampered":
        d = view.logic_defs().get("action", ACTION)
        pins = dict(d.function_pins or {})
        pins["연체여부"] = pins.get("연체여부", 1) + 7
        view.logic_defs().set_pins("action", ACTION, pins)
    elif change == "unused_function_edited":
        registry.save(view, {**_function("남은일수"), "expr": f"종료일 - today() + {n}"})
        registry.set_status(view, "function", "남은일수", "active", actor="ed@x")
    elif change == "other_invoice_data":
        for row in backend.tables["public.invoices"]["rows"]:
            if row["청구ID"] == "INV-3":
                row["청구금액"] = (row.get("청구금액") or 0) + 1000 * (n + 1)
    else:  # pragma: no cover
        raise AssertionError(change)


def _reactivate(view) -> None:
    """The owner activates the action again (if it fell back to draft): new pins."""
    if view.logic_defs().get("action", ACTION).status != "active":
        registry.set_status(view, "action", ACTION, "active", actor="owner@x")


def _audit(view, run_id: str) -> list[str]:
    with sqlite3.connect(view.store.path) as conn:
        return [
            r[0]
            for r in conn.execute(
                "SELECT action FROM audit_log WHERE target = ? ORDER BY id", (run_id,)
            )
        ]


def _ops(settings, view) -> dict:
    return {
        k: v
        for k, v in service.get_object(settings, view, INV, KEY)["values"].items()
        if k in ("독촉단계", "독촉메모")
    }


_TEMPLATE: list[tempfile.TemporaryDirectory] = []


def _fresh_store(path: Path) -> Store:
    """A copy of one seeded store (quickstart types bound, sample functions and the action
    active), built once per session: seeding takes most of an example's time. Needs the
    fake backend installed."""
    if not _TEMPLATE:
        _TEMPLATE.append(tempfile.TemporaryDirectory())
        view = fx.seed(Store(Path(_TEMPLATE[0].name) / "ontology.db"))
        _activate_all(view)
    src = sqlite3.connect(Path(_TEMPLATE[0].name) / "ontology.db")
    dst = sqlite3.connect(path)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    return Store(path)


def check(changes: list[str], stage: int) -> None:
    """Submit (pending approval), make *changes*, approve: the invariant."""
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as mp:
        mp.setattr(functions, "today", lambda: TODAY)
        backend = fx.install_backend(mp)
        settings = Settings.from_env()
        view = _fresh_store(Path(tmp) / "ontology.db").project()

        run, created = actions.submit(settings, view, ACTION, KEY, {"단계": stage}, EDITOR)
        assert created and run.status == "pending_approval", run
        submitted_version = run.action_version
        assert run.preview["functions"] == view.logic_defs().get("action", ACTION).function_pins
        before = _ops(settings, view)

        for n, change in enumerate(changes):
            _apply_change(change, view, backend, n)

        failing = [c for c in changes if c in FAILING]
        done = actions.approve(settings, view, run.id, OWNER)
        edits = view.object_edits().by_run(run.id)
        audit = _audit(view, run.id)
        if failing:
            assert done.status == "failed", (changes, done)
            # one change: its own code; several: whichever bites first (a reactivation
            # after a new draft reads as action_changed, a retirement as unknown_action...)
            pool = failing if len(changes) == 1 else list(FAILING)
            expected = set().union(*(FAILING[c] for c in pool))
            assert done.result.get("failure") in expected, (changes, done.result, done.error)
            assert edits == [], "a failed approval wrote edits"
            assert _ops(settings, view) == before
            assert audit == ["action.submit", "action.fail"], audit
        else:
            assert done.status == "applied", (changes, done.status, done.error)
            assert done.action_version == submitted_version
            assert _ops(settings, view) == {"독촉단계": stage, "독촉메모": ""}
            assert {e.edited_by for e in edits} == {"ed@x"}
            assert audit == ["action.submit", "action.approve", "action.apply"], audit
        # whatever happened, the run is decided once: a second approval is refused
        with pytest.raises(ObjectError) as exc:
            actions.approve(settings, view, run.id, OWNER)
        assert exc.value.code == "not_pending"
        actions.wait_notifications()


@pytest.mark.parametrize("change", CHANGES)
def test_each_change_alone(change):
    """Every change kind at least once, whatever Hypothesis draws below."""
    check([change], 4)


@given(
    changes=st.lists(st.sampled_from(CHANGES), min_size=2, max_size=4),
    stage=st.sampled_from([1, 2, 3, 4]),
)
@hsettings(max_examples=max(10, hsettings.default.max_examples // 4))
def test_approval_applies_only_what_was_submitted(changes, stage):
    check(changes, stage)


def _pay(backend, delta: int) -> None:
    for row in backend.tables["public.invoices"]["rows"]:
        if row["청구ID"] == KEY:
            row["수납금액"] = (row.get("수납금액") or 0) + delta


def test_approval_refuses_when_notification_changed(isolated_env, monkeypatch):
    """The preview is sealed: approving plans again, and when the notification body (here
    미수금(), computed from object data) differs from what the approver was shown, the run
    fails with ``payload_changed``: nothing written, nothing sent."""
    monkeypatch.setattr(functions, "today", lambda: TODAY)
    backend = fx.install_backend(monkeypatch)
    settings = Settings.from_env()
    view = fx.seed(Store.for_home(settings.home))
    _activate_all(view)
    run, _ = actions.submit(settings, view, ACTION, KEY, {"단계": 4}, EDITOR)
    assert run.preview["payload_sha256"]
    before = _ops(settings, view)
    _pay(backend, 1000)
    done = actions.approve(settings, view, run.id, OWNER)
    assert done.status == "failed" and done.result == {"failure": "payload_changed"}
    assert "data changed" in done.error
    assert view.object_edits().by_run(run.id) == []
    assert _ops(settings, view) == before
    assert _audit(view, run.id) == ["action.submit", "action.fail"]
    actions.wait_notifications()


class _Mailer:
    enabled = True

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, to: str, subject: str, body: str) -> bool:
        self.sent.append((to, subject, body))
        return True


@given(delta=st.sampled_from([0, 0, 1, 1000, -500]))
@hsettings(max_examples=max(10, hsettings.default.max_examples // 4), deadline=None)
def test_applied_equals_shown_iff_fingerprints_match(delta):
    """Whatever happens to the invoice between submit and approve: the run applies exactly
    the effects and notifications it showed iff the fresh fingerprint equals the sealed
    one; otherwise it fails with ``payload_changed`` and changes nothing."""
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as mp:
        mp.setattr(functions, "today", lambda: TODAY)
        backend = fx.install_backend(mp)
        settings = Settings.from_env()
        view = _fresh_store(Path(tmp) / "ontology.db").project()
        run, _ = actions.submit(settings, view, ACTION, KEY, {"단계": 4}, EDITOR)
        shown = run.preview
        _pay(backend, delta)
        fresh = actions.preview(settings, view, ACTION, KEY, {"단계": 4}, OWNER)
        mailer = _Mailer()
        done = actions.approve(settings, view, run.id, OWNER, mailer=mailer)
        actions.wait_notifications()
        if fresh["payload_sha256"] == shown["payload_sha256"]:
            assert done.status == "applied", done.error
            applied = {e.property: e.new_value for e in view.object_edits().by_run(run.id)}
            assert applied == {
                e["property"]: e["new_value"] for e in shown["effects"] if not e.get("error")
            }
            assert [m[2] for m in mailer.sent] == [n["body"] for n in shown["notify"]][
                : len(mailer.sent)
            ]
        else:
            assert done.status == "failed" and done.result["failure"] == "payload_changed"
            assert view.object_edits().by_run(run.id) == [] and mailer.sent == []
        assert (fresh["payload_sha256"] == shown["payload_sha256"]) == (delta == 0)
