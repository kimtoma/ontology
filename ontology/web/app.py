# SPDX-License-Identifier: MIT
"""Ontology service (:7800): the web UI (``/ui/``) and its REST API
(``/api/*``, ``ontology/web/api.py``), plus the upstream shims below.

``POST /ingest`` and ``POST /ingest/delete`` stand in for the upstream ingestion service
(``INGESTION_SERVICE_URL``): upstream calls them when a connection is created/deleted.
Both answer 202 and do the work in a background thread. ``/v1/*`` is the OpenAI-compatible
chat router (``ontology/web/providers/``): Ollama or OpenAI-compatible passthrough,
or the user's logged-in ``claude`` / ``codex`` CLI.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import JSONResponse, Response

from ontology.config import Settings
from ontology.engine.pg import connect
from ontology.web.runs import RunManager

logger = logging.getLogger("ontology.web")

_SECRET_MARKERS = ("password", "secret", "token", "api_key", "apikey", "credential")


def redact(value: Any) -> Any:
    """Copy of *value* with secret-looking keys masked (for logs and the request log)."""
    if isinstance(value, dict):
        return {
            k: "***" if any(m in str(k).lower() for m in _SECRET_MARKERS) else redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def _run_ingest(database: str, settings: Settings) -> None:
    from ontology.engine import jobs
    from ontology.store.db import Store

    try:
        result = jobs.run_ingest_job(
            database,
            settings=settings,
            store=Store.for_settings(settings),
        )
        if result is not None:
            logger.info("ingest run %s for %r: %s", result.run_id, database, result.status)
    except Exception:  # noqa: BLE001 - background thread: the run row holds the error
        logger.exception("ingest for database %r failed", database)


def enqueue_ingest(connection: dict, settings: Settings | None = None) -> threading.Thread | None:
    """Run the ``ingest`` step (only) for *connection* in a background thread.

    Skipped inside the job when a build for the same source is active (``onto build``
    registers the connection, which makes upstream call this, then ingests in-process).
    """
    database = str(connection.get("database") or "").strip()
    if not database:
        logger.warning("ingest request without a database name ignored")
        return None
    settings = settings or Settings.from_env()
    thread = threading.Thread(
        target=_run_ingest,
        args=(database, settings),
        daemon=True,
        name=f"ontology-ingest-{database}",
    )
    thread.start()
    return thread


def _run_delete(database: str, settings: Settings) -> None:
    if not database.strip():
        return
    from ontology.engine.jobs import prepare_upstream_env, setup_job_logging

    setup_job_logging(settings)
    try:
        prepare_upstream_env(settings)
        from auto_ontology.dal.reset import delete_all_data

        delete_all_data(database)
        logger.info("deleted ingested data for database %r", database)
    except Exception:  # noqa: BLE001 - best-effort, like upstream's ingestion service
        logger.exception("delete of ingested data for database %r failed", database)


def enqueue_delete(database: str, settings: Settings | None = None) -> threading.Thread:
    """Tear down a database's ingested graph and embeddings (``trigger_reset`` target)."""
    settings = settings or Settings.from_env()
    thread = threading.Thread(
        target=_run_delete,
        args=(database, settings),
        daemon=True,
        name=f"ontology-delete-{database}",
    )
    thread.start()
    return thread


def delete_refusal(store: Any, database: str, project: str | None) -> tuple[int, str] | None:
    """Why ``/ingest/delete`` of *database* must be refused for a caller naming *project*
    (an id or slug), or None. The database's source -- in any project, a database belongs
    to one -- must be of that project; upstream itself names no project (then nothing is
    refused)."""
    if project is None:
        return None
    from ontology.store.db import ProjectNotFound
    from ontology.structured import pipeline

    try:
        view = store.project(project)
    except ProjectNotFound:
        return 404, f"unknown project {project[:80]!r}"
    source = pipeline.source_for_database(store, database)
    if source is not None and source.project_id != view.id:
        return 409, f"database {database!r} belongs to another project"
    return None


def _sweep_stale_runs(store: Any) -> None:
    """Fail the runs a killed process left 'running' (also sourceless ``/ingest`` runs,
    which no job's own pre-check ever looks at), so the UI and their SSE streams end."""
    from ontology.engine import jobs

    try:
        before = [r.id for r in store.active_runs()]
        alive = {r.id for r in jobs.reap_stale_runs(store, None)}
    except Exception:  # noqa: BLE001 - a sweep must never keep the service from starting
        logger.exception("stale run sweep failed")
        return
    reaped = [run_id for run_id in before if run_id not in alive]
    if reaped:
        logger.info("startup sweep: reaped %d stale run(s): %s", len(reaped), ", ".join(reaped))


#: Shared mode: seconds between the background stale-run sweeps of every service process
#: (with the 120 s heartbeat TTL a dead owner's run ends failed within about 150 s).
SWEEP_INTERVAL_S = 30.0


