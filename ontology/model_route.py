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
import threading
import uuid
import weakref
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ontology import grades
from ontology.config import Settings
from ontology.web.providers.cache import _alive, _bypass_dir

#: Request header naming the grade of the data in the request (a grade code).
GRADE_HEADER = "X-Ontology-Data-Grade"
#: Folder of the scope markers, next to the cache-bypass folder under ``<home>/run``.
SCOPE_DIR = "grade-scope"
GRADE_LABELS = {"O": "Public", "S": "Internal", "C": "Confidential", "R": "Restricted"}


@dataclass(frozen=True)
class Route:
    target: str  # "external" | "internal" | "refuse"
    grade: str  # the grade the decision used ("" when routing is off)
    reason: str = ""  # for refuse: "no_internal_model" | "internal_is_external"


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
        if internal_is_external(settings):  # "internal" would be the external endpoint
            return Route("refuse", code, "internal_is_external")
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


# --- the grade of a project's data ---------------------------------------------------------


def _effective(rows: dict[str, dict[str, Any]], source_id: str) -> str:
    row = rows.get(source_id)
    return grades.effective(row.get("confirmed") if row else None)


def sources_grade(store: Any, *, project_id: str | None = None, confirmed: bool = True) -> str:
    """The highest effective grade among the project's registered sources: a source without a
    confirmed grade counts as ``R``, a project without sources is ``O``. One computation for
    routing (:func:`project_grade`) and for per-user clearance, whatever the routing setting.
    With *confirmed* False no grade is read, so every source counts as unconfirmed."""
    from ontology.store.db import scoped

    view = scoped(store, project_id)
    sources = view.list_sources()
    rows = view.list_source_grades() if confirmed else {}
    return grades.max_grade(*[_effective(rows, s.id) for s in sources])


def clearance_grade(store: Any, *, project_id: str | None = None) -> str:
    """The grade a user's clearance is compared with: the highest of :func:`sources_grade`
    (sources registered now, current grade) and, for EVERY snapshot the store still serves
    (latest, published, any ``?revision=``), each source entry that is no longer registered
    (the grade recorded in that snapshot, ``R`` when it recorded none). Deleting or replacing
    a graded source therefore never opens the data already built from it; it stays locked as
    long as any retained revision holds that source. A registered source covers an entry of
    its name only when it existed when the snapshot was built (a NEW source under the name of
    a removed one does not hide the old data); a missing or unparsable timestamp counts as
    not covered. Entries are read whether or not the source was ``included`` (stricter)."""
    from ontology.store.db import scoped

    view = scoped(store, project_id)
    sources = view.list_sources()
    registered = tuple(sorted((s.name, str(s.created_at)) for s in sources))
    return grades.max_grade(
        sources_grade(store, project_id=project_id), _unregistered_snapshot_grade(view, registered)
    )


#: Memo of the snapshot half of :func:`clearance_grade`, per store, bounded. Keyed by the
#: project, its snapshot stamp (count, max revision, max timestamp: changes on every write) and
#: the registered ``(name, created_at)`` pairs (changes on every add, delete or re-add).
_SNAPSHOT_MEMO_MAX = 256
_snapshot_memo: "weakref.WeakKeyDictionary[Any, OrderedDict[tuple, str]]" = (
    weakref.WeakKeyDictionary()
)
_snapshot_memo_lock = threading.Lock()


