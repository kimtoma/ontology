# SPDX-License-Identifier: MIT
"""REST API behind the web UI, under ``/api/`` (upstream owns ``/api/*`` on the
backend port; the UI never calls it directly).

Errors are ``{"error": <code>, "detail": <message>}`` with a matching status. Source names
follow the CLI rules (structured: ``[a-z0-9_]+``; documents: ``[a-z0-9][a-z0-9_-]*``).
Secrets never leave: database URLs are shown with the password masked, run params and
errors pass through :func:`mask`.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import threading
import time
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import anyio
import httpx
from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sse_starlette.sse import EventSourceResponse
from starlette.background import BackgroundTask
from starlette.datastructures import UploadFile

from ontology import __version__, grades
from ontology.config import LOCAL_HOSTS, REPO_ROOT, Settings, host_name
from ontology.engine.export_job import project_exports_dir
from ontology.store.db import ACTIVE_RUN_STATUSES, ProjectStore, Run, Source, Store
from ontology.uploads import resolve_upload_path
from ontology.web.projects import (
    ProjectContext,
    content_redacted,
    default_project,
    management_route,
    path_project,
    require_installation,
)
from ontology.web.runs import (
    RUN_ID_RE,
    TOP_STEPS,
    WORKSPACE,
    RunManager,
    RunStartError,
)

PREFIX = "/api"
#: the run-start error text for a caller whose clearance is below the project's grade
RUN_NOT_STARTED_TEXT = "the run could not be started"
#: Host header names the API answers to (DNS-rebinding guard); "testserver" = TestClient.
STRUCTURED_KINDS = ("files", "database")
#: Upload cap per request (all files together), ``ONTOLOGY_UPLOAD_MAX_MB``.
DEFAULT_UPLOAD_MAX_MB = 200
#: Slack for multipart boundaries/headers when comparing Content-Length with the cap.
MULTIPART_OVERHEAD = 1024 * 1024
FILE_NAME_RE = re.compile(r"^[^/\\\x00]{1,200}$")
#: one segment of an export file path: letters (Hangul too, e.g. ``okf/concepts/계약.md``),
#: digits, ``._-``; never empty, never starting with ``.`` or ``_``
EXPORT_FILE_RE = re.compile(r"^[^\W_][\w.-]{0,200}$")
#: deepest export file: ``okf/concepts/<slug>.md``
EXPORT_PATH_DEPTH = 3
#: a revision zip stays in memory up to this size, then spills to a temporary file
EXPORT_ZIP_SPOOL_BYTES = 32 * 1024 * 1024
# Masking is the only barrier between log records (ours and upstream's) and the SSE stream.
_URL_PASSWORD_RE = re.compile(r"(://[^:/@\s]*:)[^@\s]+@")  # user may be empty
#: KEY=value / KEY: value / "key": "value" / 'key': 'value' for any name ending in a secret
#: word (POSTGRES_PASSWORD, PGPASSWORD, OPENAI_API_KEY, client_secret, ...), not token_count.
_KV_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])([A-Za-z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE_KEY))"
    # the closing quote is optional: a value cut short ("password": "abc...) is masked too
    r"([\"']?\s*[=:]\s*)(?:([\"'])(?!\*\*\*)[^\"'\n]*\3?|(?!\*\*\*)[^\s,;&'\"}\]]+)"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)(?!\*\*\*)[^\s,;'\"]+")
_BARE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])(nvapi-|sk-)[A-Za-z0-9_-]{6,}")
_SECRET_KEYS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "credential",
    "private_key",
    "authorization",
)
#: Seconds between SSE polls of the run log and step rows.
SSE_POLL_S = 0.5
#: How often the SSE stream checks that an unmanaged active run's owner is alive.
SSE_STALE_CHECK_S = 5.0
MODEL_CACHE_SIZE = 4
EXPORT_DIR_RE = re.compile(r"^r\d{4,}$")
#: ``/api/ontology/concepts/{id}``: a Term class or a document concept node of the model
CONCEPT_ID_RE = re.compile(r"^(term|concept)-[a-z0-9_-]{1,100}$")
ORIGINS: tuple[str, ...] = ("structured", "document", "aligned")
STATUS_CACHE_S = 15.0
#: ``GET /api/sources/freshness`` cache (``?refresh=1`` bypasses it)
FRESHNESS_CACHE_S = 60.0
#: how long a caller waits for another caller's freshness computation
FRESHNESS_WAIT_S = 120.0


class ApiError(Exception):
    def __init__(self, status: int, error: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status, self.error, self.detail = status, error, detail
        #: Additional top-level fields of the error body (e.g. ``conflicts``).
        self.extra = extra


def mask(value: Any) -> Any:
    """Copy of *value* with URL passwords and secret-looking keys masked."""
    if isinstance(value, str):
        value = _URL_PASSWORD_RE.sub(r"\1***@", value)
        value = _KV_SECRET_RE.sub(lambda m: f"{m[1]}{m[2]}{m[3] or ''}***{m[3] or ''}", value)
        value = _BEARER_RE.sub(r"\1***", value)
        return _BARE_TOKEN_RE.sub(r"\1***", value)
    if isinstance(value, dict):
        return {
            k: "***" if any(m in str(k).lower() for m in _SECRET_KEYS) else mask(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [mask(v) for v in value]
    return value


# --- request models ------------------------------------------------------------------


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    kind: Literal["files", "database", "documents"]
    locator: str = Field(min_length=1, max_length=4096)
    recursive: bool = False


class SourceGradesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: source name -> the grade an owner confirms
    grades: dict[str, Literal["O", "S", "C", "R"]] = Field(min_length=1, max_length=500)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["accept", "reject", "acknowledge"]
    #: alignment accept: same | related | narrower | broader (default: the item's)
    #: (``broader``: the concept is narrower than the Term, concept ⊑ Term; ``narrower``:
    #: Term ⊑ concept; ``related``: skos:related)
    relation: Literal["same", "related", "narrower", "broader"] | None = None
    #: alignment accept: the item's Term (default) or one of its candidates
    term_id: str | None = Field(default=None, max_length=200)
    note: str = Field(default="", max_length=2000)
    #: definitions accept: the definition to save (what the person wrote or edited)
    text: str | None = Field(default=None, max_length=4000)
    #: definitions accept: the chat model drafted the text (recorded with the decision)
    drafted: bool = False


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: apply: the review decisions -> a new snapshot, no model call (takes only `force`)
    kind: Literal["build", "export", "apply"]
    #: apply: write a new revision even with no pending decision
    force: bool = False
    #: build: rebuild only these sources (align/merge/snapshot still cover everything)
    sources: list[str] | None = Field(default=None, max_length=100)
    #: build: continue the latest build run
    resume: bool = False
    #: export: the snapshot revision (default: the latest)
    revision: int | None = Field(default=None, ge=1)
    #: export: all | rdf | ossie | okf
    format: Literal["all", "rdf", "ossie", "okf"] | None = None


# --- helpers -----------------------------------------------------------------------------


def validate_name(name: str, kind: str) -> str:
    from ontology.engine.extract import validate_documents_source_name
    from ontology.structured.pipeline import validate_source_name

    try:
        if kind == "documents":
            return validate_documents_source_name(name)
        return validate_source_name(name)
    except ValueError as exc:
        raise ApiError(400, "invalid_name", str(exc)) from exc


def _any_name(name: str) -> str:
    """A name valid under either rule (lookups)."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*|[a-z0-9_]+", name or ""):
        raise ApiError(400, "invalid_name", f"invalid source name {name!r}")
    return name


#: Header ``tailscale serve`` adds for tailnet clients (absent on public Funnel traffic).
TAILSCALE_LOGIN_HEADER = "tailscale-user-login"
#: Header tailscaled sets on public Funnel traffic.
TAILSCALE_FUNNEL_HEADER = "tailscale-funnel-request"


def tailscale_refusal(
    settings: Settings, login: str | None, *, funnel: bool = False
) -> tuple[str, str] | None:
    """Why a request on a configured tailnet hostname is refused, or None to let it through.
    The login itself is never part of the answer."""
    login = (login or "").strip().lower()
    if funnel or not login:
        return ("tailscale_identity_required", "this hostname is served to tailnet clients only")
    if settings.tailscale_logins and login not in settings.tailscale_logins:
        return ("access_denied", "this tailnet login is not allowed")
    return None


#: Paths the Host/Origin guard leaves open (liveness/readiness probes).
UNGUARDED_PREFIXES = ("/health",)


def guarded_path(path: str) -> bool:
    """True for every route the local-only middleware checks (all but ``/health*``)."""
    return not any(path == p or path.startswith(p + "/") for p in UNGUARDED_PREFIXES)


def upload_limit_bytes() -> int:
    raw = os.environ.get("ONTOLOGY_UPLOAD_MAX_MB", "").strip()
    try:
        mb = float(raw) if raw else DEFAULT_UPLOAD_MAX_MB
    except ValueError:
        mb = DEFAULT_UPLOAD_MAX_MB
    return int(mb * 1024 * 1024)


@dataclass
class _Freshness:
    """One project's freshness cache: (monotonic time, rows), the computation in progress
    (concurrent callers wait for it) and a counter bumped by every finished computation
    (a waiter shares only a newer result)."""

    cached: tuple[float, list[dict[str, Any]]] | None = None
    flight: threading.Event | None = None
    gen: int = 0


