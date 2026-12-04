# SPDX-License-Identifier: MIT
"""Grade-based model routing: which chat model may see data of a given grade.

``decide`` is pure. ``grade_scope`` / ``scoped_grade`` carry a grade from a caller that
cannot send the :data:`GRADE_HEADER` (the engine's own calls) to the ``/v1`` router through
marker files, like the cache bypass (:func:`ontology.web.providers.cache.no_cache_scope`).
With ``ONTOLOGY_EXTERNAL_MAX_GRADE`` unset (routing off) none of this reads or writes anything.
"""

from __future__ import annotations

import contextlib
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from ontology import grades
from ontology.config import Settings
from ontology.web.providers.cache import _alive, _bypass_dir

#: Request header naming the grade of the data in the request (a grade code).
GRADE_HEADER = "X-Ontology-Data-Grade"
#: Folder of the scope markers, next to the cache-bypass folder under ``<home>/run``.
SCOPE_DIR = "grade-scope"


@dataclass(frozen=True)
class Route:
    target: str  # "external" | "internal" | "refuse"
    grade: str  # the grade the decision used ("" when routing is off)
    reason: str = ""  # for refuse: "no_internal_model"


def normalize(grade: str | None) -> str:
    """A valid grade code as given (stripped, upper-cased); anything else is the top grade."""
    code = (grade or "").strip().upper()
    return code if grades.valid(code) else grades.TOP


def decide(grade: str | None, settings: Settings) -> Route:
    if not settings.model_routing:
        return Route("external", "")
    code = normalize(grade)
    if grades.rank(code) <= grades.rank(settings.external_ceiling):
        return Route("external", code)
    if settings.internal_model_ready:
        return Route("internal", code)
    return Route("refuse", code, "no_internal_model")


# --- scope markers -------------------------------------------------------------------------


def _scope_dir(home: Path) -> Path:
    return _bypass_dir(home).parent / SCOPE_DIR


@contextlib.contextmanager
def grade_scope(settings: Settings, grade: str | None) -> Iterator[None]:
    """While inside, ``/v1`` calls without a trusted header count as *grade* (the highest of
    all open scopes). Does nothing when routing is off."""
    if not settings.model_routing:
        yield
        return
    folder = _scope_dir(settings.home)
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / f"{os.getpid()}-{uuid.uuid4().hex}"
    marker.write_text(normalize(grade), encoding="utf-8")
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            marker.unlink()


def scoped_grade(home: Path) -> str | None:
    """The highest grade among the markers of live processes, None when there is none.
    An unreadable or invalid marker of a live process counts as the top grade; markers of
    dead processes are removed."""
    folder = _scope_dir(home)
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    found: str | None = None
    for name in names:
        try:
            pid = int(name.split("-", 1)[0])
        except ValueError:
            continue
        if not _alive(pid):
            with contextlib.suppress(OSError):
                (folder / name).unlink()
            continue
        try:
            raw = (folder / name).read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            raw = ""
        code = raw if grades.valid(raw) else grades.TOP
        found = code if found is None else grades.max_grade(found, code)
    return found
