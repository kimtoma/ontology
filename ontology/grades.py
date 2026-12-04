# SPDX-License-Identifier: MIT
"""Data grade rules: Public < Internal < Confidential < Restricted.

Pure and dependency-free. Unknown or missing grades are treated as the top grade
(closed by default).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from itertools import islice

CODES: tuple[str, ...] = ("O", "S", "C", "R")
TOP = "R"
SAMPLE_SIZE = 200
VALUE_THRESHOLD = 0.6

_TEXT_TOKEN_LIMIT = 20000


def valid(grade: object) -> bool:
    """True only for a string that is one of CODES."""
    return isinstance(grade, str) and grade in CODES


def rank(grade: str | None) -> int:
    """Rank of a grade; None or any unknown value ranks as the top grade."""
    if valid(grade):
        return CODES.index(grade)  # type: ignore[arg-type]
    return len(CODES) - 1


def max_grade(*grades: str | None) -> str:
    """Highest grade by rank; no arguments gives "O", an unknown one gives "R"."""
    result = "O"
    for g in grades:
        if not valid(g):
            return TOP
        if rank(g) > rank(result):
            result = g  # type: ignore[assignment]
    return result


def effective(confirmed: str | None) -> str:
    """The confirmed grade when valid, otherwise the top grade."""
    return confirmed if isinstance(confirmed, str) and valid(confirmed) else TOP


# ---------------------------------------------------------------------------
# Column names

_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_LETTER_DIGIT = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])")
_TOKEN = re.compile(r"[^\W\d_]+|\d+")


def _tokens(name: str) -> list[str]:
    """Lower-case word tokens: split on non-alphanumerics, camelCase, letter/digit."""
    spaced = _CAMEL.sub(" ", name)
    spaced = _LETTER_DIGIT.sub(" ", spaced)
    return _TOKEN.findall(spaced.lower())


def _has_seq(tokens: list[str], seq: tuple[str, ...]) -> bool:
    n = len(seq)
    return any(tuple(tokens[i : i + n]) == seq for i in range(len(tokens) - n + 1))


def _any_sub(name: str, subs: tuple[str, ...]) -> bool:
    return any(s in name for s in subs)


def _name_rule(name: str) -> tuple[str, str]:
    low = name.lower()
    toks = _tokens(name)
    tset = set(toks)

    if "주민" in name or tset & {"resident", "ssn", "rrn"}:
        return "R", "rrn"
    if _any_sub(name, ("카드번호", "계좌")) or "card" in tset or _has_seq(toks, ("account", "no")):
        return "R", "financial"
    if _any_sub(name, ("전화", "휴대")) or tset & {"phone", "mobile", "tel", "msisdn"}:
        return "C", "phone"
    if tset & {"imsi", "imei", "iccid"}:
        return "C", "subscriber_id"
    if "메일" in name or "email" in tset or _has_seq(toks, ("e", "mail")):
        return "C", "email"
    if (
        low.strip() in ("name", "이름")
        or any(_has_seq(toks, (a, "name")) for a in ("customer", "user", "person"))
        or _any_sub(name, ("성명", "고객명"))
    ):
        return "C", "name"
    if "주소" in name or tset & {"address", "addr"}:
        return "C", "address"
    if "생년" in name or tset & {"birth", "dob"} or any(t.startswith("birth") for t in toks):
        return "C", "birth"
    return "O", ""


# ---------------------------------------------------------------------------
# Value rules

_VALUE_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("R", "rrn", re.compile(r"^\d{6}-?[1-4]\d{6}$")),
    ("C", "phone", re.compile(r"^01[016789]-?\d{3,4}-?\d{4}$")),
    ("C", "email", re.compile(r"^[\w.+-]+@[\w-]+\.[\w.]+$")),
)


def column_grade(name: str, values: Iterable[object] = ()) -> tuple[str, str]:
    """Grade a column from its name, then from a sample of its values."""
    grade, rule = _name_rule(name)
    if rule:
        return grade, rule

    def non_empty() -> Iterable[str]:
        for v in values:
            if v is None:
                continue
            s = str(v).strip()
            if s:
                yield s

    sample = list(islice(non_empty(), SAMPLE_SIZE))
    if not sample:
        return "O", ""
    for g, key, pattern in _VALUE_RULES:
        hits = sum(1 for s in sample if pattern.fullmatch(s))
        if hits / len(sample) >= VALUE_THRESHOLD:
            return g, key
    return "O", ""


# ---------------------------------------------------------------------------
# Document text

_TEXT_TOKEN = re.compile(r"[\w.+@-]{6,}")
_CONFIDENTIAL = re.compile(r"대외비|confidential", re.IGNORECASE)
_INTERNAL = re.compile(r"내부용|사내한")


def text_grade(text: str) -> tuple[str, list[str]]:
    """Grade document text; returns (grade, sorted unique rule keys)."""
    grade = "O"
    rules: set[str] = set()
    tokens = list(islice(_TEXT_TOKEN.finditer(text), _TEXT_TOKEN_LIMIT))
    for g, key, pattern in _VALUE_RULES:
        if any(pattern.fullmatch(m.group()) for m in tokens):
            grade = max_grade(grade, g)
            rules.add(key)
    if _CONFIDENTIAL.search(text):
        grade = max_grade(grade, "C")
        rules.add("marked_confidential")
    if _INTERNAL.search(text):
        grade = max_grade(grade, "S")
        rules.add("marked_internal")
    return grade, sorted(rules)
