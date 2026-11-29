# SPDX-License-Identifier: MIT
"""The /v1 router's LLM response cache (web/providers/cache.py): keys, what is stored,
bypasses, LRU pruning, the CLI and passthrough paths, the CLI commands."""

import json
import os
import stat
import subprocess
import sys
import threading

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from ontology.config import Settings
from ontology.web import app as web
from ontology.web.providers import cache as llm_cache
from ontology.web.providers.base import CLIProvider
from ontology.web.providers.openai_compat import ChatResponse, ProviderError
from ontology.web.providers.router import Registry, build_router

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}
FMT = {"type": "json_schema", "json_schema": {"name": "Ping", "schema": SCHEMA, "strict": True}}
OTHER_FMT = {
    "type": "json_schema",
    "json_schema": {
        "name": "Ping",
        "schema": {**SCHEMA, "properties": {"answer": {"type": "string", "maxLength": 9}}},
        "strict": True,
    },
}


@pytest.fixture
def cache_on(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_LLM_CACHE", "on")
    return isolated_env


def _answer(content='{"answer": "pong"}', finish="stop") -> dict:
    return {
        "id": "x",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish,
            }
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    }


class Upstream:
    def __init__(self, response=None) -> None:
        self.requests: list[httpx.Request] = []
        self.response = response or (lambda request: httpx.Response(200, json=_answer()))
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.response(request)


def _ollama(upstream: Upstream) -> TestClient:
    return TestClient(web.create_app(Settings.from_env(), llm_transport=upstream.transport))


def _body(model="openai/qwen3:8b", content="say pong", **extra) -> dict:
    return {"model": model, "messages": [{"role": "user", "content": content}], **extra}


def _post(client, body, headers=None):
    return client.post("/v1/chat/completions", json=body, headers=headers or {})


def _entries(settings: Settings) -> int:
    return llm_cache.LLMCache.for_settings(settings).stats()[0]


# --- the key ----------------------------------------------------------------------------


def test_key_covers_everything_that_changes_the_answer():
    base = _body(response_format=FMT, max_tokens=100, temperature=0)
    key = llm_cache.cache_key("ollama", "m", base)
    assert key == llm_cache.cache_key("ollama", "m", json.loads(json.dumps(base)))
    # field order and the never-relevant fields do not matter
    reordered = dict(reversed(list(base.items())))
    assert key == llm_cache.cache_key("ollama", "m", {**reordered, "stream": True, "user": "u"})
    changed = [
        llm_cache.cache_key("openai", "m", base),
        llm_cache.cache_key("ollama", "m2", base),
        llm_cache.cache_key("ollama", "m", base, {"base": "http://other/v1"}),
        llm_cache.cache_key(
            "ollama", "m", {**base, "messages": [{"role": "user", "content": "x"}]}
        ),
        llm_cache.cache_key("ollama", "m", {**base, "response_format": OTHER_FMT}),
        llm_cache.cache_key("ollama", "m", {**base, "max_tokens": 101}),
        llm_cache.cache_key("ollama", "m", {**base, "temperature": 0.5}),
        llm_cache.cache_key("ollama", "m", {**base, "top_p": 0.9}),
        llm_cache.cache_key("ollama", "m", {**base, "seed": 7}),
        llm_cache.cache_key("ollama", "m", {**base, "stop": ["\n"]}),
        llm_cache.cache_key("ollama", "m", {**base, "tools": [{"type": "function"}]}),
        llm_cache.cache_key("ollama", "m", {**base, "tool_choice": "required"}),
    ]
    assert key not in changed and len(set(changed)) == len(changed)


# --- passthrough --------------------------------------------------------------------------