def _unregistered_snapshot_grade(view: Any, registered: tuple[tuple[str, str], ...]) -> str:
    """The highest grade among snapshot source entries no registered source covers (``O``
    when none; ``R`` for an entry with no recorded grade)."""
    from ontology.store.db import root_store

    key = (view.id, view.snapshot_stamp(), registered)
    root = root_store(view)
    with _snapshot_memo_lock:
        memo = _snapshot_memo.setdefault(root, OrderedDict())
        if key in memo:
            memo.move_to_end(key)
            return memo[key]
    created = {name: _parse_time(made) for name, made in registered}
    found: list[str] = []
    for snap_created, entries in view.list_snapshot_sources():
        built = _parse_time(snap_created)
        for entry in entries:
            made = created.get(str(entry.get("name", "")))
            if built is not None and made is not None and made <= built:
                continue
            recorded = str(entry.get("grade") or "")
            found.append(normalize(recorded) if recorded else grades.TOP)
    result = grades.max_grade(*found)
    with _snapshot_memo_lock:
        memo = _snapshot_memo.setdefault(root, OrderedDict())
        memo[key] = result
        while len(memo) > _SNAPSHOT_MEMO_MAX:
            memo.popitem(last=False)
    return result


def project_grade(store: Any, settings: Settings, *, project_id: str | None = None) -> str:
    """The highest effective grade among the project's sources (:func:`sources_grade`).
    ``""`` (and no store query) when routing is off. With data grades off nothing is
    confirmed, so ``R``."""
    if not settings.model_routing:
        return ""
    return sources_grade(store, project_id=project_id, confirmed=settings.data_grades)


def _parse_time(value: Any) -> datetime | None:
    """A store timestamp (ISO 8601, UTC) as an aware datetime; None when missing or invalid."""
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def data_grade(
    store: Any, settings: Settings, *, project_id: str | None = None, revision: int | None = None
) -> str:
    """The grade of the data a request that reads a snapshot may expose: the highest of
    :func:`project_grade` (sources registered now, current grade) and every snapshot source
    that is no longer registered (its recorded grade, ``R`` when it has none). The snapshot is
    the given *revision*, else the project's latest. ``""`` (no query) when routing is off.

    Snapshot entries carry the source name only, so a source registered now covers an entry of
    its name only when it existed when the snapshot was built (its ``created_at`` is not later
    than the snapshot's): a NEW source under the name of a removed one does not hide the old
    data. A missing or unparsable timestamp counts as not covered."""
    if not settings.model_routing:
        return ""
    from ontology.store.db import scoped

    view = scoped(store, project_id)
    found = [project_grade(store, settings, project_id=project_id)]
    snap = (
        view.get_snapshot(int(revision), with_model=False)
        if revision is not None
        else view.latest_snapshot(with_model=False)
    )
    if snap is not None:
        built = _parse_time(snap.created_at)
        registered = {
            s.name
            for s in view.list_sources()
            if built is not None
            and (made := _parse_time(s.created_at)) is not None
            and made <= built
        }
        for entry in snap.sources:
            if str(entry.get("name", "")) in registered:
                continue
            recorded = str(entry.get("grade") or "")
            found.append(normalize(recorded) if recorded else grades.TOP)
    return grades.max_grade(*found)


def source_grade(store: Any, settings: Settings, source: Any) -> str:
    """The effective grade of one source (``R`` when unconfirmed); ``""`` when routing is off."""
    if not settings.model_routing:
        return ""
    from ontology.store.db import scoped

    view = scoped(store, getattr(source, "project_id", None))
    rows = view.list_source_grades() if settings.data_grades else {}
    return _effective(rows, source.id)


# --- embeddings ----------------------------------------------------------------------------


