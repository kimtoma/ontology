# SPDX-License-Identifier: MIT
"""Scoring of the claim check over labelled claims (the evaluation set of a project and
``scripts/eval_verify.py``): one implementation for both.

A row is ``{"expected", "verdict", "fabricated"}`` (``model_called`` optional). ``expected``
is one of :data:`EXPECTED`; ``verdict`` is what the claim check said (``supported``,
``contradicted``, ``not_found``, ``stale``, or ``error`` when the check itself failed).
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from ontology.ontology.verify import VerifyError, clean_statement

EXPECTED = ("supported", "contradicted", "not_found")
MIN_PRECISION = 0.9
MAX_NOTE_CHARS = 500
#: The hanbit sample's labelled claims, packaged with the library.
SAMPLE_PATH = Path(__file__).resolve().parent.parent / "samples_data" / "verify_eval_hanbit.json"
#: The sample sets that ship a labelled evaluation set (``verify_eval_<set>.json``).
SAMPLE_EVAL_SETS = ("quickstart", "hanbit")


def sample_path(set_name: str) -> Path:
    """The packaged labelled claims of sample set *set_name* (ValueError for another)."""
    if set_name not in SAMPLE_EVAL_SETS:
        raise ValueError(f"no evaluation set for sample set {set_name!r}")
    return SAMPLE_PATH.with_name(f"verify_eval_{set_name}.json")


def clean_item(raw: Any) -> dict[str, str]:
    """``{"claim", "expected", "note"}`` from an entry; ValueError (with a short reason)
    when the claim is empty or too long, or ``expected`` is not one of :data:`EXPECTED`."""
    if not isinstance(raw, dict):
        raise ValueError("an item must be an object")
    expected, note = raw.get("expected"), raw.get("note") or ""
    try:  # the claim check's own cleaning, so a stored claim is one the check accepts
        claim = clean_statement(raw.get("claim"))
    except VerifyError as exc:
        raise ValueError(exc.message) from None
    if expected not in EXPECTED:
        raise ValueError(f"expected must be one of {', '.join(EXPECTED)}")
    if not isinstance(note, str) or len(note) > MAX_NOTE_CHARS:
        raise ValueError(f"note must be text of at most {MAX_NOTE_CHARS} characters")
    return {"claim": claim, "expected": expected, "note": note.strip()}


def load_claims(path: Path = SAMPLE_PATH) -> list[dict[str, str]]:
    """The labelled claims in a JSON file (ValueError for a bad entry)."""
    claims = json.loads(path.read_text("utf-8"))
    if not isinstance(claims, list):
        raise ValueError("the file must hold a JSON list")
    out = []
    for c in claims:
        try:
            out.append(clean_item(c))
        except ValueError:
            raise ValueError(f"bad claim entry: {str(c)[:120]}") from None
    return out


def fabricated(citations: list[dict[str, Any]], model: Any) -> list[dict[str, Any]]:
    """The citations whose quote is not a stored evidence quote (compared as the check
    shows it: whitespace collapsed, at most 600 characters) or whose document hash is not
    one of the snapshot's documents."""
    quotes: dict[str, set[str]] = {}
    for ev in model.evidence.values():
        doc = model.documents.get(ev.document)
        quotes.setdefault(" ".join(ev.quote.split())[:600], set()).add(doc.sha256 if doc else "")
    return [c for c in citations if c.get("sha256") not in quotes.get(c.get("quote"), set())]


def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Metrics of *rows* (each: expected, verdict, fabricated count)."""
    total = len(rows)
    correct = sum(1 for r in rows if r["verdict"] == r["expected"])
    said = [r for r in rows if r["verdict"] == "supported"]
    right = [r for r in said if r["expected"] == "supported"]
    wanted = [r for r in rows if r["expected"] == "supported"]
    return {
        "total": total,
        "correct": correct,
        "accuracy": correct / total if total else 0.0,
        "supported_said": len(said),
        "supported_precision": len(right) / len(said) if said else 0.0,
        "supported_recall": len(right) / len(wanted) if wanted else 0.0,
        "fabricated_citations": sum(r["fabricated"] for r in rows),
        "errors": sum(1 for r in rows if r["verdict"] == "error"),
        "model_calls": sum(1 for r in rows if r.get("model_called")),
        "by_expected": dict(Counter(r["expected"] for r in rows)),
        "by_verdict": dict(Counter(r["verdict"] for r in rows)),
    }


def passed(metrics: dict[str, Any]) -> bool:
    return metrics["supported_precision"] >= MIN_PRECISION and metrics["fabricated_citations"] == 0
