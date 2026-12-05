# SPDX-License-Identifier: MIT
"""Grade-based model routing: settings, the decision function, scope markers and the /v1
router's enforcement (external vs internal model, refusal, cache separation)."""

import dataclasses
import json
import logging
import os
import re
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from ontology import model_route
from ontology.config import (
    INTERNAL_HEADER,
    Settings,
    derived_key,
    engine_api_key,
    model_profile_warnings,
)
from ontology.model_route import GRADE_HEADER, Route, decide, grade_scope, scoped_grade
from ontology.web import app as web
from ontology.web.providers import router as router_mod

EXTERNAL = "https://external.example.test/v1"
INTERNAL = "https://internal.example.test/v1"
SECRET = "sk-external-secret-123456"
INTERNAL_SECRET = "sk-internal-secret-654321"


class Upstreams:
    """One MockTransport serving both endpoints; counts calls per host."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        who = request.url.host.split(".")[0]
        body = {
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": json.loads(request.content)["model"],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": f"from {who}"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        }
        return httpx.Response(200, json=body)

    def count(self, host: str) -> int:
        return sum(1 for r in self.requests if r.url.host.startswith(host))


@pytest.fixture(autouse=True)
def _capture_provider_logs(caplog):
    """The service logger does not propagate to the root: attach caplog's handler to it."""
    plog = logging.getLogger("ontology.providers")
    plog.addHandler(caplog.handler)
    yield
    plog.removeHandler(caplog.handler)


def _lines(caplog) -> list[str]:
    """Provider log lines once each (the handler may be attached twice)."""
    out: list[str] = []
    for r in caplog.records:
        if r.name == "ontology.providers" and (r.created, r.getMessage()) not in out:
            out.append((r.created, r.getMessage()))
    return [m for _, m in out]


def _settings(**kw) -> Settings:
    base = dict(
        Settings.from_env().__dict__
        | {
            "chat_provider": "openai",
            "openai_base_url": EXTERNAL,
            "openai_api_key": SECRET,
            "openai_chat_model": "ext-model",
            "llm_cache": False,
        }
    )
    base.update(kw)
    return Settings(**base)


def _routing(**kw) -> Settings:
    return _settings(
        external_max_grade="S",
        internal_chat_model="local-model",
        internal_base_url=INTERNAL,
        internal_api_key=INTERNAL_SECRET,
        **kw,
    )


def _client(settings: Settings, up: Upstreams) -> TestClient:
    return TestClient(web.create_app(settings, llm_transport=up.transport))


def _chat(client, grade=None, headers=None, **extra):
    h = dict(headers or {})
    if grade is not None:
        h[GRADE_HEADER] = grade
    body = {
        "model": "openai/ext-model",
        "messages": [{"role": "user", "content": "say pong"}],
        **extra,
    }
    return client.post("/v1/chat/completions", json=body, headers=h)


def _content(res) -> str:
    return res.json()["choices"][0]["message"]["content"]


# --- settings ----------------------------------------------------------------------------


def test_settings_defaults_are_off():
    s = dataclasses.replace(Settings.from_env(), external_max_grade="")
    assert not s.model_routing and not s.internal_model_ready


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("ONTOLOGY_EXTERNAL_MAX_GRADE", " s ")
    monkeypatch.setenv("ONTOLOGY_INTERNAL_CHAT_MODEL", "qwen3:8b")
    monkeypatch.setenv("ONTOLOGY_INTERNAL_API_KEY", INTERNAL_SECRET)
    s = Settings.from_env()
    assert s.external_max_grade == "S" and s.external_ceiling == "S" and s.model_routing
    assert s.internal_model_ready
    assert s.effective_internal_base_url == f"{s.ollama_root_url}/v1"
    assert INTERNAL_SECRET not in repr(s)
    monkeypatch.setenv("ONTOLOGY_INTERNAL_BASE_URL", "http://gpu:8000/v1/")
    assert Settings.from_env().effective_internal_base_url == "http://gpu:8000/v1"


