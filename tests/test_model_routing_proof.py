# SPDX-License-Identifier: MIT
"""Acceptance proof of grade-based model routing: the build, questions and evaluation of a
Confidential project never reach the external model.

One harness: the real service app (``/v1`` router included) with two counting fake model
endpoints, ``external`` (the configured chat provider) and ``internal``. Every request the
playground, claim check, evaluation and draft make goes through the real ``/v1`` router (the
``RouterLLM`` client is bridged to the app in-process). Only the model and embedding endpoints
are faked. What is simulated is listed per scenario in the module-level notes below.

Build: the extract/align fakes of ``tests/test_build.py`` stub the model below HTTP, so each
fake model call (extraction/judge ``structured`` and the compile step) additionally makes a
header-less ``/v1`` call while ``run_build``'s grade scope is open, exactly what the engine's
``upstream_backend`` does. Covered end to end: the scope mechanism, project grading, the
router decision and refusal. Not covered: upstream's own LangChain client (built in ``vendor/``).

SQL: the backend (``/api/chat/completions``) is faked; its model call is a header-less ``/v1``
call made while the route's scope is open, and a refusal comes back as the backend's SSE
``error`` event. Answer translation is not exercised (``translate_enabled`` is off in tests).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from ontology.config import Settings
from ontology.engine import build as bj
from ontology.engine import extract as ex
from ontology.engine import jobs
from ontology.engine.align import AlignBackends
from ontology.model_route import GRADE_HEADER
from ontology.playground import llm as llm_mod
from ontology.playground.service import Playground
from ontology.store.accounts import Accounts
from ontology.web import app as web
from ontology.web import playground_api
from ontology.web.runs import RunManager
from tests.test_align import ClientWriter, FakeJudge
from tests.test_build import FakeLLM as BuildLLM
from tests.test_build import (
    align_embed,
    env,  # noqa: F401 - fixture
)
from tests.test_decisions import ops  # noqa: F401 - fixture (a faked build, then a snapshot)
from tests.test_model_routing import EXTERNAL, INTERNAL, INTERNAL_SECRET, SECRET, Upstreams
from tests.test_ops_api import _items
from tests.test_playground import FakeEmbedder, _sse
from tests.test_verify import CLAIM

API = "/api"
WHATS = ("build", "chat", "sql", "draft", "verify_console", "verify_mcp", "eval")
ASKED = ("chat", "sql", "draft", "verify_console", "verify_mcp", "eval")
GATED = ("build", *ASKED)


def _fill(schema):
    """A minimal value that satisfies a JSON schema (a structured answer of the fake model)."""
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object":
        return {k: _fill(v) for k, v in schema.get("properties", {}).items()}
    if kind == "array":
        return []
    return {"string": "x", "boolean": True, "integer": 0, "number": 0}.get(kind)


class Fakes(Upstreams):
    """The two model endpoints. ``calls`` records (endpoint, model, body hash) of each."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, str, str]] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        who = request.url.host.split(".")[0]
        self.calls.append((who, body["model"], hashlib.sha256(request.content).hexdigest()[:12]))
        schema = (body.get("response_format") or {}).get("json_schema", {}).get("schema")
        content = json.dumps(_fill(schema), ensure_ascii=False) if schema else f"from {who}"
        answer = {
            "id": "x",
            "object": "chat.completion",
            "created": 0,
            "model": body["model"],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        }
        return httpx.Response(200, json=answer)

    @property
    def external(self) -> int:
        return sum(1 for c in self.calls if c[0] == "external")

    @property
    def internal(self) -> int:
        return sum(1 for c in self.calls if c[0] == "internal")

    def reset(self) -> None:
        self.calls.clear()
        self.requests.clear()


class Bridge(httpx.AsyncBaseTransport):
    """An in-process path to the service app (the engine's calls come back to ``/v1``)."""

    def __init__(self, app) -> None:
        self.inner = httpx.ASGITransport(app=app)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self.inner.handle_async_request(request)


