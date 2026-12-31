# SPDX-License-Identifier: MIT
"""CLI parity with the web UI: every page's function as a command (``--json`` for scripts).

Two ways to reach the same handlers the UI calls:

* :class:`LocalApi` -- the ``/api`` router of :mod:`ontology.web.api` mounted in this
  process over the store (no service needed): ontology revisions / diff / concepts /
  concept / graph, sources freshness, samples, exports. The answers are the UI's, byte for
  byte, because they come from the same route functions.
* :class:`ServiceClient` -- HTTP to the running service (``settings.service_url``) for
  what only the service holds: run details and cancellation (its run manager), live run
  events, the playground (its index, conversations and LLM), the restart. Unreachable ->
  exit 2 with the ``up`` hint.

``settings show|test|set`` use :mod:`ontology.web.settings_api` (the Settings page's
own functions: origin rule, shell-override refusal, dimension guard); ``show`` asks the
service first so ``running``/``restart_required`` describe the running processes.

Projects: with ``--project``/``-p`` (or ``ONTOLOGY_PROJECT``) every project-scoped
call goes to ``/api/projects/<project>/...``; without it, to the ``/api/...`` aliases of
the default project. ``project list|show|create|rename|archive|unarchive`` manage them.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import typer

from ontology.i18n import msg

if TYPE_CHECKING:  # httpx is imported on first use: ``onto version``/``--help`` skip it
    import httpx


class _Cli:
    """``ontology.cli`` on first use (it imports this module at its end)."""

    def __getattr__(self, name: str) -> Any:
        from ontology import cli

        return getattr(cli, name)


base = _Cli()

PREFIX = "/api"
#: API paths without a project (never under ``/api/projects/<project>``).
INSTALLATION_PATHS = (
    "/settings",
    "/status",
    "/providers",
    "/projects",
    "/auth",
    "/audit",
    "/users",
)


def api_path(path: str, project: str | None) -> str:
    """The URL path of the API call *path* for *project* (None = the default project's
    alias): ``/api/projects/<project>/runs`` or ``/api/runs``; installation-wide calls
    (:data:`INSTALLATION_PATHS`) always ``/api/...``."""
    if project is None or path.split("?", 1)[0].startswith(INSTALLATION_PATHS):
        return PREFIX + path
    segment = quote(project, safe="")
    if segment in (".", ".."):  # a URL client resolves dot segments: -p .. would be /api/runs
        segment = segment.replace(".", "%2E")
    return f"{PREFIX}/projects/{segment}{path}"


#: Seconds `settings restart --wait` waits for the restart to finish.
RESTART_WAIT_S = 240.0
RESTART_POLL_S = 1.0
#: Rows of each diff section printed in text mode (``--json`` has them all).
DIFF_ROWS = 20


class ServiceDown(Exception):
    """The service does not answer (connection refused / connect timeout)."""

    def __init__(self, url: str) -> None:
        super().__init__(url)
        self.url = url


class CallError(Exception):
    """An API error answer: ``{"error": code, "detail": text, ...}`` with its status."""

    def __init__(self, status: int, error: str, detail: str, body: Any = None) -> None:
        super().__init__(detail)
        self.status, self.error, self.detail = status, error, detail
        self.body = body if isinstance(body, dict) else {"error": error, "detail": detail}


def _decode(resp: httpx.Response) -> Any:
    if resp.status_code >= 400:
        try:
            body = resp.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            detail = body.get("detail")
            if not isinstance(detail, str):
                detail = json.dumps(detail, ensure_ascii=False, default=str)[:600]
            raise CallError(
                resp.status_code, str(body.get("error") or "invalid_request"), detail, body
            )
        raise CallError(resp.status_code, "http_error", resp.text[:300])
    return resp


def parse_sse(lines: Iterator[str]) -> Iterator[tuple[str, Any, str | None]]:
    """``(event, data, id)`` per SSE event; ``data`` is decoded JSON when it parses."""
    event, data, ev_id = "message", [], None
    for line in lines:
        if line == "":
            if data:
                raw = "\n".join(data)
                try:
                    value: Any = json.loads(raw)
                except ValueError:
                    value = raw
                yield event, value, ev_id
            event, data, ev_id = "message", [], None
            continue
        if line.startswith(":"):
            continue  # keep-alive comment
        name, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if name == "event":
            event = value
        elif name == "data":
            data.append(value)
        elif name == "id":
            ev_id = value
    if data:
        raw = "\n".join(data)
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw
        yield event, value, ev_id


def _agent_v1_path(
    path: str, params: dict[str, Any] | None = None
) -> tuple[str, dict[str, Any] | None] | None:
    """Map a console API path to ``/agent/v1/...`` when authenticating with an agent token
    (``aok_...``). Returns None when no ``/agent/v1`` equivalent exists."""
    clean, _, query = path.partition("?")
    suffix = f"?{query}" if query else ""
    if clean == "/ontology":
        return f"/agent/v1/ontology{suffix}", params
    if clean == "/ontology/revisions":
        return f"/agent/v1/revisions{suffix}", params
    if clean == "/ontology/concepts":
        mapped = dict(params) if isinstance(params, dict) else params
        if isinstance(mapped, dict):
            mapped.pop("page", None)
            if "size" in mapped and "limit" not in mapped:
                try:
                    mapped["limit"] = min(50, max(1, int(mapped.pop("size"))))
                except (TypeError, ValueError):
                    mapped.pop("size", None)
        return f"/agent/v1/concepts{suffix}", mapped
    if clean.startswith("/ontology/concepts/"):
        seg = clean.removeprefix("/ontology/concepts/")
        return f"/agent/v1/concepts/{seg}{suffix}", params
    if clean == "/verify":
        return f"/agent/v1/verify{suffix}", params
    if clean == "/playground/sparql":
        return f"/agent/v1/sparql{suffix}", params
    if clean == "/exports":
        return f"/agent/v1/exports{suffix}", params
    if clean.startswith("/exports/") and clean.endswith(".zip"):
        seg = clean.removeprefix("/exports/")
        return f"/agent/v1/exports/{seg}{suffix}", params
    return None


class _Caller:
    client: httpx.Client
    url: str
    #: the project the calls go to (None = the default project's ``/api`` aliases)
    project: str | None = None

    def _request_target(self, path: str, kw: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if path.startswith("/agent/v1"):
            return path, kw
        if getattr(self, "is_agent_token", False):
            mapped = _agent_v1_path(path, kw.get("params"))
            if mapped is not None:
                new_path, new_params = mapped
                if new_params is not kw.get("params"):
                    kw = {**kw, "params": new_params}
                return new_path, kw
        return api_path(path, self.project), kw

    def raw(self, method: str, path: str, **kw: Any) -> httpx.Response:
        """The response of a successful call (an error answer raises :class:`CallError`)."""
        import httpx

        target, call_kw = self._request_target(path, kw)
        try:
            resp = self.client.request(method, target, **call_kw)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ServiceDown(self.url) from exc
        except httpx.HTTPError as exc:
            raise CallError(0, "connection_error", type(exc).__name__) from exc
        _decode(resp)
        return resp

    def call(self, method: str, path: str, **kw: Any) -> Any:
        """The decoded JSON body of a successful call."""
        return self.raw(method, path, **kw).json()

    def events(self, method: str, path: str, **kw: Any) -> Iterator[tuple[str, Any, str | None]]:
        import httpx

        target, call_kw = self._request_target(path, kw)
        try:
            with self.client.stream(method, target, **call_kw) as resp:
                if resp.status_code >= 400:
                    resp.read()
                    _decode(resp)
                yield from parse_sse(resp.iter_lines())
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise ServiceDown(self.url) from exc
        except httpx.HTTPError as exc:
            raise CallError(0, "stream_broken", type(exc).__name__) from exc


def http_client(settings: Any) -> httpx.Client:
    """The HTTP client of local :class:`ServiceClient` (tests replace this function)."""
    import httpx

    return httpx.Client(
        base_url=settings.service_url, timeout=httpx.Timeout(600.0, connect=5.0), trust_env=False
    )


def remote_http_client(base_url: str, token: str = "") -> httpx.Client:
    """The HTTP client of remote :class:`ServiceClient` (respects corporate HTTP proxies)."""
    import httpx

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.Client(
        base_url=base_url,
        headers=headers,
        timeout=httpx.Timeout(600.0, connect=10.0),
        trust_env=True,
    )


def remote_target() -> tuple[str, str, str | None] | None:
    """Resolved ``(server, token, project)`` when a remote server is configured via
    ``--server``, ``ONTOLOGY_SERVER``, or ``~/.config/ontology/cli.json``; else None."""
    import os

    from ontology.config import (
        SERVER_ENV,
        TOKEN_ENV,
        load_cli_config,
        normalize_server_url,
        url_origin,
    )

    cfg = load_cli_config()
    raw_server = (base._server() or os.environ.get(SERVER_ENV, "").strip() or cfg.server).strip()
    if not raw_server:
        return None
    try:
        server = normalize_server_url(raw_server)
    except ValueError as exc:
        _error("invalid_server", str(exc), 2)
    env_token = os.environ.get(TOKEN_ENV, "").strip()
    if env_token:
        token = env_token
    elif cfg.token and cfg.server and url_origin(cfg.server) == url_origin(server):
        token = cfg.token
    else:
        token = ""
    project = base._project() or (cfg.project or None)
    return server, token, project


class ServiceClient(_Caller):
    """Calls to a local running service (``127.0.0.1:<port>``, no proxy) or a configured
    remote server (``--server`` / ``ONTOLOGY_SERVER`` / ``cli.json``, Bearer auth,
    ``trust_env=True``)."""

    def __init__(
        self,
        settings: Any | None = None,
        project: str | None = None,
        *,
        server: str | None = None,
        token: str = "",
    ) -> None:
        self.settings = settings
        self.project = project
        self.token = token.strip()
        if server:
            self.remote = True
            self.url = server.rstrip("/")
            self.client = remote_http_client(self.url, self.token)
            return
        from ontology.config import internal_headers

        assert settings is not None
        self.remote = False
        self.url = settings.service_url
        self.client = http_client(settings)
        # accounts on: the service trusts this installation's local key (admin, ``cli``)
        headers = getattr(self.client, "headers", None)
        if headers is not None:
            headers.update(internal_headers(settings, base._as_user()))

    @property
    def is_agent_token(self) -> bool:
        return self.remote and self.token.startswith("aok_")


def local_app(settings: Any) -> Any:
    """A FastAPI app with only the UI's ``/api`` router over *settings*' store."""
    from fastapi import FastAPI
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse

    from ontology.web.api import Api, ApiError, build_router

    app = FastAPI()
    app.state.api = Api(settings)
    app.include_router(build_router(app.state.api))

    @app.exception_handler(ApiError)
    async def _api_error(_request: Any, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            {"error": exc.error, "detail": exc.detail, **exc.extra}, status_code=exc.status
        )

    @app.exception_handler(RequestValidationError)
    async def _invalid(_request: Any, exc: RequestValidationError) -> JSONResponse:
        detail = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        )[:600]
        return JSONResponse({"error": "invalid_request", "detail": detail}, status_code=400)

    return app


class LocalApi(_Caller):
    """The UI's ``/api`` route functions run in this process (the service may be down)."""

    def __init__(self, settings: Any, project: str | None = None) -> None:
        from fastapi.testclient import TestClient

        from ontology.config import INTERNAL_AS_HEADER

        self.url = "local"
        self.project = project
        self.client = TestClient(local_app(settings), base_url="http://127.0.0.1")
        if base._as_user():
            self.client.headers[INTERNAL_AS_HEADER] = base._as_user()


# --- shared helpers -----------------------------------------------------------------


