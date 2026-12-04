# SPDX-License-Identifier: MIT
"""``/v1/chat/completions`` + ``/v1/models`` on the service port.

Upstream sends the model name verbatim and uses ChatOpenAI only for names starting with
``openai/``, so the expanded triplets name:

* ``openai/qwen3:8b`` (an Ollama alias, forwarded unchanged) or ``openai/<model>`` for the
  ``openai`` provider (the prefix is stripped and the bearer key added): the raw
  passthroughs;
* ``openai/claude:<model>`` -> :class:`ClaudeCLIProvider` (the user's ``claude`` login);
* ``openai/chatgpt:<model>`` (or ``codex:<model>``) -> :class:`CodexCLIProvider` (the
  user's ``codex`` login; upstream gets ``chatgpt``: langchain sends names containing
  "codex" to /v1/responses).

The router serves the one chat provider selected at service start: a CLI prefix for a
provider that is not active is refused with 400 ``provider_not_active``. CLI answers to
``stream: true`` come back as one SSE chunk + ``[DONE]`` (no incremental streaming).
Requests with several tools (or ``tool_choice`` "auto"/"required"/a named function) are
answered with at most one ``tool_calls`` entry or a text answer per turn
(``openai_compat`` tool mode).
Errors are OpenAI-style ``{"error": {message, type, code, remedy?}}``.

Answers are cached (:mod:`ontology.web.providers.cache`): a request the router already
answered well is replayed without a provider call (CLI hits never take a slot); the
log line of each call ends with ``cache=hit|miss|off|stream|replay``.

During a sample build (:mod:`ontology.web.providers.replay`) a request the cache does not
know is looked up in the sample's recorded answers (response header value ``replay``); with
a recording active (``ONTOLOGY_LLM_RECORD``) every good answer is also written to it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import inspect
import json
import logging
import time
from typing import Any

import anyio
import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from ontology import model_route
from ontology.config import (
    CHAT_MODEL_RE,
    CLI_MODEL_PREFIXES,
    CLI_PROVIDERS,
    INTERNAL_HEADER,
    Settings,
    derived_key,
    engine_api_key,
)
from ontology.web.providers import cache as llm_cache
from ontology.web.providers import replay as llm_replay
from ontology.web.providers.base import ProviderStatus
from ontology.web.providers.ollama import OllamaProvider
from ontology.web.providers.openai import OpenAIProvider
from ontology.web.providers.openai_compat import (
    ChatRequest,
    ChatResponse,
    ProviderError,
    parse_request,
    to_openai,
    to_sse,
)
from ontology.web.providers.passthrough import PassthroughProvider

logger = logging.getLogger("ontology.providers")

#: model-name prefix -> CLI provider
ROUTED_PREFIXES: dict[str, str] = {"claude": "claude", "codex": "codex", "chatgpt": "codex"}
#: split_model's provider for names without a CLI prefix (the raw passthrough).
PASSTHROUGH = ""
#: Registry key (and provider name) of the on-prem model of grade routing.
INTERNAL = "internal"


def split_model(name: str) -> tuple[str, str]:
    """(provider, model) for a request's model name: ``claude``/``codex`` with the bare
    CLI model, or :data:`PASSTHROUGH` with the name unchanged."""
    bare = name.removeprefix("openai/")
    head, sep, rest = bare.partition(":")
    if sep and head in ROUTED_PREFIXES and rest:
        return ROUTED_PREFIXES[head], rest
    return PASSTHROUGH, name


def cli_provider(settings: Settings, name: str) -> Any:
    """The ``claude`` or ``codex`` provider, listing the configured model first."""
    if name == "claude":
        from ontology.web.providers.claude_cli import MODELS, ClaudeCLIProvider

        return ClaudeCLIProvider(settings.home, [settings.claude_model, *MODELS])
    from ontology.web.providers.codex_cli import MODELS, CodexCLIProvider

    return CodexCLIProvider(settings.home, [settings.codex_model, *MODELS])


class Registry:
    """The chat provider of one service process."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        providers: dict[str, Any] | None = None,
    ) -> None:
        self.settings = settings
        if providers is not None:
            self.providers = dict(providers)
        elif settings.chat_provider == "openai":
            self.providers = {"openai": OpenAIProvider(settings, transport)}
        elif settings.chat_provider in CLI_PROVIDERS:
            self.providers = {
                settings.chat_provider: cli_provider(settings, settings.chat_provider)
            }
        else:
            self.providers = {"ollama": OllamaProvider(settings, transport)}
        if providers is None and settings.internal_model_ready:
            # grade routing: data above the external ceiling; never the "active" provider
            self.providers[INTERNAL] = OpenAIProvider(
                settings,
                transport,
                base_url=settings.effective_internal_base_url,
                api_key=settings.internal_api_key,
                chat_model=settings.internal_chat_model,
                name=INTERNAL,
            )

    @property
    def active(self) -> Any:
        name = self.settings.chat_provider
        return self.get(name if name in self.providers else next(iter(self.providers)))

    def get(self, name: str) -> Any:
        try:
            return self.providers[name]
        except KeyError:
            raise ProviderError(400, "unknown_provider", f"no provider {name!r}") from None

    def status(self, name: str | None = None, *, refresh: bool = False) -> ProviderStatus:
        provider = self.active if name is None else self.get(name)
        params = inspect.signature(provider.status).parameters.values()
        if any(p.name == "refresh" or p.kind is p.VAR_KEYWORD for p in params):
            return provider.status(refresh=refresh)
        return provider.status()  # providers without a status cache (Ollama, OpenAI)

    def resolve(self, model_name: str) -> tuple[Any, str]:
        """(provider, model) serving *model_name*; 400 ``provider_not_active`` when the name
        belongs to a provider this service does not run."""
        provider, model = split_model(model_name)
        active = self.active
        if provider == PASSTHROUGH:
            if isinstance(active, PassthroughProvider):
                return active, model
            raise ProviderError(
                400,
                "provider_not_active",
                f"model {model_name[:80]!r} is not served here: the active chat provider is "
                f"{active.name} (model names openai/{CLI_MODEL_PREFIXES.get(active.name, '?')}"
                ":<model>)",
            )
        if provider not in self.providers:
            raise ProviderError(
                400,
                "provider_not_active",
                f"model {model_name[:80]!r} needs the {provider} chat provider, but this "
                f"service runs {self.settings.chat_provider}",
                f"set ONTOLOGY_CHAT_PROVIDER={provider} in .env and restart "
                "(`uv run onto down && uv run onto up`)",
            )
        return self.providers[provider], model

    async def complete(self, model_name: str, request: ChatRequest) -> ChatResponse:
        """One call by upstream model name (``doctor``), without HTTP."""
        provider, model = self.resolve(model_name)
        request.model = model
        return await provider.complete(request)


