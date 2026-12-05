# SPDX-License-Identifier: MIT
"""Grade routing in the Settings API, the status payload, doctor, the CLI and the audit log."""

from __future__ import annotations

import dataclasses
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from ontology import doctor, model_route
from ontology.cli import app as cli_app
from ontology.config import Settings
from ontology.playground.llm import LLMError
from ontology.store.accounts import Accounts
from ontology.web import api as web_api
from ontology.web import app as web
from ontology.web import settings_api
from ontology.web.providers import probe
from ontology.web.providers.openai import OpenAIProvider
from tests.test_providers_api import offline  # noqa: F401 - fixture
from tests.test_providers_cli import fakes  # noqa: F401 - fixture (envfile needs it)
from tests.test_settings_api import API, envfile, stubs  # noqa: F401 - fixtures
from tests.test_verify import CLAIM, FakeLLM, svc  # noqa: F401 - fixture

KEY = "ik-test-INTERNALSECRET-5521"
NEW_KEY = "ik-test-OTHERSECRET-9981"
CLI = CliRunner()


def _client():
    return TestClient(web.create_app(Settings.from_env()))


def _put(c, **body):
    return c.put(API, json=body)


# --- Settings API ---------------------------------------------------------------------------


def test_put_writes_the_four_variables_and_masks_the_key(envfile, stubs, caplog):  # noqa: F811
    c = _client()
    res = _put(
        c,
        external_max_grade="c",
        internal_chat_model="llama3",
        internal_base_url="http://gpu:8000/v1/",
        internal_api_key=KEY,
    )
    assert res.status_code == 200, res.text
    assert KEY not in res.text and KEY not in caplog.text
    text = envfile.read_text()
    assert "ONTOLOGY_EXTERNAL_MAX_GRADE=C" in text
    assert "ONTOLOGY_INTERNAL_CHAT_MODEL=llama3" in text
    assert "ONTOLOGY_INTERNAL_BASE_URL=http://gpu:8000/v1" in text
    assert f"ONTOLOGY_INTERNAL_API_KEY={KEY}" in text
    assert res.json()["restart_required"] is True
    got = c.get(API)
    assert KEY not in got.text
    assert got.json()["routing"] == {
        "external_max_grade": "C",
        "internal_chat_model": "llama3",
        "internal_base_url": "http://gpu:8000/v1",
        "internal_api_key_set": True,
    }


def test_empty_values_remove_the_lines_and_the_key_can_be_cleared(envfile, stubs):  # noqa: F811
    c = _client()
    _put(c, external_max_grade="S", internal_chat_model="m", internal_api_key=KEY)
    res = _put(c, external_max_grade="", internal_chat_model="", clear_internal_api_key=True)
    assert res.status_code == 200, res.text
    text = envfile.read_text()
    assert "ONTOLOGY_EXTERNAL_MAX_GRADE" not in text
    assert "ONTOLOGY_INTERNAL_CHAT_MODEL" not in text
    assert "ONTOLOGY_INTERNAL_API_KEY" not in text
    assert c.get(API).json()["routing"]["internal_api_key_set"] is False


@pytest.mark.parametrize(
    "body",
    [
        {"external_max_grade": "X"},
        {"external_max_grade": "RS"},
        {"internal_base_url": "ftp://gpu/v1"},
        {"internal_chat_model": "bad model"},
        {"internal_api_key": "has space"},
    ],
)
def test_invalid_routing_values_are_rejected(envfile, stubs, body):  # noqa: F811
    before = envfile.read_text()
    res = _put(_client(), **body)
    assert res.status_code == 400 and res.json()["error"] == "invalid_settings"
    assert envfile.read_text() == before


def test_a_saved_internal_key_never_follows_another_address(envfile, stubs):  # noqa: F811
    c = _client()
    _put(c, internal_chat_model="m", internal_base_url="http://gpu:8000/v1", internal_api_key=KEY)
    res = _put(c, internal_base_url="http://other:8000/v1")
    assert res.status_code == 400 and res.json()["error"] == "key_required"
    assert KEY not in res.text
    ok = _put(c, internal_base_url="http://other:8000/v1", internal_api_key=NEW_KEY)
    assert ok.status_code == 200 and NEW_KEY not in ok.text


