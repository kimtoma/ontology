# SPDX-License-Identifier: MIT
"""The audit action registry covers every action the code writes, and the UI labels it."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from ontology.audit_actions import AUDIT_ACTIONS

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "ontology"
#: Calls that write an audit entry (the action is the first string among the leading args).
CALLEES = {"audit", "record", "_record", "_cli_record", "_audit_to"}
NAME = re.compile(r"^[a-z_]+(\.[a-z_]+)*$")


def _callee(func: ast.expr) -> str | None:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Call):  # _audit_to(store)("source.add", ...)
        return _callee(func.func)
    return None


def _literals(node: ast.expr) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):  # "user.enable" if active else "user.disable"
        return _literals(node.body) + _literals(node.orelse)
    return []


def used_actions() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in sorted(PKG.rglob("*.py")):
        # the engine's own `record(...)` (alignment) is not the audit log
        if {"static", "vendor", "engine"} & set(path.parts):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or _callee(node.func) not in CALLEES:
                continue
            for arg in node.args[:3]:
                for lit in _literals(arg):
                    if NAME.match(lit):
                        found.setdefault(lit, set()).add(f"{path.relative_to(ROOT)}:{node.lineno}")
    return found


def test_every_audited_action_is_registered():
    used = used_actions()
    assert used, "the scan found no audit call sites"
    missing = {a: sorted(w) for a, w in used.items() if a not in AUDIT_ACTIONS}
    assert not missing, f"add these actions to ontology/audit_actions.py: {missing}"


def test_registry_has_no_dead_actions():
    dead = sorted(set(AUDIT_ACTIONS) - set(used_actions()))
    assert not dead, f"registered but never written: {dead}"


def test_scan_sees_eval_and_samples_sites():
    used = used_actions()
    for action in ("eval.run.start", "eval.run.cancel", "eval.item.add", "samples.try"):
        assert action in used, action


def test_ui_labels_every_action_in_both_languages():
    for lang in ("en", "ko"):
        text = (ROOT / "ui" / "src" / "i18n" / f"{lang}.accounts.ts").read_text(encoding="utf-8")
        keys = set(re.findall(r'"audit\.action\.([a-z_.]+)":', text))
        assert keys == set(AUDIT_ACTIONS), (lang, sorted(keys ^ set(AUDIT_ACTIONS)))
