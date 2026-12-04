# SPDX-License-Identifier: MIT
"""Tests for the data grade rules."""

import pytest

from ontology import grades
from ontology.grades import (
    CODES,
    column_grade,
    effective,
    max_grade,
    rank,
    text_grade,
    valid,
)


def test_codes_and_rank():
    assert CODES == ("O", "S", "C", "R")
    assert [rank(c) for c in CODES] == [0, 1, 2, 3]
    assert rank(None) == 3
    assert rank("X") == 3
    assert grades.TOP == "R"


def test_max_grade():
    assert max_grade("S", "R", "C") == "R"
    assert max_grade() == "O"
    assert max_grade("O", "S") == "S"
    assert max_grade("O", None) == "R"
    assert max_grade("O", "bogus") == "R"


def test_effective_and_valid():
    assert effective(None) == "R"
    assert effective("O") == "O"
    assert effective("bogus") == "R"
    assert valid("C")
    assert not valid("c")
    assert not valid(None)
    assert not valid(1)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("resident_no", ("R", "rrn")),
        ("주민번호", ("R", "rrn")),
        ("SSN", ("R", "rrn")),
        ("card_number", ("R", "financial")),
        ("account_no", ("R", "financial")),
        ("accountNo", ("R", "financial")),
        ("계좌번호", ("R", "financial")),
        ("카드번호", ("R", "financial")),
        ("phone", ("C", "phone")),
        ("msisdn", ("C", "phone")),
        ("tel2", ("C", "phone")),
        ("휴대폰번호", ("C", "phone")),
        ("전화", ("C", "phone")),
        ("imei", ("C", "subscriber_id")),
        ("e_mail", ("C", "email")),
        ("Email", ("C", "email")),
        ("메일주소", ("C", "email")),
        ("name", ("C", "name")),
        ("NAME", ("C", "name")),
        ("이름", ("C", "name")),
        ("customerName", ("C", "name")),
        ("user_name", ("C", "name")),
        ("고객명", ("C", "name")),
        ("성명", ("C", "name")),
        ("addr", ("C", "address")),
        ("주소", ("C", "address")),
        ("address_count", ("C", "address")),
        ("birth_date", ("C", "birth")),
        ("dob", ("C", "birth")),
        ("birthday", ("C", "birth")),
        ("생년월일", ("C", "birth")),
        ("card_tel", ("R", "financial")),
    ],
)
def test_name_rules(name, expected):
    assert column_grade(name) == expected


@pytest.mark.parametrize(
    "name",
    [
        "hotel",
        "hotel_name",
        "discard",
        "scorecard",
        "telemetry",
        "username",
        "filename",
        "memo",
        "",
    ],
)
def test_name_no_false_positive(name):
    assert column_grade(name) == ("O", "")


def test_value_rules():
    assert column_grade("memo", ["900101-1234567"] * 5) == ("R", "rrn")
    assert column_grade("memo", ["9001011234567"] * 5) == ("R", "rrn")
    assert column_grade("memo", ["010-1234-5678"] * 5) == ("C", "phone")
    assert column_grade("memo", [" a.b+c@ex-ample.co.kr "] * 5) == ("C", "email")
    assert column_grade("memo", ["hello", "world"]) == ("O", "")
    assert column_grade("memo") == ("O", "")


def test_threshold_boundary():
    phone = "010-1234-5678"
    assert column_grade("memo", [phone] * 6 + ["x"] * 4) == ("C", "phone")
    assert column_grade("memo", [phone] * 5 + ["x"] * 5) == ("O", "")


def test_sample_limit_and_skips():
    phone = "010-1234-5678"
    assert column_grade("memo", ["x"] * 200 + [phone] * 300) == ("O", "")
    vals = [None, "", "  "] * 50 + [phone] * 10
    assert column_grade("memo", vals) == ("C", "phone")
    vals = [None, ""] * 300 + ["x"] * 199 + [phone] * 5
    assert column_grade("memo", vals) == ("O", "")


def test_name_rule_wins_over_values():
    assert column_grade("phone", ["x"]) == ("C", "phone")
    assert column_grade("card", ["010-1234-5678"] * 5) == ("R", "financial")


def test_values_generator_is_lazy():
    consumed = []

    def gen():
        for i in range(10_000):
            consumed.append(i)
            yield "010-1234-5678"

    assert column_grade("memo", gen()) == ("C", "phone")
    assert len(consumed) <= 201


def test_text_markings():
    assert text_grade("이 문서는 대외비 입니다") == ("C", ["marked_confidential"])
    assert text_grade("내부용 자료") == ("S", ["marked_internal"])
    assert text_grade("사내한 자료") == ("S", ["marked_internal"])
    assert text_grade("CONFIDENTIAL draft") == ("C", ["marked_confidential"])


def test_text_tokens():
    grade, rules = text_grade("고객 900101-1234567 확인")
    assert grade == "R"
    assert "rrn" in rules
    assert text_grade("call 010-1234-5678 now") == ("C", ["phone"])
    assert text_grade("내부용 mail: a.b@example.com") == (
        "C",
        ["email", "marked_internal"],
    )
    both = text_grade("대외비 내부용")
    assert both == ("C", ["marked_confidential", "marked_internal"])


def test_text_plain():
    assert text_grade("plain text") == ("O", [])
    assert text_grade("") == ("O", [])