class ClientGone(Exception):
    """The HTTP client disconnected before the answer was ready."""


async def _disconnected(request: Request) -> None:
    """Return when the client hangs up. The body has been read, so the next ASGI message
    is ``http.disconnect``. (``Request.is_disconnected()`` cannot be polled here: behind
    the ``@app.middleware("http")`` wrapper it never reports a disconnect.)"""
    while True:
        message = await request.receive()
        if message.get("type") == "http.disconnect":
            return


async def until_disconnected(request: Request, coro: Any) -> Any:
    """Await *coro*, cancelling it (which kills the CLI) if the client disconnects: upstream
    retries after its own timeout, and an abandoned call would keep a slot busy."""
    task = asyncio.ensure_future(coro)
    watcher = asyncio.ensure_future(_disconnected(request))
    try:
        done, _ = await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
        if task not in done and watcher.exception() is not None:
            # only a real http.disconnect counts: a failed watcher says nothing about the
            # client, so keep serving it
            logger.warning(
                "disconnect watcher failed (%s); the call continues",
                type(watcher.exception()).__name__,
            )
            await asyncio.wait({task})
        if task.done():
            return task.result()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        raise ClientGone()
    finally:
        for pending in (task, watcher):
            if not pending.done():
                pending.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await watcher


def _trusts_grade_header(settings: Settings, request: Request) -> bool:
    """Whether the request's grade header may be believed. Accounts off: every caller is the
    local operator. Accounts on: only the engine's key or the local key (a signed-in admin
    session passes ``/v1``'s gate too, but may not lower its own grade)."""
    if not settings.accounts_enabled:
        return True
    scheme, _, raw = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() == "bearer" and hmac.compare_digest(
        raw.strip().encode(), engine_api_key(settings).encode()
    ):
        return True
    sent = request.headers.get(INTERNAL_HEADER) or ""
    return (
        bool(sent)
        and len(sent) <= 200
        and hmac.compare_digest(sent.encode(), derived_key(settings, "local").encode())
    )