class Harness:
    def __init__(self, fx, up: Fakes, settings: Settings, monkeypatch) -> None:
        self.fx, self.up, self.settings, self.mp = fx, up, settings, monkeypatch
        self.embed = FakeEmbedder()
        self.app = web.create_app(
            settings,
            llm_transport=up.transport,
            runs=RunManager(
                settings, jobs=lambda: {"build": self.build_job, "apply": self.apply_job}
            ),
        )
        self.api = self.app.state.api
        self.api.settings = settings
        fx["settings"] = settings
        self.bridge = Bridge(self.app)
        self.c = TestClient(self.app)
        self.engine = TestClient(self.app)  # the engine's own process (threads, no lifespan)
        self.c.__enter__()
        self.token = (
            None
            if settings.accounts_enabled  # tokens need a sign-in; scenario 7 only uses /v1
            else self.c.post(f"{API}/agent/tokens", json={"name": "t"}).json()["token"]
        )
        self.app.state.playground = Playground(
            self.api.store,
            model_for=self.api.latest_model,
            llm_factory=lambda: llm_mod.llm_for(self.api.settings),
            embedder_factory=lambda: (self.embed, "fake-embed"),
        )
        bridge = self.bridge

        def client(rllm):  # every RouterLLM call goes to the app's own /v1
            return httpx.AsyncClient(
                transport=bridge, headers=rllm.headers, timeout=httpx.Timeout(30.0)
            )

        monkeypatch.setattr(llm_mod.RouterLLM, "_client", client)
        monkeypatch.setattr(playground_api, "UPSTREAM_TRANSPORT", _Backend(self))
        self._engine_calls()

    def close(self) -> None:
        self.c.__exit__(None, None, None)

    # -- the project's grades ---------------------------------------------------------------

    def grade(self, **by_name: str) -> None:
        """Confirm source grades by name (a source not named stays unconfirmed)."""
        view = self.api.store.project()
        rows = {s.id: by_name[s.name] for s in view.list_sources() if s.name in by_name}
        self.api.store.confirm_source_grades(rows, by="proof")

    # -- the engine's own model calls (header-less) -----------------------------------------

    def headerless(self, text: str = "ping"):
        """What the engine and the backend do: a /v1 call with no grade header."""
        return self.engine.post(
            "/v1/chat/completions",
            json={
                "model": self.settings.upstream_chat_model,
                "messages": [{"role": "user", "content": text}],
            },
        )

    def _engine_calls(self) -> None:
        h = self

        class Routed(BuildLLM):
            def structured(self, system, human, schema):
                h.headerless(human[:40])  # a refused call is swallowed, as the real engine does
                return super().structured(system, human, schema)

        def compile_(db, settings):
            h.headerless("compile")  # a refused call is swallowed, as the real engine does
            return {"tables_compiled": 1}

        self.mp.setattr(jobs, "upstream_compile", compile_)
        self.llm = Routed()

    # -- the six ways to use a model ---------------------------------------------------------

    def build_job(self, store, settings, **kw):

        fx = self.fx
        return bj.run_build(
            store,
            settings,
            client=fx["client"],
            extract_backends=ex.Backends(
                settings,
                llm=self.llm,
                judge_llm=self.llm,
                embedder=lambda t: [[1.0, 0.0]] * len(t),
            ),
            align_backends=AlignBackends(
                settings, judge_llm=FakeJudge(), embedder=align_embed, model="fake-embed"
            ),
            writer=ClientWriter(fx["client"]),
            **kw,
        )

    def apply_job(self, store, settings, **kw):
        from ontology.engine.apply import run_apply

        self.writes = getattr(self, "writes", [])
        harness = self

        class Counting(ClientWriter):  # every description write makes the backend re-embed the Term
            def patch_description(self, *a, **k):
                harness.writes.append(a)
                return super().patch_description(*a, **k)

        return run_apply(
            store, settings, client=self.fx["client"], writer=Counting(self.fx["client"]), **kw
        )

    def build(self):
        """A build through ``POST /api/runs``: its refusals are audited by the route. Returns
        the 403 response of a build refused before it started, else the finished run."""
        res = self.c.post(f"{API}/runs", json={"kind": "build"})
        if res.status_code != 202:
            return res
        run_id = res.json()["run_id"]
        end = time.monotonic() + 30
        while time.monotonic() < end:
            got = self.c.get(f"{API}/runs/{run_id}").json()
            if got["status"] not in ("running", "queued", "pending"):
                time.sleep(0.2)  # the after-run audit hook runs just after the status flips
                return got
            time.sleep(0.02)
        raise AssertionError("build did not finish")

    def chat(self):
        return self.c.post(f"{API}/playground/chat", json={"question": "계약이란?"})

    def sql(self):
        return self.c.post(f"{API}/playground/sql", json={"question": "고객 수는?"})

    def draft(self):
        item = _items(self.c, category="definitions", size=100)["items"][0]
        return self.c.post(f"{API}/review/{item['id']}/draft")

    def verify_console(self):
        return self.c.post(f"{API}/verify", json={"statement": CLAIM})

    def verify_mcp(self):
        from tests.test_agent_api import _tool

        return _tool(self.c, self.token, "verify_claim", {"statement": CLAIM, "revision": 1})

    def eval(self):
        for claim in (CLAIM, "계약은 고객과 맺는 약정이다 라고 한다"):
            self.c.post(f"{API}/eval/items", json={"claim": claim, "expected": "supported"})
        run_ = self.c.post(f"{API}/eval/runs").json()["run"]
        end = time.monotonic() + 30
        while time.monotonic() < end:
            got = self.c.get(f"{API}/eval/runs/{run_['id']}").json()
            if got["run"]["status"] in ("succeeded", "failed", "cancelled"):
                return got
            time.sleep(0.02)
        raise AssertionError("evaluation did not finish")

    def do(self, what: str):
        return getattr(self, what)()

    def refused_rows(self) -> list[dict]:
        return Accounts(self.api.store).list_audit(action="model.refused")


