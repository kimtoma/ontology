# SPDX-License-Identifier: MIT
"""Detect a source's data grade while a build loads it.

Findings hold names, grades and rule keys only: never a cell value or document text.
Detection can never fail a build (:func:`record` swallows and logs its errors).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from ontology import grades

logger = logging.getLogger(__name__)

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
    """Run *detect* and store its result; any failure is logged (names only) and ignored."""
    try:
        grade, findings = detect()
        store.set_detected_grade(source_id, grade, findings)
    except Exception as exc:  # noqa: BLE001 - detection must never fail a build
        logger.warning("  data grade of %s not detected (%s)", what, type(exc).__name__)
