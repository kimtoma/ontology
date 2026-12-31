# SPDX-License-Identifier: MIT
"""Access for outside agents (Claude Code, Claude Desktop, Cursor, scripts): read the
ontology and -- with a token scope that allows it -- propose changes to it.

One tool layer (:data:`TOOLS`, :meth:`AgentService.run_tool`) behind two surfaces:

* ``POST /mcp`` -- MCP over Streamable HTTP, hand-rolled JSON-RPC 2.0: JSON answers only
  (no SSE stream, no session), batches, notifications answered ``202`` with no body;
  ``initialize`` / ``ping`` / ``tools/list`` / ``tools/call``. A tool's failure (unknown
  concept, a refused SPARQL query, a pinned revision) is a result with ``isError: true``;
  an unknown method is ``-32601``, unparsable JSON ``-32700``. Other HTTP methods: 405.
* ``/agent/v1/*`` -- the same tools as REST (``GET /openapi.json`` describes them), plus
  ``GET /exports/{rev}.zip``.

Every tool result has ``revision`` and ``basis`` (``{revision, revision_created_at,
stale_sources, stale}``: the sources whose inputs changed since the build, from the
sources' freshness, reused 60 s per revision; when it cannot be had the two are null and
``basis_error`` says why -- it never fails the call). ``search_concepts`` items and
``get_concept`` carry ``status`` (:mod:`ontology.ontology.trust`: ``confirmed`` |
``table`` | ``model_verified`` | ``model_unverified``) and evidence entries with the
document's title and sha256, page, quote and verified. ``verify_claim`` checks one
statement against that evidence (:mod:`ontology.ontology.verify`): one model call at most,
read-only, fail-closed, counted as :data:`TOOL_WEIGHTS` requests in the rate limit.

Every request needs ``Authorization: Bearer aok_...`` -- from localhost too -- and is
answered 401 without a valid (unrevoked, unexpired) token. A token with a revision pin is
served at that revision only (another explicit revision: ``revision_pinned``). Token scopes
are ``read`` (every token) and ``propose``; scopes an earlier version stored (``execute``,
``action:<name>``) are normalised on read (``execute`` serves as ``propose``, the others are
dropped). ``propose_claim`` and ``report_conflict`` (scope ``propose``;
``read`` gets ``scope_required``) only *propose*: a synonym for a Term, a definition for a
document concept or a conflict, each with 1 to 5 ``{sha256, quote}`` evidence items that
must be verbatim in a stored chunk of a stored document (``unverifiable_evidence``). The
proposal waits in the review inbox (``agent`` category), is audited (``proposal.create``),
never changes the ontology until a person accepts it and is never evidence
(:mod:`ontology.ontology.proposals`); ``get_concept`` shows only counts. Per token
at most :func:`rate_per_min` requests a minute (429 + ``Retry-After``), request bodies up
to :data:`MAX_BODY_BYTES` (413). Every tool call is recorded in ``agent_calls``; the raw
token is never logged or stored.

The token management routes (``/api/agent/*``, the UI's session like every ``/api``
route) are added to the ``/api`` router by :func:`add_management_routes`.
"""

from __future__ import annotations

import functools
import json
import logging
import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Literal

import anyio
from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ontology import __version__, publishing
from ontology.playground.sparql import DEFAULT_LIMIT, MAX_LIMIT, MAX_QUERY_CHARS, SparqlError
from ontology.store.agent_tokens import (
    AgentToken,
    AgentTokens,
    TokenError,
    normalize_scopes,
    write_mode,
)
from ontology.store.db import ProjectNotFound, ProjectStore
from ontology.web.api import (
    CONCEPT_ID_RE,
    Api,
    ApiError,
    _validation_text,
    concept_body,
    concept_listing,
    export_listing,
    export_zip_response,
    ontology_summary,
)
from ontology.web.projects import ProjectContext

logger = logging.getLogger("ontology.web")

PROTOCOL = "2025-06-18"
#: protocol versions a client may ask for in ``initialize`` (echoed back)
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MCP_PATH = "/mcp"
REST_PREFIX = "/agent/v1"
MAX_BODY_BYTES = 1024 * 1024
#: JSON-RPC messages one MCP request may batch
MAX_BATCH = 20
DEFAULT_RATE_PER_MIN = 120
#: requests a tool call counts as in the rate limit (default 1): ``verify_claim`` may make a
#: model call, so it counts as 5
TOOL_WEIGHTS = {"verify_claim": 5}
RATE_WINDOW_S = 60.0
RATE_ENV = "ONTOLOGY_AGENT_RATE_PER_MIN"


def rate_per_min() -> int:
    """Requests a token may make per minute (``ONTOLOGY_AGENT_RATE_PER_MIN``)."""
    raw = os.environ.get(RATE_ENV, "").strip()
    try:
        value = int(raw) if raw else DEFAULT_RATE_PER_MIN
    except ValueError:
        value = DEFAULT_RATE_PER_MIN
    return max(1, value)


#: how long a computed ``basis`` (the sources' freshness) is reused, and how many are kept
BASIS_TTL_S = 60.0
BASIS_CACHE_SIZE = 256
#: evidence entries each ``search_concepts`` item carries (``get_concept`` has them all)
SEARCH_EVIDENCE = 3


def _basis(
    revision: int | None,
    created_at: str | None,
    stale_sources: list[str] | None,
    stale: bool | None,
    error: str | None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "revision": revision,
        "revision_created_at": created_at,
        "stale_sources": stale_sources,
        "stale": stale,
    }
    if error:
        out["basis_error"] = error
    return out


def compute_basis(api: Api, view: ProjectStore, rev: int | None) -> dict[str, Any]:
    """The evidence envelope of an answer from *rev* of *view* (see :meth:`AgentService.basis`)."""
    created = None
    if rev is not None:
        snap = view.get_snapshot(rev, with_model=False)
        created = snap.created_at if snap is not None else None
    try:
        rows, age = api.freshness(project=view)
    except Exception:  # noqa: BLE001
        logger.exception("agent basis: freshness failed")
        return _basis(rev, created, None, None, "freshness_failed")
    if age is None:  # another computation is still running: nothing is known (not cached)
        return _basis(rev, created, None, None, "freshness_unknown")
    stale = [str(r["name"]) for r in rows if r.get("stale") is True]
    # an older revision: the freshness compares the inputs with the *last* build, so a
    # source rebuilt after that revision was made no longer matches what is served
    if created and rev is not None:
        # judged as always, against the project's newest build (a candidate's too); the
        # payload only ever names the revision that was asked for
        latest = view.latest_revision()
        if latest is not None and rev < latest:
            served = _parse_ts(created)
            for r in rows:
                built = _parse_ts(r.get("last_built_at"))
                name = str(r["name"])
                if served and built and built > served and name not in stale:
                    stale.append(name)
    if stale:
        return _basis(rev, created, stale, True, None)
    if any(r.get("stale") is None for r in rows):
        return _basis(rev, created, [], None, "freshness_unknown")
    return _basis(rev, created, [], False, None)


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        out = datetime.fromisoformat(value)
    except ValueError:
        return None
    return out if out.tzinfo else out.replace(tzinfo=timezone.utc)


# --- tools -------------------------------------------------------------------------------


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListRevisionsArgs(_Args):
    limit: int = Field(50, ge=1, le=500)


class SummaryArgs(_Args):
    revision: int | None = Field(None, ge=1)


class SearchArgs(_Args):
    query: str = Field("", max_length=200)
    limit: int = Field(10, ge=1, le=50)
    kind: str = Field("", max_length=40)
    revision: int | None = Field(None, ge=1)


class ConceptArgs(_Args):
    id: str | None = Field(None, max_length=120)
    name: str | None = Field(None, min_length=1, max_length=200)
    revision: int | None = Field(None, ge=1)


class VerifyArgs(_Args):
    statement: str = Field(min_length=1, max_length=500)
    concept_ids: list[str] = Field(default_factory=list, max_length=50)
    revision: int | None = Field(None, ge=1)


class ProposeClaimArgs(_Args):
    kind: Literal["synonym", "definition"]
    concept: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=2000)
    #: ``[{sha256, quote}]``: checked by :func:`ontology.ontology.proposals.verify_evidence`
    #: (``unverifiable_evidence``), so a malformed item is that error, not a schema one
    evidence: Any = None
    note: str | None = Field(None, max_length=2000)