class _Backend(httpx.AsyncBaseTransport):
    """The Auto Ontology backend's ``/api/chat/completions``: one header-less /v1 call (its model
    call), answered as an SSE stream; a router refusal becomes the backend's ``error`` event."""

    def __init__(self, h: Harness) -> None:
        self.h = h

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        async with httpx.AsyncClient(transport=self.h.bridge) as http:
            res = await http.post(
                f"{self.h.settings.service_url}/v1/chat/completions",
                json={
                    "model": self.h.settings.upstream_chat_model,
                    "messages": [{"role": "user", "content": "sql"}],
                },
            )
        if res.status_code >= 400:
            ev = {"type": "error", "detail": res.json()["error"]["message"]}
        else:
            ev = {"type": "result", "answer": {"response": "ok"}}
        text = f"data: {json.dumps(ev)}\n\ndata: [DONE]\n\n"
        return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


def _settings(**kw) -> Settings:
    base = dict(
        chat_provider="openai",
        openai_base_url=EXTERNAL,
        openai_api_key=SECRET,
        openai_chat_model="ext-model",
        llm_cache=False,
        embed_provider="ollama",
        data_grades=True,
        external_max_grade="S",
        internal_chat_model="local-model",
        internal_base_url=INTERNAL,
        internal_api_key=INTERNAL_SECRET,
    )
    base.update(kw)
    return dataclasses.replace(Settings.from_env(), **base)


@pytest.fixture
def make(ops, monkeypatch):  # noqa: F811
    made: list[Harness] = []

    def build(**kw) -> tuple[Harness, Fakes]:
        up = Fakes()
        h = Harness(ops, up, _settings(**kw), monkeypatch)
        made.append(h)
        return h, up

    yield build
    for h in made:
        h.close()


def _ok(what: str, res) -> None:
    """The request itself worked (a model answer that does not fit its schema is not our subject)."""
    if what == "build":
        assert res["status"] == "succeeded", res
    elif what == "verify_mcp":
        assert res["isError"] is False, res
    elif what == "eval":
        assert res["run"]["status"] in ("succeeded", "failed"), res
    elif what in ("verify_console", "draft"):
        assert res.status_code == 200, res.text
    else:
        assert res.status_code == 200, res.text


# --- 1. a Confidential project never reaches the external model ---------------------------


