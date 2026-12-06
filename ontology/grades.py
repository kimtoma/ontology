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


def clearance_rank(clearance: str | None) -> int:
    """Rank of a user's clearance; None or any unknown value ranks lowest (``O``): the
    opposite of :func:`rank`, so a missing clearance never opens anything."""
    return CODES.index(clearance) if valid(clearance) else 0  # type: ignore[arg-type]


def clearance_allows(clearance: str | None, grade: str | None) -> bool:
    """Whether a user with *clearance* may read data of *grade* (an unknown grade counts as
    ``R``, an unknown clearance as ``O``)."""
    return clearance_rank(clearance) >= rank(grade)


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


def _before_after(tokens: list[str], first: set[str], later: set[str]) -> bool:
    """True when a token of *first* is followed, anywhere later, by a token of *later*."""
    for i, t in enumerate(tokens):
        if t in first and any(u in later for u in tokens[i + 1 :]):
            return True
    return False


def _name_rule(name: str) -> tuple[str, str]:
    low = name.lower()
    toks = _tokens(name)
    tset = set(toks)

    def other(token: str, companions: set[str]) -> bool:
        return token in tset and bool((tset - {token}) & companions)

    if "주민" in name or "외국인등록" in name or tset & {"resident", "ssn", "rrn", "jumin", "jmn"}:
        return "R", "rrn"
    if (
        _any_sub(name, ("카드번호", "계좌"))
        or "card" in tset
        or _has_seq(toks, ("account", "no"))
        or _before_after(toks, {"acct", "account"}, {"no", "num", "number", "nbr"})
        or ("bank" in tset and bool(tset & {"account", "acct"}))
        or "iban" in tset
    ):
        return "R", "financial"
    if (
        "passport" in tset
        or (tset & {"driver", "drivers", "driving"} and tset & {"license", "licence"})
        or _any_sub(name, ("여권", "운전면허"))
    ):
        return "R", "id_document"
    if _any_sub(name, ("전화", "휴대", "연락처", "핸드폰")) or tset & {
        "phone",
        "mobile",
        "tel",
        "msisdn",
        "hp",
        "telephone",
        "handphone",
        "cellphone",
        "cell",
    }:
        return "C", "phone"
    if tset & {"imsi", "imei", "iccid"}:
        return "C", "subscriber_id"
    if "메일" in name or "email" in tset or _has_seq(toks, ("e", "mail")):
        return "C", "email"
    if (
        low.strip() in ("name", "이름")
        or any(
            _has_seq(toks, (a, "name"))
            for a in ("customer", "user", "person", "first", "last", "full")
        )
        or other("nm", {"cust", "customer", "user", "emp", "employee", "member", "person"})
        or other("name", {"cust", "emp", "employee", "member"})
        or _any_sub(name, ("성명", "고객명", "고객이름", "회원명", "사원명", "담당자명"))
    ):
        return "C", "name"
    if (
        "주소" in name
        or "우편번호" in name
        or tset
        & {
            "address",
            "addr",
            "zip",
            "zipcode",
            "postal",
            "postcode",
        }
    ):
        return "C", "address"
    if (
        _any_sub(name, ("생년", "출생", "생일"))
        or tset & {"birth", "birthday", "dob", "brth"}
        or any(t.startswith("birth") for t in toks)
    ):
        return "C", "birth"
    return "O", ""


# ---------------------------------------------------------------------------
# Value rules

_RRN = r"\d{6}-?[1-8]\d{6}"
_PHONE = r"(?:\+82[-. ]?)?0?1[016789][-. ]?\d{3,4}[-. ]?\d{4}"
_EMAIL = r"[\w.+-]+@[\w-]+\.[\w.-]+"

_VALUE_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("R", "rrn", re.compile(_RRN)),
    ("C", "phone", re.compile(_PHONE)),
    ("C", "email", re.compile(_EMAIL)),
)

_PLACEHOLDERS = frozenset(
    ("-", "--", "n/a", "na", "null", "none", "nil", ".", "?", "x", "없음", "해당없음", "미상")
)
_RRN_MIN_HITS = 5
_RRN_RATIO = 0.1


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
            if s and s.lower() not in _PLACEHOLDERS:
                yield s

    sample = list(islice(non_empty(), SAMPLE_SIZE))
    if not sample:
        return "O", ""
    counts = {
        key: sum(1 for s in sample if pattern.fullmatch(s)) for _g, key, pattern in _VALUE_RULES
    }
    rrn = counts["rrn"]
    if rrn >= 1 and (rrn >= _RRN_MIN_HITS or rrn / len(sample) >= _RRN_RATIO):
        return "R", "rrn"
    phone, email = counts["phone"], counts["email"]
    if (phone + email) / len(sample) >= VALUE_THRESHOLD:
        return "C", "phone" if phone >= email else "email"
    return "O", ""


# ---------------------------------------------------------------------------
# Document text

_TEXT_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("R", "rrn", re.compile(rf"(?<!\d){_RRN}(?!\d)")),
    ("C", "phone", re.compile(rf"(?<!\d){_PHONE}(?!\d)")),
    ("C", "email", re.compile(_EMAIL)),
)
_CONFIDENTIAL = re.compile(r"대외비|confidential", re.IGNORECASE)
_INTERNAL = re.compile(r"내부용|사내한|internal use only", re.IGNORECASE)


def text_hit(text: str) -> tuple[str, str] | None:
    """``(grade, rule)`` of the first personal-data pattern (resident number, phone, email)
    found anywhere in *text* (a substring search, unlike the whole-cell column rules), else
    ``None``. Used to vet a value before it may be stored."""
    for g, key, pattern in _TEXT_RULES:
        if pattern.search(text):
            return g, key
    return None


def text_grade(text: str) -> tuple[str, list[str]]:
    """Grade document text; returns (grade, sorted unique rule keys)."""
    grade = "O"
    rules: set[str] = set()
    for g, key, pattern in _TEXT_RULES:
        if pattern.search(text):
            grade = max_grade(grade, g)
            rules.add(key)
    if _CONFIDENTIAL.search(text):
        grade = max_grade(grade, "C")
        rules.add("marked_confidential")
    if _INTERNAL.search(text):
        grade = max_grade(grade, "S")
        rules.add("marked_internal")
    return grade, sorted(rules)