def _json(value: Any) -> None:
    typer.echo(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _json_mode() -> bool:
    """True when the running command (or its group) was given ``--json``."""
    try:  # typer >= 0.2x runs its own copy of click
        from typer._click.globals import get_current_context
    except ImportError:  # pragma: no cover - older typer on the real click
        from click import get_current_context

    ctx = get_current_context(silent=True)
    while ctx is not None:
        if ctx.params.get("as_json"):
            return True
        ctx = ctx.parent
    return False


def _error(
    error: str, detail: str, code: int, *, extra: dict[str, Any] | None = None, text: str = ""
) -> None:
    """Exit *code* with ``error: detail`` on stderr; under ``--json`` also the envelope
    ``{"error", "detail", ...}`` on stdout (every command, every failure)."""
    if _json_mode():
        _json({"error": error, "detail": detail, **(extra or {})})
    base._fail(text or f"{error}: {detail}", code=code)


def _call_error(exc: CallError) -> None:
    extra = {k: v for k, v in exc.body.items() if k not in ("error", "detail")}
    key = f"ops.error.{exc.error}"  # an error with a message of its own (ko/en)
    text = msg(key) if msg(key) != key else ""
    _error(exc.error, exc.detail, 1, extra={**extra, "status": exc.status}, text=text)


def _service_down(exc: ServiceDown) -> None:
    text = msg("ops.service_down", url=exc.url)
    _error("service_down", text, 2, text=text)


def _guard(fn: Callable[[], Any], *, as_json: bool = False) -> Any:
    """*fn*'s result; a service that is down exits 2, an API error exits 1 (``--json``:
    the error envelope on stdout)."""
    try:
        return fn()
    except ServiceDown as exc:
        _service_down(exc)
    except CallError as exc:
        _call_error(exc)


def _run_seg(run_id: str) -> str:
    """*run_id* as one URL path segment (anything but a run id: exit 2)."""
    from ontology.web.runs import RUN_ID_RE

    if not RUN_ID_RE.fullmatch(run_id):
        _error("invalid_run_id", f"invalid run id {run_id!r}", 2)
    return quote(run_id, safe="")


def _concept_seg(concept_id: str) -> str:
    from ontology.web.api import CONCEPT_ID_RE

    if not CONCEPT_ID_RE.fullmatch(concept_id):
        _error("invalid_concept_id", f"invalid concept id {concept_id!r}", 2)
    return quote(concept_id, safe="")


def _export_path(path: str) -> str:
    """An export file path as quoted URL segments; refuses what could leave the folder
    or change the request (``.``/``..``, empty segments, absolute, ``\\``, ``?``, ``#``)."""
    parts = path.split("/")
    if (
        not path
        or path.startswith("/")
        or any(c in path for c in "\\?#\x00")
        or any(p in ("", ".", "..") for p in parts)
    ):
        _error("invalid_path", f"invalid export path {path!r}", 2)
    return "/".join(quote(p, safe="") for p in parts)


def _local(settings: Any | None = None) -> _Caller:
    target = remote_target()
    if target is not None:
        server, token, project = target
        return ServiceClient(None, project=project, server=server, token=token)
    return LocalApi(settings or base._settings(), project=base._project())


def _service(settings: Any | None = None) -> ServiceClient:
    target = remote_target()
    if target is not None:
        server, token, project = target
        return ServiceClient(None, project=project, server=server, token=token)
    return ServiceClient(settings or base._settings(), project=base._project())


def _shown(name: Any) -> str:
    """A concept name for a person: without the table qualifier the engine adds to a Term
    name already in use (``--json`` keeps the stored name)."""
    from ontology.playground.suggest import display_name

    return display_name(str(name))


def _short(value: Any, size: int = 60) -> str:
    text = " ".join(str(value if value is not None else "-").split())
    return text if len(text) <= size else text[: size - 1] + "…"


def _jsonable(value: Any) -> str:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return "-" if value is None else str(value)


# --- ontology -----------------------------------------------------------------------

ontology_app = typer.Typer(help=msg("help.ontology"), invoke_without_command=True)


def _print_ontology_summary(body: dict[str, Any]) -> None:
    counts = body.get("counts") or {}
    typer.echo(f"r{body.get('revision', '-')}")
    if counts:
        typer.echo("counts: " + " ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    sources = body.get("sources") or []
    if sources:
        names = [s["name"] if isinstance(s, dict) else str(s) for s in sources]
        typer.echo("sources: " + ", ".join(names))


@ontology_app.callback()
def ontology_main(
    ctx: typer.Context,
    revision: int = typer.Option(None, "--revision", min=1, help=msg("help.opt.revision")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    if ctx.invoked_subcommand is not None:
        return
    if as_json:
        params = {"revision": revision} if revision else {}
        _json(_guard(lambda: _local().call("GET", "/ontology", params=params), as_json=True))
        return
    if remote_target() is not None:
        params = {"revision": revision} if revision else {}
        body = _guard(lambda: _local().call("GET", "/ontology", params=params))
        _print_ontology_summary(body)
        return
    base.ontology_summary(revision)


@ontology_app.command("revisions", help=msg("help.ontology.revisions"))
def ontology_revisions(
    limit: int = typer.Option(50, "--limit", min=1, max=500, help=msg("help.opt.limit")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    body = _guard(lambda: _local().call("GET", "/ontology/revisions", params={"limit": limit}))
    if as_json:
        _json(body)
        return
    approval = any("published" in r for r in body["revisions"])  # keys exist only while on

    def mark(r: dict[str, Any]) -> str:
        key = (
            "published"
            if r.get("published")
            else "candidate"
            if r.get("candidate")
            else "was_published"
            if r.get("was_published")
            else ""
        )
        return msg(f"ops.revision_mark.{key}") if key else "-"

    rows = [
        (
            f"r{r['revision']}",
            *((mark(r),) if approval else ()),
            (r["created_at"] or "-")[:19],
            r["run_id"],
            r.get("run_kind") or "-",
            str(r["counts"].get("classes", 0)),
            str(r["counts"].get("individuals", 0)),
            str(r["counts"].get("merged_concepts", 0)),
            ", ".join(s["name"] for s in r["sources"] if s.get("included")) or "-",
        )
        for r in body["revisions"]
    ]
    if not rows:
        typer.echo(msg("ops.no_snapshot"))
        return
    header = ("REVISION", "CREATED", "RUN", "KIND", "CLASSES", "INDIVIDUALS", "MERGED", "SOURCES")
    if approval:
        header = (header[0], "STATE", *header[1:])
    typer.echo(base._table(header, rows))


@ontology_app.command("publish", help=msg("help.ontology.publish"))
def ontology_publish(
    expected: int = typer.Option(
        None, "--expected", min=1, help=msg("help.ontology.publish.expected")
    ),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    state = _guard(lambda: _local().call("GET", "/ontology/publish"), as_json=as_json)
    candidate = (state.get("candidate") or {}).get("revision")
    if state["approval"] and candidate is None and expected is None:
        _error("no_candidate", msg("ops.no_candidate_to_publish"), 1)
    payload = {
        "expected_published": state["published_revision"],
        "expected_candidate": expected if expected is not None else candidate,
    }
    body = _guard(lambda: _local().call("POST", "/ontology/publish", json=payload), as_json=as_json)
    if as_json:
        _json(body)
        return
    typer.echo(msg("ops.published", revision=body["published_revision"]))


@ontology_app.command("restore", help=msg("help.ontology.restore"))
def ontology_restore(
    revision: int = typer.Argument(..., min=1, help=msg("help.ontology.restore.revision")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    body = _guard(
        lambda: _local().call("POST", "/ontology/restore", json={"revision": revision}),
        as_json=as_json,
    )
    if as_json:
        _json(body)
        return
    typer.echo(msg("ops.restored", revision=body["published_revision"]))


def _diff_section(title: str, part: dict[str, Any], label: Callable[[dict[str, Any]], str]) -> None:
    totals = part.get("totals", {})
    keys = [k for k in ("added", "removed", "changed") if k in part]
    typer.echo(f"{title}: " + ", ".join(f"{k} {totals.get(k, 0)}" for k in keys))
    for key in keys:
        sign = {"added": "+", "removed": "-", "changed": "~"}[key]
        rows = part.get(key) or []
        for entry in rows[:DIFF_ROWS]:
            typer.echo(f"  {sign} {label(entry)}")
        if totals.get(key, len(rows)) > DIFF_ROWS:
            typer.echo(f"  {sign} … {msg('ops.more', count=totals[key] - DIFF_ROWS)}")


@ontology_app.command("diff", help=msg("help.ontology.diff"))
def ontology_diff(
    from_: int = typer.Option(None, "--from", min=1, help=msg("help.ontology.diff.from")),
    to: int = typer.Option(None, "--to", min=1, help=msg("help.ontology.diff.to")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    params = {k: v for k, v in (("from", from_), ("to", to)) if v}
    body = _guard(lambda: _local().call("GET", "/ontology/diff", params=params), as_json=as_json)
    if as_json:
        _json(body)
        return
    typer.echo(f"r{body['from']} -> r{body['to']}" if body["from"] else f"(none) -> r{body['to']}")

    def node(e: dict[str, Any]) -> str:
        fields = f"  [{', '.join(e['fields'])}]" if e.get("fields") else ""
        kind = f" ({e['kind']})" if e.get("kind") else ""
        return f"{e.get('name') or e.get('id')}{kind}  {e.get('id', '')}{fields}"

    def axiom(e: dict[str, Any]) -> str:
        parts = [e.get(k) for k in ("subject_name", "kind", "object_name")]
        names = " ".join(str(p) for p in parts) if all(parts) else _jsonable(e)
        return names + ("  (accepted)" if e.get("accepted") else "  (proposed)")

    _diff_section("classes", body["classes"], node)
    _diff_section("axioms", body["axioms"], axiom)
    _diff_section(
        "merges",
        body["merges"],
        lambda e: f"{e.get('concept_name')} -> {e.get('term_name')}",
    )
    src = body.get("sources", {})
    typer.echo(
        f"sources: added {', '.join(src.get('added') or []) or '-'}; "
        f"removed {', '.join(src.get('removed') or []) or '-'}"
    )
    delta = body.get("counts_delta") or {}
    typer.echo(
        "counts: " + (" ".join(f"{k}{v:+d}" for k, v in sorted(delta.items())) or "unchanged")
    )


@ontology_app.command("quality", help=msg("help.ontology.quality"))
def ontology_quality(
    revision: int = typer.Option(None, "--revision", min=1, help=msg("help.opt.revision")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    params = {"revision": revision} if revision else {}
    body = _guard(lambda: _local().call("GET", "/ontology/quality", params=params), as_json=as_json)
    if as_json:
        _json(body)
        return
    typer.echo(f"r{body['revision']}  {body['concepts']} concept(s)")
    for check in body["checks"]:
        share = "-" if check["share"] is None else f"{check['share'] * 100:.0f}%"
        typer.echo(f"  {check['id']:<10} {share:>4}  {check['passed']}/{check['total']}")
        for item in check["items"][:5]:
            typer.echo(f"      - {item['label']} ({item['kind'] or '-'})  {item['id']}")
        if check["missing"] > 5:
            typer.echo(f"      ... {check['missing'] - 5} more (--json)")


@ontology_app.command("concepts", help=msg("help.ontology.concepts"))
def ontology_concepts(
    q: str = typer.Option("", "-q", "--query", help=msg("help.ontology.concepts.q")),
    kind: str = typer.Option("", "--kind", help=msg("help.ontology.concepts.kind")),
    origin: str = typer.Option("", "--origin", help=msg("help.ontology.concepts.origin")),
    source: str = typer.Option("", "--source", help=msg("help.ontology.concepts.source")),
    revision: int = typer.Option(None, "--revision", min=1, help=msg("help.opt.revision")),
    page: int = typer.Option(1, "--page", min=1, help=msg("help.opt.page")),
    size: int = typer.Option(50, "--size", min=1, max=200, help=msg("help.opt.size")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    params: dict[str, Any] = {"q": q, "kind": kind, "origin": origin, "source": source}
    params = {k: v for k, v in params.items() if v}
    params.update(page=page, size=size, **({"revision": revision} if revision else {}))
    body = _guard(
        lambda: _local().call("GET", "/ontology/concepts", params=params), as_json=as_json
    )
    if as_json:
        _json(body)
        return
    rows = []
    for item in body["items"]:
        best = (item.get("alignment") or {}).get("best")
        align = f"{best['relation']} {best['label']}" if best else "-"
        if item.get("folded_into"):
            align = f"folded into {_shown(item['folded_into']['name'])}"
        rows.append(
            (
                item["id"],
                _short(_shown(item["name"]), 40),
                item["kind"],
                item["origin"],
                item.get("source") or "-",
                _short(align, 40),
                str(item.get("evidence_count", 0)),
                _verified_cell(item.get("human_verified")),
            )
        )
    if rows:
        header = ("ID", "NAME", "KIND", "ORIGIN", "SOURCE", "ALIGNMENT", "EVIDENCE", "CONFIRMED")
        typer.echo(base._table(header, rows))
    else:
        typer.echo(msg("ops.no_concepts"))
    typer.echo(
        msg(
            "ops.page",
            page=body.get("page", 1),
            pages=body.get("pages", 1),
            total=body["total"],
            revision=body["revision"],
        )
    )


def _verified_cell(mark: Any, *, full: bool = False) -> str:
    """How a ``human_verified`` mark reads in a table cell (``-``: nobody confirmed it)."""
    if not isinstance(mark, dict):
        return "-"
    # ``by`` is an opaque id: only the display name is shown (nobody with accounts off)
    who = str(mark.get("by_name") or msg("ops.verified.yes"))
    if mark.get("expert"):
        who = msg("ops.verified.expert", who=who)
    if mark.get("stale"):
        who = msg("ops.verified.stale", who=who)
    return f"{who}, {str(mark.get('at') or '')[:10]}" if full else who


@ontology_app.command("confirm", help=msg("help.ontology.confirm"))
def ontology_confirm(
    subject_id: str = typer.Argument(..., help=msg("help.ontology.confirm.id")),
    relation: bool = typer.Option(False, "--relation", help=msg("help.ontology.confirm.relation")),
    undo: bool = typer.Option(False, "--undo", help=msg("help.ontology.confirm.undo")),
    note: str = typer.Option("", "--note", help=msg("help.ontology.confirm.note")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    kind = "relation" if relation else "term" if subject_id.startswith("term-") else "concept"
    if undo:
        body = _guard(
            lambda: _local().call(
                "DELETE", "/ontology/confirmations", params={"kind": kind, "id": subject_id}
            ),
            as_json=as_json,
        )
    else:
        payload = {"kind": kind, "id": subject_id, "note": note}
        body = _guard(
            lambda: _local().call("POST", "/ontology/confirmations", json=payload),
            as_json=as_json,
        )
    if as_json:
        _json(body)
        return
    key = "ops.confirmed"
    if undo:
        key = "ops.unconfirmed_still" if body.get("human_verified") else "ops.unconfirmed"
    typer.echo(msg(key, kind=msg(f"ops.kind.{kind}"), id=subject_id))


@ontology_app.command("contributors", help=msg("help.ontology.contributors"))
def ontology_contributors(
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    body = _guard(lambda: _local().call("GET", "/contributors"), as_json=as_json)
    if as_json:
        _json(body)
        return
    typer.echo(
        msg("ops.contributors", total=body["total"], week=body["week"], threshold=body["threshold"])
    )
    shown = {p["actor"]: p.get("name") or p["actor"] for p in body.get("people") or []}
    rows = [
        (
            a["area"] or "-",
            str(a["confirmed"]),
            ", ".join(shown.get(e, e) for e in a.get("experts") or []) or "-",
            ", ".join(f"{p.get('name') or p['actor']} {p['count']}" for p in a.get("people") or [])
            or "-",
        )
        for a in body["areas"]
    ]
    if rows:
        typer.echo(base._table(("AREA", "CONFIRMED", "EXPERTS", "PEOPLE"), rows))


@ontology_app.command("concept", help=msg("help.ontology.concept"))
def ontology_concept(
    concept_id: str = typer.Argument(..., help=msg("help.ontology.concept.id")),
    revision: int = typer.Option(None, "--revision", min=1, help=msg("help.opt.revision")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    params = {"revision": revision} if revision else {}
    seg = _concept_seg(concept_id)
    body = _guard(
        lambda: _local().call("GET", f"/ontology/concepts/{seg}", params=params),
        as_json=as_json,
    )
    if as_json:
        _json(body)
        return
    echo = typer.echo
    echo(f"{_shown(body['name'])}  ({body['id']}, r{body['revision']})")
    echo(f"kind {body['kind']}  origin {body['origin']}  source {body.get('source') or '-'}")
    echo(msg("ops.confirmed_by", who=_verified_cell(body.get("human_verified"), full=True)))
    if body.get("folded_into"):
        echo(f"folded into: {_shown(body['folded_into']['name'])} ({body['folded_into']['id']})")
    if body.get("enriched_by"):
        echo(f"enriched by: {body['enriched_by']}")
    for d in body.get("definitions") or ([body["definition"]] if body.get("definition") else []):
        echo(f"definition: {d}")
    if body.get("description"):
        echo(f"description: {body['description']}")
    if body.get("tables"):
        echo(f"tables: {', '.join(body['tables'])}")
    echo(f"synonyms: {', '.join(body.get('synonyms') or []) or '-'}")
    rejected = body.get("rejected_aliases") or []
    echo(
        "rejected aliases: "
        + (", ".join(str(r.get("alias") or r) for r in rejected) if rejected else "-")
    )
    if body.get("merged_concepts"):
        echo(f"merged concepts: {', '.join(body['merged_concepts'])}")
    links = body.get("alignments") or []
    echo(f"alignments ({len(links)}):")
    for a in links:
        conf = a.get("confidence")
        status = a.get("status") or ("accepted" if a.get("accepted") else "proposed")
        echo(
            f"  {a['relation']:<8} {a.get('label') or a['with']}  ({a['with']})  "
            f"{f'{conf:.2f}' if isinstance(conf, (int, float)) else '-'}  {status}"
        )
    for title, key in (("attributes", "attributes"), ("relations", "relations")):
        entries = body.get(key) or []
        if entries:
            echo(f"{title} ({len(entries)}):")
            for e in entries[:30]:
                mark = e.get("human_verified")
                tail = f"  [confirmed: {_verified_cell(mark, full=True)}]" if mark else ""
                echo(f"  {_short(e.get('label') or e.get('id'), 100)}{tail}")
    evidence = body.get("evidence") or []
    echo(f"evidence ({len(evidence)}):")
    for e in evidence:
        where = e.get("document") or e.get("path") or "-"
        page = f" p.{e['page']}" if e.get("page") else ""
        mark = "" if e.get("verified") else " (unverified)"
        echo(f'  "{_short(e.get("quote"), 160)}"  {where}{page}{mark}')
    decisions = body.get("decisions") or []
    echo(f"decisions ({len(decisions)}):")
    for d in decisions:
        rel = f" {d['relation']}" if d.get("relation") and d["relation"] != "none" else ""
        applied = f"applied r{d['applied_revision']}" if d.get("applied_revision") else "unapplied"
        note = f"  note: {d['note']}" if d.get("note") else ""
        echo(
            f"  {d.get('kind', '-')}: {d['decision']}{rel} by {d.get('decided_by') or '-'} "
            f"{(d.get('decided_at') or '')[:19]} ({applied}){note}"
        )


@ontology_app.command("graph", help=msg("help.ontology.graph"))
def ontology_graph(
    layer: str = typer.Option("all", "--layer", help=msg("help.ontology.graph.layer")),
    evidence: bool = typer.Option(False, "--evidence", help=msg("help.ontology.graph.evidence")),
    revision: int = typer.Option(None, "--revision", min=1, help=msg("help.opt.revision")),
    out: Path = typer.Option(None, "--out", help=msg("help.ontology.graph.out")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    params: dict[str, Any] = {"layer": layer, "evidence": evidence}
    if revision:
        params["revision"] = revision
    body = _guard(lambda: _local().call("GET", "/ontology/graph", params=params), as_json=as_json)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(body, ensure_ascii=False, indent=2, default=str), "utf-8")
    if as_json:
        _json(body)
        return
    counts = body.get("counts") or {}
    typer.echo(
        f"r{body['revision']} layer {body['layer']}: {len(body['nodes'])} nodes, "
        f"{len(body['edges'])} edges"
        + (f" (truncated at {body['max_nodes']})" if body.get("truncated") else "")
    )
    if counts:
        typer.echo("counts: " + " ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if out is not None:
        typer.echo(msg("ops.written", path=out))


# --- runs ---------------------------------------------------------------------------

runs_app = typer.Typer(help=msg("help.runs"), invoke_without_command=True)


@runs_app.callback()
def runs_main(
    ctx: typer.Context,
    limit: int = typer.Option(20, "--limit", min=1, max=200, help=msg("help.opt.limit")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    if ctx.invoked_subcommand is not None:
        return
    if as_json:
        _json(_guard(lambda: _local().call("GET", "/runs", params={"limit": limit})))
        return
    base.runs_table(limit)


@runs_app.command("show", help=msg("help.runs.show"))
def runs_show(
    run_id: str = typer.Argument(..., help=msg("help.runs.id")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    seg = _run_seg(run_id)
    body = _guard(lambda: _service().call("GET", f"/runs/{seg}"), as_json=as_json)
    if as_json:
        _json(body)
        return
    typer.echo(
        f"run {body['id']}  {body['kind']}  {body['status']}"
        + (f"  source {body['source']}" if body.get("source") else "")
        + ("  (managed by the service)" if body.get("managed") else "")
    )
    typer.echo(
        f"started {body.get('started_at') or '-'}  finished {body.get('finished_at') or '-'}"
    )
    if body.get("error"):
        typer.echo(f"error: {body['error']}")
    if body.get("params"):
        typer.echo(f"params: {_jsonable(body['params'])}")
    rows = [
        (
            s["name"],
            s["status"],
            (s.get("started_at") or "-")[:19],
            (s.get("finished_at") or "-")[:19],
            _short(_jsonable(s.get("detail") or {}), 60) if s.get("detail") else "-",
        )
        for s in body.get("steps") or []
    ]
    if rows:
        typer.echo(base._table(("STEP", "STATUS", "STARTED", "FINISHED", "DETAIL"), rows))
    for label, bucket in (body.get("progress") or {}).items():
        typer.echo(f"{label}: " + " ".join(f"{k}={v}" for k, v in sorted(bucket.items())))


@runs_app.command("logs", help=msg("help.runs.logs"))
def runs_logs(
    run_id: str = typer.Argument(..., help=msg("help.runs.id")),
    follow: bool = typer.Option(False, "--follow", "-f", help=msg("help.runs.logs.follow")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.runs.logs.json")),
) -> None:
    from ontology.web.api import mask
    from ontology.web.runs import run_log_path

    _run_seg(run_id)
    if follow:
        status = None
        for event, data, _id in _guard(lambda: list_or_stream(run_id)):
            if as_json:
                typer.echo(json.dumps({"event": event, "data": data}, ensure_ascii=False))
            elif event == "log":
                typer.echo(data)
            elif event == "status":
                status = data.get("status") if isinstance(data, dict) else data
                typer.echo(f"[status] {status}", err=True)
            elif event == "step" and isinstance(data, dict):
                typer.echo(f"[step] {data.get('name')} {data.get('status')}", err=True)
        if status in ("failed", "partial", "cancelled"):
            raise typer.Exit(code=1)
        return
    settings = base._settings()
    store = base._store(settings)
    if store.get_run(run_id) is None:
        _error("unknown_run", f"unknown run {run_id!r}", 1)
    path = run_log_path(settings, run_id)
    if store.shared:  # the log lives in the store (any node's run)
        from ontology.web.runlog import StoreRunLogReader

        found = [
            raw.decode("utf-8", "replace") for _, raw in StoreRunLogReader(store, run_id).read()
        ]
    elif path.is_file():
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            found = [line.rstrip("\n") for line in fh]
    else:
        found = None
    if found is None or (store.shared and not found):
        from ontology.engine.jobs import jobs_log_path

        text = msg("ops.no_run_log", run=run_id, log=jobs_log_path(settings))
        _error("no_run_log", text, 1, text=text)
    for line in found:
        text = mask(line)
        if as_json:
            typer.echo(json.dumps({"event": "log", "data": text}, ensure_ascii=False))
        else:
            typer.echo(text)


def list_or_stream(run_id: str) -> Iterator[tuple[str, Any, str | None]]:
    """The run's live events (``GET /api/runs/{id}/events``) until ``end``, consumed eagerly
    per event so a service error surfaces before any output."""
    stream = _service().events("GET", f"/runs/{_run_seg(run_id)}/events")
    first = next(stream, None)  # raises ServiceDown / CallError here, inside _guard

    def rest() -> Iterator[tuple[str, Any, str | None]]:
        if first is None:
            return
        yield first
        try:
            for item in stream:
                yield item
                if item[0] == "end":
                    return
        except CallError as exc:
            typer.echo(f"{exc.error}: {exc.detail}", err=True)
            raise typer.Exit(code=1) from None

    return rest()


@runs_app.command("cancel", help=msg("help.runs.cancel"))
def runs_cancel(
    run_id: str = typer.Argument(..., help=msg("help.runs.id")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    seg = _run_seg(run_id)
    body = _guard(lambda: _service().call("POST", f"/runs/{seg}/cancel"), as_json=as_json)
    if as_json:
        _json(body)
        return
    typer.echo(msg("ops.cancel_requested", run=run_id))


# --- sources freshness ----------------------------------------------------------------


def _reasons(row: dict[str, Any]) -> str:
    if row.get("error"):
        return f"error {row['error']}"
    parts = []
    for r in row.get("reasons") or []:
        examples = ", ".join(Path(x).name or x for x in r.get("examples") or [])
        parts.append(f"{r['kind']}({r.get('count', 0)})" + (f": {examples}" if examples else ""))
    return "; ".join(parts) or "-"


def sources_freshness(
    refresh: bool = typer.Option(False, "--refresh", help=msg("help.sources.refresh")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    body = _guard(
        lambda: _local().call("GET", "/sources/freshness", params={"refresh": refresh}),
        as_json=as_json,
    )
    if as_json:
        _json(body)
        return
    rows = [
        (
            r["name"],
            r["kind"],
            r["state"],
            "yes" if r.get("stale") else ("?" if r.get("stale") is None else "no"),
            (r.get("last_built_at") or "-")[:19],
            _short(_reasons(r), 90),
        )
        for r in body["sources"]
    ]
    if not rows:
        typer.echo(msg("ops.no_sources"))
        return
    typer.echo(base._table(("SOURCE", "KIND", "STATE", "STALE", "LAST BUILT", "REASONS"), rows))
    typer.echo(msg("ops.stale_count", stale=body["stale"], total=len(rows)))


def sources_grade(
    names: list[str] = typer.Argument(..., help=msg("help.sources.grade.names")),
    grade: str = typer.Option(..., "--set", help=msg("help.sources.grade.set")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    payload = {"grades": dict.fromkeys(names, grade.strip().upper())}
    body = _guard(lambda: _local().call("PUT", "/sources/grades", json=payload), as_json=as_json)
    if as_json:
        _json(body)
        return
    for s in body["sources"]:
        label = msg("grade.confirmed", label=msg(f"grade.{s['grade']['effective']}"))
        typer.echo(f"{s['name']}: {label}")


def sources_profile(
    name: str = typer.Argument(..., help=msg("help.sources.profile.name")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    body = _guard(
        lambda: _local().call("GET", f"/sources/{quote(name, safe='')}/profile"), as_json=as_json
    )
    if as_json:
        _json(body)
        return
    if body["kind"] == "documents":
        typer.echo(msg("profile.documents", name=body["source"]))
        return
    if not body["tables"]:
        reason = body.get("unavailable")
        if reason == "not_built":
            typer.echo(msg("profile.not_built", name=body["source"]))
        elif reason == "stale":
            typer.echo(msg("profile.stale", name=body["source"]))
        elif reason:
            typer.echo(msg("profile.unavailable", reason=reason))
        return
    masked = msg("profile.masked")
    for n, table in enumerate(body["tables"]):
        if n:
            typer.echo("")
        rows = "-" if table["rows"] is None else table["rows"]
        typer.echo(msg("profile.rows", table=table["name"], rows=rows))
        origin = table.get("origin") or {}
        parts = [origin.get("kind", ""), origin.get("file", ""), origin.get("sheet", "")]
        typer.echo(msg("profile.from", origin=" ".join(p for p in parts if p) or "-"))
        if table.get("derived_from"):
            typer.echo(msg("profile.derived", tables=", ".join(table["derived_from"])))
        if table.get("skipped"):
            typer.echo(msg("profile.skipped", reason=table["skipped"]))
        if body["kind"] == "database":
            header = ("COLUMN", "TYPE", "REFERENCES", "CONCEPTS")
            cells = [
                (c["name"], c.get("type", ""), _ref_text(c), _concepts_text(c))
                for c in table["columns"]
            ]
        else:
            header = (
                "COLUMN", "TYPE", "NULLS", "DISTINCT", "MIN", "MAX", "TOP", "REFERENCES", "CONCEPTS"
            )  # fmt: skip
            cells = [_profile_row(c, masked) for c in table["columns"]]
        typer.echo(base._table(header, cells))
    if body["kind"] == "database":
        typer.echo(msg("profile.db_no_values"))
    if body.get("unavailable"):
        typer.echo(msg("profile.unavailable", reason=body["unavailable"]))


def _ref_text(col: dict[str, Any]) -> str:
    ref = col.get("references")
    return f"{ref['table']}.{ref['column']}" if ref else ""


def _concepts_text(col: dict[str, Any]) -> str:
    return ", ".join(c["label"] for c in col.get("concepts") or [])


def _profile_row(col: dict[str, Any], masked: str) -> tuple[str, ...]:
    hidden = "masked" in col
    top = ", ".join(f"{t['value']} ({t['count']})" for t in col.get("top") or [])
    return (
        col["name"],
        str(col.get("type", "")),
        str(col.get("nulls", "")),
        str(col.get("distinct", "")),
        masked if hidden else str(col.get("min", "")),
        masked if hidden else str(col.get("max", "")),
        masked if hidden else top,
        _ref_text(col),
        _concepts_text(col),
    )


# --- samples ------------------------------------------------------------------------

samples_app = typer.Typer(help=msg("help.samples"), no_args_is_help=True)


@samples_app.command("list", help=msg("help.samples.list"))
def samples_list(as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json"))) -> None:
    settings = base._settings()
    body = _guard(lambda: _local(settings).call("GET", "/samples"))
    if as_json:
        _json(body)
        return
    rows = []
    for s in body:
        expected = (s.get("durations") or {}).get(settings.chat_provider) or {}
        rows.append(
            (
                s["set"],
                ", ".join(f"{x['name']} ({x['kind']}, {x['files']} files)" for x in s["sources"]),
                "yes" if s.get("registered") else "no",
                expected.get("text") or "-",
            )
        )
    header = ("SET", "SOURCES", "REGISTERED", f"BUILD TIME ({settings.chat_provider})")
    typer.echo(base._table(header, rows))


@samples_app.command("load", help=msg("help.samples.load"))
def samples_load(
    set_name: str = typer.Argument(..., help=msg("help.samples.load.set")),
    replace: bool = typer.Option(False, "--replace", help=msg("help.samples.load.replace")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    payload = {"set": set_name, "replace": replace}
    try:
        try:  # the running service holds the workspace claim (no build starts meanwhile)
            body = _service().call("POST", "/samples/load", json=payload)
        except ServiceDown as exc:
            if remote_target() is not None:
                _service_down(exc)
            body = _local().call("POST", "/samples/load", json=payload)
    except CallError as exc:
        extra = {k: v for k, v in exc.body.items() if k not in ("error", "detail")}
        extra["status"] = exc.status
        if exc.error == "sample_conflict":
            for c in exc.body.get("conflicts") or []:
                typer.echo(msg("demo.conflict", **c), err=True)
            detail = exc.detail.split('; send "replace"')[0]
            hint = msg("ops.sample_replace_hint")
            _error(
                "sample_conflict", detail, 2, extra=extra, text=f"sample_conflict: {detail}\n{hint}"
            )
        _error(exc.error, exc.detail, 2 if exc.status == 400 else 1, extra=extra)
    if as_json:
        _json(body)
        return
    for m in body.get("messages") or []:
        typer.echo(f"  {m}")
    rows = [
        (s["name"], s["kind"], s.get("action") or "-", s.get("locator") or "-")
        for s in body["sources"]
    ]
    typer.echo(base._table(("SOURCE", "KIND", "ACTION", "LOCATOR"), rows))
    typer.echo(msg("ops.samples_next"))


@samples_app.command("try", help=msg("help.samples.try"))
def samples_try(
    set_name: str = typer.Argument("quickstart", help=msg("help.samples.load.set")),
    wait: bool = typer.Option(True, "--wait/--no-wait", help=msg("help.samples.try.wait")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    """The same path as the UI's "Try with sample data": POST /samples/try on the running
    service (it owns the build), then follow the run."""
    started = _guard(lambda: _service().call("POST", "/samples/try", json={"set": set_name}))
    run_id = started["run_id"]
    if not as_json:
        typer.echo(msg("ops.try_started", id=run_id))
    if not wait:
        if as_json:
            _json(started)
        return
    t0, last = time.monotonic(), ""
    while True:
        run = _guard(lambda: _service().call("GET", f"/runs/{run_id}"))
        if not as_json and run["status"] != last:
            last = run["status"]
            typer.echo(msg("ops.try_progress", status=last, seconds=int(time.monotonic() - t0)))
        if run["status"] not in ("running", "queued", "pending"):
            break
        time.sleep(EVAL_POLL_S)
    if as_json:
        _json(run)
    elif run["status"] == "succeeded":
        typer.echo(msg("ops.try_done"))
    else:
        typer.echo(msg("ops.try_failed", id=run_id, status=run["status"]), err=True)
    if run["status"] != "succeeded":
        raise typer.Exit(code=1)


# --- exports ------------------------------------------------------------------------

exports_app = typer.Typer(help=msg("help.exports"), no_args_is_help=True)


def _rev_dir(rev: str) -> str:
    raw = rev.strip()
    if raw.lower().startswith("r") and raw[1:].isdigit():
        raw = raw[1:]
    if not (raw.isascii() and raw.isdigit() and len(raw) <= 12):  # not "²" nor 5000 digits
        _error("invalid_revision", msg("ops.bad_revision", value=rev), 2)
    from ontology.engine.export_job import revision_dir_name

    return revision_dir_name(int(raw))


@exports_app.command("list", help=msg("help.exports.list"))
def exports_list(as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json"))) -> None:
    body = _guard(lambda: _local().call("GET", "/exports"))
    if as_json:
        _json(body)
        return
    rows = [
        (
            f"r{e['revision']}",
            e["dir"],
            e["created_at"][:19],
            str(len(e["files"])),
            str(sum(f["bytes"] for f in e["files"])),
            ", ".join(f"{d['name']}/ ({len(d['files'])})" for d in e["dirs"]) or "-",
        )
        for e in body["exports"]
    ]
    if not rows:
        typer.echo(msg("ops.no_exports"))
        return
    typer.echo(base._table(("REVISION", "DIR", "CREATED", "FILES", "BYTES", "FOLDERS"), rows))


@exports_app.command("show", help=msg("help.exports.show"))
def exports_show(
    rev: str = typer.Argument(..., help=msg("help.exports.rev")),
    path: str = typer.Argument(None, help=msg("help.exports.path")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    folder = _rev_dir(rev)
    segs = _export_path(path) if path is not None else ""
    api = _local()
    if path is not None:
        resp = _guard(
            lambda: api.raw("GET", f"/exports/{folder}/{segs}", params={"inline": True}),
            as_json=as_json,
        )
        text = resp.text
        if as_json:
            _json({"dir": folder, "path": path, "text": text})
            return
        typer.echo(text.rstrip("\n"))
        return
    exports = _guard(lambda: api.call("GET", "/exports"))["exports"]
    entry = next((e for e in exports if e["dir"] == folder), None)
    if entry is None:
        _error("unknown_export", f"no export {folder}", 1)
    if as_json:
        _json(entry)
        return
    typer.echo(f"{folder}  ({entry['created_at'][:19]}, {len(entry['files'])} files)")
    typer.echo(
        base._table(("FILE", "BYTES"), [(f["name"], str(f["bytes"])) for f in entry["files"]])
    )


@exports_app.command("get", help=msg("help.exports.get"))
def exports_get(
    rev: str = typer.Argument(..., help=msg("help.exports.rev")),
    path: str = typer.Argument(..., help=msg("help.exports.path")),
    out: str = typer.Option(..., "--out", help=msg("help.exports.out")),
) -> None:
    import os

    folder = _rev_dir(rev)
    segs = _export_path(path)
    target = Path(out).expanduser()
    if target.is_dir():
        target = target / Path(path).name
    elif out.endswith(("/", os.sep)):
        _error("no_such_directory", msg("ops.no_such_dir", path=target), 2)
    data = _guard(lambda: _local().raw("GET", f"/exports/{folder}/{segs}")).content
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    typer.echo(msg("ops.saved", path=target, bytes=len(data)))


@exports_app.command("zip", help=msg("help.exports.zip"))
def exports_zip(
    rev: str = typer.Argument(..., help=msg("help.exports.rev")),
    out: str = typer.Option(..., "--out", help=msg("help.exports.zip.out")),
) -> None:
    import os

    folder = _rev_dir(rev)
    target = Path(out).expanduser()
    if target.is_dir():
        target = target / f"ontology-{folder}.zip"
    elif out.endswith(("/", os.sep)):
        _error("no_such_directory", msg("ops.no_such_dir", path=target), 2)
    data = _guard(lambda: _local().raw("GET", f"/exports/{folder}.zip")).content
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    typer.echo(msg("ops.saved", path=target, bytes=len(data)))


# --- playground ---------------------------------------------------------------------

playground_app = typer.Typer(help=msg("help.playground"), no_args_is_help=True)


def _stream_or_fail(
    method: str, path: str, body: dict[str, Any]
) -> Iterator[tuple[str, Any, str | None]]:
    stream = _service().events(method, path, json=body)
    first = _guard(lambda: next(stream, None))
    if first is None:
        return iter(())

    def rest() -> Iterator[tuple[str, Any, str | None]]:
        yield first
        try:
            yield from stream
        except CallError as exc:
            typer.echo(f"{exc.error}: {exc.detail}", err=True)
            raise typer.Exit(code=1) from None

    return rest()


def _event_error(data: Any) -> str:
    if isinstance(data, dict):
        return f"{data.get('error') or 'error'}: {data.get('detail') or data.get('message') or ''}"
    return str(data)


@playground_app.command("chat", help=msg("help.playground.chat"))
def playground_chat(
    question: str = typer.Argument(..., help=msg("help.playground.question")),
    conversation: str = typer.Option(
        None, "--conversation", help=msg("help.playground.conversation")
    ),
    top_k: int = typer.Option(None, "--top-k", min=1, max=40, help=msg("help.playground.top_k")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.playground.json")),
) -> None:
    body: dict[str, Any] = {"question": question}
    if conversation:
        body["conversation_id"] = conversation
    if top_k:
        body["top_k"] = top_k
    refs: dict[str, dict[str, Any]] = {}
    failed = False
    answered = False
    for event, data, _id in _stream_or_fail("POST", "/playground/chat", body):
        if as_json:
            typer.echo(json.dumps({"event": event, "data": data}, ensure_ascii=False))
            failed = failed or event in ("error", "stream_truncated")
            continue
        if event == "status" and isinstance(data, dict):
            typer.echo(f"[{data.get('provider')} {data.get('model')}]", err=True)
        elif event == "retrieved" and isinstance(data, dict):
            refs = {e["ref"]: e for e in data.get("elements") or []}
            for warning in data.get("warnings") or []:
                typer.echo(f"warning: {warning}", err=True)
        elif event == "delta" and isinstance(data, dict):
            typer.echo(data.get("text", ""), nl=False)
            answered = True
        elif event == "citations" and isinstance(data, dict):
            if answered:
                typer.echo("")
            cited = data.get("citations") or []
            typer.echo(f"\ncitations ({len(cited)}):")
            for ref in cited:
                e = refs.get(ref, {})
                typer.echo(
                    f"  [{ref}] {e.get('label', '?')}  ({e.get('type', '-')} {e.get('id', '')})"
                )
            if data.get("unknown"):
                typer.echo(f"  unknown references: {', '.join(data['unknown'])}")
        elif event == "done" and isinstance(data, dict):
            cid = data.get("conversation_id")
            if cid:
                typer.echo(msg("ops.conversation", id=cid))
        elif event in ("error", "stream_truncated"):
            if answered:
                typer.echo("")
            typer.echo(_event_error(data) if event == "error" else "stream_truncated", err=True)
            failed = True
    if failed:
        raise typer.Exit(code=1)


def _sql_parse(text: str) -> tuple[bool, Any]:
    try:
        return True, json.loads(text)
    except ValueError:
        return False, None


def _sql_rows(value: Any, columns: list[str] | None = None) -> tuple[list[str], list[list]] | None:
    """Upstream's executed-SQL result (``sql_response_from_db``) as (columns, rows), or None
    when it is not tabular. Upstream stores ``QueryResponse.result``: a list of JSON-records
    strings (``['[{"n": 40}]']``); the value may also be one JSON string, records or
    positional rows. Records take their headers from their keys (first-seen order);
    *columns* names positional rows only when it has exactly their width (``col1..n``
    otherwise), since upstream's ``sql_columns`` are semantic-layer column ids. Mirrors
    ``tabulate`` in ``ui/src/lib/playground.ts``."""
    columns = list(columns or [])
    v = value
    if isinstance(v, str):
        ok, v = _sql_parse(v)
        if not ok:
            return None
    if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
        parts = [_sql_parse(x) for x in v]
        if all(ok and isinstance(p, list) for ok, p in parts):
            v = [row for _, p in parts for row in p]
    if not isinstance(v, list):
        return None
    if not v:
        return columns, []
    if all(isinstance(r, (list, tuple)) for r in v):
        width = max(len(r) for r in v)
        cols = columns if len(columns) == width else [f"col{i + 1}" for i in range(width)]
        return cols, [list(r) for r in v]
    if all(isinstance(r, dict) for r in v):
        cols: list[str] = []
        for r in v:
            cols.extend(k for k in r if k not in cols)
        return cols, [[r.get(c) for c in cols] for r in v]
    return (columns if len(columns) == 1 else ["value"]), [[x] for x in v]


@playground_app.command("sql", help=msg("help.playground.sql"))
def playground_sql(
    question: str = typer.Argument(..., help=msg("help.playground.question")),
    source: str = typer.Option(None, "--source", help=msg("help.playground.sql.source")),
    conversation: str = typer.Option(
        None, "--conversation", help=msg("help.playground.sql.conversation")
    ),
    as_json: bool = typer.Option(False, "--json", help=msg("help.playground.json")),
) -> None:
    body: dict[str, Any] = {"question": question}
    if source:
        body["source"] = source
    if conversation:
        body["conversation_id"] = conversation
    failed = False
    answer: dict[str, Any] | None = None
    kind = ""
    response_ko = ""
    for event, data, _id in _stream_or_fail("POST", "/playground/sql", body):
        if as_json:
            typer.echo(json.dumps({"event": event, "data": data}, ensure_ascii=False))
            failed = failed or event == "error"
            continue
        d = data if isinstance(data, dict) else {}
        if event == "meta":
            codes = d.get("notice_codes") or []
            for i, notice in enumerate(d.get("notices") or []):
                code = codes[i] if i < len(codes) else None
                key = f"ops.notice.{code}"
                text = msg(key) if code and msg(key) != key else notice
                typer.echo(f"notice: {text}", err=True)
        elif event == "step" and d.get("phase") != "end":
            node = str(d.get("node") or "")
            key = f"ops.sql.node.{node}"
            label = msg(key) if node and msg(key) != key else d.get("label") or node
            typer.echo(f"[{label}]", err=True)
            if node == "unconstructable_sql_response":
                kind = "unconstructable"
        elif event == "sql":
            typer.echo(f"SQL: {d.get('sql', '')}")
        elif event == "result":
            answer = d.get("answer") or {}
            kind = str(d.get("answer_kind") or kind) or (
                "sql" if answer.get("sql_code") else "information"
            )
            if answer.get("sql_code"):
                typer.echo(f"SQL: {answer['sql_code']}")
            # sql_columns are semantic-layer column ids: they only name positional rows
            # of exactly their width (see _sql_rows)
            shaped = _sql_rows(answer.get("sql_response_from_db"), answer.get("sql_columns") or [])
            if shaped and shaped[0] and shaped[1]:
                cols, rows = shaped
                table = [
                    tuple(
                        _short(v if v is not None else "", 40)
                        for v in (list(r)[: len(cols)] + [""] * (len(cols) - len(r)))
                    )
                    for r in rows[:50]
                ]
                typer.echo(base._table(tuple(cols), table))
        elif event == "translation":
            if d.get("phase") == "start":
                typer.echo(f"[{msg('ops.sql.translating')}]", err=True)
            else:
                response_ko = str((d.get("answer") or {}).get("response_ko") or "")
        elif event == "error":
            typer.echo(_event_error(data), err=True)
            failed = True
    # the answer last: a Korean translation (its own event) follows the result
    if answer is not None:
        if kind == "information":
            typer.echo(msg("ops.sql.no_sql"), err=True)
        elif kind == "unconstructable":
            typer.echo(msg("ops.sql.unconstructable"), err=True)
        text = response_ko or str(answer.get("response") or "")
        if text:
            typer.echo(text)
    if failed:
        raise typer.Exit(code=1)


@playground_app.command("sparql", help=msg("help.playground.sparql"))
def playground_sparql(
    query: str = typer.Argument(None, help=msg("help.playground.sparql.query")),
    file: Path = typer.Option(None, "--file", help=msg("help.playground.sparql.file")),
    limit: int = typer.Option(500, "--limit", min=1, help=msg("help.playground.sparql.limit")),
    examples: bool = typer.Option(False, "--examples", help=msg("help.playground.sparql.examples")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    if examples:
        from ontology.i18n import current_lang

        listing = _guard(
            lambda: _service().call(
                "GET", "/playground/sparql/examples", params={"lang": current_lang()}
            )
        )
        if as_json:
            _json(listing)
            return
        for example in listing.get("examples") or []:
            typer.echo(f"# {example.get('title') or example.get('label') or '-'}")
            typer.echo(str(example.get("query", "")).rstrip("\n") + "\n")
        return
    if (query is None) == (file is None):
        _error("invalid_query", msg("ops.sparql_one_of"), 2)
    if file is not None:
        try:
            query = file.read_text(encoding="utf-8")
        except OSError as exc:
            _error("unreadable_file", f"{file}: {exc.strerror or exc}", 2)
    body = _guard(
        lambda: _service().call(
            "POST", "/playground/sparql", json={"query": query, "limit": limit}
        ),
        as_json=as_json,
    )
    if as_json:
        _json(body)
        return
    if body["type"] == "ASK":
        typer.echo("true" if body.get("boolean") else "false")
    elif body.get("turtle") is not None and not body.get("columns"):
        typer.echo(body["turtle"].rstrip("\n"))
    else:
        rows = [tuple(_short(_jsonable(v), 60) for v in r) for r in body.get("rows") or []]
        if rows:
            typer.echo(base._table(tuple(body["columns"]), rows))
    typer.echo(
        f"{body['type']}: {body.get('total', 0)} result(s)"
        + (" (truncated)" if body.get("truncated") else "")
        + f"; r{body['revision']} {body.get('ttl')}",
        err=True,
    )


@playground_app.command("index", help=msg("help.playground.index"))
def playground_index(
    rebuild: bool = typer.Option(False, "--rebuild", help=msg("help.playground.index.rebuild")),
    as_json: bool = typer.Option(False, "--json", help=msg("help.opt.json")),
) -> None:
    method = "POST" if rebuild else "GET"
    body = _guard(lambda: _service().call(method, "/playground/index"), as_json=as_json)
    if as_json:
        _json(body)
        return
    meta = body.get("index") or {}
    typer.echo(
        f"scope {', '.join(body.get('scope') or []) or '-'}  r{body.get('revision')}  "
        + ("stale" if body.get("stale") else "current")
    )
    if meta:
        typer.echo("index: " + " ".join(f"{k}={_jsonable(v)}" for k, v in sorted(meta.items())))
    else:
        typer.echo(msg("ops.no_index"))
    for warning in body.get("warnings") or []:
        typer.echo(f"warning: {warning}", err=True)


# --- settings -----------------------------------------------------------------------

settings_app = typer.Typer(help=msg("help.settings"), no_args_is_help=True)


def _settings_state(settings: Any) -> Any:
    from fastapi import FastAPI

    from ontology.web.api import Api
    from ontology.web.settings_api import SettingsApi

    return SettingsApi(Api(settings), FastAPI())


def _settings_call(fn: Callable[[], Any], *, as_json: bool) -> Any:
    from ontology.web.api import ApiError

    try:
        return fn()
    except ApiError as exc:
        _error(exc.error, exc.detail, 1, extra={**exc.extra, "status": exc.status})


def _settings_request(method: str, path: str, body: Any, local: Callable[[Any], Any]) -> Any:
    """The Settings page's call through the running service (its shell decides which keys
    are locked, its run manager whether a save may run), else *local* in this process."""
    payload = body.model_dump(mode="json", exclude_unset=True)
    if body.api_key is not None:  # over loopback in the JSON body, as the UI sends it
        payload["api_key"] = body.api_key.get_secret_value()
    try:
        return _service().call(method, path, json=payload)
    except ServiceDown:
        return _settings_call(lambda: local(_settings_state(base._settings())), as_json=False)
    except CallError as exc:
        _call_error(exc)


def _read_key(api_key_stdin: bool) -> str | None:
    """One line from stdin (a terminal: typed without echo); never from argv or the env."""
    if not api_key_stdin:
        return None
    if sys.stdin.isatty():
        import getpass

        key = getpass.getpass(msg("ops.key_prompt"))
    else:
        key = sys.stdin.readline()
    key = key.strip()
    if not key:
        _error("invalid_settings", msg("ops.key_empty"), 2)
    return key


def _settings_body(
    *,
    chat_provider: str | None,
    chat_model: str | None,
    embed_provider: str | None,
    embed_model: str | None,
    base_url: str | None,
    key: str | None,
    **extra: Any,
) -> Any:
    from pydantic import ValidationError

    from ontology.web.settings_api import SettingsIn

    raw: dict[str, Any] = {
        "chat_provider": chat_provider,
        "chat_model": chat_model,
        "embed_provider": embed_provider,
        "embed_model": embed_model,
        "openai_base_url": base_url,
        **extra,
    }
    raw = {k: v for k, v in raw.items() if v is not None}
    if key:
        raw["api_key"] = key
    try:
        return SettingsIn.model_validate(raw)
    except ValidationError as exc:
        problems = "; ".join(
            f"--{'.'.join(str(p) for p in e['loc']).replace('_', '-')}: {e['msg']}"
            for e in exc.errors()
        )
        _error("invalid_settings", problems, 2)


_CHAT_PROVIDER = typer.Option(None, "--chat-provider", help=msg("help.settings.chat_provider"))
_CHAT_MODEL = typer.Option(None, "--chat-model", help=msg("help.settings.chat_model"))
_EMBED_PROVIDER = typer.Option(None, "--embed-provider", help=msg("help.settings.embed_provider"))
_EMBED_MODEL = typer.Option(None, "--embed-model", help=msg("help.settings.embed_model"))
_BASE_URL = typer.Option(None, "--base-url", help=msg("help.settings.base_url"))
_KEY_STDIN = typer.Option(False, "--api-key-stdin", help=msg("help.settings.api_key_stdin"))
_JSON = typer.Option(False, "--json", help=msg("help.opt.json"))


@settings_app.command("show", help=msg("help.settings.show"))
def settings_show(as_json: bool = _JSON) -> None:
    settings = base._settings()
    note = None
    try:
        body = _service(settings).call("GET", "/settings")
    except ServiceDown:
        note = msg("ops.settings_offline")
        body = _settings_call(lambda: _settings_state(settings).get(), as_json=as_json)
        body["service_running"] = False
    except CallError as exc:
        _call_error(exc)
    else:
        body["service_running"] = True
    if as_json:
        _json(body)
        return
    echo = typer.echo
    chat, embed, running = body["chat"], body["embed"], body["running"]
    echo(f"chat       {chat['provider']}  {chat['model']}  (from {chat['origin']})")
    echo(f"embedding  {embed['provider']}  {embed['model']}  (from {embed['origin']})")
    echo(
        f"running    chat {running['chat_provider']} {running['chat_model']}; "
        f"embedding {running['embed_provider']} {running['embed_model']}"
    )
    openai = body.get("openai") or {}
    echo(
        f"openai     base URL {openai.get('base_url') or '-'}  "
        f"API key {'set' if openai.get('api_key_set') else 'not set'}"
    )
    rows = [
        (
            name,
            "yes" if c.get("found") else "no",
            "yes" if c.get("logged_in") else "no",
            c.get("model") or "-",
            c.get("login_command") or "-",
        )
        for name, c in (body.get("cli") or {}).items()
    ]
    if rows:
        echo(base._table(("CLI", "FOUND", "LOGGED IN", "MODEL", "LOGIN"), rows))
    oll = body.get("ollama") or {}
    echo(
        f"ollama     {oll.get('endpoint')}  "
        + (f"{len(oll.get('models') or [])} models" if oll.get("reachable") else "unreachable")
    )
    vec = body.get("vectors") or {}
    if vec:
        echo(f"vectors    {vec.get('rows', 0)} rows, dimension {vec.get('dimension') or '-'}")
    if body.get("locked_keys"):
        echo(f"set in the shell (locked): {', '.join(body['locked_keys'])}")
    if body.get("restart_required"):
        echo(msg("ops.restart_required"))
    if body.get("restart_in_progress"):
        echo(msg("ops.restart_in_progress"))
    if note:
        echo(note, err=True)


@settings_app.command("test", help=msg("help.settings.test"))
def settings_test(
    chat_provider: str = _CHAT_PROVIDER,
    chat_model: str = _CHAT_MODEL,
    embed_provider: str = _EMBED_PROVIDER,
    embed_model: str = _EMBED_MODEL,
    base_url: str = _BASE_URL,
    api_key_stdin: bool = _KEY_STDIN,
    use_saved_key: bool = typer.Option(
        True, "--use-saved-key/--no-saved-key", help=msg("help.settings.use_saved_key")
    ),
    as_json: bool = _JSON,
) -> None:
    import anyio

    key = _read_key(api_key_stdin)
    body = _settings_body(
        chat_provider=chat_provider,
        chat_model=chat_model,
        embed_provider=embed_provider,
        embed_model=embed_model,
        base_url=base_url,
        key=key,
        use_saved_key=use_saved_key,
    )
    result = _settings_request(
        "POST", "/settings/test", body, lambda state: anyio.run(state.test, body)
    )
    if as_json:
        _json(result)
    else:
        chat, embed = result["chat"], result["embed"]
        mark = "OK  " if chat.get("ok") else "FAIL"
        answer = chat.get("answer") or chat.get("error") or "-"
        typer.echo(
            f"chat       {mark} {chat['provider']} {chat['model']}  {answer!r}  "
            f"{chat.get('seconds')}s"
        )
        if not chat.get("ok") and chat.get("remedy"):
            typer.echo(f"           {chat['remedy']}")
        emark = "OK  " if embed.get("ok") else "FAIL"
        dim = embed.get("dimension")
        stored = embed.get("stored_dimension")
        typer.echo(
            f"embedding  {emark} {embed.get('provider')} {embed.get('model', '')}  "
            + (f"dimension {dim}" if dim else str(embed.get("error") or "-"))
            + (f" (stored vectors: {stored})" if stored else "")
        )
        if embed.get("mismatch_with_store"):
            typer.echo(msg("ops.dimension_mismatch", new=dim, old=stored), err=True)
    if not (result["chat"].get("ok") and result["embed"].get("ok")):
        raise typer.Exit(code=1)


@settings_app.command("set", help=msg("help.settings.set"))
def settings_set(
    chat_provider: str = _CHAT_PROVIDER,
    chat_model: str = _CHAT_MODEL,
    embed_provider: str = _EMBED_PROVIDER,
    embed_model: str = _EMBED_MODEL,
    base_url: str = _BASE_URL,
    api_key_stdin: bool = _KEY_STDIN,
    clear_api_key: bool = typer.Option(
        False, "--clear-api-key", help=msg("help.provider.use.clear_api_key")
    ),
    confirm_reingest: bool = typer.Option(
        False, "--confirm-reingest", help=msg("help.settings.confirm_reingest")
    ),
    as_json: bool = _JSON,
) -> None:
    if api_key_stdin and clear_api_key:
        _error("invalid_settings", msg("ops.key_and_clear"), 2)
    key = _read_key(api_key_stdin)
    body = _settings_body(
        chat_provider=chat_provider,
        chat_model=chat_model,
        embed_provider=embed_provider,
        embed_model=embed_model,
        base_url=base_url,
        key=key,
        clear_api_key=clear_api_key or None,
        confirm_reingest=confirm_reingest or None,
    )
    if not body.model_fields_set - {"confirm_reingest"}:
        _error("invalid_settings", msg("ops.settings_nothing"), 2)
    result = _settings_request("PUT", "/settings", body, lambda state: state.put(body))
    if as_json:
        _json(result)
        return
    from ontology.config import env_file_path

    if result["written"]:
        typer.echo(
            msg("ops.settings_written", keys=", ".join(result["written"]), path=env_file_path())
        )
    else:
        typer.echo(msg("ops.settings_unchanged"))
    if result.get("backup"):
        typer.echo(msg("provider.backup", path=result["backup"]))
    if result.get("restart_required"):
        typer.echo(msg("ops.restart_hint"))


@settings_app.command("restart", help=msg("help.settings.restart"))
def settings_restart(
    wait: bool = typer.Option(False, "--wait", help=msg("help.settings.restart.wait")),
    timeout: float = typer.Option(
        RESTART_WAIT_S, "--timeout", min=1, help=msg("help.settings.restart.timeout")
    ),
    as_json: bool = _JSON,
) -> None:
    settings = base._settings()
    started = _guard(lambda: _service(settings).call("POST", "/settings/restart"), as_json=as_json)
    restart_id = started["restart_id"]
    if not wait:
        if as_json:
            _json(started)
        else:
            typer.echo(msg("ops.restart_started", id=restart_id))
        return
    deadline = time.monotonic() + timeout
    record: dict[str, Any] = {"id": restart_id, "state": "running"}
    while time.monotonic() < deadline:
        time.sleep(RESTART_POLL_S)
        try:
            record = _service(settings).call(
                "GET", f"/settings/restart/{quote(str(restart_id), safe='')}"
            )
        except (ServiceDown, CallError):  # the service is between stop and start
            continue
        if record.get("state") != "running":
            break
    if as_json:
        _json(record)
    elif record.get("state") == "done":
        typer.echo(msg("ops.restart_done", id=restart_id, pid=record.get("new_pid") or "-"))
    else:
        if record.get("log_tail"):
            typer.echo(record["log_tail"], err=True)
        typer.echo(
            msg(
                "ops.restart_not_done",
                id=restart_id,
                state=record.get("state"),
                log=settings.logs_dir,
            ),
            err=True,
        )
    if record.get("state") != "done":
        raise typer.Exit(code=1)


# --- outside agents -----------------------------------------------------------------

agent_app = typer.Typer(help=msg("help.agent"), no_args_is_help=True)
agent_tokens_app = typer.Typer(help=msg("help.agent.tokens"), no_args_is_help=True)
agent_app.add_typer(agent_tokens_app, name="tokens")


def _token_seg(token_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", token_id):
        _error("unknown_token", f"unknown token {token_id!r}", 2)
    return quote(token_id, safe="")


def _token_rows(tokens: list[dict[str, Any]]) -> str:
    rows = [
        (
            t["id"],
            t["name"],
            t["status"],
            f"r{t['revision_pin']}" if t["revision_pin"] else "latest",
            (t["expires_at"] or "-")[:19],
            (t["created_at"] or "-")[:19],
            (t["last_used_at"] or "-")[:19],
            _short(",".join(t.get("scopes") or ["read"]), 40),
        )
        for t in tokens
    ]
    header = ("ID", "NAME", "STATUS", "REVISION", "EXPIRES", "CREATED", "LAST USED", "SCOPES")
    return base._table(header, rows)


def _print_new_token(body: dict[str, Any]) -> None:
    typer.echo(_token_rows([body["record"]]))
    typer.echo("")
    typer.echo(body["token"])
    typer.echo("")
    typer.echo(msg("ops.agent_token_once"))
    typer.echo(msg("ops.agent_connect_hint"))


@agent_tokens_app.command("list", help=msg("help.agent.tokens.list"))
def agent_tokens_list(as_json: bool = _JSON) -> None:
    body = _guard(lambda: _local().call("GET", "/agent/tokens"))
    if as_json:
        _json(body)
        return
    if not body["tokens"]:
        typer.echo(msg("ops.agent_no_tokens"))
        return
    typer.echo(_token_rows(body["tokens"]))


@agent_tokens_app.command("create", help=msg("help.agent.tokens.create"))
def agent_tokens_create(
    name: str = typer.Argument(..., help=msg("help.agent.tokens.create.name")),
    revision: int = typer.Option(
        None, "--revision", min=1, metavar="N", help=msg("help.agent.tokens.create.revision")
    ),
    expires_days: int = typer.Option(
        None, "--expires-days", metavar="DAYS", help=msg("help.agent.tokens.create.expires")
    ),
    scopes: list[str] = typer.Option(
        None, "--scope", metavar="SCOPE", help=msg("help.agent.tokens.create.scope")
    ),
    as_json: bool = _JSON,
) -> None:
    if expires_days is not None and expires_days not in (30, 90):
        _error("invalid_request", msg("ops.agent_bad_expiry", value=expires_days), 2)
    payload = {
        "name": name,
        "revision_pin": revision,
        "expires_days": expires_days,
        "scopes": list(scopes or ["read"]),
    }
    body = _guard(lambda: _local().call("POST", "/agent/tokens", json=payload))
    if as_json:
        _json(body)
        return
    _print_new_token(body)


@agent_tokens_app.command("rotate", help=msg("help.agent.tokens.rotate"))
def agent_tokens_rotate(
    token_id: str = typer.Argument(..., help=msg("help.agent.tokens.id")),
    as_json: bool = _JSON,
) -> None:
    seg = _token_seg(token_id)
    body = _guard(lambda: _local().call("POST", f"/agent/tokens/{seg}/rotate"))
    if as_json:
        _json(body)
        return
    _print_new_token(body)


@agent_tokens_app.command("revoke", help=msg("help.agent.tokens.revoke"))
def agent_tokens_revoke(
    token_id: str = typer.Argument(..., help=msg("help.agent.tokens.id")),
    as_json: bool = _JSON,
) -> None:
    seg = _token_seg(token_id)
    body = _guard(lambda: _local().call("DELETE", f"/agent/tokens/{seg}"))
    if as_json:
        _json(body)
        return
    typer.echo(msg("ops.agent_revoked", id=body["id"], name=body["name"]))


@agent_app.command("usage", help=msg("help.agent.usage"))
def agent_usage(
    days: int = typer.Option(None, "--days", min=1, max=365, help=msg("help.agent.usage.days")),
    as_json: bool = _JSON,
) -> None:
    params = {"days": days} if days else {}
    body = _guard(lambda: _local().call("GET", "/agent/usage", params=params))
    if as_json:
        _json(body)
        return
    if not body["total"]:
        typer.echo(msg("ops.agent_no_calls"))
        return
    typer.echo(msg("ops.agent_usage_total", total=body["total"], ok=body["ok"]))
    typer.echo("")
    rows = [(r["tool"], str(r["calls"]), str(r["ok"]), str(r["avg_ms"])) for r in body["by_tool"]]
    typer.echo(base._table(("TOOL", "CALLS", "OK", "AVG MS"), rows))
    typer.echo("")
    rows = [
        (
            t["token_id"],
            t["name"] or "-",
            str(t["calls"]),
            str(t["ok"]),
            str(t["by_surface"]["mcp"]),
            str(t["by_surface"]["rest"]),
            (t["last_call_at"] or "-")[:19],
        )
        for t in body["by_token"]
    ]
    typer.echo(base._table(("TOKEN", "NAME", "CALLS", "OK", "MCP", "REST", "LAST CALL"), rows))
    typer.echo("")
    typer.echo(base._table(("DAY", "CALLS"), [(d["day"], str(d["calls"])) for d in body["by_day"]]))


# --- projects -----------------------------------------------------------------------

project_app = typer.Typer(help=msg("help.project"), no_args_is_help=True)


def _project_seg(ref: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", ref or ""):
        _error("unknown_project", f"unknown project {ref!r}", 2)
    return quote(ref, safe="")


def _project_write(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    params: dict[str, Any] | None = None,
) -> Any:
    """A project change through the running service (its run manager sees the change),
    or in this process when the service is down."""
    kw: dict[str, Any] = {"json": payload} if payload is not None else {}
    if params:
        kw["params"] = params
    try:
        try:
            return _service().call(method, path, **kw)
        except ServiceDown as exc:
            if remote_target() is not None:
                _service_down(exc)
            return _local().call(method, path, **kw)
    except CallError as exc:
        _call_error(exc)


def _project_rows(projects: list[dict[str, Any]], default: str | None = None) -> str:
    rows = [
        (
            ("* " if p["slug"] == default or p.get("default") else "  ") + p["slug"],
            p["name"],
            (f"r{p['latest_revision']}" if p["latest_revision"] else "-")
            + (  # the keys exist only while publish approval is on
                f" (published {'r' + str(p['published_revision']) if p['published_revision'] else '-'})"
                if p.get("publish_approval")
                else ""
            ),
            str(p["sources"]),
            (
                f"{p['last_build']['status']} {(p['last_build']['finished_at'] or '')[:19]}"
                if p.get("last_build")
                else "-"
            ).strip(),
            "archived" if p["archived"] else ("running" if p.get("active") else "-"),
        )
        for p in projects
    ]
    header = ("  PROJECT", "NAME", "REVISION", "SOURCES", "LAST BUILD", "STATE")
    return base._table(header, rows)


@project_app.command("list", help=msg("help.project.list"))
def project_list(
    archived: bool = typer.Option(
        True, "--archived/--no-archived", help=msg("help.project.archived")
    ),
    as_json: bool = _JSON,
) -> None:
    params = {"include_archived": archived}
    body = _guard(lambda: _local().call("GET", "/projects", params=params))
    if as_json:
        _json(body)
        return
    typer.echo(_project_rows(body["projects"], body.get("default")))


@project_app.command("show", help=msg("help.project.show"))
def project_show(
    ref: str = typer.Argument(None, metavar="PROJECT", help=msg("help.project.ref_default")),
    as_json: bool = _JSON,
) -> None:
    ref = ref or base._project()
    if ref is None:
        body = _guard(lambda: _local().call("GET", "/projects"))
        ref = body["default"]
    seg = _project_seg(ref)
    p = _guard(lambda: _local().call("GET", f"/projects/{seg}"))
    if as_json:
        _json(p)
        return
    typer.echo(f"{p['slug']}  ({p['name']}, {p['id']})")
    if p["description"]:
        typer.echo(f"  {p['description']}")
    typer.echo(msg("ops.project_revision", revision=p["latest_revision"] or "-"))
    if p.get("publish_approval"):  # the keys exist only while publish approval is on
        typer.echo(
            msg(
                "ops.project_published",
                published=f"r{p['published_revision']}" if p["published_revision"] else "-",
                candidate=f"r{p['candidate_revision']}" if p["candidate_revision"] else "-",
            )
        )
    typer.echo(msg("ops.project_sources", sources=p["sources"]))
    build = p.get("last_build")
    typer.echo(
        msg(
            "ops.project_last_build",
            build=f"{build['id']} {build['status']}" if build else "-",
        )
    )
    if p["archived"]:
        typer.echo(msg("ops.project_archived_at", at=p["archived_at"]))
    typer.echo(f"API: {p['api_base']}")


@project_app.command("create", help=msg("help.project.create"))
def project_create(
    slug: str = typer.Argument(..., help=msg("help.project.slug")),
    name: str = typer.Option("", "--name", help=msg("help.project.name")),
    description: str = typer.Option("", "--description", help=msg("help.project.description")),
    as_json: bool = _JSON,
) -> None:
    payload = {"slug": slug, "name": name, "description": description}
    body = _project_write("POST", "/projects", payload)
    if as_json:
        _json(body)
        return
    typer.echo(msg("ops.project_created", slug=body["slug"], name=body["name"]))


@project_app.command("rename", help=msg("help.project.rename"))
def project_rename(
    ref: str = typer.Argument(..., metavar="PROJECT", help=msg("help.project.ref")),
    name: str = typer.Option(None, "--name", help=msg("help.project.name")),
    slug: str = typer.Option(None, "--slug", help=msg("help.project.new_slug")),
    description: str = typer.Option(None, "--description", help=msg("help.project.description")),
    as_json: bool = _JSON,
) -> None:
    payload = {
        k: v
        for k, v in {"name": name, "slug": slug, "description": description}.items()
        if v is not None
    }
    if not payload:
        _error("invalid_request", msg("ops.project_nothing_to_change"), 2)
    body = _project_write("PATCH", f"/projects/{_project_seg(ref)}", payload)
    if as_json:
        _json(body)
        return
    typer.echo(msg("ops.project_renamed", slug=body["slug"], name=body["name"]))


@project_app.command("approval", help=msg("help.project.approval"))
def project_approval(
    ref: str = typer.Argument(..., metavar="PROJECT", help=msg("help.project.ref")),
    state: str = typer.Argument(..., metavar="on|off", help=msg("help.project.approval.state")),
    as_json: bool = _JSON,
) -> None:
    if state not in ("on", "off"):
        _error("invalid_request", msg("ops.project_approval_bad_state"), 2)
    body = _project_write(
        "PATCH", f"/projects/{_project_seg(ref)}", {"publish_approval": state == "on"}
    )
    if as_json:
        _json(body)
        return
    if state == "on":
        published = body.get("published_revision")
        typer.echo(
            msg(
                "ops.project_approval_on",
                slug=body["slug"],
                published=f"r{published}" if published else "-",
            )
        )
    else:
        typer.echo(msg("ops.project_approval_off", slug=body["slug"]))


@project_app.command("archive", help=msg("help.project.archive"))
def project_archive(
    ref: str = typer.Argument(..., metavar="PROJECT", help=msg("help.project.ref")),
    as_json: bool = _JSON,
) -> None:
    body = _project_write("POST", f"/projects/{_project_seg(ref)}/archive")
    if as_json:
        _json(body)
        return
    typer.echo(msg("ops.project_archived", slug=body["slug"]))


@project_app.command("unarchive", help=msg("help.project.unarchive"))
def project_unarchive(
    ref: str = typer.Argument(..., metavar="PROJECT", help=msg("help.project.ref")),
    as_json: bool = _JSON,
) -> None:
    body = _project_write("POST", f"/projects/{_project_seg(ref)}/unarchive")
    if as_json:
        _json(body)
        return
    typer.echo(msg("ops.project_unarchived", slug=body["slug"]))


@project_app.command("delete", help=msg("help.project.delete"))
def project_delete(
    ref: str = typer.Argument(..., metavar="PROJECT", help=msg("help.project.ref")),
    yes: bool = typer.Option(False, "--yes", help=msg("help.project.yes")),
    force: bool = typer.Option(False, "--force", help=msg("help.project.force")),
    as_json: bool = _JSON,
) -> None:
    import click

    seg = _project_seg(ref)
    if not yes:
        p = _guard(lambda: _local().call("GET", f"/projects/{seg}"))
        if p["archived"] and not p["default"]:  # else the service refuses it anyway
            question = msg(
                "ops.project_delete_confirm",
                slug=p["slug"],
                sources=p["sources"],
                revision=p["latest_revision"] or "-",
            )
            try:
                typed = typer.prompt(question, default="", show_default=False)
            except (typer.Abort, click.exceptions.Abort):  # no terminal: a script
                _error("confirmation_required", msg("ops.project_delete_needs_yes"), 2)
            if typed.strip() != p["slug"]:
                _error("aborted", msg("ops.project_delete_aborted", slug=p["slug"]), 1)
    body = _project_write("DELETE", f"/projects/{seg}", params={"force": "true"} if force else None)
    if as_json:
        _json(body)
        return
    for line in body.get("messages") or []:
        typer.echo(f"  {line}")
    typer.echo(
        msg(
            "ops.project_deleted",
            slug=body["slug"],
            sources=body["sources"],
            revisions=body["revisions"],
        )
    )


# --- users (server-side admin) --------------------------------------------------------

user_app = typer.Typer(help=msg("help.user"), no_args_is_help=True)
#: Link purposes ``onto user link`` issues.
LINK_PURPOSES = ("magic", "reset", "invite")


def _accounts(settings: Any) -> Any:
    """The store's accounts. The CLI runs on the server: it is trusted as an admin and
    writes the store directly (the service need not run)."""
    from ontology.store.accounts import Accounts
    from ontology.store.db import Store

    base._local_only()  # never the local store while a remote server is the target
    return Accounts(Store.for_settings(settings))


def _cli_record(accounts: Any, action: str, **kw: Any) -> None:
    """An audit entry by the CLI (``actor: cli``, ``via: cli``); ``--as <email>`` attributes
    it to that user."""
    detail = dict(kw.pop("detail", None) or {})
    detail["via"] = "cli"
    email = base._as_user()
    user = accounts.by_email(email) if email else None
    if user is not None:
        accounts.record(action, user_id=user.id, detail=detail, **kw)
    else:
        accounts.record(action, actor="cli", detail=detail, **kw)


def _account_error(exc: Any) -> None:
    code = (
        2
        if exc.code in ("invalid_email", "weak_password", "invalid_purpose", "invalid_clearance")
        else 1
    )
    _error(exc.code, str(exc), code)


def _user_by_email(accounts: Any, email: str) -> Any:
    user = accounts.by_email(email)
    if user is None:
        _error("unknown_user", msg("ops.user_unknown", email=email.strip()), 1)
    return user


def _issue_link(settings: Any, accounts: Any, user: Any, purpose: str) -> dict[str, Any]:
    from ontology.web.auth import MagicLinkProvider

    provider = MagicLinkProvider()
    raw, expires = provider.issue(accounts, user, purpose)
    base_url = settings.public_url or settings.service_url
    return {
        "email": user.email,
        "purpose": purpose,
        "link": provider.link(base_url, raw, purpose),
        "expires_at": expires,
    }


def _print_link(settings: Any, issued: dict[str, Any]) -> None:
    typer.echo("")
    typer.echo(issued["link"])
    typer.echo("")
    typer.echo(msg("ops.user_link_once", expires=issued["expires_at"][:16].replace("T", " ")))
    if not settings.accounts_enabled:
        typer.echo(msg("ops.user_accounts_off"), err=True)


def _clearance_on(settings: Any) -> bool:
    """Clearance is in force (accounts and data grades on): the CLI then shows it."""
    return bool(settings.clearance_enabled)


def _sso_state(user: Any) -> str:
    """``linked`` (an identity is linked), ``pending`` (``--allow-link`` set, unused) or ``-``."""
    if user.sso_issuer is not None and user.sso_subject is not None:
        return "linked"
    return "pending" if user.sso_link_allowed else "-"


def _user_json(user: Any, settings: Any) -> dict[str, Any]:
    body = user.to_dict()
    if _clearance_on(settings):
        body["clearance"] = user.clearance
    if settings.sso_enabled:
        body["sso"] = _sso_state(user)
    return body


def _user_rows(users: list[Any], *, clearance: bool = False, sso: bool = False) -> str:
    rows = [
        (
            u.email,
            u.name or "-",
            "admin" if u.is_admin else "-",
            "active" if u.active else "disabled",
            "yes" if u.has_password else "no",
            (u.last_login_at or "-")[:19],
            *((u.clearance,) if clearance else ()),
            *((_sso_state(u),) if sso else ()),
        )
        for u in users
    ]
    head = ("EMAIL", "NAME", "ADMIN", "STATE", "PASSWORD", "LAST LOGIN")
    extra = (*(("CLEARANCE",) if clearance else ()), *(("SSO",) if sso else ()))
    return base._table((*head, *extra), rows)


@user_app.command("create", help=msg("help.user.create"))
def user_create(
    email: str = typer.Argument(..., help=msg("help.user.email")),
    name: str = typer.Option("", "--name", help=msg("help.user.name")),
    admin: bool = typer.Option(False, "--admin", help=msg("help.user.admin")),
    password_stdin: bool = typer.Option(
        False, "--password-stdin", help=msg("help.user.password_stdin")
    ),
    clearance: str = typer.Option("O", "--clearance", help=msg("help.user.clearance_initial")),
    as_json: bool = _JSON,
) -> None:
    from ontology.store.accounts import AccountError

    settings = base._settings()
    accounts = _accounts(settings)
    password = sys.stdin.readline().rstrip("\r\n") if password_stdin else None
    try:
        user = accounts.create_user(
            email, name=name, is_admin=admin, password=password, clearance=clearance
        )
    except AccountError as exc:
        _account_error(exc)
    _cli_record(accounts, "user.create", target=user.email, detail={"admin": user.is_admin})
    issued = None if password_stdin else _issue_link(settings, accounts, user, "invite")
    if as_json:
        _json({"user": _user_json(user, settings), **({"invite": issued} if issued else {})})
        return
    typer.echo(msg("ops.user_created", email=user.email, admin=" (admin)" if user.is_admin else ""))
    if issued:
        typer.echo(msg("ops.user_invite_hint"))
        _print_link(settings, issued)


@user_app.command("list", help=msg("help.user.list"))
def user_list(as_json: bool = _JSON) -> None:
    settings = base._settings()
    users = _accounts(settings).list_users()
    if as_json:
        _json({"users": [_user_json(u, settings) for u in users]})
        return
    if not users:
        typer.echo(msg("ops.user_none"))
        return
    typer.echo(_user_rows(users, clearance=_clearance_on(settings), sso=settings.sso_enabled))


@user_app.command("clearance", help=msg("help.user.clearance"))
def user_clearance(
    email: str = typer.Argument(..., help=msg("help.user.email")),
    set_to: str = typer.Option(..., "--set", help=msg("help.user.clearance_set")),
    as_json: bool = _JSON,
) -> None:
    from ontology import grades
    from ontology.store.accounts import AccountError

    settings = base._settings()
    accounts = _accounts(settings)
    user = _user_by_email(accounts, email)
    if not grades.valid(set_to):
        _error("invalid_clearance", msg("ops.user_bad_clearance", value=set_to), 2)
    before = user.clearance
    try:
        user = accounts.set_clearance(user.id, set_to)
    except AccountError as exc:
        _account_error(exc)
    if before != user.clearance:
        _cli_record(
            accounts,
            "user.clearance",
            target=user.email,
            detail={"from": before, "to": user.clearance},
        )
    if as_json:
        _json({**user.to_dict(), "clearance": user.clearance})
        return
    typer.echo(msg("ops.user_clearance_set", email=user.email, clearance=user.clearance))
    if not _clearance_on(settings):
        typer.echo(msg("ops.user_clearance_off"), err=True)


@user_app.command("sso", help=msg("help.user.sso"))
def user_sso(
    email: str = typer.Argument(..., help=msg("help.user.email")),
    allow_link: bool = typer.Option(False, "--allow-link", help=msg("help.user.sso_allow_link")),
    unlink: bool = typer.Option(False, "--unlink", help=msg("help.user.sso_unlink")),
    as_json: bool = _JSON,
) -> None:
    from ontology.store.accounts import AccountError

    if allow_link == unlink:
        _error("invalid_request", msg("ops.user_sso_choose"), 2)
    settings = base._settings()
    accounts = _accounts(settings)
    user = _user_by_email(accounts, email)
    try:
        if unlink:
            user = accounts.unlink_sso(user.id)
            _cli_record(accounts, "user.sso_unlink", target=user.email)
        else:
            user = accounts.allow_sso_link(user.id)
            _cli_record(accounts, "user.sso_allow_link", target=user.email)
    except AccountError as exc:
        _account_error(exc)
    if as_json:
        _json({**user.to_dict(), "sso": _sso_state(user)})
        return
    typer.echo(msg("ops.user_sso_unlinked" if unlink else "ops.user_sso_allowed", email=user.email))
    if not settings.sso_enabled:
        typer.echo(msg("ops.user_sso_off"), err=True)


def _set_active(email: str, active: bool, as_json: bool) -> None:
    accounts = _accounts(base._settings())
    user = _user_by_email(accounts, email)
    user = accounts.enable(user.id) if active else accounts.disable(user.id)
    _cli_record(accounts, "user.enable" if active else "user.disable", target=user.email)
    if as_json:
        _json(user.to_dict())
        return
    key = "ops.user_enabled" if active else "ops.user_disabled"
    typer.echo(msg(key, email=user.email))


@user_app.command("disable", help=msg("help.user.disable"))
def user_disable(
    email: str = typer.Argument(..., help=msg("help.user.email")), as_json: bool = _JSON
) -> None:
    _set_active(email, False, as_json)


@user_app.command("enable", help=msg("help.user.enable"))
def user_enable(
    email: str = typer.Argument(..., help=msg("help.user.email")), as_json: bool = _JSON
) -> None:
    _set_active(email, True, as_json)


@user_app.command("link", help=msg("help.user.link"))
def user_link(
    email: str = typer.Argument(..., help=msg("help.user.email")),
    purpose: str = typer.Option("magic", "--purpose", help=msg("help.user.purpose")),
    as_json: bool = _JSON,
) -> None:
    if purpose not in LINK_PURPOSES:
        _error("invalid_purpose", msg("ops.user_bad_purpose", purpose=purpose), 2)
    settings = base._settings()
    accounts = _accounts(settings)
    user = _user_by_email(accounts, email)
    if not user.active:
        _error("user_disabled", msg("ops.user_is_disabled", email=user.email), 1)
    issued = _issue_link(settings, accounts, user, purpose)
    _cli_record(accounts, "user.link", target=user.email, detail={"purpose": purpose})
    if as_json:
        _json(issued)
        return
    _print_link(settings, issued)


# --- members and audit (server-side admin) ---------------------------------------------

member_app = typer.Typer(help=msg("help.member"), no_args_is_help=True)
MEMBER_ROLES = ("owner", "editor", "reviewer", "viewer")


def _member_project(accounts: Any) -> Any:
    from ontology.store.db import ProjectNotFound

    try:
        return accounts.store.project(base._project())
    except ProjectNotFound:
        _error("unknown_project", msg("ops.member_unknown_project", ref=base._project()), 1)


def _member_role_arg(role: str) -> str:
    if role not in MEMBER_ROLES:
        _error("invalid_role", msg("ops.member_bad_role", role=role), 2)
    return role


def _member_rows(rows: list[dict[str, Any]]) -> str:
    table = [
        (
            r["email"],
            r["name"] or "-",
            r["role"],
            "active" if r["active"] else "disabled",
            (r["member_since"] or "-")[:19],
        )
        for r in rows
    ]
    return base._table(("EMAIL", "NAME", "ROLE", "STATE", "SINCE"), table)


@member_app.command("list", help=msg("help.member.list"))
def member_list(as_json: bool = _JSON) -> None:
    accounts = _accounts(base._settings())
    view = _member_project(accounts)
    rows = accounts.list_members(view.id)
    if not _clearance_on(base._settings()):  # off: the answers carry no new key
        rows = [{k: v for k, v in r.items() if k != "clearance"} for r in rows]
    if as_json:
        _json({"project": view.slug, "members": rows})
        return
    if not rows:
        typer.echo(msg("ops.member_none", slug=view.slug))
        return
    typer.echo(_member_rows(rows))


@member_app.command("add", help=msg("help.member.add"))
def member_add(
    email: str = typer.Argument(..., help=msg("help.user.email")),
    role: str = typer.Option("viewer", "--role", help=msg("help.member.role")),
    as_json: bool = _JSON,
) -> None:
    from ontology.store.accounts import AccountError

    settings = base._settings()
    accounts = _accounts(settings)
    view = _member_project(accounts)
    role = _member_role_arg(role)
    user = accounts.by_email(email)
    issued = None
    try:
        if user is None:
            user = accounts.create_user(email)
            _cli_record(accounts, "user.invite", target=user.email, project_id=view.id)
            issued = _issue_link(settings, accounts, user, "invite")
        accounts.add_member(view.id, user.id, role)
    except AccountError as exc:
        _account_error(exc)
    _cli_record(
        accounts, "member.add", target=user.email, project_id=view.id, detail={"role": role}
    )
    if as_json:
        _json(
            {
                "project": view.slug,
                "email": user.email,
                "role": role,
                **({"invite": issued} if issued else {}),
            }
        )
        return
    typer.echo(msg("ops.member_added", email=user.email, slug=view.slug, role=role))
    if issued:
        typer.echo(msg("ops.user_invite_hint"))
        _print_link(settings, issued)


@member_app.command("role", help=msg("help.member.set_role"))
def member_role(
    email: str = typer.Argument(..., help=msg("help.user.email")),
    role: str = typer.Argument(..., help=msg("help.member.role")),
    as_json: bool = _JSON,
) -> None:
    from ontology.store.accounts import AccountError

    accounts = _accounts(base._settings())
    view = _member_project(accounts)
    role = _member_role_arg(role)
    user = _user_by_email(accounts, email)
    before = accounts.role_of(view.id, user.id)
    try:
        accounts.set_role(view.id, user.id, role)
    except AccountError as exc:
        _account_error(exc)
    if before != role:
        _cli_record(
            accounts,
            "member.role",
            target=user.email,
            project_id=view.id,
            detail={"from": before, "to": role},
        )
    if as_json:
        _json({"project": view.slug, "email": user.email, "role": role})
        return
    typer.echo(msg("ops.member_role_set", email=user.email, slug=view.slug, role=role))


@member_app.command("remove", help=msg("help.member.remove"))
def member_remove(
    email: str = typer.Argument(..., help=msg("help.user.email")), as_json: bool = _JSON
) -> None:
    from ontology.store.accounts import AccountError

    accounts = _accounts(base._settings())
    view = _member_project(accounts)
    user = _user_by_email(accounts, email)
    before = accounts.role_of(view.id, user.id)
    try:
        accounts.remove_member(view.id, user.id)
    except AccountError as exc:
        _account_error(exc)
    _cli_record(
        accounts, "member.remove", target=user.email, project_id=view.id, detail={"role": before}
    )
    if as_json:
        _json({"project": view.slug, "removed": user.email})
        return
    typer.echo(msg("ops.member_removed", email=user.email, slug=view.slug))


def audit_cmd(
    project: str = typer.Option(None, "--project", help=msg("help.audit.project")),
    user: str = typer.Option(None, "--user", help=msg("help.audit.user")),
    action: str = typer.Option(None, "--action", help=msg("help.audit.action")),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help=msg("help.audit.limit")),
    as_json: bool = _JSON,
) -> None:
    if remote_target() is not None:
        params: dict[str, Any] = {"limit": limit}
        ref = project or base._project()
        if ref:
            params["project"] = ref
        if user:
            params["user"] = user
        if action:
            params["action"] = action
        body = _guard(lambda: _service().call("GET", "/audit", params=params), as_json=as_json)
        entries = body.get("entries") or []
    else:
        from ontology.store.db import ProjectNotFound
        from ontology.web.accounts_api import actor_filter, list_audit_by_actor

        accounts = _accounts(base._settings())
        store = accounts.store
        project_id = None
        ref = project or base._project()
        if ref:
            try:
                project_id = store.project(ref).id
            except ProjectNotFound:
                _error("unknown_project", msg("ops.member_unknown_project", ref=ref), 1)
        direct_actor = actor_filter(user) if user else None
        if direct_actor is not None:
            entries = list_audit_by_actor(
                accounts,
                direct_actor[0],
                prefix=direct_actor[1],
                project_id=project_id,
                action=action or None,
                limit=limit,
            )
        else:
            user_id = _user_by_email(accounts, user).id if user else None
            entries = accounts.list_audit(
                project_id=project_id, user_id=user_id, action=action or None, limit=limit
            )
        slugs = {p.id: p.slug for p in store.list_projects(include_archived=True)}
        for entry in entries:
            entry["project"] = slugs.get(entry["project_id"]) if entry["project_id"] else None
    if as_json:
        _json({"entries": entries})
        return
    if not entries:
        typer.echo(msg("ops.audit_none"))
        return
    rows = [
        (
            e["at"][:19].replace("T", " "),
            _short(e["actor"], 32),
            e["action"],
            e["project"] or "-",
            _short(e["target"] or "-", 40),
            e["ip"] or "-",
        )
        for e in entries
    ]
    typer.echo(base._table(("AT (UTC)", "ACTOR", "ACTION", "PROJECT", "TARGET", "IP"), rows))


# --- registration -------------------------------------------------------------------


# --- evaluation ---------------------------------------------------------------------

eval_app = typer.Typer(help=msg("help.eval"), no_args_is_help=True)

#: Seconds between polls of `eval run --wait` (tests shorten it).
EVAL_POLL_S = 1.0


def _eval_call(method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
    """A call through the running service (it owns the runs), in this process when the
    service is down (only reads and item changes: a run needs the service)."""
    kw = {"json": payload} if payload is not None else {}
    try:
        try:
            return _service().call(method, path, **kw)
        except ServiceDown as exc:
            if remote_target() is not None:
                _service_down(exc)
            return _local().call(method, path, **kw)
    except CallError as exc:
        _call_error(exc)


def _eval_seg(value: str, prefix: str, what: str) -> str:
    if not re.fullmatch(prefix + r"_[0-9a-f]{1,32}", value):
        _error(f"invalid_{what}_id", f"invalid {what} id {value[:80]!r}", 2)
    return value


def _pct(value: Any) -> str:
    return f"{float(value or 0):.1%}"


def _eval_metrics_line(run: dict[str, Any]) -> str:
    m = run.get("metrics") or {}
    return msg(
        "ops.eval_metrics",
        status=run["status"],
        accuracy=_pct(m.get("accuracy")),
        correct=m.get("correct", 0),
        total=m.get("total", 0),
        precision=_pct(m.get("supported_precision")),
        recall=_pct(m.get("supported_recall")),
        fabricated=m.get("fabricated_citations", 0),
        errors=m.get("errors", 0),
    )


def _eval_import_text(body: dict[str, Any]) -> str:
    return msg(
        "ops.eval_added",
        added=body["added"],
        skipped=body["skipped"],
        invalid=len(body["invalid"]),
        count=body["count"],
    )


@eval_app.command("items", help=msg("help.eval.items"))
def eval_items(as_json: bool = _JSON) -> None:
    body = _eval_call("GET", "/eval/items")
    if as_json:
        _json(body)
        return
    if not body["items"]:
        typer.echo(msg("ops.eval_none"))
        return
    rows = [
        (i["id"], i["expected"], _short(i["claim"], 70), _short(i["note"], 30))
        for i in body["items"]
    ]
    typer.echo(base._table(("ID", "EXPECTED", "CLAIM", "NOTE"), rows))


@eval_app.command("add", help=msg("help.eval.add"))
def eval_add(
    claim: str = typer.Argument(..., help=msg("help.eval.claim")),
    expect: str = typer.Option(..., "--expect", help=msg("help.eval.expect")),
    note: str = typer.Option("", "--note", help=msg("help.eval.note")),
    as_json: bool = _JSON,
) -> None:
    from ontology.ontology.evaluation import EXPECTED

    if expect not in EXPECTED:
        _error("invalid_expected", msg("ops.eval_bad_expected"), 2)
    item = _eval_call("POST", "/eval/items", {"claim": claim, "expected": expect, "note": note})
    if as_json:
        _json(item)
        return
    typer.echo(msg("ops.eval_item", id=item["id"], expected=item["expected"]))


def _read_eval_file(path: Path) -> list[Any]:
    try:
        if path.suffix.lower() == ".csv":
            import csv

            with path.open(newline="", encoding="utf-8-sig") as fh:
                return list(csv.DictReader(fh))
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:  # UnicodeDecodeError is a ValueError
        _error("bad_file", msg("ops.eval_bad_file", path=path, reason=type(exc).__name__), 2)
    if isinstance(data, dict):
        data = data.get("items")
    if not isinstance(data, list):
        _error("bad_file", msg("ops.eval_bad_file", path=path, reason="not a list"), 2)
    return data


@eval_app.command("import", help=msg("help.eval.import"))
def eval_import(
    file: Path = typer.Argument(..., help=msg("help.eval.file")),
    as_json: bool = _JSON,
) -> None:
    entries = _read_eval_file(file.expanduser())
    total: dict[str, Any] = {"added": 0, "skipped": 0, "invalid": [], "count": 0}
    for start in range(0, len(entries), 500):
        part = _eval_call("POST", "/eval/items/import", {"items": entries[start : start + 500]})
        total["added"] += part["added"]
        total["skipped"] += part["skipped"]
        total["invalid"] += [{**x, "index": x["index"] + start} for x in part["invalid"]]
        total["count"] = part["count"]
    if not entries:
        total["count"] = _eval_call("GET", "/eval/items")["count"]
    if as_json:
        _json(total)
        return
    typer.echo(_eval_import_text(total))
    full = sum(1 for bad in total["invalid"] if bad.get("code") == "set_full")
    if full:
        typer.echo(msg("ops.eval_set_full", count=full), err=True)
    for bad in [b for b in total["invalid"] if b.get("code") != "set_full"][:10]:
        typer.echo(f"  #{bad['index']}: {bad['detail']}", err=True)


@eval_app.command("remove", help=msg("help.eval.remove"))
def eval_remove(
    item_id: str = typer.Argument(..., help=msg("help.eval.item_id")),
    as_json: bool = _JSON,
) -> None:
    seg = _eval_seg(item_id, "evi", "item")
    body = _eval_call("DELETE", f"/eval/items/{seg}")
    if as_json:
        _json(body)
        return
    typer.echo(msg("ops.eval_removed", id=item_id))


@eval_app.command("sample", help=msg("help.eval.sample"))
def eval_sample(
    set_name: str = typer.Option(None, "--set", help=msg("help.eval.sample.set")),
    as_json: bool = _JSON,
) -> None:
    body = _eval_call("POST", "/eval/sample", {"set": set_name} if set_name else None)
    if as_json:
        _json(body)
        return
    typer.echo(_eval_import_text(body))


def _print_eval_run(detail: dict[str, Any]) -> None:
    run = detail["run"]
    typer.echo(_eval_metrics_line(run))
    if run.get("error"):
        typer.echo(msg("ops.eval_error", error=run["error"]), err=True)
    if detail.get("previous_run_id"):
        typer.echo(
            msg("ops.eval_changed", changed=detail["changed"], previous=detail["previous_run_id"])
        )


@eval_app.command("run", help=msg("help.eval.run"))
def eval_run(
    wait: bool = typer.Option(False, "--wait", help=msg("help.eval.wait")),
    revision: int = typer.Option(
        None, "--revision", min=1, metavar="N", help=msg("help.opt.revision")
    ),
    min_accuracy: float = typer.Option(
        None,
        "--min-accuracy",
        min=0.0,
        max=1.0,
        metavar="FLOAT",
        help="Needs --wait: exit code 1 if accuracy is below this threshold (0.0-1.0).",
    ),
    max_fabricated: int = typer.Option(
        None,
        "--max-fabricated",
        min=0,
        metavar="INT",
        help="Needs --wait: exit code 1 if fabricated citations exceed this count.",
    ),
    as_json: bool = _JSON,
) -> None:
    if not wait and (min_accuracy is not None or max_fabricated is not None):
        # a gate nobody waits for checks nothing: never let it pass a pipeline
        _error("gate_needs_wait", msg("ops.eval_gate_needs_wait"), 2)
    if revision is not None:
        started = _guard(lambda: _service().call("POST", "/eval/runs", json={"revision": revision}))
    else:
        started = _guard(lambda: _service().call("POST", "/eval/runs"))
    run = started["run"]
    if revision is not None and run.get("revision") != revision:
        # with publish approval off the server scores the latest revision whatever was asked
        _error(
            "revision_mismatch",
            msg(
                "ops.eval_revision_mismatch", asked=revision, got=run.get("revision"), id=run["id"]
            ),
            1,
            extra={"asked": revision, "revision": run.get("revision"), "run": run["id"]},
        )
    if not as_json:
        typer.echo(
            msg("ops.eval_started", id=run["id"], revision=run["revision"], total=run["total"])
        )
    if not wait:
        if as_json:
            _json(started)
        return
    last = -1
    while True:
        detail = _guard(lambda: _service().call("GET", f"/eval/runs/{run['id']}"))
        now = detail["run"]
        if not as_json and now["done"] != last:
            last = now["done"]
            typer.echo(msg("ops.eval_progress", done=now["done"], total=now["total"]))
        if now["status"] != "running":
            break
        time.sleep(EVAL_POLL_S)
    metrics = now.get("metrics") or {}
    accuracy = float(metrics.get("accuracy") or 0.0)
    fabricated = int(metrics.get("fabricated_citations") or 0)
    failures: list[str] = []
    if min_accuracy is not None and accuracy < min_accuracy:
        failures.append(f"accuracy {accuracy:.1%} < --min-accuracy {min_accuracy:.1%}")
    if max_fabricated is not None and metrics.get("fabricated_citations") is None:
        failures.append("fabricated_citations missing from the run: --max-fabricated not checked")
    elif max_fabricated is not None and fabricated > max_fabricated:
        failures.append(f"fabricated_citations {fabricated} > --max-fabricated {max_fabricated}")
    if min_accuracy is not None or max_fabricated is not None:
        detail = {
            **detail,
            "gate": {
                "passed": now["status"] == "succeeded" and not failures,
                "min_accuracy": min_accuracy,
                "max_fabricated": max_fabricated,
                "failures": failures,
            },
        }
    if as_json:
        _json(detail)
    else:
        _print_eval_run(detail)
        for reason in failures:
            typer.echo(f"gate failed: {reason}", err=True)
    if now["status"] != "succeeded" or failures:
        raise typer.Exit(code=1)


@eval_app.command("runs", help=msg("help.eval.runs"))
def eval_runs(as_json: bool = _JSON) -> None:
    body = _eval_call("GET", "/eval/runs")
    if as_json:
        _json(body)
        return
    if not body["runs"]:
        typer.echo(msg("ops.eval_no_runs"))
        return
    rows = [
        (
            r["id"],
            f"r{r['revision']}",
            r["status"],
            f"{r['done']}/{r['total']}",
            _pct((r.get("metrics") or {}).get("accuracy")) if r["status"] != "running" else "-",
            (r["started_at"] or "-")[:19],
        )
        for r in body["runs"]
    ]
    typer.echo(base._table(("ID", "REVISION", "STATUS", "DONE", "ACCURACY", "STARTED"), rows))


@eval_app.command("show", help=msg("help.eval.show"))
def eval_show(
    run_id: str = typer.Argument(..., help=msg("help.eval.run_id")),
    as_json: bool = _JSON,
) -> None:
    detail = _eval_call("GET", f"/eval/runs/{_eval_seg(run_id, 'evr', 'run')}")
    if as_json:
        _json(detail)
        return
    _print_eval_run(detail)
    rows = [
        (
            "ok" if r["correct"] else "BAD",
            r["expected"],
            r["verdict"],
            ("changed from " + r["previous_verdict"]) if r["changed"] else "",
            _short(r["claim"], 60),
        )
        for r in detail["results"]
    ]
    if rows:
        typer.echo(base._table(("", "EXPECTED", "VERDICT", "CHANGE", "CLAIM"), rows))


# --- the store (server-side admin) ----------------------------------------------------

store_app = typer.Typer(help=msg("help.store"), no_args_is_help=True)


@store_app.command("migrate", help=msg("help.store.migrate"))
def store_migrate(
    to: str = typer.Option(..., "--to", help=msg("help.store.to")),
    yes: bool = typer.Option(False, "--yes", help=msg("help.store.yes")),
    shared_dir: Path | None = typer.Option(None, "--shared-dir", help=msg("help.store.shared_dir")),
    as_json: bool = _JSON,
) -> None:
    """Copy the SQLite store into the (empty) Postgres store, in one transaction."""
    base._local_only()
    import os

    from ontology.store.backend import PG_SCHEMA, PostgresBackend
    from ontology.store.db import home_db_path
    from ontology.store.migrate import MigrateError, copy_store
    from ontology.web.providers.probe import service_up

    if to != "postgres":
        _error("invalid_target", msg("ops.store_migrate_target", target=to), 2)
    settings = base._settings()
    path = home_db_path(settings.home)
    if not path.is_file():
        _error("no_store", msg("ops.store_migrate_no_sqlite", path=path), 1)
    if service_up(settings):
        _error("service_running", msg("ops.store_migrate_service_up"), 1)
    schema = os.environ.get("ONTOLOGY_STORE_SCHEMA", "").strip() or PG_SCHEMA
    target = (
        f"{settings.postgres_user}@{settings.postgres_host}:{settings.postgres_port}/"
        f"{settings.postgres_database} schema {schema}"
    )
    if not yes:
        question = msg("ops.store_migrate_confirm", path=path, target=target)
        try:
            ok = typer.confirm(question, default=False)
        except typer.Abort:  # no terminal: a script
            _error("confirmation_required", msg("ops.store_migrate_needs_yes"), 2)
        if not ok:
            _error("aborted", msg("ops.store_migrate_aborted"), 1)
    backend = PostgresBackend.from_settings(settings, schema=schema)
    try:
        reports = copy_store(path, backend, internal_key=_sqlite_internal_key(settings))
    except MigrateError as exc:
        _error("migrate_refused", str(exc), 1)
    except Exception as exc:  # noqa: BLE001 - a connection or data error: nothing was committed
        _error("migrate_failed", f"{type(exc).__name__}: {exc}", 1)
    finally:
        backend.close()
    rows = [
        {
            "table": r.table,
            "sqlite": r.source_rows,
            "postgres": r.target_rows,
            "check": "OK" if r.source_rows == r.target_rows and r.sample_ok else "MISMATCH",
        }
        for r in reports
    ]
    commands, pending = _shared_dir_plan(settings, path, shared_dir) if shared_dir else ([], [])
    if as_json:
        out: dict[str, Any] = {
            "tables": rows,
            "rows": sum(r["sqlite"] for r in rows),
            "target": target,
        }
        if shared_dir:
            out.update(commands=commands, missing_uploads=pending)
        _json(out)
        return
    typer.echo(
        base._table(
            ("TABLE", "SQLITE", "POSTGRES", "CHECK"),
            [(r["table"], str(r["sqlite"]), str(r["postgres"]), r["check"]) for r in rows],
        )
    )
    typer.echo(msg("ops.store_migrate_done", rows=sum(r["sqlite"] for r in rows), target=target))
    if shared_dir:
        typer.echo(msg("ops.store_migrate_shared", shared=shared_dir))
        for line in commands:
            typer.echo(f"  {line}")
        if pending:
            typer.echo(msg("ops.store_migrate_pending", count=len(pending)))
        typer.echo(msg("ops.store_migrate_verify", shared=shared_dir))


def _sqlite_internal_key(settings: Any) -> str | None:
    """The SQLite installation's ``run/internal.key`` (None when it never had one)."""
    from ontology.config import INTERNAL_KEY_FILE

    try:
        raw = (Path(settings.run_dir) / INTERNAL_KEY_FILE).read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return None
    return raw if len(raw) >= 32 else None


def _shared_dir_plan(
    settings: Any, sqlite_path: Path, shared_dir: Path
) -> tuple[list[str], list[str]]:
    """The commands that move uploads/exports/reports into *shared_dir*, and the upload-backed
    sources whose files are not under ``<shared_dir>/uploads`` yet (``uploads.py``)."""
    import dataclasses
    import shlex

    from ontology.store.db import Store
    from ontology.uploads import missing_uploads

    target = Path(shared_dir).expanduser()
    sources = {
        "uploads": Path(settings.uploads_dir),
        "exports": Path(settings.exports_dir),
        "reports": Path(settings.reports_dir),
    }
    commands = [
        f"mkdir -p {shlex.quote(str(target / name))} && "
        f"cp -a {shlex.quote(str(src))}/. {shlex.quote(str(target / name))}/"
        for name, src in sources.items()
        if src.is_dir() and src.resolve() != (target / name).resolve()
    ]
    probe = dataclasses.replace(settings, shared_dir=target)
    try:
        pending = [f"{slug}/{name}" for slug, name, _ in missing_uploads(Store(sqlite_path), probe)]
    except Exception:  # noqa: BLE001 - the plan is advice; the doctor check is the verdict
        pending = []
    return commands, pending


# --- remote auth & claim verification -------------------------------------------------


def _read_token_stdin() -> str:
    if sys.stdin.isatty():
        import getpass

        raw = getpass.getpass("Token: ")
    else:
        raw = sys.stdin.readline()
    tok = raw.strip()
    if not tok:
        _error("invalid_token", "token on stdin was empty", 2)
    return tok


def login_cmd(
    server: str = typer.Option(
        None,
        "--server",
        "-s",
        metavar="URL",
        help="Remote Ontology server URL (e.g. https://ontology.example.com).",
    ),
    token: str = typer.Option(
        None,
        "--token",
        metavar="TOKEN",
        help="Bearer token (prefer --token-stdin or ONTOLOGY_TOKEN to avoid shell history).",
    ),
    token_stdin: bool = typer.Option(
        False,
        "--token-stdin",
        help="Read the bearer token from stdin (one line; hidden prompt on a TTY).",
    ),
    project: str = typer.Option(
        None,
        "--project",
        "-p",
        metavar="SLUG",
        help="Default project slug for remote commands.",
    ),
    as_json: bool = _JSON,
) -> None:
    """Save remote server URL, bearer token and default project to ~/.config/ontology/cli.json."""
    import os

    from ontology.config import SERVER_ENV, TOKEN_ENV, normalize_server_url, save_cli_config

    if server is not None and not server.strip():  # an explicit empty --server is a mistake
        _error("invalid_server", "--server is empty: pass a URL", 2)
    raw_server = (server or base._server() or os.environ.get(SERVER_ENV, "")).strip()
    if not raw_server:
        _error("invalid_server", "pass --server <url> (or set ONTOLOGY_SERVER)", 2)
    try:
        normalized = normalize_server_url(raw_server)
    except ValueError as exc:
        _error("invalid_server", str(exc), 2)
    if token is not None and token_stdin:
        _error("invalid_request", "pass at most one of --token and --token-stdin", 2)
    if token_stdin:
        tok = _read_token_stdin()
    elif token is not None:
        tok = token.strip()
        if not tok:
            _error("invalid_token", "token must not be empty", 2)
    else:
        tok = os.environ.get(TOKEN_ENV, "").strip()
    proj = (project or base._project() or "").strip()
    path = save_cli_config(server=normalized, token=tok, project=proj)
    token_type = ("agent" if tok.startswith("aok_") else "bearer") if tok else None
    out = {
        "server": normalized,
        "project": proj or None,
        "token_set": bool(tok),
        "token_type": token_type,
        "config": str(path),
    }
    if as_json:
        _json(out)
        return
    typer.echo(
        f"logged in to {normalized} (project: {proj or 'default'}, "
        f"token: {'set' if tok else 'not set'})"
    )
    typer.echo(f"config: {path}")


def logout_cmd(as_json: bool = _JSON) -> None:
    """Remove saved remote CLI credentials (~/.config/ontology/cli.json)."""
    from ontology.config import clear_cli_config, cli_config_path

    path = cli_config_path()
    removed = clear_cli_config(path)
    out = {"logged_out": True, "removed": removed, "config": str(path)}
    if as_json:
        _json(out)
        return
    if removed:
        typer.echo(f"logged out (removed {path})")
    else:
        typer.echo(f"already logged out (no config at {path})")


def whoami_cmd(as_json: bool = _JSON) -> None:
    """Show the active Ontology server, project and authenticated identity."""
    from ontology.config import cli_config_path

    cfg_path = str(cli_config_path())
    target = remote_target()
    if target is not None:
        server, token, project = target
        client = ServiceClient(None, project=project, server=server, token=token)
        if client.is_agent_token:
            info = _guard(lambda: client.call("GET", "/agent/v1/revisions"), as_json=as_json)
            out: dict[str, Any] = {
                "mode": "remote",
                "server": server,
                "project": project,
                "authenticated": True,
                "auth": "agent_token",
                "revision": info.get("revision"),
                "trust": info.get("trust"),
                "config": cfg_path,
            }
        else:
            me = _guard(lambda: client.call("GET", "/auth/me"), as_json=as_json)
            out = {
                "mode": "remote",
                "server": server,
                "project": project,
                "authenticated": bool(me.get("authenticated")),
                "auth": me.get("auth") or "unknown",
                "token_set": bool(token),
                "user": me.get("user"),
                "config": cfg_path,
            }
        if as_json:
            _json(out)
            return
        typer.echo("mode     remote")
        typer.echo(f"server   {server}")
        typer.echo(f"project  {project or 'default'}")
        typer.echo(f"auth     {out['auth']}")
        if out["auth"] != "agent_token":
            typer.echo(f"signed   {'in' if out['authenticated'] else 'out'}")
        if out.get("user"):
            u = out["user"]
            label = u.get("email") or u.get("id") or "-"
            role = " (admin)" if u.get("is_admin") else ""
            typer.echo(f"user     {label}{role}")
        elif out["auth"] == "agent_token":
            rev = f"r{out['revision']}" if out.get("revision") else "-"
            typer.echo(f"revision {rev}")
        return

    settings = base._settings()
    service_running = True
    user: dict[str, Any] | None = None
    failed: CallError | None = None
    try:
        me = ServiceClient(settings, project=base._project()).call("GET", "/auth/me")
        user = me.get("user")
    except ServiceDown:
        service_running = False
    except CallError as exc:  # the service answered, with an error: it is not stopped
        failed = exc
    out = {
        "mode": "local",
        "server": settings.service_url,
        "project": base._project(),
        "auth": settings.auth_mode,
        "as_user": base._as_user(),
        "service_running": service_running,
        "user": user,
        "config": cfg_path,
    }
    if failed is not None:
        out["error"] = {"status": failed.status, "error": failed.error, "detail": failed.detail}
    if as_json:
        _json(out)
        if failed is not None:
            raise typer.Exit(1)
        return
    typer.echo("mode     local")
    typer.echo(f"server   {settings.service_url} ({'running' if service_running else 'stopped'})")
    if failed is not None:
        typer.echo(f"error    {failed.status} {failed.error}: {failed.detail}", err=True)
        raise typer.Exit(1)
    typer.echo(f"project  {base._project() or 'default'}")
    typer.echo(f"auth     {settings.auth_mode}")
    if base._as_user():
        typer.echo(f"as       {base._as_user()}")
    if user:
        label = user.get("email") or user.get("id") or "-"
        typer.echo(f"user     {label}")


def verify_cmd(
    claim: str = typer.Argument(..., help="Claim statement to verify against the ontology."),
    revision: int = typer.Option(
        None, "--revision", min=1, metavar="N", help=msg("help.opt.revision")
    ),
    concept: list[str] = typer.Option(
        None, "--concept", metavar="ID", help="Optional concept id(s) to check the claim against."
    ),
    as_json: bool = _JSON,
) -> None:
    """Verify a claim against the ontology and its grounded evidence."""
    payload: dict[str, Any] = {"statement": claim}
    if concept:
        payload["concept_ids"] = list(concept)
    if revision is not None:
        payload["revision"] = revision
    client = _service()
    path = "/agent/v1/verify" if client.is_agent_token else "/verify"
    body = _guard(lambda: client.call("POST", path, json=payload), as_json=as_json)
    if as_json:
        _json(body)
        return
    verdict = body.get("verdict") or "-"
    rev = f" (r{body['revision']})" if body.get("revision") else ""
    reason = f"  [{body['reason']}]" if body.get("reason") else ""
    typer.echo(f"verdict: {verdict}{rev}{reason}")
    if body.get("judged"):
        typer.echo(f"judged: {body['judged']} (downgraded because cited sources are stale)")
    if body.get("explanation"):
        typer.echo(body["explanation"])
    citations = body.get("citations") or []
    if citations:
        typer.echo(f"\ncitations ({len(citations)}):")
        for c in citations:
            where = c.get("document") or c.get("source") or "-"
            page = f" p.{c['page']}" if c.get("page") else ""
            quote_text = _short(c.get("quote") or "", 140)
            typer.echo(f'  [{c.get("id", "-")}] "{quote_text}"  {where}{page}')
    stale = (body.get("basis") or {}).get("stale_sources") or []
    if stale:
        typer.echo(f"warning: stale sources: {', '.join(stale)}", err=True)


def register(app: typer.Typer, source_app: typer.Typer) -> None:
    """Add the parity commands to the CLI (called at the end of :mod:`ontology.cli`)."""
    app.add_typer(ontology_app, name="ontology")
    app.add_typer(runs_app, name="runs")
    app.add_typer(samples_app, name="samples")
    app.add_typer(exports_app, name="exports")
    app.add_typer(playground_app, name="playground")
    app.add_typer(settings_app, name="settings")
    app.add_typer(agent_app, name="agent")
    app.add_typer(project_app, name="project")
    app.add_typer(user_app, name="user")
    app.add_typer(member_app, name="member")
    app.add_typer(eval_app, name="eval")
    app.add_typer(store_app, name="store")
    app.command("audit", help=msg("help.audit"))(audit_cmd)
    app.command(
        "login",
        help="Configure remote Ontology server credentials (~/.config/ontology/cli.json).",
    )(login_cmd)
    app.command("logout", help="Remove saved remote Ontology CLI credentials.")(logout_cmd)
    app.command("whoami", help="Show the active Ontology server, project and identity.")(whoami_cmd)
    app.command("verify", help="Verify a claim against the ontology and its grounded evidence.")(
        verify_cmd
    )
    source_app.command("freshness", help=msg("help.sources.freshness"))(sources_freshness)
    source_app.command("grade", help=msg("help.sources.grade"))(sources_grade)
    source_app.command("profile", help=msg("help.sources.profile"))(sources_profile)
    # `sources freshness` (the UI's page name) is `source freshness`
    app.add_typer(source_app, name="sources", hidden=True)
