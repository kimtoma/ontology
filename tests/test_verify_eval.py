# SPDX-License-Identifier: MIT
"""The claim-check eval set (tests/fixtures/verify_eval_hanbit.json) and its script
(scripts/eval_verify.py). The script is only exercised with canned rows: it never reaches a
model or a real install here."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from ontology.ontology import model as merged
from ontology.ontology.verify import MAX_STATEMENT_CHARS

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "ontology" / "samples_data" / "verify_eval_hanbit.json"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location(
        "eval_verify", ROOT / "scripts" / "eval_verify.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["eval_verify"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_eval_set_shape():
    claims = json.loads(FIXTURE.read_text("utf-8"))
    assert len(claims) == 40
    assert Counter(c["expected"] for c in claims) == {
        "supported": 16,
        "contradicted": 12,
        "not_found": 12,
    }
    assert all(set(c) == {"claim", "expected", "note"} for c in claims)
    assert all(c["note"].strip() and 1 <= len(c["claim"]) <= MAX_STATEMENT_CHARS for c in claims)
    assert len({c["claim"] for c in claims}) == 40


def test_score_and_gate(script):
    def row(expected, verdict, bad=0):
        return {"expected": expected, "verdict": verdict, "fabricated": bad, "model_called": True}

    good = (
        [row("supported", "supported")] * 9
        + [row("supported", "not_found")]
        + [
            row("contradicted", "contradicted"),
            row("not_found", "not_found"),
        ]
    )
    m = script.score(good)
    assert m["supported_precision"] == 1.0 and m["supported_recall"] == 0.9
    assert m["accuracy"] == 11 / 12 and script.passed(m)
    # one wrong `supported` among ten: precision 0.9 still passes; two of eleven do not
    ten = [row("supported", "supported")] * 9 + [row("not_found", "supported")]
    assert script.passed(script.score(ten))
    assert not script.passed(script.score([*ten, row("contradicted", "supported")]))
    # a fabricated citation fails the gate whatever the precision; so does saying nothing
    assert not script.passed(script.score([*good, row("supported", "supported", bad=1)]))
    assert not script.passed(script.score([row("supported", "not_found")]))
    assert script.score([])["accuracy"] == 0.0


def test_fabricated_citations_are_found_by_quote_and_hash(script):
    m = merged.MergedOntology(name="w", base="http://x/#")
    m.documents["d"] = merged.ODocument("d", "T", "ab" * 32, "p", "s")
    m.evidence["e"] = merged.OEvidence("e", "d", "계약기간은   3년", None, True)
    real = {"quote": "계약기간은 3년", "sha256": "ab" * 32}
    assert script.fabricated([real], m) == []
    assert script.fabricated([{**real, "quote": "계약기간은 5년"}], m)
    assert script.fabricated([{**real, "sha256": "cd" * 32}], m)


def test_main_exit_codes(script, monkeypatch, tmp_path, capsys):
    rows = [
        {
            "claim": "a",
            "expected": "supported",
            "verdict": "supported",
            "fabricated": 0,
            "model_called": True,
        },
        {
            "claim": "b",
            "expected": "not_found",
            "verdict": "not_found",
            "fabricated": 0,
            "model_called": False,
        },
    ]
    monkeypatch.setattr(script, "run", lambda project, claims: rows)
    out = tmp_path / "r.json"
    assert script.main(["-p", "hanbit", "--json", str(out)]) == 0
    assert json.loads(out.read_text("utf-8"))["metrics"]["supported_precision"] == 1.0
    assert "PASS" in capsys.readouterr().out
    rows[1] = {**rows[1], "verdict": "supported"}
    assert script.main(["-p", "hanbit"]) == 1
    bad = tmp_path / "bad.json"
    bad.write_text('[{"claim": "x", "expected": "maybe"}]', "utf-8")
    assert script.main(["-p", "hanbit", "--fixture", str(bad)]) == 2