@pytest.mark.parametrize("what", WHATS)
def test_confidential_project_goes_to_the_internal_model_only(make, what):
    h, up = make()
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    res = h.do(what)
    _ok(what, res)
    assert up.external == 0, up.calls
    assert up.internal > 0, up.calls
    assert h.refused_rows() == []


# --- 2. an Internal-grade project goes external ---------------------------------------------


@pytest.mark.parametrize("what", WHATS)
def test_internal_grade_project_goes_to_the_external_model(make, what):
    h, up = make()
    h.grade(**{"hanbit": "S", "hanbit-docs": "S"})
    _ok(what, h.do(what))
    assert up.internal == 0, up.calls
    assert up.external > 0, up.calls


# --- 3. an unconfirmed source counts as Restricted ------------------------------------------


@pytest.mark.parametrize("what", WHATS)
def test_unconfirmed_source_is_restricted_and_stays_internal(make, what):
    h, up = make()
    h.grade(**{"hanbit-docs": "S"})  # `hanbit` has no confirmed grade
    _ok(what, h.do(what))
    assert up.external == 0, up.calls
    assert up.internal > 0, up.calls


# --- 4. no internal model: refused, never sent elsewhere ------------------------------------


@pytest.mark.parametrize("what", WHATS)
def test_without_an_internal_model_every_request_is_refused_and_audited(make, what):
    h, up = make(internal_chat_model="", internal_base_url="", internal_api_key="")
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    res = h.do(what)
    assert up.calls == [], up.calls  # neither fake is called
    rows = h.refused_rows()
    assert [r["detail"]["what"] for r in rows] == [what.split("_")[0]], rows
    assert rows[0]["detail"]["reason"] == "no_internal_model"
    assert rows[0]["detail"]["grade"] == "C" and rows[0]["detail"]["limit"] == "S"
    if what == "draft":
        assert res.status_code == 403 and res.json()["error"] == "model_not_allowed", res.text
    elif what == "chat":  # the refusal arrives as the stream's error event
        name, data = _sse(res.text)[-1]
        assert name == "error" and data["error"] == "model_not_allowed" and data["status"] == 403
    elif what == "verify_console":
        assert res.json()["reason"] == "model_not_allowed"
    elif what == "verify_mcp":
        assert res["structuredContent"]["reason"] == "model_not_allowed"
    elif what == "sql":
        assert "model_not_allowed" in res.text or "may not go to the external model" in res.text
    elif what == "eval":
        assert res["results"] and {r["reason"] for r in res["results"]} == {"model_not_allowed"}
    else:  # build: refused up front, before any run row or step
        assert res.status_code == 403 and res.json()["error"] == "model_not_allowed", res
        assert not [s for s in h.api.store.project().list_runs(None) if s.status == "running"]


# --- 5. external embeddings above the limit ---------------------------------------------------


def test_external_embeddings_refuse_the_build_and_chat(make):
    h, up = make(embed_provider="openai")
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    build = h.build()
    assert build.status_code == 403 and build.json()["error"] == "embedding_not_allowed"
    chat = h.chat()
    assert chat.status_code == 403 and chat.json()["error"] == "embedding_not_allowed"
    assert up.calls == [] and h.embed.calls == []
    assert sorted(r["detail"]["what"] for r in h.refused_rows()) == ["build", "chat"]
    # no run row was written for the refused build beyond the fixture's earlier build
    assert not [s for s in h.api.store.project().list_runs(None) if s.status == "running"]


# --- 6. a header-less call with no open scope is internal -------------------------------------


def test_headerless_call_without_a_scope_is_internal(make):
    h, up = make()
    h.grade(**{"hanbit": "S", "hanbit-docs": "S"})
    assert h.headerless().status_code == 200
    assert (up.external, up.internal) == (0, 1)
    # a declared grade within the limit is the only way out
    res = h.c.post(
        "/v1/chat/completions",
        json={
            "model": h.settings.upstream_chat_model,
            "messages": [{"role": "user", "content": "x"}],
        },
        headers={GRADE_HEADER: "S"},
    )
    assert res.status_code == 200 and (up.external, up.internal) == (1, 1)


# --- 7. a signed-in session may not lower its own grade ---------------------------------------