class ReportConflictArgs(_Args):
    concept: str = Field(min_length=1, max_length=200)
    statement: str = Field(min_length=1, max_length=2000)
    evidence: Any = None
    note: str | None = Field(None, max_length=2000)


class SparqlArgs(_Args):
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    revision: int | None = Field(None, ge=1)


class ExportsArgs(_Args):
    pass


_REVISION = {
    "type": "integer",
    "minimum": 1,
    "description": "Snapshot revision (default: the latest, or the token's pinned one).",
}

_EVIDENCE_PROP = {
    "type": "array",
    "minItems": 1,
    "maxItems": 5,
    "items": {
        "type": "object",
        "properties": {
            "sha256": {
                "type": "string",
                "description": "sha256 of a stored document (an evidence entry's sha256).",
            },
            "quote": {
                "type": "string",
                "maxLength": 400,
                "description": "Text copied verbatim from that document.",
            },
        },
        "required": ["sha256", "quote"],
        "additionalProperties": False,
    },
    "description": "Quotes that back the proposal: each must appear verbatim in a stored "
    "chunk of that document, else 400 unverifiable_evidence.",
}

#: name, description, input schema and argument model of every tool, in listing order
TOOL_SPECS: list[tuple[str, str, dict[str, Any], type[_Args]]] = [
    (
        "list_revisions",
        "List the ontology snapshot revisions, newest first: time, the run that wrote "
        "each, counts and the sources it includes.",
        {"limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50}},
        ListRevisionsArgs,
    ),
    (
        "get_ontology_summary",
        "Summary of one ontology snapshot: workspace, base IRI, sources, counts of "
        "classes/individuals/properties and alignment counts.",
        {"revision": _REVISION},
        SummaryArgs,
    ),
    (
        "search_concepts",
        "Search the concepts (structured Term classes and document concepts) by name, "
        "synonym or definition. An empty query lists them in order.",
        {
            "query": {"type": "string", "maxLength": 200, "description": "Search text."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
            "kind": {
                "type": "string",
                "description": "Only this kind (term, entity, process, rule, metric, ...).",
            },
            "revision": _REVISION,
        },
        SearchArgs,
    ),
    (
        "get_concept",
        "One concept by id (term-... / concept-..., from search_concepts) or by exact "
        "name or synonym: definition, synonyms, relations, evidence quotes with their "
        "documents, alignments and review decisions (decisions show the current review "
        "state, also for an older revision).",
        {
            "id": {"type": "string", "description": "Concept id, e.g. term-t-1."},
            "name": {"type": "string", "description": "Exact name or synonym (any case)."},
            "revision": _REVISION,
        },
        ConceptArgs,
    ),
    (
        "verify_claim",
        "Check one statement (at most 500 characters) against the ontology's own evidence, "
        "read-only. Retrieves the concepts the statement mentions (plus concept_ids), their "
        "relations and evidence quotes at one revision, then makes one model judgment: "
        "verdict supported, contradicted, not_found or stale (every cited source changed "
        "since the build). Citations are stored quotes with document title, sha256, page and "
        "verified; a verdict without a verifiable citation is not_found with a `reason`. "
        "Counts as several calls in the rate limit. Never treat supported as more than the "
        "cited quotes say.",
        {
            "statement": {
                "type": "string",
                "minLength": 1,
                "maxLength": 500,
                "description": "The claim to check.",
            },
            "concept_ids": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 50,
                "description": "Concepts to check against besides the ones the text mentions "
                "(at most 10; ids from search_concepts).",
            },
            "revision": _REVISION,
        },
        VerifyArgs,
    ),
    (
        "sparql_query",
        "Run a read-only SPARQL query (SELECT, ASK, CONSTRUCT, DESCRIBE) over the "
        "snapshot's RDF/OWL graph. Prefixes owl, rdfs, rdf, skos, prov, dcterms, xsd "
        "and onto (the ontology's own namespace; ao is an alias) are predeclared. "
        "SERVICE, FROM and LOAD are refused; queries time out and rows are capped.",
        {
            "query": {"type": "string", "maxLength": MAX_QUERY_CHARS},
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_LIMIT,
                "default": DEFAULT_LIMIT,
            },
            "revision": _REVISION,
        },
        SparqlArgs,
    ),
    (
        "list_exports",
        "List the export folders (RDF/OWL, GraphML, Ossie, OKF files) per revision. "
        f"The REST API downloads one as a zip: GET {REST_PREFIX}/exports/<rev>.zip.",
        {},
        ExportsArgs,
    ),
    (
        "propose_claim",
        "WRITE (proposal only): suggest a synonym for a Term (at most 80 characters) or a "
        "definition for a document concept (12 to 600 characters), with 1 to 5 verbatim "
        "quotes (12 to 400 characters) from stored documents as evidence; a synonym must appear "
        "in one of the quotes (value_not_in_evidence). Needs a token with the propose "
        "scope. The suggestion waits in the review inbox: it changes nothing until a person "
        "accepts it, and is never evidence (no tool reads it as such). An identical pending "
        "proposal is returned with duplicate: true; at most 50 pending per token "
        "(proposal_quota); one a person rejected is refused (already_rejected).",
        {
            "kind": {"type": "string", "enum": ["synonym", "definition"]},
            "concept": {
                "type": "string",
                "maxLength": 200,
                "description": "Concept id (term-... for a synonym, concept-... for a "
                "definition) or exact name.",
            },
            "value": {
                "type": "string",
                "maxLength": 600,
                "description": "The synonym (80 characters) or the definition (600).",
            },
            "evidence": _EVIDENCE_PROP,
            "note": {"type": "string", "maxLength": 500, "description": "Why (optional)."},
        },
        ProposeClaimArgs,
    ),
    (
        "report_conflict",
        "WRITE (proposal only): report that stored evidence contradicts a concept's "
        "definition or relations: a statement (at most 500 characters) with 1 to 5 verbatim "
        "quotes from stored documents. Needs a token with the propose scope. A "
        "person reviews it; accepting only records it as an open conflict on the concept "
        "(get_concept: open_conflicts), the ontology is not changed. Never evidence.",
        {
            "concept": {
                "type": "string",
                "maxLength": 200,
                "description": "Concept id or exact name.",
            },
            "statement": {
                "type": "string",
                "minLength": 1,
                "maxLength": 500,
                "description": "What conflicts, in one or two sentences.",
            },
            "evidence": _EVIDENCE_PROP,
            "note": {"type": "string", "maxLength": 500, "description": "Why (optional)."},
        },
        ReportConflictArgs,
    ),
]

_REQUIRED = {
    "sparql_query": ["query"],
    "search_concepts": ["query"],
    "verify_claim": ["statement"],
    "propose_claim": ["kind", "concept", "value", "evidence"],
    "report_conflict": ["concept", "statement", "evidence"],
}
#: tools that change data (``agent/tools`` lists them; their calls are audited)
WRITE_TOOLS = frozenset({"propose_claim", "report_conflict"})

#: MCP 2025-06-18 tool annotations
_READ_ANNOTATIONS: dict[str, bool] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
_PROPOSE_ANNOTATIONS: dict[str, bool] = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": name,
        "description": description,
        "annotations": dict(_PROPOSE_ANNOTATIONS if name in WRITE_TOOLS else _READ_ANNOTATIONS),
        "inputSchema": {
            "type": "object",
            "properties": props,
            **({"required": _REQUIRED[name]} if name in _REQUIRED else {}),
            "additionalProperties": False,
        },
    }
    for name, description, props, _ in TOOL_SPECS
]


def with_display_name(item: dict[str, Any]) -> dict[str, Any]:
    """*item* with ``display_name`` when its ``name`` carries the table qualifier the engine
    adds to a Term name another project or source already uses (``Contract
    (ontology_src_....public.contracts)``). ``name`` stays exact: ``get_concept`` and SPARQL
    labels take it back."""
    from ontology.playground.suggest import display_name

    shown = display_name(str(item.get("name") or ""))
    return {**item, "display_name": shown} if shown and shown != item.get("name") else item