def test_passthrough_hit_replays_the_body_without_calling_upstream(cache_on):
    upstream = Upstream()
    client = _ollama(upstream)
    first = _post(client, _body(response_format=FMT))
    second = _post(client, _body(response_format=FMT))
    assert first.status_code == second.status_code == 200
    assert len(upstream.requests) == 1
    assert second.headers[llm_cache.HEADER] == "hit" and llm_cache.HEADER not in first.headers
    assert second.json() == first.json()
    # another model, schema or message is another request
    _post(client, _body(model="openai/llama3:8b", response_format=FMT))
    _post(client, _body(response_format=OTHER_FMT))
    _post(client, _body(content="say ping", response_format=FMT))
    assert len(upstream.requests) == 4
    path = llm_cache.cache_path(Settings.from_env().home)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_passthrough_never_caches_streams_errors_or_bad_answers(cache_on):
    answers = iter(
        [
            httpx.Response(500, json={"error": {"message": "boom"}}),
            httpx.Response(200, json=_answer('{"answer": 1}')),  # fails the schema
            httpx.Response(200, json=_answer('```json\n{"answer": "x"}\n```')),  # fenced
            httpx.Response(200, json=_answer('{"answer": "po', finish="length")),
            httpx.Response(200, json={"choices": []}),
        ]
    )
    upstream = Upstream(lambda request: next(answers))
    client = _ollama(upstream)
    for _ in range(5):
        _post(client, _body(response_format=FMT))
    assert len(upstream.requests) == 5
    assert _entries(Settings.from_env()) == 0

    sse = b'data: {"choices":[{"delta":{"content":"pong"}}]}\n\ndata: [DONE]\n\n'
    streamer = Upstream(
        lambda request: httpx.Response(
            200, content=sse, headers={"content-type": "text/event-stream"}
        )
    )
    client = _ollama(streamer)
    for _ in range(2):
        res = _post(client, _body(stream=True))
        assert res.status_code == 200 and b"[DONE]" in res.content
    assert len(streamer.requests) == 2
    assert _entries(Settings.from_env()) == 0


def test_passthrough_tool_answers_need_parseable_arguments(cache_on):
    def answer(arguments):
        body = _answer()
        body["choices"][0]["message"] = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "c", "type": "function", "function": {"name": "f", "arguments": arguments}}
            ],
        }
        body["choices"][0]["finish_reason"] = "tool_calls"
        return json.dumps(body).encode()

    tools = [{"type": "function", "function": {"name": "f", "parameters": SCHEMA}}]
    forced = {"type": "function", "function": {"name": "f"}}
    payload = {"tools": tools, "tool_choice": forced}
    assert llm_cache.passthrough_storable(payload, answer('{"answer": "x"}'))
    assert not llm_cache.passthrough_storable(payload, answer('{"answer": '))
    # a forced tool answered with text is no answer
    assert not llm_cache.passthrough_storable(payload, json.dumps(_answer("hi")).encode())
    assert llm_cache.passthrough_storable(
        {"tools": tools, "tool_choice": "auto"}, json.dumps(_answer("hi")).encode()
    )


def test_header_off_bypasses_reads_and_writes(cache_on):
    upstream = Upstream()
    client = _ollama(upstream)
    off = {llm_cache.HEADER: "off"}
    _post(client, _body(), off)
    _post(client, _body(), off)
    assert len(upstream.requests) == 2 and _entries(Settings.from_env()) == 0
    _post(client, _body())
    hit = _post(client, _body())
    assert hit.headers[llm_cache.HEADER] == "hit"
    _post(client, _body(), off)  # an existing entry is not read either
    assert len(upstream.requests) == 4


def test_setting_off_disables_the_cache(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_LLM_CACHE", "off")
    upstream = Upstream()
    client = _ollama(upstream)
    _post(client, _body())
    _post(client, _body())
    assert len(upstream.requests) == 2
    assert not llm_cache.cache_path(Settings.from_env().home).exists()


def test_no_cache_scope_bypasses_while_its_process_lives(cache_on):
    settings = Settings.from_env()
    upstream = Upstream()
    client = _ollama(upstream)
    with llm_cache.no_cache_scope(settings.home):
        assert llm_cache.bypass_active(settings.home)
        _post(client, _body())
        _post(client, _body())
    assert len(upstream.requests) == 2 and _entries(settings) == 0
    assert not llm_cache.bypass_active(settings.home)
    # a marker left by a dead process (killed build) is ignored and removed
    dead = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        check=True,
        capture_output=True,
        text=True,
    )
    folder = settings.home / "run" / llm_cache.BYPASS_DIR
    marker = folder / dead.stdout.strip()
    marker.write_text("x")
    assert not llm_cache.bypass_active(settings.home) and not marker.exists()