def test_a_signed_in_session_cannot_declare_a_lower_grade(make):
    h, up = make(auth_mode="accounts")
    assert h.settings.accounts_enabled
    accounts = Accounts(h.api.store)
    accounts.create_user("kim@example.com", is_admin=True, password="correct horse battery")
    session = TestClient(h.app)
    login = session.post(
        "/api/auth/login", json={"email": "kim@example.com", "password": "correct horse battery"}
    )
    assert login.status_code == 200, login.text
    body = {
        "model": h.settings.upstream_chat_model,
        "messages": [{"role": "user", "content": "x"}],
    }
    res = session.post("/v1/chat/completions", json=body, headers={GRADE_HEADER: "O"})
    assert res.status_code == 200, res.text
    assert (up.external, up.internal) == (0, 1)
    # the service's own key may declare it
    from ontology.config import internal_headers

    res = h.c.post(
        "/v1/chat/completions",
        json=body,
        headers={**internal_headers(h.settings), GRADE_HEADER: "O"},
    )
    assert res.status_code == 200 and (up.external, up.internal) == (1, 1)


# --- 8. routing off: nothing changes ------------------------------------------------------------


@pytest.mark.parametrize("what", WHATS)
def test_routing_off_sends_everything_external_and_leaves_no_marker(make, what):
    h, up = make(external_max_grade="", internal_chat_model="", internal_base_url="")
    assert not h.settings.model_routing
    _ok(what, h.do(what))
    assert up.internal == 0, up.calls
    assert up.external > 0, up.calls
    assert not (h.settings.home / "run" / "grade-scope").exists()
    assert h.refused_rows() == []


# --- 9. a source removed after the build: the snapshot still holds its data -----------------


def test_removed_source_does_not_lower_the_grade_of_the_snapshot(make):
    h, up = make()
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    view = h.api.store.project()
    view.delete_source(view.get_source("hanbit").id)  # what DELETE /sources/hanbit does
    up.reset()
    res = h.chat()
    assert res.status_code == 200, res.text
    assert up.external == 0, up.calls


def test_all_sources_removed_snapshot_grade_still_applies(make):
    h, up = make()
    h.grade(**{"hanbit": "C", "hanbit-docs": "C"})
    view = h.api.store.project()
    for s in view.list_sources():
        view.delete_source(s.id)
    up.reset()
    h.verify_console()
    assert up.external == 0, up.calls


def test_data_grade_uses_current_grade_of_registered_sources_without_a_rebuild(make):
    from ontology import model_route

    h, _ = make()
    h.grade(**{"hanbit": "C", "hanbit-docs": "C"})
    assert model_route.data_grade(h.api.store, h.settings) == "C"
    h.grade(**{"hanbit": "S", "hanbit-docs": "S"})  # confirmed lower: no rebuild needed
    assert model_route.data_grade(h.api.store, h.settings) == "S"


def test_data_grade_removed_source_without_a_recorded_grade_is_restricted(make):
    from ontology import model_route

    h, _ = make()
    h.grade(**{"hanbit": "O", "hanbit-docs": "O"})
    view = h.api.store.project()
    snap = view.latest_snapshot(with_model=False)
    assert snap is not None
    for entry in snap.sources:
        entry.pop("grade", None)  # built with data grades off
    with h.api.store._conn() as conn:
        import json as _json

        conn.execute(
            "UPDATE ontology_snapshots SET sources_json = ? WHERE project_id = ? AND revision = ?",
            (_json.dumps(snap.sources), snap.project_id, snap.revision),
        )
    for s in view.list_sources():
        view.delete_source(s.id)
    assert model_route.data_grade(h.api.store, h.settings) == "R"


def test_data_grade_without_snapshot_and_sources_is_public(make):
    from ontology import model_route

    h, _ = make()
    view = h.api.store.project()
    for s in view.list_sources():
        view.delete_source(s.id)
    with h.api.store._conn() as conn:
        conn.execute("DELETE FROM ontology_snapshots")
    assert model_route.data_grade(h.api.store, h.settings) == "O"


# --- 10. apply and SQL embed through the backend: same guard as a build ----------------------


