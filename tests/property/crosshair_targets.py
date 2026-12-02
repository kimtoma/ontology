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

_ORACLE = re.compile(r"ontology(_src_[a-z0-9_]+)?")


def db_name_rule(name: str) -> None:
    """Invariant 1: validate_pg_database_name accepts exactly the oracle's names."""
    assert len(name) <= 70
    try:
        accepted = validate_pg_database_name(name) == name
    except ValueError:
        accepted = False
    assert accepted == (_ORACLE.fullmatch(name) is not None and len(name.encode()) <= 63)