# --- the store ----------------------------------------------------------------------------


def test_lru_prune_keeps_the_recently_used(tmp_path):
    store = llm_cache.LLMCache(tmp_path / "c" / "llm.db", max_bytes=1000)
    for name in "abcd":
        assert store.put(name, "p", "m", name.encode() * 300)
    # 4 x 300 > 1000: the oldest (a) went, down to <= 900 bytes
    assert store.get("a") is None
    assert store.get("b") is not None  # b is now the most recently used
    store.put("e", "p", "m", b"e" * 300)
    assert store.get("c") is None and store.get("b") is not None
    assert store.stats() == (3, 900)
    assert not store.put("huge", "p", "m", b"x" * 1001)  # larger than the cap: not stored
    assert store.clear() == (3, 900) and store.stats() == (0, 0)


def test_concurrent_stores_do_not_corrupt(tmp_path):
    store = llm_cache.LLMCache(tmp_path / "llm.db", max_bytes=10_000_000)
    errors: list[BaseException] = []

    def work(n):
        try:
            for i in range(30):
                store.put(f"k{i % 5}", "p", "m", f"{n}-{i}".encode())
                store.get(f"k{(i + 1) % 5}")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and store.stats()[0] == 5


def test_a_broken_cache_never_fails_the_call(cache_on):
    settings = Settings.from_env()
    path = llm_cache.cache_path(settings.home)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a sqlite file at all" * 100)
    upstream = Upstream()
    client = _ollama(upstream)
    assert _post(client, _body()).status_code == 200
    assert _post(client, _body()).status_code == 200
    assert len(upstream.requests) == 2


# --- CLI providers ------------------------------------------------------------------------


class FakeCLI(CLIProvider):
    """Real ``complete`` (slot, schema check, re-ask); canned ``call`` answers."""

    name = "claude"

    def __init__(self, home, answers):
        super().__init__(home, ["sonnet"])
        self.answers = list(answers)
        self.calls = 0
        self.slots = 0

    def _semaphore(self):
        self.slots += 1
        return super()._semaphore()

    async def call(self, request, *, timeout):
        self.calls += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, ChatResponse):
            return answer
        return ChatResponse(content=answer, model=request.model, prompt_tokens=4)


