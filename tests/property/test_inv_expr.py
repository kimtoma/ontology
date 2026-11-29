# SPDX-License-Identifier: MIT
"""Invariant 10: the expression evaluator agrees with a tiny reference interpreter on
arithmetic, three-valued logic and null semantics, raises only EvalError while running,
stays within its step budget, and compile_expr raises only ExprError for any text (a
cached compile behaves exactly like a fresh one)."""

from __future__ import annotations

import datetime as dt
import math
import time
from typing import Any

from hypothesis import example, given
from hypothesis import strategies as st

from ontology.logic import expr as ex
from tests import logic_fixtures as fx
from tests.test_logic import SCHEMA, scope

TODAY = dt.date(2026, 11, 25)
NUM_PARAMS = ("p0", "p1", "p2")
BOOL_PARAMS = ("b0", "b1")
PARAM_TYPES = {**{p: "number" for p in NUM_PARAMS}, **{b: "bool" for b in BOOL_PARAMS}}


class Err(Exception):
    """The reference interpreter's evaluation error."""


# --- generation: (source text, reference AST) ------------------------------------------------

num_leaf = st.one_of(
    st.integers(0, 9).map(lambda n: (str(n), ("lit", n))),
    st.sampled_from(["0.5", "2.5", "1.25"]).map(lambda s: (s, ("lit", float(s)))),
    st.just(("null", ("null",))),
    st.sampled_from(NUM_PARAMS).map(lambda p: (f"param.{p}", ("param", p))),
)


def _num_ops(inner):
    return st.one_of(
        inner.map(lambda e: (f"-({e[0]})", ("neg", e[1]))),
        st.tuples(st.sampled_from("+-*/%"), inner, inner).map(
            lambda t: (f"({t[1][0]} {t[0]} {t[2][0]})", ("arith", t[0], t[1][1], t[2][1]))
        ),
    )


num_expr = st.recursive(num_leaf, _num_ops, max_leaves=8)

bool_leaf = st.one_of(
    st.sampled_from([("true", ("lit", True)), ("false", ("lit", False)), ("null", ("null",))]),
    st.sampled_from(BOOL_PARAMS).map(lambda p: (f"param.{p}", ("param", p))),
    st.tuples(st.sampled_from(["==", "!=", "<", "<=", ">", ">="]), num_expr, num_expr).map(
        lambda t: (f"({t[1][0]} {t[0]} {t[2][0]})", ("cmp", t[0], t[1][1], t[2][1]))
    ),
)


def _bool_ops(inner):
    return st.one_of(
        inner.map(lambda e: (f"not ({e[0]})", ("not", e[1]))),
        st.tuples(st.sampled_from(["and", "or"]), inner, inner).map(
            lambda t: (f"({t[1][0]} {t[0]} {t[2][0]})", (t[0], t[1][1], t[2][1]))
        ),
    )


bool_expr = st.recursive(bool_leaf, _bool_ops, max_leaves=8)
params = st.fixed_dictionaries(
    {
        **{p: st.one_of(st.none(), st.integers(-5, 5)) for p in NUM_PARAMS},
        **{b: st.sampled_from([True, False, None]) for b in BOOL_PARAMS},
    }
)


# --- the reference interpreter (the semantics expr.py's docstring states) -------------------


def ref(node: tuple, env: dict[str, Any]) -> Any:
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "null":
        return None
    if kind == "param":
        return env[node[1]]
    if kind == "neg":
        v = ref(node[1], env)
        return None if v is None else -v
    if kind == "arith":
        a, b = ref(node[2], env), ref(node[3], env)
        if a is None or b is None:
            return None
        op = node[1]
        if op in "/%" and b == 0:
            raise Err("division by zero")
        return (
            {"+": a + b, "-": a - b, "*": a * b}[op]
            if op in "+-*"
            else (a / b if op == "/" else a % b)
        )
    if kind == "cmp":
        op, a, b = node[1], ref(node[2], env), ref(node[3], env)
        if op in ("==", "!="):
            same = (a is None and b is None) or (a is not None and b is not None and a == b)
            return same if op == "==" else not same
        if a is None or b is None:
            return None
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    if kind == "not":
        v = ref(node[1], env)
        return None if v is None else not v
    if kind in ("and", "or"):  # Kleene logic, left to right, short-circuit
        stop = kind == "or"  # the value that decides: True for or, False for and
        a = ref(node[1], env)
        if a is stop:
            return stop
        b = ref(node[2], env)
        if b is stop:
            return stop
        return None if a is None or b is None else not stop
    raise AssertionError(node)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool) or a is None or b is None:
        return a is b
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def _run(text: str, env: dict[str, Any]) -> tuple[str, Any]:
    compiled = ex.compile_expr(text, scope(fx.INV, PARAM_TYPES))
    obj = ex.Obj(SCHEMA.types[fx.INV], dict(fx.INVOICES[1]))
    ctx = ex.EvalContext(today=TODAY)
    try:
        value = compiled.evaluate(obj, ctx, env)
    except ex.EvalError as exc:
        return "error", exc
    assert ctx.steps <= ex.STEP_BUDGET
    return "ok", value


