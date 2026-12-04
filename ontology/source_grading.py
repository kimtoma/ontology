# SPDX-License-Identifier: MIT
"""Detect a source's data grade while a build loads it.

Findings hold names, grades and rule keys only: never a cell value or document text.
Detection can never fail a build (:func:`record` swallows and logs its errors).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any

from ontology import grades

if TYPE_CHECKING:
    from ontology.ontology.model import MergedOntology

logger = logging.getLogger(__name__)


class Incomplete(Exception):
    """The source could not be checked completely (*reason*: ``failed``, ``not_read`` or
    ``empty``): it is recorded as "not checked", never as Public."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


#: rows read per table for value rules (column_grade looks at the first 200 non-empty values)
SAMPLE_ROWS = 1000


def grade_columns(
    tables: Iterable[tuple[str, Iterable[tuple[str, Iterable[object]]]]],
    *,
    originals: Mapping[tuple[str, str], str] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Grade ``(table, [(column, values), ...])``; lists only columns above ``"O"``.

    *originals* maps ``(table, column)`` to the header the column had in the input file:
    that header is graded first, then the loaded name. The finding names the loaded column.
    """
    found: list[dict[str, str]] = []
    top = "O"
    for table, columns in tables:
        for column, values in columns:
            sample = list(values)
            grade, rule = "O", ""
            original = (originals or {}).get((table, column))
            if original and original != column:
                grade, rule = grades.column_grade(original, sample)
            if grade == "O":
                grade, rule = grades.column_grade(column, sample)
            top = grades.max_grade(top, grade)
            if grade != "O":
                found.append({"table": table, "column": column, "grade": grade, "rule": rule})
    return top, {"columns": found}


def grade_documents(documents: Iterable[tuple[str, str]]) -> tuple[str, dict[str, Any]]:
    """Grade ``(document_name, text)``; lists only documents above ``"O"``."""
    found: list[dict[str, Any]] = []
    top = "O"
    for name, text in documents:
        grade, rules = grades.text_grade(text)
        top = grades.max_grade(top, grade)
        if grade != "O":
            found.append({"document": name, "grade": grade, "rules": list(rules)})
    return top, {"documents": found}


def record(
    store: Any,
    source_id: str,
    detect: Callable[[], tuple[str, dict[str, Any]]],
    *,
    what: str,
) -> None:
    """Run *detect* and store its result. An incomplete or failed check is stored as "not
    checked" (replacing an older grade); any failure is logged (names only) and ignored."""
    try:
        grade, findings = detect()
        store.set_detected_grade(source_id, grade, findings)
        return
    except Incomplete as exc:
        reason = exc.reason
        logger.warning("  data grade of %s not detected (%s)", what, reason)
    except Exception as exc:  # noqa: BLE001 - detection must never fail a build
        reason = "failed"
        logger.warning("  data grade of %s not detected (%s)", what, type(exc).__name__)
    try:
        store.set_detection_incomplete(source_id, reason)
    except Exception as exc:  # noqa: BLE001 - still never fail a build
        logger.warning("  data grade of %s not recorded (%s)", what, type(exc).__name__)


def snapshot_source_grades(sources: Iterable[Mapping[str, Any]]) -> dict[str, str] | None:
    """``{source name: grade}`` from a snapshot's ``sources``; ``None`` when none carries a grade
    (built with data grades off: not graded, which is not the same as Public)."""
    found = {str(s["name"]): str(s["grade"]) for s in sources if s.get("grade")}
    return found or None


def concept_grades(model: MergedOntology, source_grades: Mapping[str, str]) -> dict[str, str]:
    """``{local: grade}`` of every class and individual: the highest grade among the sources it
    draws on. A source with no recorded grade, or a concept with no source, is ``"R"``."""
    merged: dict[str, list[str]] = {}
    for m in model.merges:
        merged.setdefault(m.term_local, []).append(m.documents_source)

    def grade_of(*names: str) -> str:
        used = [n for n in names if n]
        if not used:
            return "R"
        return grades.max_grade(*(source_grades.get(n) for n in used))

    out = {
        local: grade_of(c.structured_source, c.documents_source, *merged.get(local, ()))
        for local, c in model.classes.items()
    }
    out.update({local: grade_of(i.documents_source) for local, i in model.individuals.items()})
    return out
