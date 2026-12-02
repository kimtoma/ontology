# SPDX-License-Identifier: MIT
"""Recorded-answer replay of the sample build (web/providers/replay.py): key
normalisation, the router in both provider shapes, the scope's lifetime, the recorder."""

import gzip
import json
import os
import time

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ontology.config import Settings
from ontology.web.providers import cache as llm_cache
from ontology.web.providers import replay
from ontology.web.providers.router import Registry, build_router
from tests.test_llm_cache import (
    FMT,
    FakeCLI,
    Upstream,
    _answer,
    _body,
    _ollama,
    _post,
)

U1 = "11111111-1111-4111-8111-111111111111"
U2 = "22222222-2222-4222-8222-222222222222"
V1 = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
V2 = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _msg(*parts: str) -> dict:
    return {"model": "m", "messages": [{"role": "user", "content": " ".join(parts)}]}


@pytest.fixture
def cache_on(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_LLM_CACHE", "on")
    return isolated_env


def _install(set_name: str, rows: list[dict], tmp_path, monkeypatch) -> None:
    """A replay file for *set_name* in a temp data dir."""
    path = tmp_path / "llm_replay"
    path.mkdir(exist_ok=True)
    with gzip.open(path / f"{set_name}.jsonl.gz", "wt", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    monkeypatch.setattr(replay, "DATA_DIR", path)
    replay._stores.clear()


def _row(body: dict, content: str, tool_calls=None) -> dict:
    norm = replay.normalise(body)
    return {
        "k": norm.key,
        "c": norm.to_placeholders(content),
        "tc": json.loads(norm.to_placeholders(json.dumps(tool_calls or []))),
    }


# --- normalisation ---------------------------------------------------------------------


def test_uuids_are_ordinal_and_round_trip():
    a = replay.normalise(_msg(f"ids {U1} then {U2} then {U1}"))
    b = replay.normalise(_msg(f"ids {V1} then {V2} then {V1}"))
    assert a.key == b.key  # same shape, other random ids
    assert a.originals == {"<id1>": U1, "<id2>": U2}
    assert replay.normalise(_msg(f"ids {U2} then {U1}")).key != a.key  # another pattern
    text = f"picked {U2} over {U1}"
    stored = a.to_placeholders(text)
    assert stored == "picked <id2> over <id1>"
    assert b.restore(stored) == f"picked {V2} over {V1}"
    assert a.restore(stored) == text
    # case does not make a new id; an unknown uuid in an answer is left alone
    upper = replay.normalise(_msg(f"ids {U1.upper()} then {U2}")).originals
    assert len(upper) == 2
    assert a.to_placeholders(f"x {V1}") == f"x {V1}"


def test_database_prefix_and_slug_are_normalised():
    default = replay.normalise(_msg("db ontology_src_quickcontracts"))
    other = replay.normalise(_msg("db ontology_src_my_proj__quickcontracts"))
    assert default.key == other.key
    assert other.originals == {"<dbp1>": "ontology_src_my_proj__"}
    assert other.restore("<dbp1>quickcontracts") == "ontology_src_my_proj__quickcontracts"
    assert default.restore("<dbp1>quickcontracts") == "ontology_src_quickcontracts"


def test_key_ignores_model_and_stream_but_not_content_or_schema():
    base = {**_msg("hi"), "response_format": FMT, "temperature": 0}
    key = replay.normalise(base).key
    assert key == replay.normalise({**base, "model": "other", "stream": True, "user": "u"}).key
    assert key != replay.normalise({**base, "temperature": 1}).key
    assert key != replay.normalise({**base, "messages": []}).key
    assert key != replay.normalise({k: v for k, v in base.items() if k != "response_format"}).key


def test_store_loads_and_a_missing_or_broken_file_is_empty(tmp_path, monkeypatch):
    _install("s", [_row(_msg("a"), "A")], tmp_path, monkeypatch)
    assert len(replay.store_for("s")) == 1
    assert len(replay.store_for("absent")) == 0
    (tmp_path / "llm_replay" / "bad.jsonl.gz").write_bytes(b"not gzip")
    assert len(replay.store_for("bad")) == 0


def test_write_store_keeps_the_last_row_per_key(tmp_path):
    src = tmp_path / "rec.jsonl"
    src.write_text(
        json.dumps({"k": "a", "c": "1"}) + "\n" + json.dumps({"k": "a", "c": "2"}) + "\nbad\n"
    )
    out = tmp_path / "out.jsonl.gz"
    assert replay.write_store(src, out) == 1
    assert replay.ReplayStore.load(out).get("a").content == "2"


# --- the router, CLI shape -------------------------------------------------------------


def _cli_client(answers, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_CHAT_PROVIDER", "claude")
    settings = Settings.from_env()
    provider = FakeCLI(settings.home, answers)
    app = FastAPI()
    app.include_router(
        build_router(settings, registry=Registry(settings, providers={"claude": provider}))
    )
    return TestClient(app), provider, settings


def test_cli_replays_inside_the_scope_only_and_counts(cache_on, monkeypatch, tmp_path):
    body = _body(model="openai/claude:sonnet", response_format=FMT)
    recorded_body = {**body, "messages": [{"role": "user", "content": f"term {U1}"}]}
    _install("demo", [_row(recorded_body, f'{{"answer": "{U1}"}}')], tmp_path, monkeypatch)
    client, provider, settings = _cli_client(['{"answer": "live"}'], monkeypatch)
    live = {**body, "messages": [{"role": "user", "content": f"term {V1}"}]}
    # outside the scope: a live call
    assert _post(client, live).json()["choices"][0]["message"]["content"] == '{"answer": "live"}'
    assert provider.calls == 1
    with replay.replay_scope(settings.home, "demo") as stats:
        replayed = _post(client, {**live, "messages": [{"role": "user", "content": f"term {V2}"}]})
        assert replayed.status_code == 200
        assert replayed.headers[llm_cache.HEADER] == "replay"
        assert json.loads(replayed.json()["choices"][0]["message"]["content"]) == {"answer": V2}
        assert provider.calls == 1
        miss = _post(
            client, _body(model="openai/claude:sonnet", content="other", response_format=FMT)
        )
        assert miss.headers.get(llm_cache.HEADER) is None and provider.calls == 2
    assert (stats.replayed, stats.total) == (1, 2)
    assert replay.active_scope(settings.home) is None  # the marker is gone
    # a replayed answer is not stored in the normal cache
    assert llm_cache.LLMCache.for_settings(settings).stats()[0] == 2  # the two live ones
    after = _post(client, {**live, "messages": [{"role": "user", "content": f"term {V2}"}]})
    assert provider.calls == 3 and after.headers.get(llm_cache.HEADER) is None


def test_replay_respects_header_off_and_no_cache_bypass(cache_on, monkeypatch, tmp_path):
    body = _body(model="openai/claude:sonnet", response_format=FMT)
    _install("demo", [_row(body, '{"answer": "rec"}')], tmp_path, monkeypatch)
    client, provider, settings = _cli_client(['{"answer": "live"}'], monkeypatch)
    with replay.replay_scope(settings.home, "demo"):
        _post(client, body, {llm_cache.HEADER: "off"})
        assert provider.calls == 1
        with llm_cache.no_cache_scope(settings.home):
            _post(client, body)
        assert provider.calls == 2
        assert _post(client, body).headers[llm_cache.HEADER] == "replay"


def test_dead_process_marker_is_ignored(cache_on):
    home = Settings.from_env().home
    folder = home / "run" / replay.SCOPE_DIR
    folder.mkdir(parents=True)
    (folder / "999999999").write_text(json.dumps({"set": "demo"}))
    assert replay.active_scope(home) is None
    assert not (folder / "999999999").exists()


# --- the router, passthrough shape -------------------------------------------------------


def test_passthrough_replays_a_neutral_answer_in_openai_shape(cache_on, monkeypatch, tmp_path):
    body = _body(response_format=FMT)
    _install("demo", [_row(body, '{"answer": "rec"}')], tmp_path, monkeypatch)
    upstream = Upstream()
    client = _ollama(upstream)
    home = Settings.from_env().home
    with replay.replay_scope(home, "demo") as stats:
        res = _post(client, body)
        assert res.headers[llm_cache.HEADER] == "replay"
        data = res.json()
        assert data["choices"][0]["message"]["content"] == '{"answer": "rec"}'
        assert data["choices"][0]["finish_reason"] == "stop"
        assert upstream.requests == []
        # a streaming request is never replayed
        _post(client, {**body, "stream": True})
        assert len(upstream.requests) == 1
    assert stats.replayed == 1
    _post(client, body)  # outside the scope: live
    assert len(upstream.requests) == 2


def test_passthrough_does_not_replay_an_answer_that_fails_the_schema(
    cache_on, monkeypatch, tmp_path
):
    body = _body(response_format=FMT)
    _install("demo", [_row(body, "not json")], tmp_path, monkeypatch)
    upstream = Upstream()
    client = _ollama(upstream)
    with replay.replay_scope(Settings.from_env().home, "demo"):
        res = _post(client, body)
    assert res.headers.get(llm_cache.HEADER) is None and len(upstream.requests) == 1


def test_passthrough_replays_tool_calls(cache_on, monkeypatch, tmp_path):
    calls = [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": '{"a": 1}'}}]
    tools = [{"type": "function", "function": {"name": "f", "parameters": {"type": "object"}}}]
    body = _body(tools=tools, tool_choice="required")
    _install("demo", [_row(body, "", calls)], tmp_path, monkeypatch)
    upstream = Upstream()
    with replay.replay_scope(Settings.from_env().home, "demo"):
        res = _post(_ollama(upstream), body)
    message = res.json()["choices"][0]["message"]
    assert message["tool_calls"] == calls and upstream.requests == []


# --- the recorder ----------------------------------------------------------------------


def test_recorder_writes_normalised_entries_for_both_paths(cache_on, monkeypatch, tmp_path):
    out = tmp_path / "rec.jsonl"
    client, provider, settings = _cli_client([f'{{"answer": "{U1}"}}'], monkeypatch)
    body = _body(
        model="openai/claude:sonnet",
        content=f"pick {U1}",
        response_format=FMT,
    )
    with replay.record_scope(settings.home, out):
        _post(client, body)
        _post(client, body)  # a cache hit is recorded too
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(rows) == 2 and rows[0] == rows[1]
    assert rows[0]["k"] == replay.normalise(body).key
    assert rows[0]["c"] == '{"answer": "<id1>"}'
    assert U1 not in out.read_text()
    assert oct(os.stat(out).st_mode & 0o777) == "0o600"
    assert replay.recording_target(settings.home) is None  # scope over

    out2 = tmp_path / "rec2.jsonl"
    monkeypatch.delenv("ONTOLOGY_CHAT_PROVIDER")
    monkeypatch.setenv(replay.RECORD_ENV, str(out2))
    upstream = Upstream(lambda r: httpx.Response(200, json=_answer(f'{{"answer": "{V1}"}}')))
    pt_body = _body(content=f"x {V1}", response_format=FMT)
    _post(_ollama(upstream), pt_body)
    row = json.loads(out2.read_text().splitlines()[0])
    assert row["c"] == '{"answer": "<id1>"}'


def test_recorded_file_replays_for_another_project(cache_on, monkeypatch, tmp_path):
    out = tmp_path / "rec.jsonl"
    client, _provider, settings = _cli_client(['{"answer": "ontology_src_a__t"}'], monkeypatch)
    body = _body(
        model="openai/claude:sonnet", content=f"{U1} ontology_src_a__t", response_format=FMT
    )
    with replay.record_scope(settings.home, out):
        _post(client, body)
    gz = tmp_path / "llm_replay"
    replay.write_store(out, gz / "demo.jsonl.gz")
    monkeypatch.setattr(replay, "DATA_DIR", gz)
    replay._stores.clear()
    again = {**body, "messages": [{"role": "user", "content": f"{V1} ontology_src_zz__t"}]}
    with replay.replay_scope(settings.home, "demo"):
        res = _post(client, again)
    assert res.headers[llm_cache.HEADER] == "replay"
    assert res.json()["choices"][0]["message"]["content"] == '{"answer": "ontology_src_zz__t"}'


def test_a_recorded_answer_wins_over_a_normal_cache_entry(cache_on, monkeypatch, tmp_path):
    """The cache of an install that built before holds other answers to the same requests;
    the recorded chain only matches requests built from the recorded answers, so inside the
    scope the recording comes first (found on the demo install: 0/39 replayed behind a warm
    cache)."""
    body = _body(model="openai/claude:sonnet", response_format=FMT)
    _install("demo", [_row(body, '{"answer": "rec"}')], tmp_path, monkeypatch)
    client, provider, settings = _cli_client(['{"answer": "live"}'], monkeypatch)
    assert _post(client, body).json()["choices"][0]["message"]["content"] == '{"answer": "live"}'
    with replay.replay_scope(settings.home, "demo") as stats:
        res = _post(client, body)  # the cache has an answer now
    assert res.headers[llm_cache.HEADER] == "replay" and provider.calls == 1
    assert json.loads(res.json()["choices"][0]["message"]["content"]) == {"answer": "rec"}
    assert stats.replayed == 1
    # outside the scope the cache answers again
    assert _post(client, body).headers[llm_cache.HEADER] == "hit"


def test_passthrough_recorded_answer_wins_over_a_normal_cache_entry(
    cache_on, monkeypatch, tmp_path
):
    body = _body(response_format=FMT)
    _install("demo", [_row(body, '{"answer": "rec"}')], tmp_path, monkeypatch)
    upstream = Upstream()
    client = _ollama(upstream)
    _post(client, body)  # fills the cache with {"answer": "pong"}
    with replay.replay_scope(Settings.from_env().home, "demo"):
        res = _post(client, body)
    assert res.headers[llm_cache.HEADER] == "replay"
    assert res.json()["choices"][0]["message"]["content"] == '{"answer": "rec"}'
    assert len(upstream.requests) == 1


def test_real_request_shapes_normalise_to_one_key_across_projects():
    """Shapes seen on the demo install (sample content only): a compile prompt naming the
    database of a Term, and an align prompt with positional candidate ids."""

    def compile_body(prefix: str, column_id: str) -> dict:
        text = (
            f"column_id={column_id} | ColumnAttribute: Invoice ID of Term Invoice "
            f"({prefix}quick.public.invoices). Unique identifier of the invoice."
        )
        return {"model": "m", "messages": [{"role": "user", "content": text}]}

    a = replay.normalise(compile_body("ontology_src_", U1))
    b = replay.normalise(compile_body("ontology_src_rec_12021348__", V1))
    c = replay.normalise(compile_body("ontology_src_sample_try__", V2))
    assert a.key == b.key == c.key

    def align_body(slug_db: str) -> dict:
        concept = '{"name": "계약", "kind": "entity"}'
        cand = '{"id": "t1", "name": "Contract", "columns": ["계약id"]}'
        return {
            "model": "m",
            "messages": [
                {
                    "role": "user",
                    "content": f"Concept:\n{concept}\n\nCandidate Terms:\n{cand}\n{slug_db}",
                }
            ],
        }

    assert (
        replay.normalise(align_body("ontology_src_a__q")).key
        == replay.normalise(align_body("ontology_src_zz__q")).key
    )


def test_the_shipped_quickstart_replay_is_a_clean_recording():
    store = replay.ReplayStore.load(replay.replay_path("quickstart"))
    assert len(store) >= 100
    raw = gzip.open(replay.replay_path("quickstart"), "rt", encoding="utf-8").read()
    for private in ("/Users/", "macmini", "Bearer", "rec-12"):
        assert private not in raw


def test_counting_never_resurrects_a_removed_marker(cache_on):
    home = Settings.from_env().home
    with replay.replay_scope(home, "demo") as stats:
        scope = replay.active_scope(home)
        assert scope is not None
        replay._count(scope, hit=True)
        scope.marker.unlink()  # the scope owner (another process) ended it
        replay._count(scope, hit=False)
        assert not scope.marker.exists()
        assert (replay.read_stats(scope.marker).total) == 1  # the late count was dropped
        assert replay.active_scope(home) is None
    assert stats.total == 0  # the orphaned stats file was cleaned up
    assert not list((home / "run" / replay.SCOPE_DIR).iterdir())


def test_marker_older_than_the_cap_is_ignored(cache_on, monkeypatch):
    home = Settings.from_env().home
    folder = home / "run" / replay.SCOPE_DIR
    folder.mkdir(parents=True)
    marker = folder / str(os.getpid())  # alive pid (reused after a SIGKILL)
    marker.write_text(json.dumps({"set": "demo", "started": time.time()}))
    assert replay.active_scope(home) is not None
    marker.write_text(
        json.dumps({"set": "demo", "started": time.time() - replay.MAX_MARKER_AGE_S - 5})
    )
    assert replay.active_scope(home) is None
    assert not marker.exists()


def test_recording_refuses_a_missing_target_folder(cache_on, tmp_path):
    home = Settings.from_env().home
    gone = tmp_path / "gone-temp" / "raw.jsonl"
    folder = home / "run" / replay.RECORD_DIR
    folder.mkdir(parents=True)
    (folder / str(os.getpid())).write_text(str(gone))  # a stale marker of a killed recorder
    assert replay.record(home, _body(response_format=FMT), "answer") is False
    assert not gone.parent.exists()


def test_stale_record_marker_is_ignored(cache_on, tmp_path):
    home = Settings.from_env().home
    folder = home / "run" / replay.RECORD_DIR
    folder.mkdir(parents=True)
    marker = folder / str(os.getpid())
    marker.write_text(str(tmp_path / "raw.jsonl"))
    old = time.time() - replay.MAX_MARKER_AGE_S - 5
    os.utime(marker, (old, old))
    assert replay.recording_target(home) is None
    assert not marker.exists()


def test_a_discarded_recorded_hit_is_counted_as_a_miss(cache_on, monkeypatch, tmp_path):
    body = _body(model="openai/claude:sonnet", response_format=FMT)
    calls = [{"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]
    _install("demo", [_row(body, "", calls)], tmp_path, monkeypatch)
    client, provider, settings = _cli_client(['{"answer": "live"}'], monkeypatch)
    # outside any scope nothing is counted
    replay.count_call(settings.home, hit=True)
    with replay.replay_scope(settings.home, "demo") as stats:
        res = _post(client, body)  # the recording holds tool calls: not served, live call
        assert res.headers.get(llm_cache.HEADER) is None and provider.calls == 1
    assert (stats.replayed, stats.total) == (0, 1)