def _request_grade(settings: Settings, request: Request) -> str | None:
    """Header (when trusted) -> scope markers -> None (= the top grade)."""
    if _trusts_grade_header(settings, request):
        sent = request.headers.get(model_route.GRADE_HEADER)
        if sent is not None:
            return model_route.normalize(sent)
    return model_route.scoped_grade(settings.home)


def _error(exc: ProviderError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content=exc.body())


def _identity(provider: Any) -> dict[str, Any]:
    """What besides model and request decides a provider's answer (its cache identity)."""
    hook = getattr(provider, "cache_identity", None)
    return hook() if callable(hook) else {}


def _response_json(resp: ChatResponse) -> bytes:
    """A validated CLI answer as stored in the cache (no cost: a replay costs nothing)."""
    return json.dumps(
        {
            "content": resp.content,
            "model": resp.model,
            "prompt_tokens": resp.prompt_tokens,
            "completion_tokens": resp.completion_tokens,
            "finish_reason": resp.finish_reason,
        },
        ensure_ascii=False,
    ).encode("utf-8")


def _passthrough_body(model: str, answer: llm_replay.Answer) -> bytes:
    """A recorded answer as the ``chat.completion`` body a passthrough would return."""
    message: dict[str, Any] = {"role": "assistant", "content": answer.content}
    if answer.tool_calls:
        message["tool_calls"] = list(answer.tool_calls)
    return json.dumps(
        {
            "id": "chatcmpl-replay",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": "tool_calls" if answer.tool_calls else "stop",
                }
            ],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        },
        ensure_ascii=False,
    ).encode("utf-8")


def _response_from_json(raw: bytes) -> ChatResponse | None:
    try:
        data = json.loads(raw)
        return ChatResponse(
            content=str(data["content"]),
            model=str(data.get("model") or ""),
            prompt_tokens=int(data.get("prompt_tokens") or 0),
            completion_tokens=int(data.get("completion_tokens") or 0),
            finish_reason=str(data.get("finish_reason") or ""),
            schema_checked=True,
        )
    except (ValueError, KeyError, TypeError):
        return None


def _cli_storable(chat: ChatRequest, resp: ChatResponse) -> bool:
    """Only complete answers; a structured one only after it passed the schema check."""
    return resp.finish_reason != "length" and (not chat.structured or resp.schema_checked)