def find_by_name(items: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """The concept called *name* (any case): its exact name, then a synonym, then its
    display name when exactly one concept has it."""
    from ontology.playground.suggest import display_name

    needle = name.strip().casefold()
    for item in items:
        if str(item["name"]).casefold() == needle:
            return item
    for item in items:
        if any(str(s).casefold() == needle for s in item.get("synonyms") or []):
            return item
    shown = [i for i in items if display_name(str(i["name"])).casefold() == needle]
    return shown[0] if len(shown) == 1 else None


def tools_for_token(token: AgentToken) -> list[dict[str, Any]]:
    """The MCP tools visible to *token*: write tools require the ``propose`` scope."""
    if write_mode(token.scopes) is not None:
        return TOOLS
    return [t for t in TOOLS if t["name"] not in WRITE_TOOLS]


def tool_catalog() -> list[dict[str, Any]]:
    """Full tool catalog entries for ``GET /api/agent/tools`` (UI Connect page & sandbox)."""
    return [
        {
            "name": t["name"],
            "description": t["description"],
            "scope": "propose" if t["name"] in WRITE_TOOLS else "read",
            "rate_weight": TOOL_WEIGHTS.get(t["name"], 1),
            "annotations": t["annotations"],
            "inputSchema": t["inputSchema"],
        }
        for t in TOOLS
    ]


_MODELS: dict[str, type[_Args]] = {name: model for name, _, _, model in TOOL_SPECS}


class ToolError(Exception):
    """A tool's domain failure: an ``isError`` result (MCP) or an error status (REST)."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def body(self) -> dict[str, Any]:
        return {"error": self.code, "detail": self.message}


class UnknownTool(Exception):
    pass


# --- service -----------------------------------------------------------------------------


class AgentService:
    """The tools over the API state, plus each token's rate window."""

    def __init__(self, api: Api, sparql: Callable[[], Any]) -> None:
        self.api = api
        self._sparql = sparql
        self._hits: dict[str, deque[float]] = {}
        self._hits_lock = threading.Lock()
        #: ``basis`` per (project id, revision): (monotonic time, basis), BASIS_TTL_S
        self._basis: dict[tuple[str, int | None], tuple[float, dict[str, Any]]] = {}
        self._basis_lock = threading.Lock()

    @property
    def tokens(self) -> AgentTokens:
        return AgentTokens(self.api.store)

    # --- auth and limits ------------------------------------------------------------

    def authenticate(self, request: Request) -> AgentToken | None:
        header = request.headers.get("authorization") or ""
        scheme, _, raw = header.partition(" ")
        if scheme.lower() != "bearer" or not raw.strip():
            return None
        token = self.tokens.lookup(raw.strip())
        if token is None or not self.creator_allows(token):
            return None
        return token

    def creator_allows(self, token: AgentToken) -> bool:
        """With accounts on, a token lives on its creator's access: refused once the
        creator is disabled, gone or no longer at least a viewer of the token's project.
        Tokens without a creator (from before accounts, or the CLI's) keep working."""
        if not self.api.settings.accounts_enabled or not token.created_by:
            return True
        from ontology.store.accounts import Accounts
        from ontology.web.projects import member_role

        user = Accounts(self.api.store).get(token.created_by)
        return member_role(self.api, token.project_id, user) is not None

    def clearance_refusal(self, token: AgentToken, what: str = "request") -> tuple[str, str] | None:
        """``(required grade, the creator's clearance)`` when the token's creator may not
        read its project's content, else None -- the same rule as a signed-in user's
        (:func:`~ontology.web.projects.project_clearance_refusal`), decided now. Only with
        accounts and data grades on; a token without a creator (the CLI's) counts as clearance
        ``O`` (fail closed). A refusal is audited."""
        if not self.api.settings.clearance_enabled:
            return None
        from ontology.store.accounts import Accounts
        from ontology.web.projects import audit, project_clearance_refusal

        try:
            view = self.project(token)
        except ToolError:
            return None  # the project is gone: the tool says so
        creator = Accounts(self.api.store).get(token.created_by) if token.created_by else None
        refused = project_clearance_refusal(self.api, view.id, creator)  # None: clearance O
        if refused is not None:
            try:
                audit(
                    view.store,
                    "clearance.refused",
                    f"agent:{token.id}",
                    None,
                    "agent",
                    "",
                    project_id=view.id,
                    target=what,
                    detail={"required": refused[0], "clearance": refused[1]},
                )
            except Exception:  # noqa: BLE001 - the refusal stands
                logger.exception("audit of the clearance refusal failed")
        return refused

    def creator_role(self, token: AgentToken) -> str | None:
        """The role a token acts with: its creator's current role in the token's project
        (accounts off, or a token without a creator -- the CLI's -- : owner; None: the
        creator lost access)."""
        if not self.api.settings.accounts_enabled or not token.created_by:
            return "owner"
        from ontology.store.accounts import Accounts
        from ontology.web.projects import member_role

        user = Accounts(self.api.store).get(token.created_by)
        return member_role(self.api, token.project_id, user)

    def creator_email(self, token: AgentToken) -> str:
        """The email of *token*'s creator ("" when it has none: accounts off, the CLI's) --
        the person behind its proposals."""
        if not self.api.settings.accounts_enabled or not token.created_by:
            return ""
        from ontology.store.accounts import Accounts

        user = Accounts(self.api.store).get(token.created_by)
        return (user.email or "").strip().lower() if user is not None else ""

    def retry_after(self, token_id: str) -> int | None:
        """None when *token_id* may make another request now (it is counted), else the
        seconds until it may."""
        limit, now = rate_per_min(), time.monotonic()
        with self._hits_lock:
            hits = self._hits.setdefault(token_id, deque())
            while hits and now - hits[0] >= RATE_WINDOW_S:
                hits.popleft()
            if len(hits) >= limit:
                return max(1, math.ceil(hits[0] + RATE_WINDOW_S - now))
            hits.append(now)
        return None

    def charge(self, token_id: str, tool: str) -> int | None:
        """Charge *tool*'s weight beyond the one request :meth:`retry_after` counted: None
        when it fits in the token's window, else the seconds until it would."""
        extra = TOOL_WEIGHTS.get(tool, 1) - 1
        if extra <= 0:
            return None
        limit, now = rate_per_min(), time.monotonic()
        with self._hits_lock:
            hits = self._hits.setdefault(token_id, deque())
            while hits and now - hits[0] >= RATE_WINDOW_S:
                hits.popleft()
            if len(hits) + extra > limit:
                oldest = hits[min(len(hits) - 1, len(hits) + extra - limit - 1)] if hits else now
                return max(1, math.ceil(oldest + RATE_WINDOW_S - now))
            hits.extend([now] * extra)
        return None

    def forget(self, token_id: str) -> None:
        """Drop *token_id*'s rate window (the token was rotated or revoked)."""
        with self._hits_lock:
            self._hits.pop(token_id, None)

    # --- tools ------------------------------------------------------------------------

    def project(self, token: AgentToken) -> ProjectStore:
        """The project *token* belongs to: every tool reads only its snapshots and
        exports, and its ``revision_pin`` is a revision of that project. (A token whose
        project is gone reads as unknown.)"""
        try:
            return self.api.store.project(token.project_id or None)
        except ProjectNotFound as exc:
            raise ToolError(404, "unknown_project", "this token's project is gone") from exc

    def latest_revision(self, token: AgentToken | None = None) -> int | None:
        """The newest revision an agent is told about: the latest, or the published one
        while publish approval is on (None: nothing is served yet)."""
        view = self.project(token) if token is not None else self.api.store.project()
        served = publishing.served_revision(view)
        if served is None:
            return view.latest_revision()
        return None if served == publishing.NOTHING_SERVED else served

    def run_tool(self, token: AgentToken, name: str, arguments: Any) -> dict[str, Any]:
        """*name*'s result (always with ``revision``); :class:`ToolError` for a domain
        failure, :class:`UnknownTool` for a name that is no tool. Blocking."""
        model = _MODELS.get(name)
        if model is None:
            raise UnknownTool(name)
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise ToolError(400, "invalid_arguments", "arguments must be an object")
        try:
            args = model.model_validate(arguments)
        except ValidationError as exc:
            raise ToolError(400, "invalid_arguments", _validation_text(exc)) from exc
        try:
            data = getattr(self, f"_tool_{name}")(token, args)
            data["basis"] = self.basis(token, data.get("revision"))
            return data
        except ApiError as exc:
            raise ToolError(exc.status, exc.error, exc.detail) from exc
        except SparqlError as exc:
            raise ToolError(exc.status, exc.code, exc.message) from exc

    def basis(self, token: AgentToken, revision: Any) -> dict[str, Any]:
        """The evidence envelope of an answer served from *revision*: ``{revision,
        revision_created_at, stale_sources, stale}``. ``stale_sources`` names the sources
        whose inputs changed (or were never built) since their last build, as the
        freshness check of the project's sources says now; it is computed at most once per
        (project, revision) every :data:`BASIS_TTL_S`. Never raises: when the freshness
        cannot be had, ``stale_sources`` and ``stale`` are None and ``basis_error`` says
        why (``freshness_failed``; ``freshness_unknown``: some source could not be
        checked and none is known stale)."""
        rev = revision if isinstance(revision, int) else None
        try:
            view = self.project(token)
            key = (view.id, rev)
            now = time.monotonic()
            with self._basis_lock:
                hit = self._basis.get(key)
            if hit is not None and now - hit[0] < BASIS_TTL_S:
                return dict(hit[1])
            basis = self._compute_basis(view, rev)
            if basis.get("basis_error") == "freshness_unknown" and basis["stale_sources"] is None:
                return dict(basis)  # the freshness was still being computed: ask again
            with self._basis_lock:
                if len(self._basis) >= BASIS_CACHE_SIZE:
                    self._basis.pop(next(iter(self._basis)))
                self._basis[key] = (now, basis)
            return dict(basis)
        except Exception:  # noqa: BLE001 - a basis failure never breaks a tool call
            logger.exception("agent basis failed")
            return _basis(rev, None, None, None, "freshness_failed")

    def _compute_basis(self, view: ProjectStore, rev: int | None) -> dict[str, Any]:
        return compute_basis(self.api, view, rev)

    def _revision(self, token: AgentToken, asked: int | None) -> int | None:
        pin = token.revision_pin
        if pin is not None and asked is not None and asked != pin:
            raise ToolError(
                403, "revision_pinned", f"this token is pinned to revision {pin} (asked {asked})"
            )
        found = asked if asked is not None else pin
        if found is not None and not publishing.is_served(self.project(token), found):
            # a revision that was never published answers like one that does not exist
            raise ToolError(404, "unknown_revision", f"unknown revision {found}")
        return found

    def _served(self, token: AgentToken) -> int | None:
        return token.revision_pin if token.revision_pin is not None else self.latest_revision(token)

    def _tool_list_revisions(self, token: AgentToken, args: ListRevisionsArgs) -> dict[str, Any]:
        from ontology.web.revisions import revision_list, revision_row

        view = self.project(token)
        if token.revision_pin is not None:
            snap = view.get_snapshot(token.revision_pin, with_model=False)
            if snap is not None and not publishing.is_served(view, snap.revision):
                snap = None
            rows = [revision_row(view, snap)] if snap is not None else []
        else:
            rows = revision_list(view, args.limit, consumer=True)
        return {"revision": self._served(token), "revisions": rows}

    def _tool_get_ontology_summary(self, token: AgentToken, args: SummaryArgs) -> dict[str, Any]:
        return ontology_summary(
            self.api, self._revision(token, args.revision), project=self.project(token)
        )

    def _tool_search_concepts(self, token: AgentToken, args: SearchArgs) -> dict[str, Any]:
        found = concept_listing(
            self.api,
            q=args.query,
            kind=args.kind,
            page=1,
            size=args.limit,
            revision=self._revision(token, args.revision),
            evidence=SEARCH_EVIDENCE,
            project=self.project(token),
        )
        found["items"] = [with_display_name(i) for i in found["items"]]
        return {k: found[k] for k in ("revision", "items", "total")}

    def _tool_get_concept(self, token: AgentToken, args: ConceptArgs) -> dict[str, Any]:
        # argument errors first (as ever), then the revision (an unknown or unpublished one)
        if args.id and not CONCEPT_ID_RE.fullmatch(args.id):
            raise ToolError(400, "invalid_concept_id", f"invalid concept id {args.id!r}")
        if not args.id and not args.name:
            raise ToolError(400, "invalid_arguments", "give the concept's id or name")
        revision = self._revision(token, args.revision)
        if args.id:
            return with_display_name(
                concept_body(self.api, args.id, revision, project=self.project(token))
            )
        if not args.name:
            raise ToolError(400, "invalid_arguments", "give the concept's id or name")
        _, _, index = self.api.concepts(revision, project=self.project(token))
        match = find_by_name(index.items, args.name)
        if match is None:
            raise ToolError(404, "unknown_concept", f"no concept named {args.name[:80]!r}")
        return with_display_name(
            concept_body(self.api, match["id"], revision, project=self.project(token))
        )

    def _tool_verify_claim(self, token: AgentToken, args: VerifyArgs) -> dict[str, Any]:
        from ontology.ontology.verify import VerifyError
        from ontology.web.verify_api import verify_claim

        view = self.project(token)
        try:
            found = verify_claim(
                self.api,
                view,
                args.statement,
                args.concept_ids,
                self._revision(token, args.revision),
                basis=lambda rev: self.basis(token, rev),
            )
        except VerifyError as exc:
            raise ToolError(exc.status, exc.code, exc.message) from exc
        if found.get("reason") == "model_not_allowed":  # grade routing refused the model call
            self._audit_refusal(token, view, found.get("revision"))
        return found

    def _audit_refusal(self, token: AgentToken, view: Any, revision: int | None = None) -> None:
        """One ``model.refused`` row for a claim check the router refused (best effort: the
        verdict is already computed)."""
        from ontology import model_route
        from ontology.web.projects import audit

        try:
            grade = model_route.data_grade(view, self.api.settings, revision=revision)
            audit(
                view.store,
                "model.refused",
                f"agent:{token.id}",
                None,
                "agent",
                "",
                project_id=view.id,
                target="verify",
                detail=model_route.refusal_detail(
                    self.api.settings, grade, "model_not_allowed", "verify"
                ),
            )
        except Exception:  # noqa: BLE001 - the verdict stands
            logger.exception("audit of the model refusal failed")

    def _tool_sparql_query(self, token: AgentToken, args: SparqlArgs) -> dict[str, Any]:
        from ontology.web.playground_api import sparql_answer

        runner = self._sparql()
        if runner is None:
            raise ToolError(503, "sparql_unavailable", "the SPARQL runner is not running")
        return sparql_answer(
            self.api,
            runner,
            args.query,
            limit=args.limit,
            revision=self._revision(token, args.revision),
            project=self.project(token),
        )

    def _tool_list_exports(self, token: AgentToken, args: ExportsArgs) -> dict[str, Any]:
        view = self.project(token)
        exports = export_listing(self.api.settings, view)
        allowed = publishing.served_revisions(view)
        if allowed is not None:  # approval on: never a folder of an unpublished revision
            exports = [e for e in exports if e["revision"] in allowed]
        if token.revision_pin is not None:
            exports = [e for e in exports if e["revision"] == token.revision_pin]
        return {"revision": self._served(token), "exports": exports}

    def _propose(
        self,
        token: AgentToken,
        kind: str,
        concept: str,
        value: str,
        evidence: Any,
        note: str | None,
    ) -> dict[str, Any]:
        from ontology.ontology import proposals
        from ontology.web.projects import audit

        if write_mode(token.scopes) is None:
            raise ToolError(403, "scope_required", "this token may only read (scope propose)")
        if self.creator_role(token) is None:
            raise ToolError(403, "forbidden", "the token's creator has no access any more")
        view = self.project(token)
        current = self.api.store.get_project(view.id)
        if current is not None and current.archived:
            raise ToolError(
                409,
                "project_archived",
                f"project {view.project.slug!r} is archived: unarchive it to change it",
            )
        revision = self._served(token)
        _, model, _ = self.api.concepts(self._revision(token, None), project=view)
        try:
            row, outcome = proposals.create(
                view,
                model,
                kind=kind,
                concept=concept,
                value=value,
                evidence=evidence,
                note=note,
                token_id=token.id,
                requested_for=self.creator_email(token),
                revision=revision,
            )
        except proposals.ProposalError as exc:
            raise ToolError(exc.status, exc.code, exc.message) from exc
        if outcome == "created":
            try:
                audit(
                    view.store,
                    "proposal.create",
                    f"agent:{token.id}",
                    None,
                    "agent",
                    "",
                    project_id=view.id,
                    target=row.id,
                    detail={
                        "kind": kind,
                        "concept": row.concept_id,
                        "via": "agent",
                        "token_id": token.id,
                    },
                )
            except Exception:  # noqa: BLE001 - the proposal already committed
                logger.exception("audit of proposal %s failed", row.id)
        return {
            "revision": revision,
            "proposal": proposals.public(row),
            "duplicate": outcome == "duplicate",
        }

    def _tool_propose_claim(self, token: AgentToken, args: ProposeClaimArgs) -> dict[str, Any]:
        return self._propose(token, args.kind, args.concept, args.value, args.evidence, args.note)

    def _tool_report_conflict(self, token: AgentToken, args: ReportConflictArgs) -> dict[str, Any]:
        return self._propose(
            token, "conflict", args.concept, args.statement, args.evidence, args.note
        )

    def instructions(self, token: AgentToken) -> str:
        ws = self.project(token).name
        latest = self.latest_revision(token)
        text = f"Ontology: the versioned ontology of project '{ws}'. "
        if token.revision_pin is not None:
            text += (
                f"This token is pinned to r{token.revision_pin}: every tool answers from that "
                "revision. "
            )
        elif latest is not None:
            kind = "published" if publishing.served_revision(self.project(token)) else "latest"
            text += f"The {kind} revision is r{latest}; tools answer from it by default. "
        else:
            text += "No ontology has been built yet. "
        mode = write_mode(token.scopes)
        propose = (
            "This token has the propose scope: propose_claim and report_conflict suggest a "
            "synonym, a definition or a conflict with verbatim quotes from stored documents; "
            "a person decides in the review inbox and a proposal is never evidence. "
            if mode
            else "This token is read-only: propose_claim and report_conflict are refused. "
        )
        return (
            text + "Every tool reads, except propose_claim / report_conflict, which only "
            "propose. " + propose + "Start with get_ontology_summary or search_concepts, then "
            "get_concept for definitions, relations and evidence (every answer has `basis`: "
            "its revision and the sources changed since it was built; concepts have a "
            "`status`: confirmed, table, model_verified or model_unverified); verify_claim "
            "checks one statement against that evidence (supported, contradicted, not_found "
            "or stale, with cited quotes; a model judgment, so use it sparingly); "
            "sparql_query runs SPARQL over the RDF/OWL graph."
        )


# --- HTTP helpers ------------------------------------------------------------------------


def _unauthorized() -> JSONResponse:
    return JSONResponse(
        {"error": "unauthorized", "detail": "a valid bearer token is required"},
        status_code=401,
        headers={"WWW-Authenticate": 'Bearer realm="ontology"'},
    )


def _error(status: int, code: str, detail: str, **headers: str) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status, headers=headers)