def _start_sweeper(store: Any) -> tuple[threading.Event, threading.Thread] | None:
    """Shared mode only: a daemon thread that sweeps the stale runs of every project each
    :data:`SWEEP_INTERVAL_S`, so a killed worker's run fails without anyone opening it.
    Failures are logged and never end the thread. None with SQLite (no thread)."""
    from ontology.engine.jobs import root_store

    if not getattr(root_store(store), "shared", False):
        return None
    stop = threading.Event()

    def loop() -> None:
        from ontology.engine import jobs

        while not stop.wait(SWEEP_INTERVAL_S):
            try:
                jobs.reap_stale_runs(store, None)
            except Exception:  # noqa: BLE001 - the next tick retries
                logger.warning("background stale run sweep failed", exc_info=True)

    thread = threading.Thread(target=loop, name="ontology-run-sweeper", daemon=True)
    thread.start()
    return stop, thread


def _recover_exports(settings: Settings, store: Any) -> None:
    """Restore an export a crash left only in its ``.prev-*`` backup (logged per folder)."""
    from ontology.engine.export_job import recover_interrupted_exports

    try:
        recover_interrupted_exports(settings, store)
    except Exception:  # noqa: BLE001 - a recovery must never keep the service from starting
        logger.exception("startup export recovery failed")


def _llms_txt(settings: Settings) -> str:
    """Machine-readable product & API summary for ``GET /llms.txt`` (no secrets or tenant data)."""
    from ontology.web.agent_api import MCP_PATH, PROTOCOL, REST_PREFIX, TOOLS, WRITE_TOOLS

    base = settings.public_url.rstrip("/")
    lines = [
        "# Ontology",
        "",
        "> Versioned enterprise ontology over structured databases/files and unstructured",
        "> documents, with verifiable evidence quotes, trust statuses, fail-closed claim",
        "> verification, read-only SPARQL queries, and human-reviewed agent proposals.",
        "",
        "## Agent Endpoints",
        f"- MCP Streamable HTTP (JSON-RPC 2.0, protocol {PROTOCOL}): POST {base}{MCP_PATH}",
        f"- MCP Discovery: GET {base}/.well-known/mcp",
        f"- Agent REST API: {base}{REST_PREFIX}",
        f"- Public OpenAPI 3.1 Schema (unauthenticated): GET {base}{REST_PREFIX}/openapi.json",
        "",
        "## Authentication",
        "- Bearer token: `Authorization: Bearer aok_...`",
        "- Scopes: `read` (default; read-only tools) and `propose` (adds proposal tools).",
        "- Proposals wait in the human review inbox and never alter the ontology or act as evidence.",
        "",
        "## Trust Envelope",
        "- Every JSON tool answer includes `revision` and `basis` (`revision_created_at`, `stale_sources`, `stale`).",
        "- Concepts carry trust `status`: `confirmed`, `table`, `model_verified`, or `model_unverified`.",
        "- `verify_claim` is fail-closed and cites verbatim stored document quotes.",
        "",
        "## Tools",
    ]
    for tool in TOOLS:
        scope = "propose" if tool["name"] in WRITE_TOOLS else "read"
        first_sentence = tool["description"].split(". ", 1)[0].rstrip(".")
        lines.append(f"- `{tool['name']}` ({scope}): {first_sentence}.")
    lines.append("")
    return "\n".join(lines)


def _well_known_mcp(settings: Settings) -> dict[str, Any]:
    """Machine-readable MCP discovery document for ``GET /.well-known/mcp`` (no tenant data)."""
    from ontology import __version__
    from ontology.web.agent_api import MCP_PATH, PROTOCOL, PROTOCOLS, REST_PREFIX

    base = settings.public_url.rstrip("/")
    return {
        "name": "ontology",
        "version": __version__,
        "description": (
            "Versioned enterprise ontology with verifiable evidence, fail-closed claim "
            "verification, SPARQL queries, and human-reviewed proposals."
        ),
        "protocolVersion": PROTOCOL,
        "supportedProtocolVersions": list(PROTOCOLS),
        "transport": {
            "type": "streamable-http",
            "endpoint": f"{base}{MCP_PATH}",
            "method": "POST",
        },
        "authentication": {
            "type": "bearer",
            "scheme": "Bearer",
            "scopes": ["read", "propose"],
        },
        "rest": {
            "base": f"{base}{REST_PREFIX}",
            "openapi": f"{base}{REST_PREFIX}/openapi.json",
        },
        "documentation": {
            "llms": f"{base}/llms.txt",
        },
    }