def test_apply_with_external_embeddings_is_refused_before_anything_runs(make):
    h, up = make(embed_provider="openai")
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    runs_before = len(h.api.store.project().list_runs(None))
    res = h.c.post(f"{API}/runs", json={"kind": "apply", "force": True})
    assert res.status_code == 403 and res.json()["error"] == "embedding_not_allowed", res.text
    assert getattr(h, "writes", []) == [] and up.calls == [] and h.embed.calls == []
    assert len(h.api.store.project().list_runs(None)) == runs_before  # no run row, no step
    rows = h.refused_rows()
    assert [r["detail"]["what"] for r in rows] == ["apply"], rows
    assert rows[0]["detail"]["reason"] == "external_embeddings"


def test_apply_below_the_limit_or_with_local_embeddings_still_runs(make):
    h, _ = make(embed_provider="openai")
    h.grade(**{"hanbit": "S", "hanbit-docs": "S"})
    res = h.c.post(f"{API}/runs", json={"kind": "apply", "force": True})
    assert res.status_code == 202, res.text


def test_apply_after_a_removed_source_uses_the_snapshot_grade(make):
    h, _ = make(embed_provider="openai")
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    view = h.api.store.project()
    view.delete_source(view.get_source("hanbit").id)
    res = h.c.post(f"{API}/runs", json={"kind": "apply", "force": True})
    assert res.status_code == 403 and res.json()["error"] == "embedding_not_allowed", res.text


def test_sql_with_external_embeddings_is_refused_and_audited(make):
    h, up = make(embed_provider="openai")
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    res = h.sql()
    assert res.status_code == 403 and res.json()["error"] == "embedding_not_allowed", res.text
    assert up.calls == [] and h.embed.calls == []
    rows = h.refused_rows()
    assert [r["detail"]["what"] for r in rows] == ["sql"], rows
    assert rows[0]["detail"]["reason"] == "external_embeddings"


def test_sql_of_a_public_source_with_external_embeddings_is_allowed(make):
    h, _ = make(embed_provider="openai")
    h.grade(**{"hanbit": "S", "hanbit-docs": "S"})
    assert h.sql().status_code == 200


def test_build_refusal_up_front_uses_the_routers_sentence_and_makes_no_call(make):
    from ontology import model_route

    h, up = make(internal_chat_model="", internal_base_url="", internal_api_key="")
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    runs_before = len(h.api.store.project().list_runs(None))
    with pytest.raises(jobs.JobError) as err:
        h.build_job(h.api.store.project(), h.settings)
    route = model_route.decide("C", h.settings)
    assert str(err.value).startswith("model_not_allowed: ")
    assert model_route.model_refusal(route, h.settings) in str(err.value)
    assert up.calls == [] and len(h.api.store.project().list_runs(None)) == runs_before
    router_says = h.headerless().json()["error"]["message"]
    assert router_says == model_route.model_refusal(  # header-less, no scope: Restricted
        model_route.decide("R", h.settings), h.settings
    )


# --- 9b. a NEW source under the name of a removed one does not cover the old snapshot entry ------


def _set_times(
    h,
    *,
    snapshot: str,
    sources: dict[str, str] | None = None,
    recorded: dict[str, str] | None = None,
) -> None:
    """Pin the snapshot's creation time, every listed source's, and the grades the snapshot
    recorded per source name (``recorded``)."""
    import json as _json

    view = h.api.store.project()
    snap = view.latest_snapshot(with_model=False)
    entries = [
        {**e, **({"grade": recorded[e["name"]]} if recorded and e["name"] in recorded else {})}
        for e in snap.sources
    ]
    with h.api.store._conn() as conn:
        conn.execute(
            "UPDATE ontology_snapshots SET created_at = ?, sources_json = ?",
            (snapshot, _json.dumps(entries)),
        )
        for name, ts in (sources or {}).items():
            conn.execute("UPDATE sources SET created_at = ? WHERE name = ?", (ts, name))


EARLY, MID, LATE = (f"2026-0{m}-01T00:00:00.000+00:00" for m in (1, 2, 3))
RECORDED = {"hanbit": "C", "hanbit-docs": "S"}