def test_invalid_ceiling_fails_closed_with_a_warning(monkeypatch):
    monkeypatch.setenv("ONTOLOGY_EXTERNAL_MAX_GRADE", "x")
    s = Settings.from_env()
    assert s.model_routing and s.external_ceiling == "O"
    assert any("ONTOLOGY_EXTERNAL_MAX_GRADE" in w for w in model_profile_warnings(s))
    assert decide("S", s) == Route("refuse", "S", "no_internal_model")
    assert decide("O", s) == Route("external", "O")
    ok = dataclasses.replace(s, external_max_grade="C")
    assert not any("EXTERNAL_MAX_GRADE" in w for w in model_profile_warnings(ok))


# --- decide ------------------------------------------------------------------------------


def test_decide_off_ignores_the_grade():
    s = _settings(external_max_grade="")
    for g in ("O", "R", None, "zzz"):
        assert decide(g, s) == Route("external", "")


@pytest.mark.parametrize("ceiling", ["O", "S", "C", "R"])
@pytest.mark.parametrize("grade", ["O", "S", "C", "R"])
def test_decide_every_grade_against_every_ceiling(ceiling, grade):
    codes = "OSCR"
    s = _routing_with(ceiling)
    expected = "external" if codes.index(grade) <= codes.index(ceiling) else "internal"
    assert decide(grade, s) == Route(expected, grade)


def _routing_with(ceiling, internal=True):
    return _settings(
        external_max_grade=ceiling, internal_chat_model="local-model" if internal else ""
    )


@pytest.mark.parametrize("grade", [None, "", "X", "confidential"])
def test_decide_unknown_grade_is_restricted(grade):
    assert decide(grade, _routing_with("S")) == Route("internal", "R")
    assert decide(grade, _routing_with("R")) == Route("external", "R")


def test_decide_without_an_internal_model_refuses():
    s = _routing_with("S", internal=False)
    assert decide("C", s) == Route("refuse", "C", "no_internal_model")
    assert decide("S", s) == Route("external", "S")


# --- scope markers -----------------------------------------------------------------------


def test_grade_scope_off_writes_nothing(tmp_path):
    s = _settings(home=tmp_path / "h")
    with grade_scope(s, "C"):
        pass
    assert not (tmp_path / "h").exists()


def test_scoped_grade_highest_live_marker_and_cleanup(tmp_path):
    s = _routing(home=tmp_path)
    assert scoped_grade(tmp_path) is None
    with grade_scope(s, "S"):
        assert scoped_grade(tmp_path) == "S"
        with grade_scope(s, "C"):
            assert scoped_grade(tmp_path) == "C"
        assert scoped_grade(tmp_path) == "S"
    assert scoped_grade(tmp_path) is None
    assert not list(model_route._scope_dir(tmp_path).iterdir())


def test_dead_pid_marker_is_ignored_and_removed(tmp_path):
    folder = model_route._scope_dir(tmp_path)
    folder.mkdir(parents=True)
    dead = folder / f"999999999-{uuid.uuid4().hex}"
    dead.write_text("R")
    assert scoped_grade(tmp_path) is None
    assert not dead.exists()


def test_unreadable_marker_of_a_live_pid_counts_as_restricted(tmp_path):
    folder = model_route._scope_dir(tmp_path)
    folder.mkdir(parents=True)
    (folder / f"{os.getpid()}-{uuid.uuid4().hex}").write_text("???")
    assert scoped_grade(tmp_path) == "R"


# --- router: off ---------------------------------------------------------------------------


def test_off_is_unchanged(caplog, tmp_path):
    up = Upstreams()
    s = _settings(home=tmp_path / "home")
    client = _client(s, up)
    with caplog.at_level(logging.INFO, logger="ontology.providers"):
        res = _chat(client, grade="R")  # the header is ignored
    assert res.status_code == 200 and _content(res) == "from external"
    assert up.count("external") == 1 and up.count("internal") == 0
    assert set(res.json()) == {"id", "object", "created", "model", "choices", "usage"}
    lines = _lines(caplog)
    assert lines and all("route=" not in m and "grade=" not in m for m in lines)
    assert re.fullmatch(r"openai openai/ext-model: [\d.]+s, status 200, cache=off", lines[-1])
    assert not (tmp_path / "home" / "run" / model_route.SCOPE_DIR).exists()