def _iso(ts: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


class Api:
    """State shared by the handlers: settings, store, run manager, caches."""

    def __init__(self, settings: Settings, runs: RunManager | None = None) -> None:
        self.settings = settings
        self.runs = runs or RunManager(settings)
        self._store: Store | None = None
        #: parsed models by (revision, snapshot run): a recreated store reuses revisions
        self._models: dict[tuple[int, str], Any] = {}
        #: the concept routes' :class:`~ontology.web.concepts.ConceptIndex`, same keys
        self._concepts: dict[tuple[int, str], Any] = {}
        self._model_lock = threading.Lock()
        self._status: tuple[float, dict[str, Any]] | None = None
        #: One probe round at a time: concurrent cache misses wait for it and share it.
        self._status_lock = threading.Lock()
        #: The service's chat provider registry (set by ``create_app``).
        self.providers: Any = None
        #: One provider test (``POST /api/providers/test``) at a time.
        self._provider_test_lock = threading.Lock()
        #: ``GET /api/sources/freshness`` per project id, one computation at a time each
        self._fresh: dict[str, _Freshness] = {}
        self._freshness_lock = threading.Lock()

    @property
    def store(self) -> Store:
        if self._store is None:
            self._store = Store.for_settings(self.settings)
        return self._store

    def project(self, ref: str | None = None) -> ProjectStore:
        """The project view of *ref* (an id or slug; None = the default project)."""
        return self.store.project(ref)

    def _view(self, project: ProjectStore | None) -> ProjectStore:
        return project if project is not None else self.store.project()

    @property
    def uploads_dir(self) -> Path:
        return Path(self.settings.uploads_dir)

    def uploads_root(self, project: ProjectStore | None = None) -> Path:
        """Where the project's uploaded sources live: ``uploads/<name>`` for the default
        project (as before projects), ``uploads/.projects/<project id>/<name>`` for the
        others (an id never changes; no source name starts with ".")."""
        view = self._view(project)
        return self.uploads_dir if view.is_default else self.uploads_dir / ".projects" / view.id

    def _fresh_state(self, project: ProjectStore | None = None) -> _Freshness:
        """The project's freshness cache entry (caller holds ``_freshness_lock``)."""
        return self._fresh.setdefault(self._view(project).id, _Freshness())

    @property
    def _freshness(self) -> tuple[float, list[dict[str, Any]]] | None:
        """The default project's cached freshness (tests)."""
        with self._freshness_lock:
            return self._fresh_state().cached

    @_freshness.setter
    def _freshness(self, value: tuple[float, list[dict[str, Any]]] | None) -> None:
        with self._freshness_lock:
            self._fresh_state().cached = value

    def source(self, name: str, *, project: ProjectStore | None = None) -> Source:
        """The source *name* of *project* (None = the default project); 404 otherwise."""
        source = self._view(project).get_source(_any_name(name))
        if source is None:
            raise ApiError(404, "unknown_source", f"unknown source {name!r}")
        return source

    # --- serialisation ---------------------------------------------------------------

    def run_dict(
        self,
        run: Run,
        *,
        names: dict[str, str] | None = None,
        steps: bool = True,
        project: ProjectStore | None = None,
        redact: bool = False,
    ) -> dict[str, Any]:
        """*run* (of *project*, None = the default project) for the API. *redact*: the caller
        is below the project's clearance grade, so the error text and the step details (which
        can name concepts, tables and columns) are left out."""
        view = self._view(project)
        names = names if names is not None else {s.id: s.name for s in view.list_sources()}
        out: dict[str, Any] = {
            "id": run.id,
            "kind": run.kind,
            "source": names.get(run.source_id or ""),
            "status": run.status,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
            "error": (RUN_ERROR_REDACTED if run.error else run.error)
            if redact
            else mask(run.error),
            "params": mask({k: v for k, v in run.params.items() if k not in ("pid", "request")}),
            "managed": self.runs.is_managed(run.id),
        }
        if steps:
            out.update(self.step_state(run, project=view, redact=redact))
        return out

    def step_state(
        self, run: Run, *, project: ProjectStore | None = None, redact: bool = False
    ) -> dict[str, Any]:
        """The steps of *run*, a run of *project* (callers looked it up through the
        project's view, so its steps are the project's)."""
        from ontology.engine.build import is_top_step, registration_order, step_names

        view = self._view(project)
        rows = view.get_steps(run.id)
        by_name = {s.name: s for s in rows}
        top = list(TOP_STEPS.get(run.kind, ()))
        if run.kind == "build" and run.status in ACTIVE_RUN_STATUSES:
            top = step_names(registration_order(view))  # the plan, before it runs
        names = list(dict.fromkeys([*(s.name for s in rows if is_top_step(s.name)), *top]))
        if top:  # plan order first, then rows the plan does not know
            names = [n for n in top if n in names] + [n for n in names if n not in top]
        steps = []
        for name in names:
            s = by_name.get(name)
            steps.append(
                {
                    "name": name,
                    "status": s.status if s else "pending",
                    "started_at": s.started_at if s else None,
                    "finished_at": s.finished_at if s else None,
                    "detail": {} if redact or not s else mask(_short_detail(s.detail)),
                }
            )
        progress: dict[str, dict[str, int]] = {}
        for s in rows:
            for prefix, label in (("chunk:", "chunks"), ("concept:", "concepts")):
                if s.name.startswith(prefix):
                    bucket = progress.setdefault(label, {})
                    bucket[s.status] = bucket.get(s.status, 0) + 1
        return {"steps": steps, "progress": progress}

    def source_dict(
        self,
        source: Source,
        *,
        project: ProjectStore | None = None,
        grade_rows: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """*source*, one of *project*'s sources (None = the default project). With data
        grades on, ``grade`` too (*grade_rows*: the project's ``list_source_grades()``, so a
        list does one query; None looks the source's row up)."""
        from ontology.store.documents import DocumentStore
        from ontology.structured import pipeline

        view = self._view(project)
        if view.get_source_by_id(source.id) is None:  # never describe another project's
            raise ApiError(404, "unknown_source", f"unknown source {source.name!r}")
        last = view.latest_run(source.id) or next(
            (r for r in view.list_runs(None, limit=50) if r.kind == "build"), None
        )
        active = self.runs.active_source(source.name, project=view.id)
        out: dict[str, Any] = {
            "name": source.name,
            "kind": source.kind,
            "locator": mask(pipeline.display_locator(source)),
            "database": (
                pipeline.catalog_database_name(source) if source.kind in STRUCTURED_KINDS else None
            ),
            "built": bool(source.catalog_database_id),
            "uploaded": self._is_upload(source, view),
            "created_at": source.created_at,
            "last_run": (
                {
                    "id": last.id,
                    "kind": last.kind,
                    "status": last.status,
                    "finished_at": last.finished_at,
                }
                if last
                else None
            ),
            "active_run": ({"id": active.run_id, "kind": active.kind} if active else None),
        }
        if source.kind == "documents":
            docs = DocumentStore(view)
            out["documents"] = len(docs.list_documents(source.id))
            out["concepts"] = len(docs.list_concepts(source.id))
        if self.settings.data_grades:
            row = (
                grade_rows.get(source.id)
                if grade_rows is not None
                else view.get_source_grade(source.id)
            )
            out["grade"] = {
                "effective": grades.effective(row["confirmed"] if row else None),
                "detected": row["detected"] if row else None,
                "detected_at": row["detected_at"] if row else None,
                "confirmed": row["confirmed"] if row else None,
                "confirmed_by": row["confirmed_by"] if row else None,
                "confirmed_at": row["confirmed_at"] if row else None,
                "findings": (row["findings"] or {}) if row else {},
            }
        return out

    def _is_upload(self, source: Source, project: ProjectStore | None = None) -> bool:
        if source.kind == "database":
            return False
        try:
            path = resolve_upload_path(self.settings, source.locator).resolve()
        except (ValueError, KeyError, TypeError):
            return False
        return path == (self.uploads_root(project) / source.name).resolve()

    # --- ontology snapshot ---------------------------------------------------------------

    def snapshot(
        self,
        revision: int | None = None,
        *,
        project: ProjectStore | None = None,
        pointer: tuple[bool, int | None] | None = None,
    ) -> tuple[Any, Any]:
        """``(Snapshot without model, MergedOntology)`` of the project's *revision*
        (default: what consumers read, :func:`ontology.publishing.served_head`: its latest,
        or its published revision while publish approval is on; *project* None = the default
        project), parsed once per snapshot; 404 ``no_snapshot`` before the first build (or
        the first publication). *pointer*: the project's ``get_publish_state()`` when the
        caller already read it (one read per request)."""
        from ontology import publishing
        from ontology.ontology.model import MergedOntology

        view = self._view(project)
        head = (
            publishing.served_head(view, pointer)
            if revision is None
            else view.get_snapshot(revision, with_model=False)
        )
        if head is None:
            if revision is None:
                raise ApiError(404, "no_snapshot", "no ontology yet: run a build (`onto build`)")
            raise ApiError(404, "unknown_revision", f"unknown revision {revision}")
        key = (head.revision, head.run_id)
        with self._model_lock:
            model = self._models.get(key)
        if model is None:
            full = view.get_snapshot(head.revision)
            assert full is not None and full.model is not None
            model = MergedOntology.from_dict(full.model)
            with self._model_lock:
                if len(self._models) >= MODEL_CACHE_SIZE:
                    self._models.pop(next(iter(self._models)))
                self._models[key] = model
        return head, model

    def concepts(
        self,
        revision: int | None = None,
        *,
        project: ProjectStore | None = None,
        pointer: tuple[bool, int | None] | None = None,
    ) -> tuple[Any, Any, Any]:
        """``(head, model, ConceptIndex)`` of the project's *revision* (default: its
        latest); the index is computed once per snapshot."""
        from ontology.web.concepts import concept_index

        head, model = self.snapshot(revision, project=project, pointer=pointer)
        key = (head.revision, head.run_id)
        with self._model_lock:
            index = self._concepts.get(key)
        if index is None:
            index = concept_index(model)
            with self._model_lock:
                if len(self._concepts) >= MODEL_CACHE_SIZE:
                    self._concepts.pop(next(iter(self._concepts)))
                self._concepts[key] = index
        return head, model, index

    def freshness(
        self, refresh: bool = False, *, project: ProjectStore | None = None
    ) -> tuple[list[dict[str, Any]], float | None]:
        """``(rows, age in seconds)`` of the per-source freshness of *project* (None = the
        default project), computed at most every :data:`FRESHNESS_CACHE_S` (``refresh``:
        now). One computation per project at a time (file hashes, database connections),
        outside the lock: only the caller that atomically takes the producer role
        computes; a caller arriving meanwhile waits for it (at most
        :data:`FRESHNESS_WAIT_S`) and shares its result. A wait that runs out while the
        producer is still active returns the cached rows however old, or ``([], None)``
        (still computing) -- it never starts a second computation."""
        from ontology.web.freshness import freshness

        view = self._view(project)
        deadline = time.monotonic() + FRESHNESS_WAIT_S
        waited_gen: int | None = None
        while True:
            with self._freshness_lock:
                state = self._fresh_state(view)
                cached = state.cached
                if cached and not refresh and time.monotonic() - cached[0] < FRESHNESS_CACHE_S:
                    return cached[1], time.monotonic() - cached[0]
                if waited_gen is not None and state.gen != waited_gen and cached:
                    # the producer this caller waited for finished: share its result
                    return cached[1], time.monotonic() - cached[0]
                flight = state.flight
                if flight is None:
                    flight = state.flight = threading.Event()
                    break  # the producer role, taken under the lock
                if waited_gen is None:
                    waited_gen = state.gen
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not flight.wait(remaining):
                done = self.cached_freshness(project=view)
                return done if done is not None else ([], None)
        try:
            rows = freshness(view, self.settings)
            with self._freshness_lock:
                state.cached = (time.monotonic(), rows)
                state.gen += 1
            return rows, 0.0
        finally:
            with self._freshness_lock:
                state.flight = None
            flight.set()

    def cached_freshness(
        self, *, project: ProjectStore | None = None
    ) -> tuple[list[dict[str, Any]], float] | None:
        """The project's last computed freshness and its age, never computing it (None:
        never)."""
        with self._freshness_lock:
            cached = self._fresh_state(project).cached
        return (cached[1], time.monotonic() - cached[0]) if cached else None

    def inbox(self, *, sources: bool = False, project: ProjectStore | None = None) -> Any:
        """The review :class:`~ontology.web.review.Inbox` over the project's latest
        snapshot (decisions, items and stale sources are the project's). Stale sources
        come from the freshness cache; *sources*: computed when it expired (the badge and
        the other categories never pay for file hashing)."""
        from ontology.web.review import Inbox

        view = self._view(project)
        model = previous = None
        head = view.latest_snapshot(with_model=False)
        if head is not None:
            _, model = self.snapshot(head.revision, project=view)
            older = view.previous_revision(head.revision)
            if older is not None:
                _, previous = self.snapshot(older, project=view)
        if sources:
            rows = self.freshness(project=view)[0]
        else:
            cached = self.cached_freshness(project=view)
            rows = cached[0] if cached else []
        return Inbox(view, model, previous, rows)

    def decided_by(self, request: Request) -> str:
        """The tailnet login of a request that came through a configured tailnet hostname
        (``tailscale serve`` sets it), else ``local``."""
        host = host_name(request.headers.get("host") or "")
        login = (request.headers.get(TAILSCALE_LOGIN_HEADER) or "").strip().lower()
        if host in self.settings.tailscale_hosts and login:
            return login[:200]
        return "local"

    def latest_model(self, project: ProjectStore | None = None) -> tuple[int, Any]:
        """``(revision, model)`` of the project's served snapshot (the playground's scope:
        the latest, or the published revision while approval is on; *project* None = the
        default project)."""
        head, model = self.snapshot(project=project)
        return head.revision, model

    # --- status ------------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Read-only service status (cached ``STATUS_CACHE_S``): backend health, Postgres
        reachability, Ollama models present, kordoc availability and the provider summary
        (names and models only, never keys)."""
        cached = self._status
        if cached and time.monotonic() - cached[0] < STATUS_CACHE_S:
            return cached[1]
        with self._status_lock:
            cached = self._status  # another request may have probed while we waited
            if cached and time.monotonic() - cached[0] < STATUS_CACHE_S:
                return cached[1]
            result = self._probe_status()
            self._status = (time.monotonic(), result)
            return result

    def _probe_status(self) -> dict[str, Any]:
        s = self.settings
        checks: dict[str, dict[str, str]] = {}
        try:
            code = httpx.get(f"{s.backend_url}/api/health/live", timeout=2.0).status_code
            checks["backend"] = (
                {"status": "ok", "detail": s.backend_url}
                if code == 200
                else {"status": "error", "detail": f"HTTP {code}"}
            )
        except httpx.HTTPError as exc:
            checks["backend"] = {"status": "error", "detail": type(exc).__name__}
        try:
            from ontology.engine.pg import connect

            with connect(s) as conn:
                conn.execute("select 1")
            checks["postgres"] = {
                "status": "ok",
                "detail": f"{s.postgres_host}:{s.postgres_port}/{s.postgres_database}",
            }
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            checks["postgres"] = {
                "status": "error",
                "detail": type(exc).__name__,
                "remedy": "start Postgres (e.g. `docker compose up -d`), then `uv run onto setup`",
            }
        if "ollama" in (s.chat_provider, s.embed_provider):
            from ontology.engine.ollama import has_model, list_models

            try:
                names = list_models(s.ollama_endpoint)
                wanted = [
                    *([s.ollama_chat_model] if s.chat_provider == "ollama" else []),
                    *([s.ollama_embed_model] if s.embed_provider == "ollama" else []),
                ]
                missing = [m for m in wanted if not has_model(names, m)]
                checks["ollama"] = (
                    {
                        "status": "error",
                        "detail": f"missing models: {', '.join(missing)}",
                        "remedy": "uv run onto setup",
                    }
                    if missing
                    else {"status": "ok", "detail": ", ".join(wanted)}
                )
            except (httpx.HTTPError, ValueError) as exc:
                checks["ollama"] = {
                    "status": "error",
                    "detail": type(exc).__name__,
                    "remedy": "start Ollama (`ollama serve`)",
                }
        from ontology.unstructured import kordoc

        try:
            kordoc.resolve_engine(s.home)
            kordoc_ok = True
        except Exception:  # noqa: BLE001 - optional component (KordocUnavailable, OSError)
            kordoc_ok = False
        ocr_ready = False
        if kordoc_ok:
            try:
                ocr_ready = bool(kordoc.ocr_models_status(s.home)["ready"])
            except Exception:  # noqa: BLE001 - optional component
                ocr_ready = False
        from ontology import formats
        from ontology.config import CLI_PROVIDERS

        chat = self._chat_provider_status()
        if s.chat_provider in CLI_PROVIDERS:
            checks[s.chat_provider] = {
                "status": "ok" if chat["available"] and chat["logged_in"] else "error",
                "detail": chat["detail"],
                **({"remedy": chat["remedy"]} if chat["remedy"] else {}),
            }
        overall = "error" if any(c["status"] == "error" for c in checks.values()) else "ok"
        result = {
            "status": overall,
            "version": __version__,
            "providers": {
                "chat_provider": s.chat_provider,
                "chat_model": s.effective_chat_model,
                "embed_provider": s.embed_provider,
                "embed_model": s.effective_embed_model,
                "openai_base_url": s.openai_base_url
                if "openai" in (s.chat_provider, s.embed_provider)
                else "",
                "chat": chat,
                "embed": {"name": s.embed_provider, "model": s.effective_embed_model},
            },
            "kordoc_available": kordoc_ok,
            "ocr_ready": ocr_ready,
            "vision_model": s.vision_model or None,
            "formats": formats.describe(),
            "service_url": s.service_url,
            "checks": checks,
            "doctor": "uv run onto doctor",
            "upload_max_mb": round(upload_limit_bytes() / (1024 * 1024), 1),
            "remote": {
                "tailscale_hosts": list(s.tailscale_hosts),
                "logins_restricted": bool(s.tailscale_logins),
            },
        }
        from ontology import model_route

        routing = model_route.routing_facts(s, self.providers)
        if routing is not None:  # only with routing on or an internal model configured
            result["routing"] = routing
        return mask(result)

    def _chat_provider_status(self) -> dict[str, Any]:
        """The active chat provider's status (CLI login, endpoint) and its last test."""
        from ontology.web.providers import probe
        from ontology.web.providers.router import Registry

        s = self.settings
        out: dict[str, Any] = {"name": s.chat_provider, "model": s.effective_chat_model}
        try:
            st = (self.providers or Registry(s)).status()
            out.update(
                available=st.available, logged_in=st.logged_in, detail=st.detail, remedy=st.remedy
            )
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            out.update(
                available=False,
                logged_in=False,
                detail=f"status failed: {type(exc).__name__}",
                remedy="uv run onto doctor",
            )
        from ontology.web.providers.base import scrub

        out["detail"] = scrub(out["detail"], 300)
        last = probe.last_test(s)
        # entries written before home paths were scrubbed may still carry one
        out["last_test"] = (
            {k: scrub(v, 300) if isinstance(v, str) else v for k, v in last.items()}
            if last
            else last
        )
        return out

    async def test_provider(self, app: Any) -> dict[str, Any]:
        """One pong through this service's own /v1 router, in-process (409 while another
        test runs)."""
        from ontology.web.providers import probe

        if not self._provider_test_lock.acquire(blocking=False):
            raise ApiError(409, "test_in_progress", "a provider test is already running")
        try:
            from ontology.config import internal_headers

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://127.0.0.1",
                headers=internal_headers(self.settings),
            ) as c:
                result = await probe.run_test_async(self.settings, client=c, via="service")
        finally:
            self._provider_test_lock.release()
        self._status = None  # the next /api/status shows the new last_test
        # error/answer strings are scrubbed by the probe; mask() would also blank the
        # usage counters (their keys contain "token")
        return result


def _short_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """Step detail for the API: scalars and small values only (no per-chunk lists)."""
    out: dict[str, Any] = {}
    for k, v in detail.items():
        if isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = v[:300] if isinstance(v, str) else v
        elif isinstance(v, dict) and len(json.dumps(v, default=str)) < 2000:
            out[k] = v
        elif isinstance(v, list):
            out[k] = v[:5] if len(json.dumps(v[:5], default=str)) < 600 else len(v)
    return out


#: What an under-cleared caller sees in place of a run's error text.
RUN_ERROR_REDACTED = "run_failed"


# --- router --------------------------------------------------------------------------------


def build_router(api: Api) -> APIRouter:
    """Every ``/api`` route: the project-scoped ones twice (canonical
    ``/api/projects/{project}/...`` and the default project's ``/api/...`` alias, see
    :mod:`ontology.web.projects`), the project management routes and the
    installation-wide ones (status, provider test)."""
    from ontology.web import projects

    router = APIRouter()
    # the management routes first: ``/api/projects/{project}`` itself is theirs
    router.include_router(projects.build_router(api, PREFIX))
    router.include_router(
        project_routes(api, path_project(api)), prefix=f"{PREFIX}/projects/{{project}}"
    )
    router.include_router(project_routes(api, default_project(api)), prefix=PREFIX)
    router.include_router(installation_routes(api), prefix=PREFIX)
    from ontology.web import accounts_api

    router.include_router(accounts_api.users_router(api, PREFIX))
    router.include_router(accounts_api.audit_router(api, PREFIX))
    return router


def installation_routes(api: Api) -> APIRouter:
    """Routes without a project: the service status and the provider test."""
    router = APIRouter()

    @router.get("/status")
    def status() -> dict[str, Any]:
        return api.status()

    @router.post("/providers/test")
    async def test_provider(request: Request) -> dict[str, Any]:
        require_installation(request, "settings.manage")
        return await api.test_provider(request.app)

    return router


def project_routes(api: Api, ctx_dep: Any) -> APIRouter:
    """The project-scoped routes (no prefix); *ctx_dep* resolves the
    :class:`~ontology.web.projects.ProjectContext` (from the path, or the default
    project for the aliases). Every handler works on ``ctx.store`` only."""
    router = APIRouter()
    Ctx = Depends(ctx_dep)  # noqa: N806 - a dependency marker shared by the handlers

    # sources ------------------------------------------------------------------------

    @router.get("/sources")
    @management_route
    def list_sources(ctx: ProjectContext = Ctx) -> dict[str, Any]:
        view = ctx.store
        rows = view.list_source_grades() if api.settings.data_grades else None
        return {
            "sources": [
                api.source_dict(s, project=view, grade_rows=rows) for s in view.list_sources()
            ]
        }

    @router.post("/sources", status_code=201)
    @management_route
    async def add_source(request: Request, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("sources.write")
        ctype = request.headers.get("content-type", "")
        if ctype.startswith("multipart/form-data"):
            limit = upload_limit_bytes()
            try:
                declared = int(request.headers.get("content-length") or 0)
            except ValueError:
                declared = 0
            if declared > limit + MULTIPART_OVERHEAD:  # refuse before reading the body
                raise ApiError(
                    413,
                    "too_large",
                    f"upload exceeds {limit // (1024 * 1024)} MB (ONTOLOGY_UPLOAD_MAX_MB)",
                )
            form = await request.form()
            try:
                added = await _add_upload(api, form, ctx.store)
            finally:
                await form.close()
        else:
            try:
                body = SourceIn.model_validate(await request.json())
            except (ValidationError, ValueError) as exc:
                raise ApiError(400, "invalid_request", _validation_text(exc)) from exc
            added = await anyio.to_thread.run_sync(_add_locator, api, body, ctx.store)
        name = added.get("name") if isinstance(added, dict) else None
        await anyio.to_thread.run_sync(
            lambda: ctx.audit(
                "source.add", target=str(name or ""), detail={"kind": added.get("kind")}
            )
        )
        return added

    @router.put("/sources/grades")
    @management_route
    def confirm_source_grades(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """Confirm the data grade of sources (owners and admins), all or none."""
        ctx.require("sources.grade")
        if not api.settings.data_grades:
            raise ApiError(404, "data_grades_off", "data grades are off (ONTOLOGY_DATA_GRADES)")
        try:
            req = SourceGradesIn.model_validate(body)
        except ValidationError as exc:
            raise ApiError(400, "invalid_request", _validation_text(exc)) from exc
        view = ctx.store
        found = [(api.source(name, project=view), grade) for name, grade in req.grades.items()]
        rows = view.list_source_grades()
        if api.settings.clearance_enabled:
            # all or none: classifying needs clearance for the grade the source holds now
            # (unconfirmed = R) AND the one it is given, or a lower grade would open the data
            needed = grades.max_grade(
                *[
                    grades.max_grade(
                        grades.effective((rows.get(src.id) or {}).get("confirmed")), grade
                    )
                    for src, grade in found
                ]
            )
            ctx.require_cleared_for(needed)
        detected = {src.id: (rows.get(src.id) or {}).get("detected") for src, _ in found}
        previous = view.confirm_source_grades({src.id: g for src, g in found}, by=ctx.actor)
        for src, grade in found:
            ctx.audit(
                "source.grade",
                target=src.name,
                detail={"from": previous.get(src.id), "to": grade, "detected": detected[src.id]},
            )
        rows = view.list_source_grades()
        return {"sources": [api.source_dict(s, project=view, grade_rows=rows) for s, _ in found]}

    @router.get("/sources/{name}/profile")
    def source_profile(name: str, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """A source's columns with their statistics, where each table came from and the
        concepts each column feeds (``ontology/web/source_profile_answer.py``). Works with
        ``ONTOLOGY_DATA_GRADES`` on or off; when off, raw sample values stay masked."""
        ctx.require("project.read")
        from ontology.web.source_profile_answer import profile_answer

        view = ctx.store
        source = api.source(name, project=view)
        if api.settings.data_grades:
            row = view.get_source_grade(source.id)
            grade = api.source_dict(
                source, project=view, grade_rows={source.id: row} if row else {}
            )["grade"]
            return profile_answer(api, view, source, grade=grade, grade_row=row)
        fallback = _profile_when_grades_off(api, view, source)
        return profile_answer(api, view, source, grade=None, grade_row=None, fallback=fallback)

    @router.delete("/sources/{name}")
    @management_route
    def delete_source(
        name: str, drop_db: bool = False, force: bool = False, ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        from ontology.structured.remove import RemoveError, remove_source

        ctx.require("sources.write")
        view = ctx.store
        source = api.source(name, project=view)
        if api.runs.active_source(source.name, project=view.id):
            raise ApiError(409, "run_active", f"source {name!r} has an active run")
        messages: list[str] = []
        try:
            remove_source(
                api.settings,
                view,
                source,
                drop_db=drop_db,
                force=force,
                notify=lambda m, _w: messages.append(mask(m)),
            )
        except RemoveError as exc:
            raise ApiError(409, "remove_failed", mask(str(exc))) from exc
        upload = api.uploads_root(view) / source.name
        if api._is_upload(source, view) and upload.is_dir():
            shutil.rmtree(upload, ignore_errors=True)
            messages.append("deleted the uploaded files")
        ctx.audit("source.delete", target=source.name, detail={"drop_db": drop_db})
        return {"removed": source.name, "messages": messages}

    # runs ---------------------------------------------------------------------------

    @router.post("/runs", status_code=202)
    @management_route
    def start_run(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        kind = body.get("kind") if isinstance(body, dict) else None
        ctx.require(run_permission(kind))
        try:
            req = RunIn.model_validate(body)
        except ValidationError as exc:
            raise ApiError(400, "invalid_request", _validation_text(exc)) from exc
        request = _job_request(api, req, ctx.store, ctx)
        from ontology import model_route
        from ontology.engine import runner

        def after_run(run_id: str) -> None:
            # grade routing refused a model call of the build (one audit row per run); a
            # candidate made under publish approval is scored (a worker runs the same hooks)
            runner.after_run(api, ctx, req.kind, run_id)

        try:
            run_id = api.runs.start(
                req.kind,
                WORKSPACE,
                runner.call_for(req.kind, request, api.settings, ctx.id),
                project=ctx.id,
                after=after_run,
                request=request,
            )
        except RunStartError as exc:
            refused = str(exc).split(":", 1)[0]
            # an under-cleared caller gets a fixed text: the error may name project content
            redact = content_redacted(api, ctx)
            if refused in model_route.REFUSAL_TYPES and req.kind in ("build", "apply"):
                # refused before any run row (the engine's preflight)
                grade = (
                    model_route.data_grade(ctx.store, api.settings)
                    if req.kind == "apply"
                    else model_route.project_grade(ctx.store, api.settings)
                )
                ctx.audit_refusal(api.settings, grade, refused, req.kind)
                raise ApiError(
                    403,
                    refused,
                    RUN_NOT_STARTED_TEXT if redact else mask(str(exc).split(":", 1)[1].strip()),
                    **model_route.refusal_error_fields(api.settings, grade),
                ) from exc
            code = {409: "run_active", 503: "backend_unavailable"}.get(
                exc.status, "run_not_started"
            )
            raise ApiError(
                exc.status, code, RUN_NOT_STARTED_TEXT if redact else mask(str(exc))
            ) from exc
        ctx.audit(
            "run.start",
            target=run_id,
            detail={
                k: v
                for k, v in req.model_dump().items()
                if v not in (None, False) and k != "sources"
            }
            | ({"sources": req.sources} if req.sources else {}),
        )
        if api.runs.queued_mode:
            return {"run_id": run_id, "status": "queued"}
        return {"run_id": run_id}

    @router.get("/runs")
    @management_route
    def list_runs(
        limit: int = Query(30, ge=1, le=200), ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        view = ctx.store
        names = {s.id: s.name for s in view.list_sources()}
        runs = view.list_runs(None, limit=limit)  # this project's runs only
        redact = content_redacted(api, ctx)
        return {"runs": [api.run_dict(r, names=names, project=view, redact=redact) for r in runs]}

    def _run(run_id: str, view: ProjectStore) -> Run:
        if not RUN_ID_RE.fullmatch(run_id):
            raise ApiError(400, "invalid_run_id", f"invalid run id {run_id!r}")
        run = view.get_run(run_id)  # another project's run reads as unknown
        if run is None:
            raise ApiError(404, "unknown_run", f"unknown run {run_id!r}")
        return run

    @router.get("/runs/{run_id}")
    @management_route
    def get_run(run_id: str, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        return api.run_dict(
            _run(run_id, ctx.store), project=ctx.store, redact=content_redacted(api, ctx)
        )

    @router.post("/runs/{run_id}/cancel", status_code=202)
    @management_route
    def cancel_run(run_id: str, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        run = _run(run_id, ctx.store)
        ctx.require(run_permission(run.kind))
        # shared mode: a run another process works on gets its cancel flag set in the store
        if run.status not in ACTIVE_RUN_STATUSES or not api.runs.cancel(run_id, project=ctx.id):
            raise ApiError(
                409,
                "not_cancellable",
                f"run {run_id} is not running in this service ({run.status})",
            )
        ctx.audit("run.cancel", target=run_id, detail={"kind": run.kind})
        return {"run_id": run_id, "cancel_requested": True}

    @router.get("/runs/{run_id}/events")
    @management_route
    async def run_events(
        run_id: str, request: Request, ctx: ProjectContext = Ctx
    ) -> EventSourceResponse:
        _run(run_id, ctx.store)
        redact = content_redacted(api, ctx)
        return EventSourceResponse(_events(api, run_id, request, ctx.store, redact=redact), ping=15)

    # review inbox, revisions, freshness (living ontology operations) --------------------

    def _review(call: Any) -> Any:
        from ontology.web.review import ReviewError

        try:
            return call()
        except ReviewError as exc:
            raise ApiError(exc.status, exc.error, exc.detail, **exc.extra) from exc

    @router.get("/review")
    def review(
        category: str | None = Query(None, max_length=40),
        status: str = Query("pending", max_length=20),
        page: int = Query(1, ge=1),
        size: int = Query(20, ge=1, le=100),
        sources: bool = False,
        ctx: ProjectContext = Ctx,
    ) -> dict[str, Any]:
        from ontology.web.review import CATEGORIES, STATUSES

        if category and category not in CATEGORIES:
            raise ApiError(
                400, "invalid_category", f"category must be one of {', '.join(CATEGORIES)}"
            )
        if status not in STATUSES:
            raise ApiError(400, "invalid_status", f"status must be one of {', '.join(STATUSES)}")
        inbox = api.inbox(sources=sources or category == "stale_sources", project=ctx.store)
        head = ctx.store.latest_snapshot(with_model=False)
        listing = inbox.listing(category=category, status=status, page=page, size=size)
        if inbox.model is not None and head is not None:
            from ontology.web import verified_api

            state = verified_api.state_for(api, ctx.store, inbox.model, head.revision)
            for item in listing["items"]:
                for part in (item.get("concept"), item.get("term")):
                    if part and part.get("node"):
                        part["human_verified"] = verified_api.compact(state.of_local(part["node"]))
        listing["items"] = [_shown_item(api, ctx, item) for item in listing["items"]]
        return {"revision": head.revision if head else None, **listing}

    @router.get("/review/pending-count")
    def review_pending_count(ctx: ProjectContext = Ctx) -> dict[str, Any]:
        listing = api.inbox(project=ctx.store).listing(
            category=None, status="pending", page=1, size=1
        )
        return {
            "pending": listing["counts"]["total"],
            "counts": listing["counts"],
            "unapplied": listing["unapplied"],
        }

    @router.post("/review/{item_id:path}/draft")
    async def review_draft(item_id: str, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """A first version of the definition of a ``df:`` item, from the chat model
        (``ontology/define.py``). Nothing is saved: the person edits and accepts it."""
        from starlette.concurrency import run_in_threadpool

        from ontology.ontology.define import draft
        from ontology.playground.llm import LLMError, llm_for

        ctx.require("review.decide")
        if not item_id.startswith("df:"):
            raise ApiError(400, "not_draftable", "only definitions (df:) items take a draft")
        inbox = await run_in_threadpool(lambda: api.inbox(project=ctx.store))
        item = _review(lambda: inbox.item(item_id))
        concept = item["concept"] or {}
        quotes = [str(e.get("quote") or "") for e in item.get("evidence") or []]
        from ontology import model_route

        grade = await run_in_threadpool(
            lambda: model_route.data_grade(ctx.store, api.settings) or None
        )
        try:
            found = await draft(
                llm_for(api.settings, grade=grade),
                inbox.model,
                concept.get("node", ""),
                concept,
                quotes,
            )
        except LLMError as exc:
            if exc.code in model_route.REFUSAL_TYPES:  # grade routing: audited, worded by the UI
                ctx.audit_refusal(api.settings, grade or "", exc.code, "draft")
                raise ApiError(
                    exc.status,
                    exc.code,
                    exc.message,
                    **model_route.refusal_error_fields(api.settings, grade or ""),
                ) from exc
            raise ApiError(exc.status, exc.code, exc.message) from exc
        if not found["text"]:
            raise ApiError(502, "empty_draft", "the model returned no definition")
        ctx.audit("review.draft", target=item_id[:300], detail={"model": found["model"]})
        return {"item": item_id, **found}

    @router.post("/review/{item_id:path}/decision")
    def review_decide(
        item_id: str, body: dict[str, Any], ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        from ontology.web.review import decide_item

        ctx.require("review.decide")
        try:
            req = DecisionIn.model_validate(body)
        except ValidationError as exc:
            raise ApiError(400, "invalid_request", _validation_text(exc)) from exc
        inbox = api.inbox(project=ctx.store)  # items and decisions of this project only
        decision = _review(
            lambda: decide_item(
                inbox,
                api.settings,
                item_id,
                decision=req.decision,
                relation=req.relation,
                term_id=req.term_id,
                note=req.note.strip(),
                decided_by=ctx.actor,
                text=req.text,
                drafted=req.drafted,
                audit=ctx.audit,
                user_id=ctx.user_id,
            )
        )
        item = {**inbox.items[item_id], "decision": decision.to_dict()}
        return {"item": _shown_item(api, ctx, item), "decision": decision.to_dict()}

    @router.delete("/review/{item_id:path}/decision")
    def review_undo(item_id: str, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        from ontology.web.review import undo_item

        ctx.require("review.decide")
        inbox = api.inbox(project=ctx.store)
        if not _review(lambda: undo_item(inbox, item_id, audit=ctx.audit, actor=ctx.actor)):
            raise ApiError(404, "no_decision", f"no decision on {item_id[:80]!r}")
        return {"removed": item_id}

    @router.get("/ontology/revisions")
    def ontology_revisions(
        limit: int = Query(50, ge=1, le=500), ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        from ontology.web.revisions import revision_list

        return {"revisions": revision_list(ctx.store, limit)}

    @router.get("/ontology/quality")
    def ontology_quality(
        revision: int | None = Query(None, ge=1), ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        """How complete the snapshot is: connected, defined, evidenced and grounded
        concepts, with the first ones that are not (``ontology/quality.py``)."""
        from ontology.ontology.quality import quality

        head, model = api.snapshot(revision, project=ctx.store)
        return {"revision": head.revision, **quality(model)}

    @router.get("/ontology/diff")
    def ontology_diff(
        from_: int | None = Query(None, alias="from", ge=1),
        to: int | None = Query(None, ge=1),
        ctx: ProjectContext = Ctx,
    ) -> dict[str, Any]:
        from ontology.web.revisions import diff

        view = ctx.store
        # the diff is for people reviewing: its default is the newest revision, a candidate
        # included (not the published one the other reads default to)
        new_head, new = api.snapshot(view.latest_revision() if to is None else to, project=view)
        if from_ is None:
            from_ = view.previous_revision(new_head.revision)
        old_head = old = None
        if from_ is not None:
            old_head, old = api.snapshot(from_, project=view)
        return {
            "from": from_,
            "to": new_head.revision,
            **diff(
                old,
                new,
                old_sources=old_head.sources if old_head else [],
                new_sources=new_head.sources,
            ),
        }

    @router.get("/sources/freshness")
    @management_route
    def sources_freshness(refresh: bool = False, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        rows, age = api.freshness(refresh, project=ctx.store)
        return {
            "sources": rows,
            "stale": sum(bool(r.get("stale")) for r in rows),
            "age_s": round(age, 1) if age is not None else None,
            "cache_s": FRESHNESS_CACHE_S,
            "computing": age is None,
        }

    # ontology (the latest snapshot) -----------------------------------------------------

    @router.get("/ontology")
    def ontology(
        revision: int | None = Query(None, ge=1), ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        body = ontology_summary(api, revision, project=ctx.store)
        # what made this revision (build | apply), so the UI does not call every one "built"
        run = ctx.store.get_run(body["run_id"]) if body.get("run_id") else None
        return {**body, "run_kind": run.kind if run is not None else None}

    @router.get("/ontology/graph")
    def ontology_graph(
        layer: str = "all",
        evidence: bool = False,
        revision: int | None = Query(None, ge=1),
        ctx: ProjectContext = Ctx,
    ) -> dict[str, Any]:
        from ontology.web.graph import LAYERS, max_nodes_from_env, to_view

        if layer not in LAYERS:
            raise ApiError(400, "invalid_layer", f"layer must be one of {', '.join(LAYERS)}")
        from ontology.web import verified_api

        head, model = api.snapshot(revision, project=ctx.store)
        cap = max_nodes_from_env()
        view = to_view(model, layer, evidence=evidence, max_nodes=cap)
        state = verified_api.state_for(api, ctx.store, model, head.revision)
        return {
            **view,
            "nodes": verified_api.mark_nodes(state, view["nodes"]),
            "revision": head.revision,
            "max_nodes": cap,
            "warnings": [],
        }

    @router.get("/ontology/graph/neighborhood")
    def ontology_graph_neighborhood(
        id: str = Query(..., min_length=1, max_length=500),  # noqa: A002 - the API's name
        depth: int = Query(1, ge=1, le=3),
        rel: str | None = Query(None, max_length=200),
        limit: int = Query(1500, ge=1, le=5000),
        revision: int | None = Query(None, ge=1),
        ctx: ProjectContext = Ctx,
    ) -> dict[str, Any]:
        """The exact neighbourhood of one node, also when ``/ontology/graph`` is truncated."""
        from ontology.web.graph import neighborhood, parse_rels

        try:
            rels = parse_rels(rel)
        except ValueError as exc:
            raise ApiError(400, "invalid_rel", str(exc)) from exc
        head, model = api.snapshot(revision, project=ctx.store)
        try:
            body = neighborhood(model, id, depth=depth, rels=rels, limit=limit)
        except KeyError:
            raise ApiError(404, "unknown_node", f"no graph node {id[:80]!r}") from None
        from ontology.web import verified_api

        state = verified_api.state_for(api, ctx.store, model, head.revision)
        return {
            **body,
            "nodes": verified_api.mark_nodes(state, body["nodes"]),
            "revision": head.revision,
            "warnings": [],
        }

    @router.get("/ontology/graph/tree")
    def ontology_graph_tree(
        group: str = "source",
        revision: int | None = Query(None, ge=1),
        ctx: ProjectContext = Ctx,
    ) -> dict[str, Any]:
        """The mind map hierarchy of the whole ontology (no node cap)."""
        from ontology.web.graph import TREE_GROUPS, graph_tree

        if group not in TREE_GROUPS:
            raise ApiError(400, "invalid_group", f"group must be one of {', '.join(TREE_GROUPS)}")
        head, model = api.snapshot(revision, project=ctx.store)
        from ontology.web import verified_api

        state = verified_api.state_for(api, ctx.store, model, head.revision)
        tree = verified_api.mark_tree(state, graph_tree(model, group))
        return {"group": group, "revision": head.revision, "tree": tree}

    @router.get("/ontology/concepts")
    def ontology_concepts(
        q: str = Query("", max_length=200),
        kind: str = Query("", max_length=40),
        origin: str = Query("", max_length=20),
        source: str = Query("", max_length=80),
        status: str = Query("", max_length=40),
        verified: str = Query("", max_length=10),
        page: int = Query(1, ge=1),
        size: int = Query(50, ge=1, le=200),
        revision: int | None = Query(None, ge=1),
        ctx: ProjectContext = Ctx,
    ) -> dict[str, Any]:
        return concept_listing(
            api,
            q=q,
            kind=kind,
            origin=origin,
            source=source,
            status=status,
            verified=verified,
            page=page,
            size=size,
            revision=revision,
            project=ctx.store,
        )

    @router.get("/ontology/trust")
    def ontology_trust(
        revision: int | None = Query(None, ge=1), ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        """How many concepts hold each trust status (the Overview's Trust card)."""
        return trust_summary(api, revision, project=ctx.store)

    @router.get("/ontology/concepts/{concept_id}")
    def ontology_concept(
        concept_id: str, revision: int | None = Query(None, ge=1), ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        return concept_body(api, concept_id, revision, project=ctx.store)

    # exports ----------------------------------------------------------------------------

    @router.get("/exports")
    def list_exports(ctx: ProjectContext = Ctx) -> dict[str, Any]:
        return {"exports": export_listing(api.settings, ctx.store)}

    # no collision with the route below: ``{rev}`` never holds a ``/``
    @router.get("/exports/{rev}.zip")
    def download_export_zip(rev: str, ctx: ProjectContext = Ctx) -> Response:
        """The whole revision folder as one zip (:func:`export_zip_response`). Sync, so
        the zipping runs in the threadpool."""
        ctx.require("exports.read")
        return export_zip_response(api.settings, rev, ctx.store)

    @router.get("/exports/{rev}/{file_path:path}")
    def download_export(
        rev: str, file_path: str, inline: bool = False, ctx: ProjectContext = Ctx
    ) -> Response:
        ctx.require("exports.read")
        rev = _export_dir(rev)
        if not _export_path_ok(file_path):
            raise ApiError(400, "invalid_path", "invalid export path")
        root = project_exports_dir(api.settings, ctx.store).resolve()
        candidate = (root / rev / unicodedata.normalize("NFC", file_path)).resolve()
        if candidate.is_file() and candidate.is_relative_to(root / rev):
            if inline:
                if candidate.stat().st_size > 5 * 1024 * 1024:
                    raise ApiError(413, "too_large", "file too large to preview")
                return Response(
                    candidate.read_text(encoding="utf-8", errors="replace"),
                    media_type="text/plain; charset=utf-8",
                )
            return FileResponse(candidate, filename=candidate.name)
        raise ApiError(404, "unknown_export", f"no export file {rev}/{file_path}")

    # sample sets ----------------------------------------------------------------------

    @router.get("/samples")
    def list_samples(ctx: ProjectContext = Ctx) -> list[dict[str, Any]]:
        from ontology import onboarding
        from ontology.ontology import evaluation

        def claims(name: str) -> int:
            """The labelled claims the set ships (0: none), for the Evaluation page's offer."""
            if name not in evaluation.SAMPLE_EVAL_SETS:
                return 0
            try:
                return len(evaluation.load_claims(evaluation.sample_path(name)))
            except (OSError, ValueError):
                return 0

        return [
            {**s, "eval_claims": claims(s["set"])}
            for s in onboarding.list_sample_sets(api.settings, ctx.store)
        ]

    @router.post("/samples/load")
    async def load_samples(request: Request, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("sources.write")
        try:
            body = await request.json()
        except ValueError as exc:
            raise ApiError(400, "invalid_body", "the body must be a JSON object") from exc
        if not isinstance(body, dict):
            raise ApiError(400, "invalid_body", "the body must be a JSON object")
        loaded = await anyio.to_thread.run_sync(_load_samples, api, body, ctx.store)
        await anyio.to_thread.run_sync(
            lambda: ctx.audit("samples.load", target=str(body.get("set") or "")[:100])
        )
        return loaded

    @router.post("/samples/try", status_code=202)
    async def try_samples(request: Request, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """One click from an empty project to a built sample ontology: register the set,
        load its evaluation set, start the build with recorded answers replayed
        (:mod:`ontology.web.providers.replay`; a miss is a live call)."""
        for permission in ("sources.write", "runs.start", "playground.manage"):
            ctx.require(permission)
        try:
            body = await request.json()
        except ValueError as exc:
            raise ApiError(400, "invalid_body", "the body must be a JSON object") from exc
        if not isinstance(body, dict):
            raise ApiError(400, "invalid_body", "the body must be a JSON object")
        target = str(body.get("set") or "")[:100]
        try:
            out = await anyio.to_thread.run_sync(_try_samples, api, body, ctx)
        except ApiError as exc:  # sources may be registered already: leave a trace
            code = exc.error
            await anyio.to_thread.run_sync(
                lambda: ctx.audit(
                    "samples.try", target=target, detail={"outcome": "failed", "error": code}
                )
            )
            raise
        await anyio.to_thread.run_sync(
            lambda: ctx.audit("samples.try", target=target, detail={"outcome": "started"})
        )
        return out

    # claim check (ontology/web/verify_api.py, extended with optional revision) ---------
    _add_verify_route(router, api, ctx_dep)
    from ontology.web import verified_api

    verified_api.add_routes(router, api, Ctx)

    # publish approval: state, publish, restore (ontology/web/publish_api.py) ------------
    from ontology.web.publish_api import add_publish_routes

    add_publish_routes(router, api, ctx_dep)

    # batch evaluation of the claim check (ontology/web/eval_api.py) --------------------
    from ontology.web.eval_api import add_eval_routes

    add_eval_routes(router, api, ctx_dep)

    # outside-agent tokens and usage (the agent surface itself: agent_api.install) ---------
    from ontology.web.agent_api import add_management_routes

    add_management_routes(router, api, ctx_dep)
    return router


# --- route bodies shared with the agent API (ontology/web/agent_api.py) -------------


def ontology_summary(
    api: Api, revision: int | None = None, *, project: ProjectStore | None = None
) -> dict[str, Any]:
    """``GET /api/ontology``: the snapshot's header, counts and alignment counts."""
    head, model = api.snapshot(revision, project=project)
    return {
        "revision": head.revision,
        "created_at": head.created_at,
        "run_id": head.run_id,
        "workspace": model.name,
        "base_iri": model.base,
        "sources": head.sources,
        "counts": head.counts,
        "alignment": model.alignment_counts,
    }


def _shown_item(api: Api, ctx: ProjectContext, item: dict[str, Any]) -> dict[str, Any]:
    """A review item as the caller may read it (:func:`ontology.web.review.present`)."""
    if item.get("category") != "feedback":
        return item
    from ontology.ontology import verified
    from ontology.web.review import present

    named = api.settings.accounts_enabled
    return present(
        item,
        reviewer=ctx.can("review.decide"),
        user_id=ctx.user_id,
        actor=ctx.actor,
        named=named,
        names=verified.user_names(ctx.store) if named else {},
    )


def concept_listing(
    api: Api,
    *,
    q: str = "",
    kind: str = "",
    origin: str = "",
    source: str = "",
    status: str = "",
    verified: str = "",
    page: int = 1,
    size: int = 50,
    revision: int | None = None,
    evidence: int = 0,
    project: ProjectStore | None = None,
) -> dict[str, Any]:
    """``GET /api/ontology/concepts``: the concept index filtered and paged. Every item
    carries its trust ``status`` (:mod:`ontology.ontology.trust`) and ``human_verified``
    (:mod:`ontology.ontology.verified`: who confirmed it, or null); *status* keeps the
    concepts of one trust status; *verified* ``yes`` keeps the ones a person confirmed,
    ``stale`` the ones whose confirmation needs another look; *evidence* > 0 adds up to
    that many ``evidence`` entries (document title and sha256, page, quote, verified)."""
    from ontology.ontology import trust
    from ontology.web import verified_api

    if verified not in ("", "yes", "stale"):
        raise ApiError(400, "invalid_verified", "verified must be yes or stale")

    if origin and origin not in ORIGINS:
        raise ApiError(400, "invalid_origin", f"origin must be one of {', '.join(ORIGINS)}")
    if status and status not in trust.STATUSES:
        raise ApiError(400, "invalid_status", f"status must be one of {', '.join(trust.STATUSES)}")
    head, model, index = api.concepts(revision, project=project)
    items = index.items
    needle = q.strip().casefold()
    if needle:
        items = [i for i in items if needle in i["_text"]]
    if kind:
        items = [i for i in items if i["kind"] == kind]
    if origin:
        items = [i for i in items if i["origin"] == origin]
    if source:
        items = [i for i in items if i["source"] == source]
    confirmed = trust.load_confirmed(api._view(project), head.revision)
    if status:
        items = [i for i in items if trust.concept_status(model, i["id"], confirmed) == status]
    state = verified_api.state_for(api, api._view(project), model, head.revision)
    if verified:
        want_stale = verified == "stale"
        items = [
            i
            for i in items
            if (m := state.of_local(i["id"])) is not None and m["stale"] == want_stale
        ]
    total = len(items)
    chunk = items[(page - 1) * size : page * size]

    def shown(i: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in i.items() if not k.startswith("_")}
        out["status"] = trust.concept_status(model, i["id"], confirmed)
        out["human_verified"] = verified_api.compact(state.of_local(i["id"]))
        if evidence > 0:
            out["evidence"] = trust.evidence_entries(model, i["id"])[:evidence]
        return out

    return {
        "revision": head.revision,
        "items": [shown(i) for i in chunk],
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, -(-total // size)),
    }


def trust_summary(
    api: Any, revision: int | None = None, project: ProjectStore | None = None
) -> dict[str, Any]:
    """``GET /api/ontology/trust``: the number of concepts per trust ``status`` of a
    revision (default: the latest), in the order of :data:`trust.STATUSES`."""
    from ontology.ontology import trust

    head, model, index = api.concepts(revision, project=project)
    confirmed = trust.load_confirmed(api._view(project), head.revision)
    by_status = dict.fromkeys(trust.STATUSES, 0)
    for item in index.items:
        by_status[trust.concept_status(model, item["id"], confirmed)] += 1
    from ontology.web import verified_api

    state = verified_api.state_for(api, api._view(project), model, head.revision)
    return {
        "revision": head.revision,
        "total": len(index.items),
        "by_status": by_status,
        # what a person confirmed (any trust status), and what needs another look
        "human_verified": state.counts(i["id"] for i in index.items),
    }


def concept_body(
    api: Api,
    concept_id: str,
    revision: int | None = None,
    *,
    project: ProjectStore | None = None,
) -> dict[str, Any]:
    """``GET /api/ontology/concepts/{id}``: relations, evidence, alignments, decisions."""
    from ontology.ontology import trust
    from ontology.web.concept_decisions import concept_decisions
    from ontology.web.concepts import concept_detail

    if not CONCEPT_ID_RE.fullmatch(concept_id):
        raise ApiError(400, "invalid_concept_id", f"invalid concept id {concept_id!r}")
    view = api._view(project)
    pointer = view.get_publish_state()  # one read of the published pointer for the request
    head, model, index = api.concepts(revision, project=project, pointer=pointer)
    detail = concept_detail(model, concept_id, index)
    if detail is None:
        raise ApiError(404, "unknown_concept", f"unknown concept {concept_id!r}")
    status = trust.concept_status(model, concept_id, trust.load_confirmed(view, head.revision))
    decisions = concept_decisions(view, concept_id)
    if pointer[0]:
        # a decision applied into a newer revision is that revision's: a reader of an older
        # (published) one is not told that the newer revision exists, so it shows as still
        # pending (an apply cannot be inferred from it)
        decisions = [
            {**d, "applied_revision": None}
            if d["applied_revision"] is not None and d["applied_revision"] > head.revision
            else d
            for d in decisions
        ]
    from ontology.ontology import verified as verified_
    from ontology.web import verified_api

    state = verified_api.state_for(api, view, model, head.revision)
    kind = verified_.kind_of(model, concept_id)
    detail = {
        **detail,
        "relations": [
            {**r, "human_verified": verified_api.compact(state.of("relation", r["id"]))}
            for r in detail["relations"]
        ],
    }
    return {
        "revision": head.revision,
        **detail,
        "status": status,
        "subject_kind": kind,
        "human_verified": state.of(kind, concept_id) if kind else None,
        "decisions": decisions,
        # counts only: an agent's proposal is never read as evidence
        **view.agent_proposals().concept_counts(concept_id),
    }


def export_listing(settings: Settings, project: Any) -> list[dict[str, Any]]:
    """``GET /api/exports``: the revision folders of *project* (a project view, row or
    slug: ``exports/<slug>/``), newest first, with their files."""
    root = project_exports_dir(settings, project)
    folders = (
        sorted(
            (
                p
                for p in root.iterdir()
                # a symlinked folder is refused by the downloads, so it is not listed
                if p.is_dir() and not p.is_symlink() and EXPORT_DIR_RE.fullmatch(p.name)
            ),
            key=lambda p: int(p.name[1:]),
            reverse=True,
        )
        if root.is_dir()
        else []
    )
    out = []
    for folder in folders:
        files = [{"name": n, "bytes": f.stat().st_size} for n, f in _export_files(folder)]
        dirs: dict[str, dict[str, Any]] = {}
        for f in files:
            head, sep, rest = f["name"].partition("/")
            if sep:
                entry = dirs.setdefault(head, {"name": head, "files": [], "bytes": 0})
                entry["files"].append(rest)
                entry["bytes"] += f["bytes"]
        out.append(
            {
                "revision": int(folder.name[1:]),
                "dir": folder.name,
                "created_at": _iso(folder.stat().st_mtime),
                "files": files,
                #: the sub-folders (upstream/, ossie/, okf/) with their files
                "dirs": [dirs[k] for k in sorted(dirs)],
            }
        )
    return out


def export_zip_response(
    settings: Settings, rev: str, project: Any, *, only_revisions: set[int] | None = None
) -> Response:
    """``GET /api/exports/{rev}.zip``: the whole revision folder as one zip, exactly the
    files :func:`export_listing` lists, under ``r0003/``. Blocking: call it from a sync
    route or a worker thread."""
    rev = _export_dir(rev)
    folder = project_exports_dir(settings, project).resolve() / rev
    if not folder.is_dir() or folder.is_symlink():
        raise ApiError(404, "unknown_export", f"no export {rev}")
    if only_revisions is not None and int(rev[1:]) not in only_revisions:
        # outside agents (publish approval on): an unpublished revision's export is not there
        raise ApiError(404, "unknown_export", f"no export {rev}")
    # A re-export of the same revision swaps the folder by rename (export_job._install):
    # a zip that straddles the swap would mix old and new files, so it is built again.
    for _attempt in range(2):
        spool = tempfile.SpooledTemporaryFile(max_size=EXPORT_ZIP_SPOOL_BYTES)
        try:
            before = folder.stat().st_ino
            with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as zf:
                for name, path in _export_files(folder):
                    zf.write(path, f"{rev}/{unicodedata.normalize('NFC', name)}")
            if folder.stat().st_ino == before:
                break
        except FileNotFoundError:
            pass
        except BaseException:
            spool.close()
            raise
        spool.close()
    else:
        raise ApiError(409, "export_changed", f"export {rev} changed while zipping: retry")
    size = spool.tell()
    spool.seek(0)

    def chunks():
        try:
            while block := spool.read(1024 * 1024):
                yield block
        finally:
            spool.close()

    return StreamingResponse(
        chunks(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="ontology-{rev}.zip"',
            "Content-Length": str(size),
        },
        # a client that hangs up mid-stream never finishes the generator
        background=BackgroundTask(spool.close),
    )


def _load_samples(api: Api, body: dict[str, Any], view: ProjectStore) -> dict[str, Any]:
    """Register a sample set's sources in project *view* exactly like ``ontology
    demo``."""
    from ontology import onboarding
    from ontology.engine.jobs import JobError
    from ontology.structured.loaders import LoadError
    from ontology.structured.remove import RemoveError

    name = body.get("set") if isinstance(body, dict) else None
    if not isinstance(name, str) or name not in onboarding.SAMPLE_SETS:
        raise ApiError(
            400,
            "unknown_sample_set",
            f"unknown sample set {name!r} (choose one of: {', '.join(onboarding.SAMPLE_SETS)})",
        )
    replace = body.get("replace", False)
    if not isinstance(replace, bool):
        raise ApiError(400, "invalid_body", "'replace' must be true or false")
    busy_text = "a build or export is running: load the samples when it has finished"
    try:  # held while registering: no run may start in between
        api.runs.claim_idle(WORKSPACE, "samples")
    except RunStartError as exc:
        raise ApiError(409, "run_active", busy_text) from exc
    try:
        if api.store.active_runs():  # a CLI run (of any project: the claim is global)
            raise ApiError(409, "run_active", busy_text)
        messages: list[str] = []
        try:
            registered = onboarding.register_sample_set(
                api.settings,
                view,
                name,
                notify=lambda m: messages.append(mask(m)),
                replace=replace,
            )
        except onboarding.SampleConflict as exc:
            raise ApiError(
                409,
                "sample_conflict",
                mask(f'{exc}; send "replace": true to replace them'),
                conflicts=[{k: mask(str(v)) for k, v in c.items()} for c in exc.conflicts],
            ) from exc
        except onboarding.SampleSetError as exc:
            raise ApiError(400, "unknown_sample_set", mask(str(exc))) from exc
        except (RemoveError, LoadError, JobError, ValueError) as exc:
            raise ApiError(409, "samples_not_loaded", mask(str(exc))) from exc
    finally:
        api.runs.release_idle(WORKSPACE)
    return {
        "set": name,
        "sources": [
            {**api.source_dict(src, project=view), "action": action} for src, action in registered
        ],
        "messages": messages,
    }


def _fresh_for_sample(api: Api, view: ProjectStore, name: str) -> bool:
    """Empty, or left by an earlier ``samples/try`` that registered the set but failed to
    start the build (the global build gate was taken between the two steps): every source is
    one of the set's own, as registered, nothing was built, and nothing runs. A retry then
    works instead of dead-ending on ``project_not_empty``."""
    from ontology import onboarding

    sources = view.list_sources()
    if not sources:
        return True
    samples = {s.name: s for s in onboarding.sample_sources(api.settings, name)}
    if any(
        src.name not in samples or not onboarding.is_registered(view, samples[src.name])
        for src in sources
    ):
        return False
    return (
        view.latest_revision() is None
        and api.runs.busy(project=view.id) is None
        and not api.store.active_runs()
        and not any(r.status == "succeeded" for r in view.list_runs(limit=200))
    )


def _try_samples(api: Api, body: dict[str, Any], ctx: ProjectContext) -> dict[str, Any]:
    """The body of ``POST /samples/try`` (blocking). Checks first, so a refusal changes
    nothing: a known set with an evaluation set, a chat provider that can answer (a replay
    miss is a live call), an empty project."""
    from ontology import onboarding
    from ontology.ontology import evaluation as core
    from ontology.web.providers.router import Registry

    view = ctx.store
    name = body.get("set")
    if not isinstance(name, str) or name not in onboarding.SAMPLE_SETS:
        raise ApiError(
            400,
            "unknown_sample_set",
            f"unknown sample set {name!r} (choose one of: {', '.join(onboarding.SAMPLE_SETS)})",
        )
    if name not in core.SAMPLE_EVAL_SETS:
        raise ApiError(400, "unknown_sample_set", f"sample set {name!r} has no evaluation set")
    try:
        status = (api.providers or Registry(api.settings)).status()
    except Exception as exc:  # noqa: BLE001 - reported as a refusal, not a crash
        raise ApiError(
            409, "provider_not_ready", f"the chat provider cannot be checked ({type(exc).__name__})"
        ) from exc
    if not status.ok:
        raise ApiError(
            409,
            "provider_not_ready",
            mask(status.detail or f"the chat provider {status.name} is not ready"),
            remedy=mask(status.remedy) if status.remedy else "uv run onto doctor",
        )
    if not _fresh_for_sample(api, view, name):
        raise ApiError(
            409,
            "project_not_empty",
            "the project already has sources: try the sample on an empty one",
        )
    loaded = _load_samples(api, {"set": name}, view)  # 409 run_active while a build runs
    claims = core.load_claims(core.sample_path(name))
    made = view.evaluation().import_items(claims, ctx.actor)
    added = {"added": made["added"], "skipped": made["skipped"]}
    from ontology.engine import runner

    request = _job_request(api, RunIn(kind="build"), view, ctx, replay=name)
    try:
        run_id = api.runs.start(
            "build",
            WORKSPACE,
            runner.call_for("build", request, api.settings, ctx.id),
            project=ctx.id,
            request=request,
        )
    except RunStartError as exc:
        code = {409: "run_active", 503: "backend_unavailable"}.get(exc.status, "run_not_started")
        raise ApiError(exc.status, code, mask(str(exc))) from exc
    ctx.audit("run.start", target=run_id, detail={"kind": "build", "replay": name})
    return {"run_id": run_id, "set": name, "sources": loaded["sources"], "eval": added}


def _validation_text(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'body'}: {e['msg']}" for e in exc.errors()
        )[:600]
    return str(exc)[:600]


def _add_locator(api: Api, body: SourceIn, view: ProjectStore) -> dict[str, Any]:
    validate_name(body.name, body.kind)
    try:  # a sample load holds the workspace: it may remove a source of this name
        api.runs.claim(body.name, "register", project=view.id)
    except RunStartError as exc:
        raise ApiError(409, "busy", f"{exc}; try again when it has finished") from exc
    try:
        source = _add_locator_claimed(api, body, view)
    finally:
        api.runs.release(body.name, project=view.id)
    return api.source_dict(source, project=view)


def _add_locator_claimed(api: Api, body: SourceIn, view: ProjectStore) -> Any:
    from ontology.engine.extract import ensure_documents_source
    from ontology.structured import pipeline
    from ontology.structured.loaders import LoadError

    if view.get_source(body.name):
        raise ApiError(409, "source_exists", f"source {body.name!r} already exists")
    try:
        if body.kind == "documents":
            path = Path(body.locator).expanduser()
            if not path.is_absolute():
                raise ApiError(400, "invalid_locator", "use an absolute path")
            if not path.exists():
                raise ApiError(400, "invalid_locator", f"no such file or directory: {path}")
            source = ensure_documents_source(view, body.name, path, body.recursive)
        else:
            if body.kind == "files" and not Path(body.locator).expanduser().is_absolute():
                raise ApiError(400, "invalid_locator", "use an absolute path")
            source = pipeline.add_source(
                view, body.locator, name=body.name, kind=body.kind, recursive=body.recursive
            )
    except (LoadError, ValueError) as exc:
        raise ApiError(400, "invalid_source", mask(str(exc))) from exc
    return source


async def _add_upload(api: Api, form: Any, view: ProjectStore) -> dict[str, Any]:
    name = str(form.get("name") or "")
    kind = str(form.get("kind") or "")
    if kind not in ("files", "documents"):
        raise ApiError(400, "invalid_kind", "uploads need kind files or documents")
    validate_name(name, kind)
    from ontology.store.db import SourceBusy

    try:
        # concurrent uploads of the same name in the project: 409
        api.runs.claim(name, "upload", project=view.id)
    except RunStartError as exc:
        raise ApiError(409, "source_busy", str(exc)) from exc
    token: str | None = None
    if not api.runs.shared:  # shared mode: the claim is itself a lease row (other processes see it)
        try:
            # the store lease also excludes CLI runs / removals of the same name
            token = await anyio.to_thread.run_sync(
                lambda: view.acquire_leases([name], "upload", ttl=3600.0)
            )
        except SourceBusy as exc:
            api.runs.release(name, project=view.id)
            raise ApiError(409, "source_busy", str(exc)) from exc
    try:
        return await _add_upload_claimed(api, form, name, kind, view)
    finally:
        if token is not None:
            await anyio.to_thread.run_sync(view.release_lease, token)
        api.runs.release(name, project=view.id)


async def _add_upload_claimed(
    api: Api, form: Any, name: str, kind: str, view: ProjectStore
) -> dict[str, Any]:
    from ontology.structured import pipeline
    from ontology.structured.loaders import SUPPORTED_SUFFIXES, LoadError
    from ontology.unstructured.readers import SUPPORTED_EXTENSIONS

    if view.get_source(name):
        raise ApiError(409, "source_exists", f"source {name!r} already exists")
    uploads = [f for f in form.getlist("files") if isinstance(f, UploadFile)]
    if not uploads:
        raise ApiError(400, "no_files", "add at least one file (field 'files')")
    allowed = SUPPORTED_SUFFIXES if kind == "files" else SUPPORTED_EXTENSIONS
    names: list[str] = []
    for f in uploads:
        fname = f.filename or ""
        # a bare file name only: no directories, no hidden files, no "..": the upload
        # folder is the only place anything is written
        if not FILE_NAME_RE.fullmatch(fname) or fname.startswith(".") or fname != fname.strip():
            raise ApiError(400, "invalid_file_name", f"invalid file name {f.filename!r}")
        if Path(fname).suffix.lower() not in allowed:
            raise ApiError(
                400,
                "unsupported_file",
                f"unsupported file type {fname!r} (supported: {', '.join(sorted(allowed))})",
            )
        if fname.casefold() in (n.casefold() for n in names):
            raise ApiError(400, "duplicate_file", f"duplicate file name {fname!r}")
        names.append(fname)
    target = api.uploads_root(view) / name
    if target.exists():  # left behind by an earlier failed upload (no source row)
        shutil.rmtree(target)
    target.mkdir(parents=True)
    limit, total = upload_limit_bytes(), 0
    try:
        for f, fname in zip(uploads, names, strict=True):
            with (target / fname).open("wb") as out:
                while chunk := await f.read(1024 * 1024):
                    total += len(chunk)
                    if total > limit:
                        raise ApiError(
                            413,
                            "too_large",
                            f"upload exceeds {limit // (1024 * 1024)} MB (ONTOLOGY_UPLOAD_MAX_MB)",
                        )
                    out.write(chunk)

        def register() -> Source:
            from ontology.engine.extract import ensure_documents_source

            if kind == "documents":
                return ensure_documents_source(view, name, target, False)
            return pipeline.add_source(view, str(target), name=name, kind="files")

        try:
            source = await anyio.to_thread.run_sync(register)
        except (LoadError, ValueError) as exc:
            raise ApiError(400, "invalid_source", mask(str(exc))) from exc
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return {**api.source_dict(source, project=view), "files": names}


def _export_dir(rev: str) -> str:
    """``3`` or ``r0003`` -> the export folder name ``r0003``; else 400 ``invalid_path``."""
    if rev.isdigit() and not (rev.isascii() and len(rev) <= 12):
        # "²" or "٣" pass isdigit(); int() refuses the first and a 5000-digit number
        raise ApiError(400, "invalid_path", "invalid export path")
    if rev.isdigit():
        from ontology.engine.export_job import revision_dir_name

        rev = revision_dir_name(int(rev))
    if not EXPORT_DIR_RE.fullmatch(rev):
        raise ApiError(400, "invalid_path", "invalid export path")
    return rev


def _export_files(folder: Path) -> list[tuple[str, Path]]:
    """``(relative name, path)`` of the files in an export folder, sorted by name: plain
    paths (:func:`_export_path_ok`) whose target stays inside the folder, so a symlink
    pointing elsewhere is neither listed nor zipped (the download refuses it as well)."""
    real = folder.resolve()
    found = []
    for f in folder.rglob("*"):
        name = f.relative_to(folder).as_posix()
        if f.is_file() and _export_path_ok(name) and f.resolve().is_relative_to(real):
            found.append((name, f))
    return sorted(found, key=lambda item: item[0])


def _export_path_ok(path: str) -> bool:
    """A file path inside an export folder: at most :data:`EXPORT_PATH_DEPTH` plain
    segments (``upstream/...``, ``ossie/...``, ``okf/concepts/...``)."""
    parts = unicodedata.normalize("NFC", path).split("/")
    return 1 <= len(parts) <= EXPORT_PATH_DEPTH and all(EXPORT_FILE_RE.fullmatch(p) for p in parts)


def run_permission(kind: Any) -> str:
    """The project permission starting or cancelling a run of *kind* needs."""
    return {"apply": "review.apply"}.get(kind, "runs.start")


def _job_request(
    api: Api,
    req: RunIn,
    view: ProjectStore,
    creator: ProjectContext | None = None,
    *,
    replay: str | None = None,
) -> dict[str, Any]:
    """The run described as data (:func:`ontology.engine.runner.request_of`), after
    validating the request; the run manager (or a worker) rebuilds the call from it. The
    job gets project *view* over the manager's (tracking) store. *creator* (the request's
    context) is recorded on the snapshot a build or apply makes, and kept to audit as."""
    from ontology.engine import runner

    who: dict[str, Any] = (
        {
            "created_by": creator.actor,
            "created_by_user_id": creator.user_id,
            "requester": runner.requester_of(creator),
        }
        if creator is not None
        else {}
    )
    if req.force and req.kind != "apply":
        raise ApiError(400, "invalid_request", "`force` is for apply runs only")
    if req.kind == "build":
        sources = [api.source(n, project=view).name for n in req.sources] if req.sources else None
        if not view.list_sources():
            raise ApiError(400, "no_sources", "no sources: add one first")
        return runner.request_of("build", sources=sources, resume=req.resume, replay=replay, **who)
    if req.kind == "apply":
        if req.sources or req.resume or req.revision or req.format:
            raise ApiError(400, "invalid_request", "apply takes only `force`")
        if view.latest_revision() is None:  # apply works on the latest revision, not the served
            raise ApiError(404, "no_snapshot", "no ontology yet: run a build (`onto build`)")
        return runner.request_of("apply", force=req.force, **who)
    if req.sources or req.resume:
        raise ApiError(400, "invalid_request", "export takes only `revision` and `format`")
    api.snapshot(req.revision, project=view)  # 404 before a thread starts
    return runner.request_of(
        "export", revision=req.revision, format=req.format or "all", requester=who.get("requester")
    )


async def _events(
    api: Api,
    run_id: str,
    request: Request,
    view: ProjectStore | None = None,
    *,
    redact: bool = False,
):
    """SSE (*redact*: no ``log`` events, no step details, a fixed error code): ``log`` (one line; its id is the byte offset after it, so a reconnect with
    ``Last-Event-ID`` resumes there), ``step`` / ``progress`` / ``status`` on change, ``end``."""
    try:
        offset = max(0, int(request.headers.get("last-event-id") or 0))
    except ValueError:
        offset = 0
    from ontology.web import runlog

    log_reader = runlog.open_reader(api.settings, api.store, run_id, offset)
    last_steps: dict[str, str] = {}
    last_progress: Any = None
    last_status: str | None = None
    finished_at: float | None = None

    next_stale_check = 0.0
    view = api._view(view)

    def snapshot() -> tuple[Run | None, dict[str, Any]]:
        nonlocal next_stale_check
        run = view.get_run(run_id)
        if (
            run is not None
            and run.status in ACTIVE_RUN_STATUSES
            and not api.runs.is_managed(run_id)
            and time.monotonic() >= next_stale_check
        ):
            # a run whose owner died never changes status by itself: reap it, so `end` comes
            next_stale_check = time.monotonic() + SSE_STALE_CHECK_S
            from ontology.engine import jobs

            reason = jobs.stale_reason(api.store, run)
            if reason is not None and jobs.reap_run(api.store, run, reason):
                run = view.get_run(run_id)
        return run, (
            api.step_state(run, project=view, redact=redact)
            if run
            else {"steps": [], "progress": {}}
        )

    def read_lines(final: bool = False):
        """New complete lines (all of them, and the trailing partial one, when *final*)."""
        return log_reader.read(final)

    def log_event(pos: int, raw: bytes) -> dict[str, str]:
        return {"event": "log", "id": str(pos), "data": mask(raw.decode("utf-8", errors="replace"))}

    while True:
        if await request.is_disconnected():
            return
        run, state = await anyio.to_thread.run_sync(snapshot)
        finished = run is None or run.status not in ACTIVE_RUN_STATUSES
        for pos, raw in [] if redact else read_lines():
            yield log_event(pos, raw)
        for step in state["steps"]:
            if last_steps.get(step["name"]) != step["status"]:
                last_steps[step["name"]] = step["status"]
                yield {"event": "step", "data": json.dumps(step, ensure_ascii=False, default=str)}
        if state["progress"] != last_progress:
            last_progress = state["progress"]
            yield {"event": "progress", "data": json.dumps(last_progress)}
        if run is not None and run.status != last_status:
            last_status = run.status
            yield {
                "event": "status",
                "data": json.dumps(
                    {
                        "status": run.status,
                        "error": (RUN_ERROR_REDACTED if run.error else run.error)
                        if redact
                        else mask(run.error),
                    },
                    ensure_ascii=False,
                ),
            }
        if not finished:
            finished_at = None
        elif finished_at is None:
            finished_at = time.monotonic()
        if (
            finished
            and not api.runs.is_managed(run_id)
            and (log_reader.closed or time.monotonic() - (finished_at or 0) >= runlog.CLOSE_WAIT_S)
        ):
            # the run thread may have written its last lines after the read above; in the
            # store a finished run's stream ends only once the writer's closing marker was
            # read (or its writer is presumed dead after CLOSE_WAIT_S)
            for pos, raw in [] if redact else read_lines(final=True):
                yield log_event(pos, raw)
            yield {"event": "end", "data": json.dumps({"status": last_status})}
            return
        await asyncio.sleep(SSE_POLL_S)


def install(app: FastAPI, settings: Settings, runs: RunManager | None = None) -> Api:
    """Mount the API, its error handlers and the static UI on *app*."""
    from fastapi.exception_handlers import request_validation_exception_handler
    from fastapi.responses import RedirectResponse

    api = Api(settings, runs)
    app.state.api = api
    app.include_router(build_router(api))
    from ontology.web import playground_api

    playground_api.install(app, api)
    from ontology.web import settings_api

    settings_api.install(app, api)
    from ontology.web import agent_api

    agent_api.install(app, api)
    from ontology.web import auth

    # /api/auth/* and /auth/magic/*: behind the same host and cross-origin checks below
    # (they are what stops login CSRF)
    auth.install(app, api)

    @app.middleware("http")
    async def _local_only(request: Request, call_next):
        # The service has no auth and listens on 127.0.0.1 only. Refuse what a web page on
        # another origin could still send: requests with a foreign Host (DNS rebinding) and
        # cross-origin state changes (a form POST needs no CORS preflight). That covers
        # every route -- the API, the /ingest shims (POST /ingest/delete tears a graph
        # down) and the /v1 passthrough -- except the health probes. Upstream (Host
        # 127.0.0.1:7800, no Origin) and curl/CLI clients pass.
        if guarded_path(request.url.path):
            host = host_name(request.headers.get("host") or "")
            if host in settings.tailscale_hosts:
                # Only tailscaled (`tailscale serve`) delivers this Host to 127.0.0.1, and it
                # adds the identity header for tailnet clients only -- never for Funnel.
                refusal = tailscale_refusal(
                    settings,
                    request.headers.get(TAILSCALE_LOGIN_HEADER),
                    funnel=TAILSCALE_FUNNEL_HEADER in request.headers,
                )
                if refusal:
                    return JSONResponse(
                        {"error": refusal[0], "detail": refusal[1]}, status_code=403
                    )
            elif host not in LOCAL_HOSTS:
                return JSONResponse(
                    {
                        "error": "forbidden_host",
                        "detail": "the API answers on 127.0.0.1/localhost only",
                    },
                    status_code=403,
                )
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                origin = request.headers.get("origin")
                site = request.headers.get("sec-fetch-site", "")
                same = (
                    origin is None
                    or urlsplit(origin).netloc.lower()
                    == (request.headers.get("host") or "").lower()
                )
                # the SAML assertion consumer service is the one POST that arrives cross-site
                # by design (the IdP's page posts the form): exact path, POST, SAML mode only;
                # the host check above still applies and the route checks the binding cookie,
                # InResponseTo and the single-use state itself
                acs = (
                    request.method == "POST"
                    and settings.sso_mode == "saml"
                    and request.url.path == "/api/auth/sso/acs"
                )
                if not acs and (not same or site == "cross-site"):
                    return JSONResponse(
                        {"error": "cross_origin", "detail": "cross-origin requests are refused"},
                        status_code=403,
                    )
        # accounts on: sign-in required everywhere but the public paths; /v1 and /ingest
        # only for the local engine, the CLI or an admin (auth.engine_refusal)
        if settings.accounts_enabled and not _is_public_extra_path(request.url.path):
            refused = await anyio.to_thread.run_sync(auth.engine_refusal, api, request)
            if refused is not None:
                return refused
        return await call_next(request)

    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            {"error": exc.error, "detail": exc.detail, **exc.extra}, status_code=exc.status
        )

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> Response:
        if request.url.path.startswith(PREFIX):
            detail = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
            )[:600]
            return JSONResponse({"error": "invalid_request", "detail": detail}, status_code=400)
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        import logging

        logging.getLogger("ontology.web").error(
            "%s %s failed", request.method, request.url.path, exc_info=exc
        )
        return JSONResponse(
            {"error": "internal_error", "detail": f"{type(exc).__name__} (see service.log)"},
            status_code=500,
        )

    install_ui(app, public_url=settings.public_url)
    install_site(app)

    @app.get("/", include_in_schema=False)
    def _root() -> RedirectResponse:
        return RedirectResponse("/ui/")

    return api


def _is_public_extra_path(path: str) -> bool:
    """Machine-readable discovery and local site preview routes (no tenant data)."""
    if ".." in path.split("/"):
        return False
    if path in ("/llms.txt", "/.well-known/mcp", "/site", "/site/"):
        return True
    return path.startswith(("/site/", "/_site/"))


class _VerifyRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statement: str = Field(min_length=1, max_length=500)
    concept_ids: list[str] = Field(default_factory=list, max_length=50)
    revision: int | None = Field(default=None, ge=1)


def _add_verify_route(router: APIRouter, api: Api, ctx_dep: Any) -> None:
    """``POST /verify`` over :func:`ontology.web.verify_api.verify_claim`, with optional
    ``revision`` so ``onto verify --revision N`` works on the console surface too."""
    from ontology.web import verify_api
    from ontology.web.projects import allowed_when_archived

    Ctx = Depends(ctx_dep)  # noqa: N806
    rate = getattr(api, "_verify_rate", None)
    if rate is None:
        rate = api._verify_rate = verify_api.UserRate()

    @router.post("/verify")
    @allowed_when_archived
    def verify(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        """Check one claim against the project's evidence (read-only; sync: threadpool)."""
        ctx.require("project.read")
        try:
            req = _VerifyRequestIn.model_validate(body)
        except ValidationError as exc:
            raise ApiError(400, "invalid_request", _validation_text(exc)) from exc
        wait = rate.retry_after(str(ctx.user_id or ctx.actor))
        if wait is not None:
            raise ApiError(
                429,
                "rate_limited",
                f"at most {verify_api.rate_per_min()} claim checks a minute",
                retry_after=wait,
            )
        try:
            found = verify_api.verify_claim(
                api, ctx.store, req.statement, req.concept_ids, req.revision
            )
        except verify_api.VerifyError as exc:
            raise ApiError(exc.status, exc.code, exc.message) from exc
        if found.get("reason") == "model_not_allowed":
            from ontology import model_route

            grade = model_route.data_grade(ctx.store, api.settings, revision=found.get("revision"))
            ctx.audit_refusal(api.settings, grade, "model_not_allowed", "verify")
        ctx.audit(
            "claim.verify",
            detail={"verdict": found["verdict"], "model_called": found["model_called"]},
        )
        return found


#: One lock per source for the lazy profile below, so concurrent first opens of a source
#: read and profile its files once.
_PROFILE_LOCKS: dict[str, threading.Lock] = {}
_PROFILE_LOCKS_GUARD = threading.Lock()


def _profile_lock(source_id: str) -> threading.Lock:
    with _PROFILE_LOCKS_GUARD:
        return _PROFILE_LOCKS.setdefault(source_id, threading.Lock())


def _files_as_loaded(
    view: ProjectStore, source: Source, stamp: str | None
) -> list[Path] | Literal["changed", "unknown"]:
    """The files of *source* when they are still the ones its latest successful load read
    (same set as the load's manifest, none modified since its stamp), ``"changed"`` when
    they are not, and ``"unknown"`` when no manifest says what that load read."""
    from ontology.structured import pipeline
    from ontology.web import freshness

    manifest = view.get_file_manifest(source.id) or {}
    if not stamp or not any(
        isinstance(t, dict) and t.get("source_file") for t in manifest.values()
    ):
        return "unknown"
    if freshness._files_reasons(view, source, stamp):
        return "changed"
    return pipeline.files_locator(source).files()


def _profile_when_grades_off(api: Api, view: ProjectStore, source: Source) -> dict[str, Any] | None:
    """With ``ONTOLOGY_DATA_GRADES=0`` builds store no profile, so the first
    ``GET /sources/{name}/profile`` of a built source takes one. Never raises. Returns what
    the answer should use when the store has no current profile, else ``None``:

    - a files source whose files are still the loaded ones is profiled once (under a
      per-source lock), stored and stamped with that load: ``None``;
    - files that changed since the load are never profiled as if they were the built data:
      ``{"unavailable": "stale"}``;
    - otherwise (a database source, a load without a manifest, a failed read) the column
      names come from the served snapshot and are *not* stored, so they follow every
      rebuild: ``{"profile": None, "lineage": {...}}``."""
    if source.kind == "documents" or not source.catalog_database_id:
        return None
    from ontology import source_profiles

    def current() -> bool:
        stored = view.get_source_profile(source.id)
        return stored is not None and not source_profiles.is_stale(
            stored, view.get_file_manifest_stamp(source.id)
        )

    if current():
        return None
    if source.kind == "files":
        with _profile_lock(source.id):
            if current():  # another request took it while this one waited
                return None
            stamp = view.get_file_manifest_stamp(source.id)
            try:
                files = _files_as_loaded(view, source, stamp)
            except Exception:  # noqa: BLE001 - best-effort lazy profile
                files = "unknown"
            if files == "changed":
                return {"unavailable": "stale"}
            if files and files != "unknown":
                try:
                    import duckdb

                    from ontology.structured import loaders

                    duck = duckdb.connect()
                    try:
                        plans = loaders.read_tables(files, duck, [])
                        profile, lineage = source_profiles.profile_tables(plans, duck)
                    finally:
                        duck.close()
                    # The files may have changed while they were being read: what was just
                    # profiled is then not the built data, and nothing is stored.
                    if (
                        view.get_file_manifest_stamp(source.id) != stamp
                        or _files_as_loaded(view, source, stamp) != files
                    ):
                        return {"unavailable": "stale"}
                    if source_profiles.record(view, source.id, profile, lineage, what=source.name):
                        source_profiles.stamp(view, source.id, stamp, what=source.name)
                        return None
                except Exception:  # noqa: BLE001 - best-effort lazy profile
                    pass
    # The lock above is per process: with several API processes two of them may profile
    # the same source once each, which stores the same answer twice and nothing else.
    try:
        _, model = api.snapshot(project=view)
    except ApiError:
        return None
    tables: dict[str, dict[str, Any]] = {}
    prefix = "public." if source.kind != "database" else ""
    origin_kind = "table" if source.kind == "database" else "file"
    for p in model.properties.values():
        if p.owner != source.name or not p.source_column:
            continue
        col_path = p.source_column
        if prefix and col_path.startswith(prefix):
            col_path = col_path[len(prefix) :]
        if "." not in col_path:
            continue
        table_name, col_name = col_path.rsplit(".", 1)
        entry = tables.setdefault(table_name, {"origin": {"kind": origin_kind}, "columns": {}})
        entry["columns"].setdefault(col_name, {})
    if not tables:
        return None
    return {"profile": None, "lineage": {"tables": tables}}


#: The built UI (``ui/`` -> ``pnpm build``), committed so the service needs no Node.
UI_DIST = Path(__file__).parent / "static" / "dist"
UI_MISSING = "the web UI is not built: run `uv run onto tools build-ui` (needs Node.js and pnpm)"


#: Media types the stdlib does not map (or maps differently on some platforms); the bundled
#: fonts are .woff2.
UI_MEDIA_TYPES = {
    ".webmanifest": "application/manifest+json",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}

#: Link-preview meta tags whose ``content`` must be an absolute URL for crawlers.
_SHARE_META = re.compile(
    r'(<meta\s+(?:property|name)="(?:og:url|og:image|twitter:image)"\s+content=")(/[^"]*)(")'
)


def _share_base(public_url: str) -> str:
    """The escaped ``ONTOLOGY_PUBLIC_URL`` for link-preview tags, or "" if unusable."""
    from html import escape

    value = (public_url or "").strip().rstrip("/")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    if parts.query or parts.fragment:
        return ""
    return escape(value, quote=True)


def absolutize_share_urls(page: str, public_url: str) -> str:
    """Prefix the relative ``og:url``/``og:image``/``twitter:image`` values in *page* with
    the public base URL (crawlers need absolute URLs); unchanged without a usable one."""
    base = _share_base(public_url)
    if not base:
        return page
    return _SHARE_META.sub(lambda m: f"{m.group(1)}{base}{m.group(2)}{m.group(3)}", page)


def install_ui(app: FastAPI, dist: Path | None = None, *, public_url: str = "") -> None:
    """Serve the single-page UI at ``/ui/``: real files as they are (hashed ``assets/`` are
    cached for good), every other ``/ui/*`` path gets ``index.html`` (client-side routes).
    With *public_url* (``ONTOLOGY_PUBLIC_URL``) the link-preview tags in ``index.html`` get
    absolute URLs."""
    from fastapi.responses import RedirectResponse

    root = (dist or UI_DIST).resolve()
    cache: dict[str, tuple[tuple[int, int], bytes]] = {}

    def index() -> Response:
        page = root / "index.html"
        try:
            stat = page.stat()
        except OSError:
            stat = None
        if stat is None or not page.is_file():
            return JSONResponse({"error": "ui_not_built", "detail": UI_MISSING}, status_code=503)
        key = (stat.st_mtime_ns, stat.st_size)
        hit = cache.get("index")
        if hit is None or hit[0] != key:
            text = page.read_text(encoding="utf-8")
            hit = (key, absolutize_share_urls(text, public_url).encode("utf-8"))
            cache["index"] = hit
        return Response(
            hit[1], media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"}
        )

    @app.get("/ui", include_in_schema=False)
    def _ui_root() -> RedirectResponse:
        return RedirectResponse("/ui/")

    @app.get("/ui/{path:path}", include_in_schema=False)
    def _ui(path: str) -> Response:
        if path:
            try:
                candidate = (root / path).resolve()
            except (ValueError, OSError):  # e.g. a NUL byte in the path
                return JSONResponse(
                    {"error": "not_found", "detail": "invalid UI path"}, status_code=404
                )
            if candidate.is_relative_to(root) and candidate.is_file():
                immutable = candidate.parent == root / "assets"
                return FileResponse(
                    candidate,
                    media_type=UI_MEDIA_TYPES.get(candidate.suffix.lower()),
                    headers={
                        "Cache-Control": "public, max-age=31536000, immutable"
                        if immutable
                        else "no-cache"
                    },
                )
            if path.startswith("assets/") or "." in path.rsplit("/", 1)[-1]:
                # a missing file, not a client route: no HTML for a script/style URL
                return JSONResponse(
                    {"error": "not_found", "detail": f"no UI file {path!r}"}, status_code=404
                )
        return index()


#: Built public landing page (``site/build.py`` -> ``site/dist/``), optional local preview.
SITE_DIST = REPO_ROOT / "site" / "dist"


def _serve_site_enabled() -> bool:
    return os.environ.get("ONTOLOGY_SERVE_SITE", "").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )


def install_site(app: FastAPI, dist: Path | None = None) -> bool:
    """When ``site/dist/index.html`` exists (and ``ONTOLOGY_SERVE_SITE`` is not ``0``),
    expose the local landing page preview at ``/site``, ``/site/``, ``/site/en``,
    ``/site/en/`` and ``/_site/{path:path}`` (with path-traversal protection). Does not
    change ``GET /`` (which still redirects to ``/ui/``). Returns True when mounted."""
    if not _serve_site_enabled():
        return False
    root = (dist or SITE_DIST).resolve()
    index_html = root / "index.html"
    if not index_html.is_file():
        return False
    en_html = root / "en" / "index.html"
    assets_root = (root / "_site").resolve()

    def _html_page(path: Path, missing_detail: str) -> Response:
        if not path.is_file():
            return JSONResponse({"error": "not_found", "detail": missing_detail}, status_code=404)
        return FileResponse(
            path,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/site", include_in_schema=False)
    @app.get("/site/", include_in_schema=False)
    def _site_index() -> Response:
        return _html_page(index_html, "site index not found")

    @app.get("/site/en", include_in_schema=False)
    @app.get("/site/en/", include_in_schema=False)
    def _site_en() -> Response:
        return _html_page(en_html, "English site page not found")

    @app.get("/_site/{path:path}", include_in_schema=False)
    def _site_assets(path: str) -> Response:
        if not path or path.startswith("/") or "\\" in path or "\x00" in path:
            return JSONResponse(
                {"error": "not_found", "detail": "invalid site path"}, status_code=404
            )
        try:
            candidate = (assets_root / path).resolve()
        except (ValueError, OSError):
            return JSONResponse(
                {"error": "not_found", "detail": "invalid site path"}, status_code=404
            )
        try:  # is_file() raises for names the filesystem refuses (e.g. ENAMETOOLONG)
            served = candidate.is_relative_to(assets_root) and candidate.is_file()
        except (ValueError, OSError):
            served = False
        if not served:
            return JSONResponse(
                {"error": "not_found", "detail": "site file not found"}, status_code=404
            )
        return FileResponse(
            candidate,
            media_type=UI_MEDIA_TYPES.get(candidate.suffix.lower()),
            headers={"Cache-Control": "no-cache"},
        )

    return True