def _check(case, env) -> None:
    text, node = case
    got_kind, got = _run(text, env)
    try:
        want = ref(node, env)
    except Err:
        assert got_kind == "error" and got.code == "division_by_zero", (text, got)
        return
    assert got_kind == "ok", (text, got)
    assert _same(got, want), (text, got, want)


@given(num_expr, params)
@example(("(1 / 0)", ("arith", "/", ("lit", 1), ("lit", 0))), dict.fromkeys(PARAM_TYPES))
@example(("(null / 0)", ("arith", "/", ("null",), ("lit", 0))), dict.fromkeys(PARAM_TYPES))
def test_arithmetic_matches_the_reference(case, env):
    _check(case, env)


@given(bool_expr, params)
@example(
    ("(false and (1 / 0 > 0))", ("and", ("lit", False), ("cmp", ">", ("arith", "/",
     ("lit", 1), ("lit", 0)), ("lit", 0)))),
    dict.fromkeys(PARAM_TYPES),
)  # fmt: skip
def test_three_valued_logic_matches_the_reference(case, env):
    _check(case, env)


def test_runaway_evaluation_stops_at_the_step_budget():
    deep = " + ".join(["param.p0"] * 150)
    compiled = ex.compile_expr(deep, scope(fx.INV, PARAM_TYPES))
    obj = ex.Obj(SCHEMA.types[fx.INV], {})
    ctx = ex.EvalContext(today=TODAY, step_budget=50)
    start = time.perf_counter()
    try:
        compiled.evaluate(obj, ctx, {"p0": 1})
        raise AssertionError("expected budget_exceeded")
    except ex.EvalError as exc:
        assert exc.code == "budget_exceeded"
    assert ctx.steps == 51 and time.perf_counter() - start < 1.0


# --- compile_expr: only ExprError; cached == uncached ---------------------------------------

_TOKENS = st.sampled_from(
    ["청구ID", "금액", "param.p0", "param.b0", "count(", "sum(", "exists(", "where", "today()",
     "date(", '"2026-01-31"', '"x"', "1", "2.5", "1e400", "-", "+", "*", "/", "%", "(", ")",
     ",", ".", "==", "=", "<>", "<", ">=", "and", "or", "not", "in", "[", "]", "true", "null",
     "`", "#", "\n", " ", "if(", "coalesce(", "len(", "round(", "fn.", "x", "\\", "'", "\x00"]
)  # fmt: skip
expr_text = st.one_of(st.lists(_TOKENS, max_size=14).map(" ".join), st.text(max_size=30))


def _outcome(compiled: ex.Compiled) -> tuple[str, Any]:
    obj = ex.Obj(SCHEMA.types[fx.INV], dict(fx.INVOICES[1]))
    try:
        return "ok", ex.to_json(
            compiled.evaluate(obj, ex.EvalContext(today=TODAY), {"p0": 2, "b0": True})
        )
    except ex.EvalError as exc:
        return "error", exc.code


@given(expr_text)
@example("((((((((((((((((((((((((((((((((((1))))))))))))))))))))))))))))))))))")
@example("1" * 500)
@example('"' + "a" * 2000 + '"')
def test_compile_expr_raises_only_expr_error_and_caching_is_transparent(text):
    sc = scope(fx.INV, {"p0": "number", "b0": "bool"})
    try:
        first = ex.compile_expr(text, sc)
    except ex.ExprError:
        return
    cached = ex.compile_expr(text, scope(fx.INV, {"p0": "number", "b0": "bool"}))
    ex.clear_compile_cache()
    fresh = ex.compile_expr(text, sc)
    for other in (cached, fresh):
        assert (other.type, other.functions, other.links) == (
            first.type,
            first.functions,
            first.links,
        )
        assert _outcome(other) == _outcome(first)
