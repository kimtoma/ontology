# SPDX-License-Identifier: MIT
"""The active chat provider for playground calls: the service's own ``/v1`` router
(Ollama or OpenAI-compatible passthrough), called over HTTP with the model name upstream
would send (``Settings.upstream_chat_model``), so the playground goes through exactly the
path, limits and deadlines the engine uses.

Streaming: token deltas are relayed as they arrive. A stream that ends without
``data: [DONE]`` raises ``LLMError(502, "stream_truncated")``."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, Protocol

import httpx

from ontology.config import CHAT_PROVIDERS, Settings, internal_headers
from ontology.web.providers.base import parse_json_answer, schema_problem
from ontology.web.providers.ollama import proxy_timeout_s
from ontology.web.providers.openai_compat import ProviderError

ROUTED = CHAT_PROVIDERS


class LLMError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class LLMTruncated(LLMError):
    """The answer stopped at ``max_tokens`` (``finish_reason`` "length"); raised only for a
    caller that asked (``stream(..., fail_on_length=True)``), after the partial text."""


class PlaygroundLLM(Protocol):
    provider: str
    model: str

    def stream(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
        fail_on_length: bool = False,
    ) -> AsyncIterator[str]: ...

    async def structured(
        self, messages: list[dict[str, str]], schema: dict[str, Any], name: str
    ) -> Any: ...


def _error_message(raw: bytes) -> str:
    try:
        data = json.loads(raw)
    except ValueError:
        return raw.decode("utf-8", "replace")[:300]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        msg = str(err.get("message") or err)
        return f"{msg} ({err['remedy']})" if err.get("remedy") else msg
    return str(data)[:300]


def _error_code(raw: bytes | str) -> str:
    """``provider_error``, or the router's own refusal type (``model_not_allowed``): the
    grade-routing refusals keep their code so callers can word and audit them."""
    try:
        data = json.loads(raw)
        kind = (data.get("error") or {}).get("type") if isinstance(data, dict) else None
    except (ValueError, AttributeError):
        kind = None
    return kind if kind in ("model_not_allowed", "embedding_not_allowed") else "provider_error"


class RouterLLM:
    def __init__(
        self,
        base_url: str,
        model_name: str,
        *,
        provider: str,
        model: str,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        #: the service's local key with accounts on (``config.internal_headers``)
        self.headers = dict(headers or {})
        self.model_name = model_name
        self.provider = provider
        self.model = model
        # the router enforces the provider deadline; leave slack
        self.timeout = timeout or proxy_timeout_s() + 30
        self.transport = transport

    def with_grade(self, grade: str | None, settings: Settings | None = None) -> RouterLLM:
        """Declare the data grade of what this client sends (no-op without a grade). With
        *settings* (routing on) ``provider``/``model`` become what the router will really use
        for that grade, so status events and stored answers name the right model."""
        if grade:
            from ontology.model_route import GRADE_HEADER, serving_model

            self.headers[GRADE_HEADER] = grade
            if settings is not None and settings.model_routing:
                self.provider, self.model = serving_model(grade, settings)
        return self

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout, connect=5.0),
            transport=self.transport,
            headers=self.headers,
        )

    async def stream(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
        fail_on_length: bool = False,
    ) -> AsyncIterator[str]:
        """Token deltas. With *fail_on_length*, an answer the router ended with
        ``finish_reason`` "length" (cut at *max_tokens*) raises :class:`LLMTruncated`
        after its partial text; other callers keep the partial text as before."""

        def cut() -> LLMTruncated:
            return LLMTruncated(
                502,
                "answer_truncated",
                f"the {self.provider} answer stopped at max_tokens ({max_tokens})",
            )

        body: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "stream": True,
            "temperature": 0,
        }
        if max_tokens:  # the router enforces it, also for CLIs without a native limit
            body["max_tokens"] = max_tokens
        async with self._client() as http:
            try:
                async with http.stream(
                    "POST", f"{self.base_url}/v1/chat/completions", json=body
                ) as resp:
                    if resp.status_code >= 400:
                        raw = await resp.aread()
                        raise LLMError(resp.status_code, _error_code(raw), _error_message(raw))
                    if "text/event-stream" not in resp.headers.get("content-type", ""):
                        data = json.loads(await resp.aread())
                        choice = data["choices"][0]
                        yield choice["message"].get("content") or ""
                        if fail_on_length and choice.get("finish_reason") == "length":
                            raise cut()
                        return
                    length = False
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            if length:
                                raise cut()
                            return  # the only normal end of an SSE answer
                        try:
                            chunk = json.loads(payload)
                        except ValueError:
                            continue
                        if chunk.get("error"):
                            raise LLMError(502, "provider_error", _error_message(payload.encode()))
                        for choice in chunk.get("choices") or []:
                            text = (choice.get("delta") or {}).get("content") or (
                                choice.get("message") or {}
                            ).get("content")
                            if text:
                                yield text
                            if fail_on_length and choice.get("finish_reason") == "length":
                                length = True
                    # EOF without [DONE]: a cut connection or proxy, never a full answer
                    raise LLMError(
                        502,
                        "stream_truncated",
                        f"the {self.provider} answer stream ended without [DONE] "
                        "(the partial answer is stored as incomplete)",
                    )
            except httpx.TimeoutException as exc:
                raise LLMError(
                    504,
                    "provider_timeout",
                    f"{self.provider} did not answer within {self.timeout:.0f}s",
                ) from exc
            except httpx.HTTPError as exc:
                raise LLMError(
                    502, "provider_unreachable", f"chat router unreachable: {type(exc).__name__}"
                ) from exc

    async def structured(
        self, messages: list[dict[str, str]], schema: dict[str, Any], name: str
    ) -> Any:
        body = {
            "model": self.model_name,
            "messages": messages,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": name, "schema": schema, "strict": True},
            },
        }
        async with self._client() as http:
            try:
                resp = await http.post(f"{self.base_url}/v1/chat/completions", json=body)
            except httpx.TimeoutException as exc:
                raise LLMError(
                    504,
                    "provider_timeout",
                    f"{self.provider} did not answer within {self.timeout:.0f}s",
                ) from exc
            except httpx.HTTPError as exc:
                raise LLMError(
                    502, "provider_unreachable", f"chat router unreachable: {type(exc).__name__}"
                ) from exc
        if resp.status_code >= 400:
            raise LLMError(
                resp.status_code, _error_code(resp.content), _error_message(resp.content)
            )
        content = resp.json()["choices"][0]["message"].get("content") or ""
        try:
            value = parse_json_answer(content)
        except ValueError as exc:
            raise LLMError(422, "invalid_answer", f"answer is not JSON: {content[:200]}") from exc
        try:  # CPU-bound validation: off the event loop
            problem = await asyncio.to_thread(schema_problem, value, schema)
        except ProviderError as exc:
            raise LLMError(exc.status, exc.type, exc.message) from exc
        if problem:
            raise LLMError(422, "invalid_answer", f"answer does not match {name}: {problem}")
        return value


def llm_for(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    grade: str | None = None,
) -> RouterLLM:
    """The selected chat provider through the service's router. *grade* (a data grade code)
    is declared to the router with routing on; without it the call counts as Restricted."""
    if settings.chat_provider not in ROUTED:
        raise LLMError(
            400,
            "provider_unsupported",
            f"the playground uses the service's chat router ({', '.join(ROUTED)});"
            f" chat provider {settings.chat_provider!r} is not routed there",
        )
    llm = RouterLLM(
        settings.service_url,
        settings.upstream_chat_model,
        provider=settings.chat_provider,
        model=settings.effective_chat_model,
        transport=transport,
        headers=internal_headers(settings),
    )
    return llm.with_grade(grade, settings) if settings.model_routing else llm


def graded(llm: Any, grade: str, settings: Settings | None = None) -> Any:
    """*llm* declaring *grade* when it is a router client and *grade* is set (routing on);
    any other client (a test double) comes back unchanged. *settings* makes the client report
    the provider/model the router will use (see :meth:`RouterLLM.with_grade`)."""
    with_grade = getattr(llm, "with_grade", None)
    return with_grade(grade, settings) if with_grade is not None and grade else llm