def build_router(
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
    registry: Registry | None = None,
) -> APIRouter:
    router = APIRouter()
    registry = registry or Registry(settings, transport)
    router.registry = registry  # type: ignore[attr-defined]
    cache = llm_cache.LLMCache.for_settings(settings) if settings.llm_cache else None
    router.llm_cache = cache  # type: ignore[attr-defined]

    @router.post("/v1/chat/completions")
    async def chat_completions(request: Request) -> Response:
        try:
            body = json.loads(await request.body())
        except ValueError:
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "message": "request body is not valid JSON",
                        "type": "invalid_request",
                    }
                },
            )
        if not isinstance(body, dict):
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "message": "request body must be a JSON object",
                        "type": "invalid_request",
                    }
                },
            )
        name = str(body.get("model") or "")
        llm_replay.debug_dump(body)
        tag = ""
        try:
            if settings.model_routing:
                grade = await asyncio.to_thread(_request_grade, settings, request)
                route = model_route.decide(grade, settings)
                tag = f" route={route.target} grade={route.grade}"
                if route.target == "refuse":
                    return _refuse(route)
                if route.target == "internal":
                    body = {**body, "model": settings.internal_chat_model}
                    provider, model = registry.get(INTERNAL), settings.internal_chat_model
                else:
                    provider, model = registry.resolve(name)
            else:
                provider, model = registry.resolve(name)
        except ProviderError as exc:
            return _error(exc)
        use_cache = (
            cache is not None
            and request.headers.get(llm_cache.HEADER, "").strip().lower() != "off"
            and not llm_cache.bypass_active(settings.home)
        )
        if isinstance(provider, PassthroughProvider):
            return await _passthrough(provider, model, body, request, use_cache, tag)
        if not CHAT_MODEL_RE.fullmatch(model):
            return _error(
                ProviderError(
                    400,
                    "invalid_model",
                    f"model name {model[:80]!r} is not allowed "
                    "(letters, digits, . _ : / @ -; must not start with -)",
                )
            )
        key = None
        replayable = request.headers.get(
            llm_cache.HEADER, ""
        ).strip().lower() != "off" and not llm_cache.bypass_active(settings.home)
        try:
            # schema admission (meta-validation, cycle walk): off the event loop
            chat = await asyncio.to_thread(parse_request, body, model)
            # a recorded answer first: the normal cache may hold other answers to the same
            # request (earlier builds), and the rest of the recorded chain only matches
            # requests built from the recorded answers
            if replayable:
                recorded = await asyncio.to_thread(llm_replay.lookup, settings.home, body)
                served = recorded is not None and not recorded.tool_calls
                await asyncio.to_thread(llm_replay.count_call, settings.home, hit=served)
                if recorded is not None and served:
                    logger.info("%s %s: 0.0s, cache=replay%s", provider.name, model, tag)
                    answer = ChatResponse(
                        content=recorded.content, model=model, schema_checked=True
                    )
                    return _cli_answer(chat, answer, name, cached=True, state="replay")
            if use_cache:
                assert cache is not None
                # looked up before the provider's slot: a hit never waits for one
                key = llm_cache.cache_key(provider.name, model, body, _identity(provider))
                raw = await cache.aget(key)
                hit = _response_from_json(raw) if raw is not None else None
                if hit is not None:
                    logger.info(
                        "%s %s: 0.0s, tokens %d/%d, cache=hit%s",
                        provider.name,
                        model,
                        hit.prompt_tokens,
                        hit.completion_tokens,
                        tag,
                    )
                    await _record(body, hit.content)
                    return _cli_answer(chat, hit, name, cached=True)
            resp = await until_disconnected(request, provider.complete(chat))
        except ClientGone:
            logger.info("%s call (%s) cancelled: the client disconnected", provider.name, model)
            return Response(status_code=499)
        except ProviderError as exc:
            logger.warning(
                "%s call (%s) failed: %s %s", provider.name, model, exc.status, exc.message
            )
            return _error(exc)
        logger.info(
            "%s %s: %.1fs, tokens %d/%d%s, cache=%s%s",
            provider.name,
            model,
            resp.duration_s,
            resp.prompt_tokens,
            resp.completion_tokens,
            f", list-price equivalent ${resp.cost_usd:.4f}" if resp.cost_usd is not None else "",
            "miss" if key else "off",
            tag,
        )
        if _cli_storable(chat, resp):
            await _record(body, resp.content)
            if key:
                assert cache is not None
                await cache.aput(key, provider.name, model, _response_json(resp))
        return _cli_answer(chat, resp, name, cached=False)

    def _refuse(route: model_route.Route) -> Response:
        names = {"O": "Public", "S": "Internal", "C": "Confidential", "R": "Restricted"}
        ceiling = settings.external_ceiling
        message = (
            f"data graded {names[route.grade]} may not go to the external model "
            f"(limit: {names[ceiling]}) and no internal model is configured"
        )
        logger.warning(
            "model routing refused a call: grade=%s limit=%s reason=%s",
            route.grade,
            ceiling,
            route.reason,
        )
        return _error(
            ProviderError(
                403,
                "model_not_allowed",
                message,
                "set ONTOLOGY_INTERNAL_CHAT_MODEL (an on-prem model) or raise "
                "ONTOLOGY_EXTERNAL_MAX_GRADE",
            )
        )

    async def _record(
        body: dict[str, Any], content: str, tool_calls: list[Any] | None = None
    ) -> None:
        if llm_replay.recording_target(settings.home) is not None:
            await asyncio.to_thread(llm_replay.record, settings.home, body, content, tool_calls)

    def _cli_answer(
        chat: ChatRequest,
        resp: ChatResponse,
        name: str,
        *,
        cached: bool,
        state: str = "hit",
    ) -> Response:
        headers = {llm_cache.HEADER: state} if cached else None
        if chat.stream:
            return Response(
                content=to_sse(chat, resp, name), media_type="text/event-stream", headers=headers
            )
        return JSONResponse(to_openai(chat, resp, name), headers=headers)

    async def _passthrough(
        provider: PassthroughProvider,
        model: str,
        body: dict[str, Any],
        request: Request,
        use_cache: bool,
        tag: str = "",
    ) -> Response:
        """Forward to Ollama / the OpenAI-compatible endpoint. Non-streaming requests are
        cached (the upstream body as received); streaming ones are relayed uncached."""
        start = time.monotonic()
        key = None
        payload: dict[str, Any] = {}
        # recorded answers before the cache (see chat_completions)
        if (
            not body.get("stream")
            and request.headers.get(llm_cache.HEADER, "").strip().lower() != "off"
            and not llm_cache.bypass_active(settings.home)
        ):
            recorded = await asyncio.to_thread(llm_replay.lookup, settings.home, body)
            served = False
            if recorded is not None:
                content = _passthrough_body(model, recorded)
                check = provider.payload(body)
                served = await asyncio.to_thread(llm_cache.passthrough_storable, check, content)
            await asyncio.to_thread(llm_replay.count_call, settings.home, hit=served)
            if recorded is not None and served:
                logger.info("%s %s: 0.0s, cache=replay%s", provider.name, model, tag)
                return Response(
                    content=content,
                    media_type="application/json",
                    headers={llm_cache.HEADER: "replay"},
                )
        if use_cache and not body.get("stream"):
            assert cache is not None
            payload = provider.payload(body)  # what is really sent (no_think, prefix strip)
            key = llm_cache.cache_key(provider.name, model, payload, _identity(provider))
            raw = await cache.aget(key)
            if raw is not None:
                logger.info("%s %s: 0.0s, cache=hit%s", provider.name, model, tag)
                await _record_passthrough(body, raw)
                return Response(
                    content=raw, media_type="application/json", headers={llm_cache.HEADER: "hit"}
                )
        resp = await provider.forward(body, request)
        state = "miss" if key else ("stream" if body.get("stream") else "off")
        logger.info(
            "%s %s: %.1fs, status %d, cache=%s%s",
            provider.name,
            model,
            time.monotonic() - start,
            resp.status_code,
            state,
            tag,
        )
        if key and resp.status_code == 200 and not isinstance(resp, StreamingResponse):
            assert cache is not None
            content = bytes(resp.body or b"")
            if await asyncio.to_thread(llm_cache.passthrough_storable, payload, content):
                await _record_passthrough(body, content)
                await cache.aput(key, provider.name, model, content)
        elif (
            resp.status_code == 200
            and not body.get("stream")
            and not isinstance(resp, StreamingResponse)
            and llm_replay.recording_target(settings.home) is not None
        ):  # the cache is off but a recording is on
            content = bytes(resp.body or b"")
            check = payload or provider.payload(body)
            if await asyncio.to_thread(llm_cache.passthrough_storable, check, content):
                await _record_passthrough(body, content)
        return resp

    async def _record_passthrough(body: dict[str, Any], raw: bytes) -> None:
        try:
            message = json.loads(raw)["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            return
        await _record(body, str(message.get("content") or ""), message.get("tool_calls") or None)

    @router.get("/v1/models")
    async def models(request: Request) -> Response:
        provider = registry.active
        if isinstance(provider, OllamaProvider):
            return await provider.list_models_raw(request)
        if isinstance(provider, PassthroughProvider):
            data: list[dict[str, Any]] = [
                {"id": f"openai/{m}", "object": "model", "owned_by": provider.name}
                for m in provider.models()
            ]
            return JSONResponse({"object": "list", "data": data})
        data = []
        prefix = CLI_MODEL_PREFIXES.get(provider.name)
        # status() may run the CLI (up to its timeout): never on the event loop
        status = await anyio.to_thread.run_sync(registry.status)
        if prefix and status.ok:
            data = [
                {"id": f"openai/{prefix}:{m}", "object": "model", "owned_by": provider.name}
                for m in provider.models()
            ]
        return JSONResponse({"object": "list", "data": data})

    return router