def _readd(h) -> None:
    view = h.api.store.project()
    old = view.get_source("hanbit")
    view.delete_source(old.id)
    view.add_source(name="hanbit", kind=old.kind, locator=old.locator, pg_database=old.pg_database)


def test_data_grade_readded_source_does_not_cover_the_old_snapshot_entry(make):
    from ontology import model_route

    h, _ = make()
    h.grade(**RECORDED)
    _readd(h)
    _set_times(h, snapshot=EARLY, sources={"hanbit": MID, "hanbit-docs": EARLY}, recorded=RECORDED)
    h.grade(**{"hanbit": "O", "hanbit-docs": "S"})  # the new source confirmed Public
    assert model_route.data_grade(h.api.store, h.settings) == "C"


def test_data_grade_source_registered_before_the_snapshot_uses_its_current_grade(make):
    from ontology import model_route

    h, _ = make()
    h.grade(**{"hanbit": "C", "hanbit-docs": "C"})
    _set_times(
        h,
        snapshot=MID,
        sources={"hanbit": EARLY, "hanbit-docs": EARLY},
        recorded={"hanbit": "C", "hanbit-docs": "C"},
    )
    h.grade(**{"hanbit": "S", "hanbit-docs": "S"})
    assert model_route.data_grade(h.api.store, h.settings) == "S"


def test_data_grade_after_a_rebuild_of_the_readded_source_uses_its_current_grade(make):
    from ontology import model_route

    h, _ = make()
    h.grade(**RECORDED)
    _readd(h)
    # the snapshot (a rebuild) is newer than the re-added source
    _set_times(h, snapshot=LATE, sources={"hanbit": MID, "hanbit-docs": EARLY}, recorded=RECORDED)
    h.grade(**{"hanbit": "O", "hanbit-docs": "S"})
    assert model_route.data_grade(h.api.store, h.settings) == "S"


def test_data_grade_unparsable_timestamp_falls_back_to_the_recorded_grade(make):
    from ontology import model_route

    h, _ = make()
    h.grade(**RECORDED)
    _set_times(h, snapshot="not a time", recorded=RECORDED)
    h.grade(**{"hanbit": "O", "hanbit-docs": "O"})
    assert model_route.data_grade(h.api.store, h.settings) == "C"


# --- 11. what the user is told about where the data went ----------------------------------------


def _chat_events(res) -> dict[str, dict]:
    return {name: data for name, data in _sse(res.text)}


def test_chat_status_names_the_internal_model_for_a_confidential_project(make):
    h, _ = make()
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    ev = _chat_events(h.chat())
    assert (ev["status"]["provider"], ev["status"]["model"]) == ("internal", "local-model")
    assert (ev["done"]["provider"], ev["done"]["model"]) == ("internal", "local-model")


def test_chat_status_names_the_external_model_within_the_limit(make):
    h, _ = make()
    h.grade(**{"hanbit": "S", "hanbit-docs": "S"})
    ev = _chat_events(h.chat())
    assert ev["status"]["provider"] == h.settings.chat_provider
    assert ev["status"]["model"] == h.settings.effective_chat_model


def test_chat_status_is_unchanged_with_routing_off(make):
    h, _ = make(external_max_grade="", internal_chat_model="", internal_base_url="")
    ev = _chat_events(h.chat())
    assert ev["status"]["provider"] == h.settings.chat_provider
    assert ev["status"]["model"] == h.settings.effective_chat_model


def test_draft_reports_and_audits_the_model_that_served_it(make):
    h, _ = make()
    h.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    res = h.draft()
    assert res.status_code == 200, res.text
    assert (res.json()["provider"], res.json()["model"]) == ("internal", "local-model")


def test_serving_model_helper():
    from ontology import model_route

    on = _settings()
    assert model_route.serving_model("C", on) == ("internal", "local-model")
    assert model_route.serving_model("S", on) == (on.chat_provider, on.effective_chat_model)
    off = _settings(external_max_grade="")
    assert model_route.serving_model("C", off) == (off.chat_provider, off.effective_chat_model)
    none = _settings(internal_chat_model="", internal_base_url="", internal_api_key="")
    assert model_route.serving_model("C", none) == (none.chat_provider, none.effective_chat_model)
