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
        ("출생일자", ("C", "birth")),
        ("생일", ("C", "birth")),
        ("card_tel", ("R", "financial")),
        ("jumin_no", ("R", "rrn")),
        ("acct_no", ("R", "financial")),
        ("accountNumber", ("R", "financial")),
        ("bank_account", ("R", "financial")),
        ("passport_no", ("R", "id_document")),
        ("driver_license", ("R", "id_document")),
        ("여권번호", ("R", "id_document")),
        ("운전면허번호", ("R", "id_document")),
        ("외국인등록번호", ("R", "rrn")),
        ("HP", ("C", "phone")),
        ("hp_no", ("C", "phone")),
        ("telephone", ("C", "phone")),
        ("cellphone", ("C", "phone")),
        ("연락처", ("C", "phone")),
        ("cust_nm", ("C", "name")),
        ("customer_nm", ("C", "name")),
        ("first_name", ("C", "name")),
        ("last_name", ("C", "name")),
        ("full_name", ("C", "name")),
        ("고객이름", ("C", "name")),
        ("brth_dt", ("C", "birth")),
        ("zip_code", ("C", "address")),
        ("우편번호", ("C", "address")),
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
        "product_nm",
        "account_type",
        "account_status",
        "php_version",
        "shipment",
        "cellar",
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


def test_value_rules_widened_and_placeholders():
    assert column_grade("memo", ["9001015234567"] * 5) == ("R", "rrn")
    assert column_grade("memo", ["+82 10 1234 5678"] * 5) == ("C", "phone")
    assert column_grade("memo", ["010.1234.5678"] * 5) == ("C", "phone")
    assert column_grade("memo", ["010-1234-5678"] * 5 + ["a@b.com"] * 5) == ("C", "phone")
    assert column_grade("memo", ["900101-1234567"] * 5 + ["n/a"] * 5) == ("R", "rrn")
    phone = "010-1234-5678"
    assert column_grade("memo", [phone] * 59 + ["-"] * 41) == ("C", "phone")
    assert column_grade("memo", ["a@b.com"] * 3 + ["010-1234-5678"] * 2) == ("C", "email")


def test_rrn_value_thresholds():
    rrn = "900101-1234567"
    assert column_grade("memo", [rrn] * 3 + [f"v{i}" for i in range(197)]) == ("O", "")
    assert column_grade("memo", [rrn] * 5 + [f"v{i}" for i in range(195)]) == ("R", "rrn")
    assert column_grade("memo", [rrn] * 2 + [f"v{i}" for i in range(18)]) == ("R", "rrn")


def test_threshold_boundary():
    phone = "010-1234-5678"
    assert column_grade("memo", [phone] * 6 + ["abc"] * 4) == ("C", "phone")
    assert column_grade("memo", [phone] * 5 + ["abc"] * 5) == ("O", "")


def test_sample_limit_and_skips():
    phone = "010-1234-5678"
    assert column_grade("memo", ["abc"] * 200 + [phone] * 300) == ("O", "")
    vals = [None, "", "  "] * 50 + [phone] * 10
    assert column_grade("memo", vals) == ("C", "phone")
    vals = [None, ""] * 300 + ["abc"] * 199 + [phone] * 5
    assert column_grade("memo", vals) == ("O", "")


def test_name_rule_wins_over_values():
    assert column_grade("phone", ["abc"]) == ("C", "phone")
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


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ("010-1234-5678로 연락", "phone"),
        ("900101-1234567이고", "rrn"),
        ("주민 900101-1234567.", "rrn"),
        ("tel.010-1234-5678", "phone"),
        ("번호010-1234-5678", "phone"),
        ("+82 10 1234 5678", "phone"),
        ("문의: a@b.co.kr입니다", "email"),
        ("Internal Use Only", "marked_internal"),
    ],
)
def test_text_bounded_search(text, rule):
    assert rule in text_grade(text)[1]


@pytest.mark.parametrize(
    "text", ["12345900101123456789", "2024-01-15", "주문 12345678901 확인", "x" * 30000]
)
def test_text_no_false_positive(text):
    assert text_grade(text) == ("O", [])


def test_text_searches_whole_text():
    assert text_grade("word " * 50000 + "010-1234-5678") == ("C", ["phone"])


def test_text_plain():
    assert text_grade("plain text") == ("O", [])
    assert text_grade("") == ("O", [])


def test_text_hit_is_a_substring_search():
    from ontology.grades import text_hit

    assert text_hit("call me at 010-1234-5678 please") == ("C", "phone")
    assert text_hit("id 900100-1234567.") == ("R", "rrn")
    assert text_hit("mail a.b@example.com now") == ("C", "email")
    assert text_hit("order 2024-01-28 shipped") is None