def _too_large() -> JSONResponse:
    return _error(413, "too_large", f"request body exceeds {MAX_BODY_BYTES // 1024} KB")


async def _read_body(request: Request) -> bytes | None:
    """The request body, or None when it exceeds :data:`MAX_BODY_BYTES`."""
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > MAX_BODY_BYTES:
        return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > MAX_BODY_BYTES:
            return None
    return bytes(buf)


def _rpc_error(mid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _ints(params: dict[str, str], *names: str) -> dict[str, Any]:
    out: dict[str, Any] = dict(params)
    for name in names:
        if name in out:
            try:
                out[name] = int(out[name])
            except ValueError as exc:
                raise ToolError(400, "invalid_arguments", f"{name}: must be an integer") from exc
    return out


# --- routes ------------------------------------------------------------------------------


def build_router(service: AgentService) -> APIRouter:
    router = APIRouter()

    async def gate(request: Request) -> AgentToken | Response:
        """The caller's token, or the 401/429 answer."""
        token = await anyio.to_thread.run_sync(service.authenticate, request)
        if token is None:
            return _unauthorized()
        refused = await anyio.to_thread.run_sync(service.clearance_refusal, token, request.url.path)
        if refused is not None:
            return JSONResponse(
                {
                    "error": "clearance",
                    "detail": f"this project's data is graded {refused[0]}: "
                    f"the token's creator is cleared for {refused[1]}",
                    "required": refused[0],
                    "clearance": refused[1],
                },
                status_code=403,
            )
        wait = service.retry_after(token.id)
        if wait is not None:
            return _error(
                429,
                "rate_limited",
                f"at most {rate_per_min()} requests a minute per token",
                **{"Retry-After": str(wait)},
            )
        await anyio.to_thread.run_sync(service.tokens.touch, token.id)
        return token

    async def call(token: AgentToken, surface: str, tool: str, arguments: Any) -> dict[str, Any]:
        """Run *tool* in a worker thread and record the call (domain errors included)."""
        start, ok = time.monotonic(), False
        try:
            wait = service.charge(token.id, tool)
            if wait is not None:
                raise ToolError(
                    429, "rate_limited", f"at most {rate_per_min()} requests a minute per token"
                )
            data = await anyio.to_thread.run_sync(service.run_tool, token, tool, arguments)
            ok = True
            return data
        finally:
            ms = int((time.monotonic() - start) * 1000)
            await anyio.to_thread.run_sync(
                service.tokens.record_call, token.id, surface, tool, ok, ms
            )

    # --- MCP ------------------------------------------------------------------------

    @router.post(MCP_PATH, include_in_schema=False)
    async def mcp(request: Request) -> Response:
        token = await gate(request)
        if isinstance(token, Response):
            return token
        raw = await _read_body(request)
        if raw is None:
            return _too_large()
        try:
            msg = json.loads(raw)
        except (ValueError, RecursionError):  # RecursionError: absurdly deep nesting
            return JSONResponse(_rpc_error(None, -32700, "parse error"))
        if isinstance(msg, list):
            if not msg:
                return JSONResponse(_rpc_error(None, -32600, "empty batch"))
            if len(msg) > MAX_BATCH:
                return JSONResponse(
                    _rpc_error(None, -32600, f"batch too large (at most {MAX_BATCH} messages)")
                )
            # gate() charged the request once, which covers its first tool call; every
            # further tool call of the batch is charged on its own
            charged = [False]
            out = []
            for m in msg:
                if await request.is_disconnected():
                    break  # nobody reads the answer: run nothing more
                reply = await rpc(token, m, charged)
                if reply is not None:
                    out.append(reply)
            return JSONResponse(out) if out else Response(status_code=202)
        reply = await rpc(token, msg, [False])
        return JSONResponse(reply) if reply is not None else Response(status_code=202)

    async def rpc(token: AgentToken, m: Any, charged: list[bool]) -> dict[str, Any] | None:
        if not isinstance(m, dict) or not isinstance(m.get("method"), str):
            mid = m.get("id") if isinstance(m, dict) else None
            return _rpc_error(mid, -32600, "invalid request")
        if "id" not in m:  # a notification: no answer
            return None
        mid, method = m["id"], m["method"]
        params = m.get("params") or {}
        if not isinstance(params, dict):
            return _rpc_error(mid, -32602, "params must be an object")
        if method == "initialize":
            asked = params.get("protocolVersion")
            res: Any = {
                "protocolVersion": asked if asked in PROTOCOLS else PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "ontology", "version": __version__},
                "instructions": await anyio.to_thread.run_sync(service.instructions, token),
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": tools_for_token(token)}
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or name not in _MODELS:
                return _rpc_error(mid, -32602, f"unknown tool: {str(name)[:80]}")
            try:
                if charged[0] and service.retry_after(token.id) is not None:
                    raise ToolError(
                        429, "rate_limited", f"at most {rate_per_min()} requests a minute per token"
                    )
                charged[0] = True
                data = await call(token, "mcp", name, params.get("arguments"))
            except ToolError as exc:
                text = json.dumps(exc.body(), ensure_ascii=False)
                res = {"content": [{"type": "text", "text": text}], "isError": True}
            except Exception:  # noqa: BLE001 - answered as a JSON-RPC error
                logger.exception("agent tool %s failed", name)
                return _rpc_error(mid, -32603, "internal error (see service.log)")
            else:
                res = {
                    "content": [
                        {"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}
                    ],
                    "structuredContent": data,
                    "isError": False,
                }
        else:
            return _rpc_error(mid, -32601, f"method not found: {method[:80]}")
        return {"jsonrpc": "2.0", "id": mid, "result": res}

    @router.api_route(MCP_PATH, methods=["GET", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    async def mcp_other() -> Response:
        return JSONResponse(
            {"error": "method_not_allowed", "detail": "MCP takes POST only (no SSE stream)"},
            status_code=405,
            headers={"Allow": "POST"},
        )

    # --- REST -----------------------------------------------------------------------

    async def rest(request: Request, tool: str, args: Callable[[], dict[str, Any]]) -> Response:
        token = await gate(request)
        if isinstance(token, Response):
            return token
        try:
            data = await call(token, "rest", tool, args())
        except ToolError as exc:
            return _error(exc.status, exc.code, exc.message)
        return JSONResponse(data)

    def query(request: Request, *ints: str, rename: dict[str, str] | None = None):
        def build() -> dict[str, Any]:
            params = {(rename or {}).get(k, k): v for k, v in request.query_params.items()}
            return _ints(params, *ints)

        return build

    @router.get(f"{REST_PREFIX}/revisions", include_in_schema=False)
    async def rest_revisions(request: Request) -> Response:
        return await rest(request, "list_revisions", query(request, "limit"))

    @router.get(f"{REST_PREFIX}/ontology", include_in_schema=False)
    async def rest_ontology(request: Request) -> Response:
        return await rest(request, "get_ontology_summary", query(request, "revision"))

    @router.get(f"{REST_PREFIX}/concepts", include_in_schema=False)
    async def rest_concepts(request: Request) -> Response:
        return await rest(
            request,
            "search_concepts",
            query(request, "limit", "revision", rename={"q": "query"}),
        )

    @router.get(f"{REST_PREFIX}/concepts/{{concept_id}}", include_in_schema=False)
    async def rest_concept(request: Request, concept_id: str) -> Response:
        build = query(request, "revision")
        return await rest(request, "get_concept", lambda: {**build(), "id": concept_id})

    @router.post(f"{REST_PREFIX}/sparql", include_in_schema=False)
    async def rest_sparql(request: Request) -> Response:
        token = await gate(request)
        if isinstance(token, Response):
            return token
        raw = await _read_body(request)
        if raw is None:
            return _too_large()
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            return _error(400, "invalid_arguments", "the body must be a JSON object")
        try:
            data = await call(token, "rest", "sparql_query", body)
        except ToolError as exc:
            return _error(exc.status, exc.code, exc.message)
        return JSONResponse(data)

    @router.post(f"{REST_PREFIX}/verify", include_in_schema=False)
    async def rest_verify(request: Request) -> Response:
        return await rest_body(request, "verify_claim", {})

    async def rest_body(request: Request, tool: str, extra: dict[str, Any]) -> Response:
        """A POST tool whose JSON body holds its arguments (plus *extra* from the path)."""
        token = await gate(request)
        if isinstance(token, Response):
            return token
        raw = await _read_body(request)
        if raw is None:
            return _too_large()
        try:
            body = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            return _error(400, "invalid_arguments", "the body must be a JSON object")
        if not isinstance(body, dict):
            return _error(400, "invalid_arguments", "the body must be a JSON object")
        try:
            data = await call(token, "rest", tool, {**body, **extra})
        except ToolError as exc:
            return _error(exc.status, exc.code, exc.message)
        return JSONResponse(data)

    @router.post(f"{REST_PREFIX}/proposals/claim", include_in_schema=False)
    async def rest_propose_claim(request: Request) -> Response:
        return await rest_body(request, "propose_claim", {})

    @router.post(f"{REST_PREFIX}/proposals/conflict", include_in_schema=False)
    async def rest_report_conflict(request: Request) -> Response:
        return await rest_body(request, "report_conflict", {})

    @router.get(f"{REST_PREFIX}/exports", include_in_schema=False)
    async def rest_exports(request: Request) -> Response:
        return await rest(request, "list_exports", query(request))

    @router.get(f"{REST_PREFIX}/exports/{{rev}}.zip", include_in_schema=False)
    async def rest_export_zip(request: Request, rev: str) -> Response:
        token = await gate(request)
        if isinstance(token, Response):
            return token
        start, ok = time.monotonic(), False
        try:
            if token.revision_pin is not None:
                number = rev[1:] if rev[:1].lower() == "r" else rev
                if (
                    not (number.isascii() and number.isdigit() and len(number) <= 12)
                    or int(number) != token.revision_pin
                ):
                    return _error(
                        403,
                        "revision_pinned",
                        f"this token is pinned to revision {token.revision_pin}",
                    )
            try:
                view = service.project(token)
                allowed = await anyio.to_thread.run_sync(publishing.served_revisions, view)
                resp = await anyio.to_thread.run_sync(
                    functools.partial(
                        export_zip_response,
                        service.api.settings,
                        rev,
                        view,
                        only_revisions=allowed,
                    )
                )
            except ApiError as exc:
                return _error(exc.status, exc.error, exc.detail)
            except ToolError as exc:
                return _error(exc.status, exc.code, exc.message)
            ok = True
            return resp
        finally:
            ms = int((time.monotonic() - start) * 1000)
            await anyio.to_thread.run_sync(
                service.tokens.record_call, token.id, "rest", "download_export", ok, ms
            )

    @router.get(f"{REST_PREFIX}/openapi.json", include_in_schema=False)
    async def rest_openapi() -> Response:
        return JSONResponse(openapi_schema())

    return router


def openapi_schema() -> dict[str, Any]:
    """OpenAPI 3.1 description of the ``/agent/v1`` routes (only those)."""

    def param(name: str, where: str, schema: dict[str, Any], **kw: Any) -> dict[str, Any]:
        return {"name": name, "in": where, "schema": schema, **kw}

    def ref(name: str) -> dict[str, str]:
        return {"$ref": f"#/components/schemas/{name}"}

    revision = param("revision", "query", {"type": "integer", "minimum": 1})
    err_content = {"application/json": {"schema": ref("ErrorResponse")}}
    errors = {
        "401": {
            "description": "Missing, invalid, revoked or expired token.",
            "content": err_content,
        },
        "403": {
            "description": "revision_pinned: the token serves another revision; "
            "scope_required, forbidden: the propose tools' refusals.",
            "content": err_content,
        },
        "404": {
            "description": "Unknown revision or concept, or no snapshot yet.",
            "content": err_content,
        },
        "429": {
            "description": "Rate limit; see Retry-After.",
            "content": err_content,
        },
    }

    def op(
        summary: str,
        params: list[dict[str, Any]] | None = None,
        *,
        response_schema: str = "TrustEnvelope",
        **extra: Any,
    ) -> Any:
        return {
            "summary": summary,
            "parameters": params or [],
            "responses": {
                "200": {
                    "description": "OK (JSON with `revision` and `basis`)",
                    "content": {"application/json": {"schema": ref(response_schema)}},
                },
                **errors,
            },
            **extra,
        }

    tools = {t["name"]: t for t in TOOLS}

    schemas: dict[str, Any] = {
        "ErrorResponse": {
            "type": "object",
            "properties": {
                "error": {"type": "string"},
                "detail": {"type": "string"},
            },
            "required": ["error", "detail"],
        },
        "TrustStatus": {
            "type": "string",
            "enum": ["confirmed", "table", "model_verified", "model_unverified"],
            "description": "Verification status of a concept or cited evidence.",
        },
        "HumanVerified": {
            "type": ["object", "null"],
            "description": "Set when a person confirmed the concept, Term or relation "
            "(null otherwise). Separate from `status`: a `table` Term can be confirmed. "
            "`stale`: its content changed since, so it needs another look and should not "
            "be relied on. `by` is an opaque id of the person (never an address) and "
            "`by_name` their display name; both null when accounts are off. An agent proposal never "
            "sets this; `agent_assisted` marks a person's acceptance of one.",
            "properties": {
                "by": {"type": ["string", "null"]},
                "by_name": {"type": ["string", "null"]},
                "at": {"type": "string"},
                "expert": {"type": "boolean"},
                "stale": {"type": "boolean"},
                "agent_assisted": {"type": "boolean"},
            },
            "required": ["at", "expert", "stale"],
        },
        "Basis": {
            "type": "object",
            "description": "Evidence freshness envelope attached to every agent response.",
            "properties": {
                "revision": {"type": ["integer", "null"], "minimum": 1},
                "revision_created_at": {"type": ["string", "null"], "format": "date-time"},
                "stale_sources": {"type": ["array", "null"], "items": {"type": "string"}},
                "stale": {"type": ["boolean", "null"]},
                "basis_error": {"type": "string"},
            },
            "required": ["revision", "revision_created_at", "stale_sources", "stale"],
        },
        "TrustEnvelope": {
            "type": "object",
            "description": "Trust envelope carried by every JSON response: revision and freshness basis.",
            "properties": {
                "revision": {"type": ["integer", "null"], "minimum": 1},
                "basis": ref("Basis"),
            },
            "required": ["revision", "basis"],
        },
        "EvidenceEntry": {
            "type": "object",
            "properties": {
                "quote": {"type": "string"},
                "verified": {"type": "boolean"},
                "page": {"type": ["integer", "null"]},
                "document": {"type": "string"},
                "path": {"type": "string"},
                "sha256": {"type": "string"},
            },
            "required": ["quote", "verified", "document", "sha256"],
        },
        "ConceptHit": {
            "type": "object",
            "description": "Concept summary returned by search_concepts.",
            "properties": {
                "id": {"type": "string"},
                "name": {"type": "string"},
                "display_name": {
                    "type": "string",
                    "description": "Present when `name` carries a table qualifier: the plain "
                    "name to show. Pass `name` (or the id) back, not this.",
                },
                "kind": {"type": "string"},
                "origin": {"type": "string", "enum": ["structured", "document", "aligned"]},
                "source": {"type": ["string", "null"]},
                "synonyms": {"type": "array", "items": {"type": "string"}},
                "definition": {"type": ["string", "null"]},
                "evidence_count": {"type": "integer", "minimum": 0},
                "status": ref("TrustStatus"),
                "human_verified": ref("HumanVerified"),
                "evidence": {"type": "array", "items": ref("EvidenceEntry")},
            },
            "required": ["id", "name", "kind", "origin", "status"],
        },
        "ConceptSearchResult": {
            "allOf": [
                ref("TrustEnvelope"),
                {
                    "type": "object",
                    "properties": {
                        "items": {"type": "array", "items": ref("ConceptHit")},
                        "total": {"type": "integer", "minimum": 0},
                    },
                    "required": ["items", "total"],
                },
            ]
        },
        "ConceptDetail": {
            "allOf": [
                ref("TrustEnvelope"),
                {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "name": {"type": "string"},
                        "display_name": {"type": "string"},
                        "kind": {"type": "string"},
                        "origin": {"type": "string"},
                        "source": {"type": ["string", "null"]},
                        "definition": {"type": ["string", "null"]},
                        "synonyms": {"type": "array", "items": {"type": "string"}},
                        "status": ref("TrustStatus"),
                        "human_verified": ref("HumanVerified"),
                        "relations": {
                            "type": "array",
                            "description": "Each relation carries its own `human_verified`.",
                            "items": {"type": "object"},
                        },
                        "evidence": {"type": "array", "items": ref("EvidenceEntry")},
                        "alignments": {"type": "array", "items": {"type": "object"}},
                        "decisions": {"type": "array", "items": {"type": "object"}},
                        "pending_proposals": {"type": "integer", "minimum": 0},
                        "open_conflicts": {"type": "integer", "minimum": 0},
                    },
                    "required": ["id", "name", "kind", "origin", "status"],
                },
            ]
        },
        "Citation": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "concept": {"type": "string"},
                "concept_display_name": {
                    "type": "string",
                    "description": "Present when `concept` carries a table qualifier: "
                    "the plain name to show.",
                },
                "quote": {"type": "string"},
                "document": {"type": "string"},
                "sha256": {"type": "string"},
                "page": {"type": ["integer", "null"]},
                "verified": {"type": "boolean"},
                "status": ref("TrustStatus"),
                "human_verified": ref("HumanVerified"),
            },
            "required": ["id", "concept", "quote", "document", "sha256", "verified", "status"],
        },
        "VerifyResult": {
            "allOf": [
                ref("TrustEnvelope"),
                {
                    "type": "object",
                    "description": "Fail-closed claim verification verdict with verbatim citations.",
                    "properties": {
                        "verdict": {
                            "type": "string",
                            "enum": ["supported", "contradicted", "not_found", "stale"],
                        },
                        "explanation": {"type": "string"},
                        "citations": {
                            "type": "array",
                            "description": "Quotes of concepts a person confirmed first.",
                            "items": ref("Citation"),
                        },
                        "evidence_basis": {
                            "type": "object",
                            "description": "How many cited quotes ground a concept a person "
                            "confirmed. `basis`: confirmed (all), mixed (some), model (none). "
                            "The verdict itself is always the model's reading.",
                            "properties": {
                                "total": {"type": "integer", "minimum": 0},
                                "confirmed": {"type": "integer", "minimum": 0},
                                "basis": {
                                    "type": "string",
                                    "enum": ["confirmed", "mixed", "model"],
                                },
                            },
                        },
                        "concepts": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "string"},
                                    "label": {"type": "string"},
                                    "display_name": {
                                        "type": "string",
                                        "description": "Present when `label` carries a "
                                        "table qualifier: the plain name to show.",
                                    },
                                    "status": ref("TrustStatus"),
                                    "human_verified": ref("HumanVerified"),
                                },
                                "required": ["id", "label", "status"],
                            },
                        },
                        "retrieved": {
                            "type": "object",
                            "properties": {
                                "concepts": {"type": "integer", "minimum": 0},
                                "relations": {"type": "integer", "minimum": 0},
                                "evidence": {"type": "integer", "minimum": 0},
                            },
                            "required": ["concepts", "relations", "evidence"],
                        },
                        "model_called": {"type": "boolean"},
                        "prompt_version": {"type": "string"},
                        "reason": {"type": "string"},
                        "judged": {"type": "string", "enum": ["supported", "contradicted"]},
                    },
                    "required": [
                        "verdict",
                        "explanation",
                        "citations",
                        "concepts",
                        "retrieved",
                        "model_called",
                        "prompt_version",
                    ],
                },
            ]
        },
        "RevisionListResult": {
            "allOf": [
                ref("TrustEnvelope"),
                {
                    "type": "object",
                    "properties": {"revisions": {"type": "array", "items": {"type": "object"}}},
                    "required": ["revisions"],
                },
            ]
        },
        "OntologySummary": {
            "allOf": [
                ref("TrustEnvelope"),
                {
                    "type": "object",
                    "properties": {
                        "created_at": {"type": "string"},
                        "run_id": {"type": "string"},
                        "workspace": {"type": "string"},
                        "base_iri": {"type": "string"},
                        "sources": {"type": "array", "items": {"type": "object"}},
                        "counts": {"type": "object"},
                        "alignment": {"type": "object"},
                    },
                    "required": ["workspace", "base_iri", "sources", "counts"],
                },
            ]
        },
        "SparqlResult": {
            "allOf": [
                ref("TrustEnvelope"),
                {
                    "type": "object",
                    "properties": {
                        "type": {
                            "type": "string",
                            "enum": ["SELECT", "ASK", "CONSTRUCT", "DESCRIBE"],
                        },
                        "columns": {"type": "array", "items": {"type": "string"}},
                        "rows": {"type": "array", "items": {"type": "array"}},
                        "boolean": {"type": "boolean"},
                        "turtle": {"type": "string"},
                        "total": {"type": "integer", "minimum": 0},
                        "truncated": {"type": "boolean"},
                    },
                    "required": ["type"],
                },
            ]
        },
        "ProposalResult": {
            "allOf": [
                ref("TrustEnvelope"),
                {
                    "type": "object",
                    "properties": {
                        "proposal": {"type": "object"},
                        "duplicate": {"type": "boolean"},
                    },
                    "required": ["proposal", "duplicate"],
                },
            ]
        },
        "ExportListResult": {
            "allOf": [
                ref("TrustEnvelope"),
                {
                    "type": "object",
                    "properties": {"exports": {"type": "array", "items": {"type": "object"}}},
                    "required": ["exports"],
                },
            ]
        },
    }

    paths = {
        f"{REST_PREFIX}/revisions": {
            "get": op(
                tools["list_revisions"]["description"],
                [param("limit", "query", {"type": "integer", "minimum": 1, "maximum": 500})],
                response_schema="RevisionListResult",
            )
        },
        f"{REST_PREFIX}/ontology": {
            "get": op(
                tools["get_ontology_summary"]["description"],
                [revision],
                response_schema="OntologySummary",
            )
        },
        f"{REST_PREFIX}/concepts": {
            "get": op(
                tools["search_concepts"]["description"],
                [
                    param("q", "query", {"type": "string", "maxLength": 200}),
                    param("limit", "query", {"type": "integer", "minimum": 1, "maximum": 50}),
                    param("kind", "query", {"type": "string"}),
                    revision,
                ],
                response_schema="ConceptSearchResult",
            )
        },
        f"{REST_PREFIX}/concepts/{{concept_id}}": {
            "get": op(
                tools["get_concept"]["description"],
                [param("concept_id", "path", {"type": "string"}, required=True), revision],
                response_schema="ConceptDetail",
            )
        },
        f"{REST_PREFIX}/verify": {
            "post": op(
                tools["verify_claim"]["description"],
                response_schema="VerifyResult",
                requestBody={
                    "required": True,
                    "content": {
                        "application/json": {"schema": tools["verify_claim"]["inputSchema"]}
                    },
                },
            )
        },
        f"{REST_PREFIX}/sparql": {
            "post": op(
                tools["sparql_query"]["description"],
                response_schema="SparqlResult",
                requestBody={
                    "required": True,
                    "content": {
                        "application/json": {"schema": tools["sparql_query"]["inputSchema"]}
                    },
                },
            )
        },
        f"{REST_PREFIX}/proposals/claim": {
            "post": op(
                tools["propose_claim"]["description"],
                response_schema="ProposalResult",
                requestBody={
                    "required": True,
                    "content": {
                        "application/json": {"schema": tools["propose_claim"]["inputSchema"]}
                    },
                },
            )
        },
        f"{REST_PREFIX}/proposals/conflict": {
            "post": op(
                tools["report_conflict"]["description"],
                response_schema="ProposalResult",
                requestBody={
                    "required": True,
                    "content": {
                        "application/json": {"schema": tools["report_conflict"]["inputSchema"]}
                    },
                },
            )
        },
        f"{REST_PREFIX}/exports": {
            "get": op(tools["list_exports"]["description"], response_schema="ExportListResult")
        },
        f"{REST_PREFIX}/exports/{{rev}}.zip": {
            "get": {
                **op(
                    "One export revision folder as a zip (rev: 3 or r0003).",
                    [param("rev", "path", {"type": "string"}, required=True)],
                ),
                "responses": {
                    "200": {
                        "description": "The zip",
                        "content": {"application/zip": {}},
                    },
                    **errors,
                },
            }
        },
    }
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Ontology agent API",
            "version": __version__,
            "description": (
                "Access to the built ontology. Every operation reads, except the "
                "POST /proposals/* ones (a token with the propose scope; they only propose). "
                "The same tools are served over MCP (Streamable HTTP, JSON-RPC 2.0) at "
                f"POST {MCP_PATH}."
            ),
        },
        "paths": paths,
        "components": {
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}},
            "schemas": schemas,
        },
        "security": [{"bearer": []}],
    }