# --- router: on, ceiling S -----------------------------------------------------------------


@pytest.mark.parametrize("grade", ["O", "S", "o", " s "])
def test_low_grades_go_external(grade, tmp_path):
    up = Upstreams()
    res = _chat(_client(_routing(home=tmp_path), up), grade=grade)
    assert res.status_code == 200 and _content(res) == "from external"
    assert up.count("internal") == 0


@pytest.mark.parametrize("grade", ["C", "R", "bogus", ""])
def test_high_or_invalid_grades_go_internal(grade, tmp_path):
    up = Upstreams()
    res = _chat(_client(_routing(home=tmp_path), up), grade=grade)
    assert res.status_code == 200 and _content(res) == "from internal"
    assert up.count("external") == 0
    assert json.loads(up.requests[0].content)["model"] == "local-model"
    assert up.requests[0].headers["authorization"] == f"Bearer {INTERNAL_SECRET}"


def test_no_header_and_no_marker_is_internal(tmp_path):
    up = Upstreams()
    res = _chat(_client(_routing(home=tmp_path), up))
    assert _content(res) == "from internal" and up.count("external") == 0


def test_marker_resolution(tmp_path):
    up = Upstreams()
    s = _routing(home=tmp_path)
    client = _client(s, up)
    with grade_scope(s, "S"):
        assert _content(_chat(client)) == "from external"
        with grade_scope(s, "C"):
            assert _content(_chat(client)) == "from internal"
        # a header wins over the marker
        assert _content(_chat(client, grade="C")) == "from internal"
    assert _content(_chat(client)) == "from internal"


def test_dead_marker_is_ignored_by_the_router(tmp_path):
    up = Upstreams()
    s = _routing(home=tmp_path)
    folder = model_route._scope_dir(tmp_path)
    folder.mkdir(parents=True)
    dead = folder / f"999999999-{uuid.uuid4().hex}"
    dead.write_text("O")
    assert _content(_chat(_client(s, up))) == "from internal"
    assert not dead.exists()


def test_route_and_grade_are_logged_when_on(caplog, tmp_path):
    up = Upstreams()
    client = _client(_routing(home=tmp_path), up)
    with caplog.at_level(logging.INFO, logger="ontology.providers"):
        _chat(client, grade="C")
        _chat(client, grade="S")
    lines = _lines(caplog)
    assert len(lines) == 2
    assert lines[0].endswith(" route=internal grade=C") and lines[0].startswith("internal ")
    assert lines[1].endswith(" route=external grade=S")


def test_streaming_goes_internal(tmp_path):
    up = Upstreams()
    res = _chat(_client(_routing(home=tmp_path), up), grade="C", stream=True)
    assert res.status_code == 200
    assert json.loads(up.requests[0].content)["stream"] is True
    assert up.count("external") == 0


def test_no_internal_model_refuses(caplog, tmp_path):
    up = Upstreams()
    s = _settings(home=tmp_path, external_max_grade="S")
    client = _client(s, up)
    with caplog.at_level(logging.WARNING, logger="ontology.providers"):
        res = _chat(client, grade="C")
    assert res.status_code == 403
    err = res.json()["error"]
    assert err["type"] == "model_not_allowed"
    assert "Confidential" in err["message"] and "Internal" in err["message"]
    assert "ONTOLOGY_INTERNAL_CHAT_MODEL" in err["remedy"]
    assert "ONTOLOGY_EXTERNAL_MAX_GRADE" in err["remedy"]
    assert up.requests == []
    assert any("refused" in r.getMessage() for r in caplog.records)
    assert _chat(client, grade="S").status_code == 200


def test_invalid_ceiling_routes_on_with_ceiling_o(tmp_path):
    up = Upstreams()
    s = _settings(
        home=tmp_path,
        external_max_grade="X",
        internal_chat_model="local-model",
        internal_base_url=INTERNAL,
    )
    client = _client(s, up)
    assert _content(_chat(client, grade="O")) == "from external"
    assert _content(_chat(client, grade="S")) == "from internal"