def _cli_client(answers, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_CHAT_PROVIDER", "claude")
    settings = Settings.from_env()
    provider = FakeCLI(settings.home, answers)
    app = FastAPI()
    app.include_router(
        build_router(settings, registry=Registry(settings, providers={"claude": provider}))
    )
    return TestClient(app), provider


def test_cli_hit_takes_no_slot_and_replays_stream_and_json(cache_on, monkeypatch):
    client, provider = _cli_client(['{"answer": "pong"}'], monkeypatch)
    body = _body(model="openai/claude:sonnet", response_format=FMT)
    first = _post(client, body)
    assert first.status_code == 200 and (provider.calls, provider.slots) == (1, 1)
    second = _post(client, body)
    assert second.headers[llm_cache.HEADER] == "hit"
    assert (provider.calls, provider.slots) == (1, 1)
    assert second.json()["choices"] == first.json()["choices"]
    assert "ontology_cost_usd" not in second.json()
    streamed = _post(client, {**body, "stream": True})  # the same answer, as SSE
    assert streamed.headers["content-type"].startswith("text/event-stream")
    assert '\\"pong\\"' in streamed.text and "[DONE]" in streamed.text
    assert provider.calls == 1
    # another schema or model: a miss
    _post(client, _body(model="openai/claude:sonnet", response_format=OTHER_FMT))
    _post(client, _body(model="openai/claude:opus", response_format=FMT))
    assert provider.calls == 3


def test_cli_stores_only_validated_complete_answers(cache_on, monkeypatch):
    client, provider = _cli_client(
        [
            '{"wrong": 1}',  # fails the schema, and so does the re-ask:
            '{"wrong": 2}',
            ChatResponse(content='{"answer": "po', model="sonnet", finish_reason="length"),
            ProviderError(504, "upstream_timeout", "slow"),
            '{"answer": "pong"}',
        ],
        monkeypatch,
    )
    body = _body(model="openai/claude:sonnet", response_format=FMT)
    assert _post(client, body).status_code == 422
    truncated = _post(client, body)
    assert truncated.json()["choices"][0]["finish_reason"] == "length"
    assert _post(client, body).status_code == 504
    assert _entries(Settings.from_env()) == 0
    assert _post(client, body).status_code == 200
    assert _post(client, body).headers[llm_cache.HEADER] == "hit"
    assert provider.calls == 5 and _entries(Settings.from_env()) == 1


def test_cli_free_text_answers_are_cached_and_header_bypasses(cache_on, monkeypatch):
    client, provider = _cli_client(["hello"], monkeypatch)
    body = _body(model="openai/claude:sonnet")
    _post(client, body)
    assert _post(client, body).headers[llm_cache.HEADER] == "hit"
    _post(client, body, {llm_cache.HEADER: "OFF"})
    assert provider.calls == 2


# --- commands -----------------------------------------------------------------------------


def test_clear_command_and_doctor_row(cache_on):
    from ontology import doctor
    from ontology.cli import app

    settings = Settings.from_env()
    store = llm_cache.LLMCache.for_settings(settings)
    store.put("a", "ollama", "m", b"x" * 2048)
    row = doctor.check_llm_cache(settings)
    assert row.status == "OK" and "on: 1 answer(s)" in row.detail
    res = CliRunner().invoke(app, ["tools", "clear-llm-cache"])
    assert res.exit_code == 0, res.output
    assert "removed 1 cached answer(s)" in res.output
    assert store.stats() == (0, 0)
    res = CliRunner().invoke(app, ["tools", "clear-llm-cache"])
    assert "removed 0 cached answer(s)" in res.output


def test_build_no_cache_holds_the_bypass_during_the_build(cache_on, monkeypatch):
    from ontology.cli import app
    from ontology.engine import build as build_mod

    seen = {}

    class Result:
        revision = None
        counts: dict = {}
        warnings: list = []
        status = "succeeded"
        run_id = "r1"
        problems: list = []

    def fake_run_build(*args, **kwargs):
        seen["active"] = llm_cache.bypass_active(Settings.from_env().home)
        return Result()

    monkeypatch.setattr(build_mod, "run_build", fake_run_build)
    res = CliRunner().invoke(app, ["build", "--no-cache"])
    assert res.exit_code == 0, res.output
    assert seen["active"] is True
    assert not llm_cache.bypass_active(Settings.from_env().home)
    res = CliRunner().invoke(app, ["build"])
    assert res.exit_code == 0 and seen["active"] is False
    assert os.listdir(Settings.from_env().home / "run" / llm_cache.BYPASS_DIR) == []


def test_bench_script_parses_step_and_router_lines():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "scripts" / "bench_rebuild.py"
    spec = importlib.util.spec_from_file_location("bench_rebuild", path)
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    jobs = (
        "2026 INFO MainThread ontology.jobs: [1/7] structured: ok (12.5s)\n"
        "2026 INFO MainThread ontology.jobs: [3/5] judge: partial (3.0s)\n"
    )
    service = (
        "2026 INFO ontology.providers: claude sonnet: 0.0s, tokens 4/2, cache=hit\n"
        "2026 INFO ontology.providers: claude sonnet: 3.1s, tokens 4/2, list-price "
        "equivalent $0.0010, cache=miss\n"
        "2026 INFO ontology.providers: ollama openai/qwen3:8b: 1.0s, status 200, cache=stream\n"
        "2026 WARNING ontology.providers: claude call (sonnet) failed: 504 slow\n"
    )
    assert bench.parse_steps(jobs) == [("structured", "ok", 12.5), ("judge", "partial", 3.0)]
    calls = bench.parse_calls(service)
    assert calls == {"hit": 1, "miss": 1, "stream": 1}
    assert bench.summary(calls) == "3 router call(s) (hit 1, miss 1, stream 1), hit rate 33%"