def install(app: FastAPI, api: Api) -> AgentService:
    """Mount ``POST /mcp`` and ``/agent/v1/*`` on *app*."""
    service = AgentService(
        api,
        lambda: getattr(app.state, "sparql", None),
    )
    app.state.agent = service
    app.include_router(build_router(service))
    return service


# --- token management (/api/agent/*) ----------------------------------------------------


class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    #: serve only this snapshot revision (None: follow the latest)
    revision_pin: int | None = Field(None, ge=1)
    #: days until the token expires (None: never)
    expires_days: Literal[30, 90] | None = None
    #: read (always) | propose
    scopes: list[str] = Field(default_factory=lambda: ["read"], max_length=30)


ONCE_NOTE = "This token is shown only once: copy it now."


def add_management_routes(router: APIRouter, api: Api, ctx_dep: Any = None) -> None:
    """``/api/agent/*`` on a project router (the UI and :class:`~ontology.cli_ops.
    LocalApi` share it): the tokens and usage of the request's project (*ctx_dep*: the
    :class:`~ontology.web.projects.ProjectContext` dependency; None = the default
    project). Another project's token id reads as unknown (404)."""
    from ontology.web.projects import default_project

    Ctx = Depends(ctx_dep or default_project(api))  # noqa: N806

    def guard(fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except TokenError as exc:
            raise ApiError(exc.status, exc.code, exc.message) from exc

    @router.get("/agent/tokens")
    def list_agent_tokens(ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("agent.tokens")
        tokens = ctx.store.agent_tokens().list_tokens()
        emails: dict[str, str] = {}
        creator_ids = {t.created_by for t in tokens if t.created_by}
        if creator_ids:
            from ontology.store.accounts import Accounts

            accounts = Accounts(api.store)
            for uid in creator_ids:
                user = accounts.get(uid)
                if user is not None:
                    emails[uid] = user.email
        items = []
        for t in tokens:
            item = t.to_dict()
            item["id"] = t.id
            item["created_by"] = emails.get(t.created_by, t.created_by) if t.created_by else None
            items.append(item)
        return {"tokens": items}

    @router.post("/agent/tokens", status_code=201)
    def create_agent_token(body: dict[str, Any], ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("agent.tokens")
        try:
            req = TokenIn.model_validate(body)
        except ValidationError as exc:
            raise ApiError(400, "invalid_request", _validation_text(exc)) from exc
        name = " ".join(req.name.split())
        if not name:
            raise ApiError(400, "invalid_request", "name: must not be blank")
        if req.revision_pin is not None and (
            ctx.store.get_snapshot(req.revision_pin, with_model=False) is None
            or not publishing.is_served(ctx.store, req.revision_pin)
        ):
            raise ApiError(404, "unknown_revision", f"unknown revision {req.revision_pin}")
        try:
            scopes = normalize_scopes(req.scopes)
        except ValueError as exc:
            raise ApiError(400, "invalid_scope", str(exc)) from exc
        raw, record = ctx.store.agent_tokens().create(
            name,
            revision_pin=req.revision_pin,
            expires_days=req.expires_days,
            created_by=ctx.user_id,
            scopes=scopes,
        )
        ctx.audit(
            "token.create",
            target=record.id,
            detail={
                "name": name,
                "revision_pin": req.revision_pin,
                "expires_days": req.expires_days,
                "scopes": list(scopes),
            },
        )
        return {"token": raw, "record": record.to_dict(), "note": ONCE_NOTE}

    def forget(request: Request, token_id: str) -> None:
        service = getattr(request.app.state, "agent", None)
        if service is not None:  # the CLI's in-process app has no agent surface
            service.forget(token_id)

    @router.post("/agent/tokens/{token_id}/rotate")
    def rotate_agent_token(
        token_id: str, request: Request, ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        ctx.require("agent.tokens")
        raw, record = guard(
            lambda: ctx.store.agent_tokens().rotate(token_id, created_by=ctx.user_id)
        )
        forget(request, token_id)
        ctx.audit("token.rotate", target=token_id)
        return {"token": raw, "record": record.to_dict(), "note": ONCE_NOTE}

    @router.delete("/agent/tokens/{token_id}")
    def revoke_agent_token(
        token_id: str, request: Request, ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        ctx.require("agent.tokens")
        record = guard(lambda: ctx.store.agent_tokens().revoke(token_id)).to_dict()
        forget(request, token_id)
        ctx.audit("token.revoke", target=token_id)
        return record

    @router.get("/agent/usage")
    def agent_usage(
        days: int | None = Query(None, ge=1, le=365), ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        ctx.require("agent.tokens")
        return ctx.store.agent_tokens().usage(days)

    @router.get("/agent/tools")
    def agent_tools(ctx: ProjectContext = Ctx) -> dict[str, Any]:  # noqa: ARG001 - access
        return {
            "tools": tool_catalog(),
            "write_tools": sorted(WRITE_TOOLS),
            "scopes": ["read", "propose"],
            "protocol": PROTOCOL,
            "mcp_path": MCP_PATH,
            "rest_base": REST_PREFIX,
            "rate_per_min": rate_per_min(),
            "max_body_bytes": MAX_BODY_BYTES,
        }