def _origin(url: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
        if not parts.scheme or not host:
            return None
        port = parts.port or {"http": 80, "https": 443}.get(parts.scheme.lower())
    except ValueError:
        return None
    return parts.scheme.lower(), host, port


def serving_model(grade: str | None, settings: Settings) -> tuple[str, str]:
    """``(provider, model)`` that answers a call declaring *grade*: ``("internal", <internal
    model>)`` when :func:`decide` routes it there, else the configured chat provider and model
    (also with routing off, and for a refused call)."""
    if settings.model_routing and decide(grade, settings).target == "internal":
        return "internal", settings.internal_chat_model
    return settings.chat_provider, settings.effective_chat_model


def internal_is_external(settings: Settings) -> bool:
    """Is the internal chat address the external one (same scheme, host and port as
    ``ONTOLOGY_OPENAI_BASE_URL`` while the chat provider is ``openai``)? Then "internal" is
    the external endpoint and cannot hold data above the limit."""
    if settings.chat_provider != "openai":
        return False
    external = _origin(settings.openai_base_url)
    return external is not None and external == _origin(settings.effective_internal_base_url)


def model_refusal(route: Route, settings: Settings) -> str:
    """The sentence for a refused chat call (the router's error message and a build's
    ``model_not_allowed:`` error)."""
    label = GRADE_LABELS.get(route.grade, route.grade)
    limit = GRADE_LABELS.get(settings.external_ceiling, settings.external_ceiling)
    why = (
        "the internal model address is the external model's address"
        if route.reason == "internal_is_external"
        else "no internal model is configured"
    )
    return f"data graded {label} may not go to the external model (limit: {limit}) and {why}"


def model_refusal_hint(route: Route) -> str:
    """The remedy that goes with :func:`model_refusal`."""
    if route.reason == "internal_is_external":
        return (
            "point ONTOLOGY_INTERNAL_BASE_URL at an on-prem model (not "
            "ONTOLOGY_OPENAI_BASE_URL) or raise ONTOLOGY_EXTERNAL_MAX_GRADE"
        )
    return (
        "set ONTOLOGY_INTERNAL_CHAT_MODEL (an on-prem model) or raise ONTOLOGY_EXTERNAL_MAX_GRADE"
    )


def embedding_allowed(grade: str, settings: Settings) -> bool:
    """May project content of *grade* be embedded? Embeddings bypass the router: Ollama counts
    as on-premises, the openai endpoint is external unless it is the internal address."""
    if not settings.model_routing or settings.embed_provider == "ollama":
        return True
    if grades.rank(grade) <= grades.rank(settings.external_ceiling):
        return True
    embed, internal = (
        _origin(settings.openai_base_url),
        _origin(settings.effective_internal_base_url),
    )
    return embed is not None and embed == internal


def embedding_refusal(grade: str, settings: Settings) -> str:
    """The message for a refused embedding."""
    label = GRADE_LABELS.get(grade, grade)
    limit_label = GRADE_LABELS.get(settings.external_ceiling, settings.external_ceiling)
    return (
        f"this project's data is graded {label}, above the external model limit "
        f"({limit_label}), and embeddings go to an external address "
        "(ONTOLOGY_OPENAI_BASE_URL). Use Ollama embeddings or an internal address."
    )


# --- status and refusals -------------------------------------------------------------------

#: Warning codes of :func:`routing_facts` (the Status page, ``onto status`` and ``onto doctor``).
WARNING_CODES = (
    "grades_off",
    "no_internal_model",
    "internal_is_external",
    "external_embeddings",
    "invalid_ceiling",
)
#: The ``type`` of the router's refusal and of an embedding refusal (routes and jobs).
REFUSAL_TYPES = ("model_not_allowed", "embedding_not_allowed")
#: A refusal as it appears in a failed build's error text: the router's sentence (see
#: ``web/providers/router.py``) or the build's own ``embedding_not_allowed:`` prefix.
_REFUSAL_TEXT = ("may not go to the external model", "model_not_allowed", "embedding_not_allowed")


def display_url(url: str) -> str:
    """*url* without credentials, query or fragment (``scheme://host:port/path``)."""
    try:
        parts = urlsplit(url.strip())
        if not parts.scheme or not parts.hostname:
            return ""
        host = parts.hostname + (f":{parts.port}" if parts.port else "")
        return f"{parts.scheme}://{host}{parts.path}".rstrip("/")
    except ValueError:
        return ""


def routing_warnings(settings: Settings) -> list[str]:
    """The warning codes for a routing-on installation (empty when routing is off)."""
    if not settings.model_routing:
        return []
    found: list[str] = []
    if settings.external_max_grade not in grades.CODES:
        found.append("invalid_ceiling")
    if not settings.data_grades:
        found.append("grades_off")
    if grades.rank(settings.external_ceiling) < grades.rank(grades.TOP) and (
        not settings.internal_model_ready
    ):
        found.append("no_internal_model")
    if (
        grades.rank(settings.external_ceiling) < grades.rank(grades.TOP)
        and settings.internal_model_ready
        and internal_is_external(settings)
    ):
        found.append("internal_is_external")
    if not embedding_allowed(grades.TOP, settings):
        found.append("external_embeddings")
    return found


def internal_status(settings: Settings, registry: Any = None) -> dict[str, Any]:
    """``{model, base_url, configured, detail}`` of the internal model. ``configured`` only
    says an address and a model name are set: nothing is probed here (the Settings "test"
    action is the real check), so the state is never reported as "ready"."""
    out: dict[str, Any] = {"model": "", "base_url": "", "configured": False, "detail": ""}
    if not settings.internal_model_ready:
        return out
    base = display_url(settings.effective_internal_base_url)
    out.update(
        model=settings.internal_chat_model,
        base_url=base,
        configured=True,
        detail=f"{base} model {settings.internal_chat_model}",
    )
    return out


def routing_facts(settings: Settings, registry: Any = None) -> dict[str, Any] | None:
    """The routing block of the status payload, ``None`` when routing is off and no internal
    model is configured (then nothing about routing is shown anywhere)."""
    if not (settings.model_routing or settings.internal_model_ready):
        return None
    return {
        "enabled": settings.model_routing,
        "ceiling": settings.external_ceiling if settings.model_routing else "",
        "internal": internal_status(settings, registry),
        "warnings": routing_warnings(settings),
    }


def refusal_detail(settings: Settings, grade: str, code: str, what: str) -> dict[str, str]:
    """The ``model.refused`` audit detail: ``what`` is build, apply, chat, sql, draft, verify or eval."""
    return {
        "grade": normalize(grade),
        "limit": settings.external_ceiling,
        "reason": (
            "external_embeddings"
            if code == "embedding_not_allowed"
            else decide(grade, settings).reason or "no_internal_model"
        ),
        "what": what,
    }


def refusal_error_fields(settings: Settings, grade: str) -> dict[str, str]:
    """Extra error-body fields a refused request carries (the UI words the sentence)."""
    return {
        "grade": normalize(grade),
        "limit": settings.external_ceiling,
        "reason": decide(grade, settings).reason,
    }


def is_refusal_text(text: str | None) -> bool:
    """Does a failed run's error text come from a routing refusal?"""
    return bool(text) and any(marker in str(text) for marker in _REFUSAL_TEXT)


def build_refusal(
    store: Any, settings: Settings, run_id: str | None, message: str = ""
) -> tuple[str, str] | None:
    """``(code, grade)`` when a failed build was refused by grade routing, else ``None``.

    A refusal inside a step reaches the build only as an error text, so the text must name
    it *and* the project's grade must make the refusal certain (every model call of the build
    carries the project grade: refused when ``decide`` says so, and embeddings above the
    ceiling to an external address). Failures that leave no such text are not recognised."""
    if not settings.model_routing:
        return None
    texts = [message]
    if run_id:
        run = store.get_run(run_id)
        if run is not None and run.error:
            texts.append(run.error)
        for step in store.get_steps(run_id):
            if step.status == "failed":
                texts.append(str(step.detail.get("error") or ""))
    text = " ".join(texts)
    if not is_refusal_text(text):
        return None
    grade = project_grade(store, settings)
    if "embedding_not_allowed" in text and not embedding_allowed(grade, settings):
        return "embedding_not_allowed", grade
    if decide(grade, settings).target == "refuse" and "embedding_not_allowed" not in text:
        return "model_not_allowed", grade
    return None
