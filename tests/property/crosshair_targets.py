# SPDX-License-Identifier: MIT
"""CrossHair targets (``asserts`` analysis): leading ``assert`` lines are preconditions,
the last ``assert`` is the postcondition CrossHair tries to falsify symbolically.

Run (bounded; see docs/INVARIANTS.md):

    uv run crosshair check --analysis_kind=asserts --per_condition_timeout=20 \
        --per_path_timeout=2 tests/property/crosshair_targets.py

``tests/property/test_crosshair.py`` runs the same command when ``ONTOLOGY_CROSSHAIR=1``.
"""

import re

from ontology.config import validate_pg_database_name
from ontology.logic import expr as ex

_ORACLE = re.compile(r"ontology(_src_[a-z0-9_]+)?")


def db_name_rule(name: str) -> None:
    """Invariant 1: validate_pg_database_name accepts exactly the oracle's names."""
    assert len(name) <= 70
    try:
        accepted = validate_pg_database_name(name) == name
    except ValueError:
        accepted = False
    assert accepted == (_ORACLE.fullmatch(name) is not None and len(name.encode()) <= 63)


def arith_total(op: int, a: int, b: int, a_null: bool, b_null: bool) -> None:
    """Invariant 10: _arith on numbers/null returns null, a number, or raises EvalError."""
    assert 0 <= op < 5
    assert -(10**6) <= a <= 10**6 and -(10**6) <= b <= 10**6
    sym = "+-*/%"[op]
    x = None if a_null else a
    y = None if b_null else b
    try:
        out = ex._arith(sym, x, y)
        ok = (out is None) == (a_null or b_null) and (out is None or ex._is_num(out))
    except ex.EvalError:
        ok = not (a_null or b_null) and b == 0 and sym in "/%"
    assert ok


def compare_three_valued(op: int, a: int, b: int, a_null: bool, b_null: bool) -> None:
    """Invariant 10: ``==``/``!=`` are two-valued (null == null), ordering with null is null."""
    assert 0 <= op < 6
    sym = ("==", "!=", "<", "<=", ">", ">=")[op]
    x = None if a_null else a
    y = None if b_null else b
    out = ex._compare(sym, x, y)
    if sym in ("==", "!="):
        same = (x is None and y is None) or (x is not None and y is not None and x == y)
        ok = out is (same if sym == "==" else not same)
    else:
        ok = (out is None) == (a_null or b_null)
    assert ok


def bool_accepts_only_bool_or_null(v: int, kind: int) -> None:
    """Invariant 10: _bool passes bool/None through and refuses anything else."""
    assert 0 <= kind < 3
    value = (None, v != 0, v)[kind]
    try:
        ok = ex._bool(value) is value and kind < 2
    except ex.EvalError:
        ok = kind == 2
    assert ok