def create_app(
    settings: Settings | None = None,
    *,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    runs: RunManager | None = None,
    providers: Any = None,
) -> FastAPI:
    from ontology.web import api
    from ontology.web.providers.router import Registry, build_router

    settings = settings or Settings.from_env()
    _provider_logging()
    from ontology import __version__

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        _recover_exports(settings, state.store)  # (state: api.install below)
        sweeper = _start_sweeper(state.store)
        app.state.sweeper = sweeper
        yield
        if sweeper is not None:
            sweeper[0].set()
            sweeper[1].join(timeout=5)
        _shutdown_providers(registry)
        sparql = getattr(app.state, "sparql", None)
        if sparql is not None:  # stop its worker processes, running queries included
            sparql.close()

    app = FastAPI(title="Ontology", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    # /v1/*: OpenAI-compatible chat router (Ollama/OpenAI passthrough or a CLI provider).
    registry = providers or Registry(settings, llm_transport)
    app.state.providers = registry
    app.include_router(build_router(settings, llm_transport, registry))
    # /api/* + the UI at /ui/ (/ redirects there)
    state = api.install(app, settings, runs)
    state.providers = registry  # /api/status.providers, POST /api/providers/test
    _sweep_stale_runs(state.store)
    _sweep_provider_workdirs(settings)

    @app.get("/health/live")
    def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/llms.txt", include_in_schema=False)
    def llms_txt() -> Response:
        return Response(_llms_txt(settings), media_type="text/plain; charset=utf-8")

    @app.get("/.well-known/mcp", include_in_schema=False)
    def well_known_mcp() -> JSONResponse:
        return JSONResponse(_well_known_mcp(settings))

    @app.get("/health")
    def health() -> JSONResponse:
        checks: dict[str, dict[str, str]] = {}
        try:
            with connect(settings) as conn:
                conn.execute("select 1")
            checks["postgres"] = {"status": "ok"}
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            checks["postgres"] = {"status": "error", "detail": type(exc).__name__}
        backend = f"{settings.backend_url}/api/health/live"
        try:
            code = httpx.get(backend, timeout=2.0).status_code
            checks["backend"] = (
                {"status": "ok"} if code == 200 else {"status": "error", "detail": f"HTTP {code}"}
            )
        except httpx.HTTPError as exc:
            checks["backend"] = {"status": "error", "detail": type(exc).__name__}
        healthy = all(c["status"] == "ok" for c in checks.values())
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "checks": checks},
            status_code=200 if healthy else 503,
        )

    @app.post("/ingest", status_code=202)
    def ingest(connection: dict = Body(...)) -> dict[str, str]:  # noqa: B008
        safe = redact(connection)
        logger.info("POST /ingest database=%r", connection.get("database"))
        settings.run_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "received_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "database": connection.get("database"),
            "connection": safe,
        }
        with (settings.run_dir / "ingest-requests.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        enqueue_ingest(connection, settings)
        return {"status": "accepted"}

    @app.post("/ingest/delete", status_code=202)
    def ingest_delete(database_name: str, project: str | None = None) -> dict[str, str]:
        # upstream server/ingestion/proxy.py:trigger_reset (called on connection delete)
        logger.info("POST /ingest/delete database=%r", database_name)
        if not database_name.strip():
            # delete_all_data(None) would wipe every database: never forward a blank name.
            raise HTTPException(status_code=422, detail="database_name is required")
        refusal = delete_refusal(state.store, database_name, project)
        if refusal is not None:
            raise HTTPException(status_code=refusal[0], detail=refusal[1])
        enqueue_delete(database_name, settings)
        return {"status": "accepted"}

    return app


def _shutdown_providers(registry: Any) -> None:
    """Provider shutdown hooks (codex: write a refreshed login back to the user's)."""
    for provider in getattr(registry, "providers", {}).values():
        hook = getattr(provider, "on_shutdown", None)
        if callable(hook):
            try:
                hook()
            except Exception:  # noqa: BLE001 - never block the shutdown
                logger.exception("%s shutdown hook failed", getattr(provider, "name", "?"))


def _sweep_provider_workdirs(settings: Settings) -> None:
    """Remove per-call CLI workdirs a killed service left in the temp dir."""
    from ontology.web.providers.base import sweep_workdirs

    try:
        removed = sweep_workdirs(settings.home)
    except Exception:  # noqa: BLE001 - a sweep must never keep the service from starting
        logger.exception("provider workdir sweep failed")
        return
    if removed:
        logger.info("startup sweep: removed %d stale provider workdir(s)", removed)


def _provider_logging() -> None:
    """Provider log lines (stream breaks, failures) in service.log."""
    plog = logging.getLogger("ontology.providers")
    if not plog.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        plog.addHandler(handler)
        plog.setLevel(logging.INFO)
        plog.propagate = False


_app: FastAPI | None = None


def __getattr__(name: str) -> FastAPI:
    """``ontology.web.app:app`` for uvicorn, built lazily so importing has no side effects."""
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(name)