def test_test_endpoint_pings_the_internal_model_directly(envfile, stubs, monkeypatch):  # noqa: F811
    calls = []

    async def provider_call(provider, model, timeout):
        calls.append((provider.name, model))
        return {"ok": True, "seconds": 0.3, "answer": "pong"}

    monkeypatch.setattr(probe, "provider_call", provider_call)
    c = _client()
    body = {"internal_chat_model": "llama3", "internal_base_url": "http://gpu:8000/v1"}
    res = c.post(f"{API}/test", json=body)
    assert res.status_code == 200, res.text
    assert res.json()["internal"] == {
        "ok": True,
        "model": "llama3",
        "seconds": 0.3,
        "answer": "pong",
        "error": None,
        "remedy": None,
    }
    assert calls == [("internal", "llama3")]
    plain = c.post(f"{API}/test", json={})
    assert "internal" not in plain.json() and len(calls) == 1


def test_provider_call_sends_only_the_fixed_ping_to_the_internal_address():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        content = json.dumps({"answer": "pong"})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    provider = OpenAIProvider(
        Settings.from_env(),
        httpx.MockTransport(handler),
        base_url="http://gpu:8000/v1",
        api_key=KEY,
        chat_model="llama3",
        name="internal",
    )
    import asyncio

    out = asyncio.run(probe.provider_call(provider, "llama3", 5))
    assert out["ok"] is True
    (req,) = seen
    assert str(req.url) == "http://gpu:8000/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(req.content)
    assert body == probe.ping_body("llama3")


# --- status payload -------------------------------------------------------------------------


def _routing(**kw) -> Settings:
    return dataclasses.replace(
        Settings.from_env(),
        external_max_grade="S",
        internal_chat_model="llama3",
        internal_base_url="http://user:pw@gpu:8000/v1",
        data_grades=True,
        **kw,
    )


def test_status_has_no_routing_key_when_off(fakes_off=None, offline=None):  # noqa: F811
    assert model_route.routing_facts(dataclasses.replace(Settings.from_env())) is None


def test_status_api_payload_without_and_with_routing(offline, isolated_env):  # noqa: F811
    off = TestClient(web.create_app(Settings.from_env())).get("/api/status").json()
    assert "routing" not in off
    on = TestClient(web.create_app(_routing())).get("/api/status")
    assert "pw" not in on.text
    routing = on.json()["routing"]
    assert routing["enabled"] is True and routing["ceiling"] == "S"
    assert routing["internal"]["model"] == "llama3"
    assert routing["internal"]["base_url"] == "http://gpu:8000/v1"
    assert routing["internal"]["configured"] is True
    assert "ok" not in routing["internal"]  # nothing is probed
    assert routing["warnings"] == []
    # an internal model with routing off still shows (disabled)
    only = dataclasses.replace(_routing(), external_max_grade="")
    shown = TestClient(web.create_app(only)).get("/api/status").json()["routing"]
    assert shown["enabled"] is False and shown["ceiling"] == ""


@pytest.mark.parametrize(
    ("changes", "codes"),
    [
        ({}, []),
        ({"data_grades": False}, ["grades_off"]),
        ({"internal_chat_model": ""}, ["no_internal_model"]),
        ({"internal_chat_model": "", "external_max_grade": "R"}, []),
        (
            {"embed_provider": "openai", "openai_base_url": "https://api.x.test/v1"},
            ["external_embeddings"],
        ),
        (
            {"embed_provider": "openai", "openai_base_url": "http://user:pw@gpu:8000/v1"},
            [],
        ),
        ({"external_max_grade": "Z"}, ["invalid_ceiling"]),
        (
            {"external_max_grade": "Z", "data_grades": False, "internal_chat_model": ""},
            ["invalid_ceiling", "grades_off", "no_internal_model"],
        ),
    ],
)
def test_routing_warning_codes(changes, codes):
    s = dataclasses.replace(_routing(), **changes)
    assert model_route.routing_warnings(s) == codes
    assert set(model_route.routing_warnings(s)) <= set(model_route.WARNING_CODES)


def test_no_warnings_when_routing_is_off():
    s = dataclasses.replace(_routing(), external_max_grade="", data_grades=False)
    assert model_route.routing_warnings(s) == []


# --- doctor and `onto status` ---------------------------------------------------------------


def test_doctor_lists_a_routing_check_only_when_configured(isolated_env):
    names = [c.name for c in doctor.run_checks(Settings.from_env(), skip_models=True)]
    assert "model routing" not in names
    s = dataclasses.replace(_routing(), data_grades=False, embed_provider="openai")
    checks = {c.name: c for c in doctor.run_checks(s, skip_models=True)}
    check = checks["model routing"]
    assert check.status == "WARN"
    assert "ONTOLOGY_DATA_GRADES=on" in check.remedy
    assert "ONTOLOGY_EMBED_PROVIDER=ollama" in check.remedy
    assert "pw" not in check.detail
    ok = doctor.check_model_routing(_routing())
    assert ok.status == "OK" and "llama3" in ok.detail
    assert "configured, not probed" in ok.detail and "ready" not in ok.detail