def test_registry_active_and_models_do_not_change(tmp_path):
    up = Upstreams()
    s = _routing(home=tmp_path)
    reg = router_mod.Registry(s, up.transport)
    assert reg.active.name == "openai" and reg.get("internal").name == "internal"
    plain = router_mod.Registry(_settings(home=tmp_path), up.transport)
    assert list(plain.providers) == ["openai"]
    a = TestClient(web.create_app(s, llm_transport=up.transport)).get("/v1/models").json()
    b = (
        TestClient(web.create_app(_settings(home=tmp_path), llm_transport=up.transport))
        .get("/v1/models")
        .json()
    )
    assert a == b


# --- cache separation ---------------------------------------------------------------------


def test_cache_never_crosses_between_external_and_internal(tmp_path):
    up = Upstreams()
    s = (
        _routing(home=tmp_path, llm_cache=True)
        if False
        else dataclasses.replace(_routing(home=tmp_path), llm_cache=True)
    )
    client = _client(s, up)
    assert _content(_chat(client, grade="S")) == "from external"
    assert _content(_chat(client, grade="C")) == "from internal"
    assert (up.count("external"), up.count("internal")) == (1, 1)
    # both are now cached, each under its own key
    assert _content(_chat(client, grade="S")) == "from external"
    assert _content(_chat(client, grade="C")) == "from internal"
    assert (up.count("external"), up.count("internal")) == (1, 1)


def test_internal_first_then_external_is_not_a_hit(tmp_path):
    up = Upstreams()
    s = dataclasses.replace(_routing(home=tmp_path), llm_cache=True)
    client = _client(s, up)
    assert _content(_chat(client, grade="C")) == "from internal"
    assert _content(_chat(client, grade="O")) == "from external"
    assert up.count("external") == 1


# --- header trust (accounts on) -----------------------------------------------------------


class _Req:
    def __init__(self, headers):
        self.headers = headers


def test_header_is_trusted_without_accounts():
    assert router_mod._trusts_grade_header(_settings(), _Req({}))


def test_header_trust_with_accounts_needs_the_engine_or_local_key(tmp_path):
    s = _routing(home=tmp_path, auth_mode="accounts")
    trust = router_mod._trusts_grade_header
    assert not trust(s, _Req({}))
    assert not trust(s, _Req({"authorization": "Bearer nope"}))
    assert not trust(s, _Req({"cookie": "session=abc"}))  # a signed-in session
    assert trust(s, _Req({"authorization": f"Bearer {engine_api_key(s)}"}))
    assert trust(s, _Req({INTERNAL_HEADER: derived_key(s, "local")}))


def test_untrusted_caller_cannot_lower_its_grade(tmp_path):
    s = _routing(home=tmp_path, auth_mode="accounts")
    seen = router_mod._request_grade(s, _Req({GRADE_HEADER: "O"}))
    assert seen is None  # header ignored, no marker -> unknown -> R
    trusted = router_mod._request_grade(
        s, _Req({GRADE_HEADER: "O", "authorization": f"Bearer {engine_api_key(s)}"})
    )
    assert trusted == "O"


@pytest.mark.parametrize("name", ["openai/gpt-oss-120b", "qwen3:8b", "org/model@v1"])
def test_internal_model_name_reaches_the_endpoint_unchanged(name, tmp_path):
    up = Upstreams()
    s = dataclasses.replace(_routing(home=tmp_path), internal_chat_model=name)
    res = _chat(_client(s, up), grade="C")
    assert res.status_code == 200 and _content(res) == "from internal"
    assert json.loads(up.requests[0].content)["model"] == name


def test_external_model_name_still_loses_only_the_router_prefix(tmp_path):
    up = Upstreams()
    _chat(_client(_routing(home=tmp_path), up), grade="S")
    assert json.loads(up.requests[0].content)["model"] == "ext-model"