def test_onto_status_prints_routing_lines_only_when_configured(isolated_env, monkeypatch):
    from ontology.engine import supervisor

    monkeypatch.setattr(supervisor.Supervisor, "status", lambda self: [])
    monkeypatch.setattr(supervisor, "format_status", lambda rows: "NAME")
    base = CLI.invoke(cli_app, ["status"])
    assert "model limit" not in base.output and "Internal model" not in base.output
    monkeypatch.setenv("ONTOLOGY_EXTERNAL_MAX_GRADE", "S")
    monkeypatch.setenv("ONTOLOGY_INTERNAL_CHAT_MODEL", "llama3")
    monkeypatch.setenv("ONTOLOGY_INTERNAL_BASE_URL", "http://gpu:8000/v1")
    on = CLI.invoke(cli_app, ["status"])
    assert "External model limit: Internal" in on.output
    assert "Internal model: llama3 at http://gpu:8000/v1 (configured, not probed)" in on.output
    assert "data grades are off" in on.output
    monkeypatch.setenv("ONTOLOGY_LANG", "ko")
    ko = CLI.invoke(cli_app, ["status"])
    assert "외부 모델 허용 등급: 내부" in ko.output


# --- audit ----------------------------------------------------------------------------------


def _refused_rows(api):
    return Accounts(api.store).list_audit(action="model.refused")


def test_a_refused_claim_check_writes_one_model_refused_row(svc):  # noqa: F811
    c, _token, _llm = svc
    api = c.app.state.api
    api.settings = dataclasses.replace(
        api.settings, external_max_grade="S", data_grades=True, chat_provider="openai"
    )

    def refuse(_messages):
        raise LLMError(403, "model_not_allowed", "refused")

    api.verify_llm_factory = lambda: FakeLLM(refuse)
    res = c.post("/api/verify", json={"statement": CLAIM})
    assert res.status_code == 200, res.text
    assert res.json()["reason"] == "model_not_allowed" and res.json()["model_called"] is False
    rows = _refused_rows(api)
    assert len(rows) == 1
    detail = rows[0]["detail"]
    assert detail["what"] == "verify" and detail["limit"] == "S"
    assert detail["grade"] == "R" and detail["reason"] == "no_internal_model"
    assert {"grade", "limit", "reason", "what"} <= set(detail)


def test_a_refused_embedding_chat_and_build_each_write_one_row(svc, monkeypatch):  # noqa: F811
    c, _token, _llm = svc
    api = c.app.state.api
    api.settings = dataclasses.replace(
        api.settings,
        external_max_grade="S",
        data_grades=True,
        embed_provider="openai",
        openai_base_url="https://api.x.test/v1",
    )
    chat = c.post("/api/playground/chat", json={"question": "계약이란?"})
    assert chat.status_code == 403 and chat.json()["error"] == "embedding_not_allowed"
    assert chat.json()["grade"] == "R" and chat.json()["limit"] == "S"
    assert [r["detail"]["what"] for r in _refused_rows(api)] == ["chat"]
    build = c.post("/api/runs", json={"kind": "build"})
    assert build.status_code == 403 and build.json()["error"] == "embedding_not_allowed"
    rows = _refused_rows(api)
    assert sorted(r["detail"]["what"] for r in rows) == ["build", "chat"]
    assert {r["detail"]["reason"] for r in rows} == {"external_embeddings"}


def test_build_refusal_needs_the_text_and_a_certain_refusal(svc):  # noqa: F811
    c, _token, _llm = svc
    api = c.app.state.api
    s = dataclasses.replace(api.settings, external_max_grade="S", data_grades=True)
    view = api.store.project()
    msg = "step align failed: x: data graded Restricted may not go to the external model"
    assert model_route.build_refusal(view, s, None, msg) == ("model_not_allowed", "R")
    assert model_route.build_refusal(view, s, None, "step failed: timeout") is None
    # the project can reach an internal model: nothing was refused
    ready = dataclasses.replace(s, internal_chat_model="m")
    assert model_route.build_refusal(view, ready, None, msg) is None
    assert (
        model_route.build_refusal(view, dataclasses.replace(s, external_max_grade=""), None, msg)
        is None
    )


def test_settings_api_module_still_lists_the_new_variables():
    for var in (
        "ONTOLOGY_EXTERNAL_MAX_GRADE",
        "ONTOLOGY_INTERNAL_CHAT_MODEL",
        "ONTOLOGY_INTERNAL_BASE_URL",
        "ONTOLOGY_INTERNAL_API_KEY",
    ):
        assert var in settings_api.EDITABLE
    assert web_api  # imported for the status tests
