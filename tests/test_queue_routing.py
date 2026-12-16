# SPDX-License-Identifier: MIT
"""Grade routing when a WORKER runs the build (queue mode): the worker's process opens the
grade scope for the build, and the router of the worker node's own service reads it, so a
Confidential project never reaches the external model. Same fakes as
``tests/test_model_routing_proof.py`` (two counting model endpoints; the engine's header-less
``/v1`` calls go to the service app in-process), on a Postgres store."""

from __future__ import annotations

import dataclasses
import time

import pytest
from conftest import PG_PORT, PG_UP
from fastapi.testclient import TestClient
from shared_nodes import drop, new_schema, shared_env

from ontology.config import Settings
from ontology.engine import build as bj
from ontology.engine import extract as ex
from ontology.engine import jobs
from ontology.engine import worker as worker_mod
from ontology.engine.align import AlignBackends
from ontology.store import db as store_db
from ontology.store.accounts import Accounts
from ontology.store.db import Store
from ontology.structured import pipeline
from ontology.web import app as web
from ontology.web.runs import RunManager
from tests.test_align import ClientWriter, FakeJudge
from tests.test_build import FakeLLM as BuildLLM
from tests.test_build import align_embed
from tests.test_build import env as build_env  # noqa: F401 - fixture (patches the engine's IO)
from tests.test_model_routing import EXTERNAL, INTERNAL, INTERNAL_SECRET, SECRET
from tests.test_model_routing_proof import Fakes

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")


class Cluster:
    def __init__(self, fx, monkeypatch, tmp_path, **settings_kw) -> None:
        self.env, self.mp = fx, monkeypatch
        self.schema = new_schema()
        shared_env(monkeypatch, tmp_path, self.schema, "worker-node", run_mode="queue")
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
        base.update(settings_kw)
        self.settings = dataclasses.replace(Settings.from_env(), **base)
        monkeypatch.setattr(store_db, "PROCESS_OWNER", "worker-node:9:" + "9" * 32)
        self.store = Store.for_settings(self.settings)
        pipeline.add_source(self.store, str(fx["data"]), name="hanbit")
        ex.ensure_documents_source(self.store, "hanbit-docs", fx["docs"])
        self.up = Fakes()
        runs = RunManager(self.settings, jobs=dict)
        self.app = web.create_app(self.settings, llm_transport=self.up.transport, runs=runs)
        self.api = self.app.state.api
        self.client = TestClient(self.app)  # the worker node's local service (and the API)
        self.client.__enter__()
        self.engine = TestClient(self.app)  # the engine's own calls (threads, no lifespan)
        h = self

        class Routed(BuildLLM):
            def structured(self, system, human, schema):
                h.engine.post("/v1/chat/completions", json=h._body(human[:40]))
                return super().structured(system, human, schema)

        def compile_(db, settings):
            h.engine.post("/v1/chat/completions", json=h._body("compile"))
            return {"tables_compiled": 1}

        monkeypatch.setattr(jobs, "upstream_compile", compile_)
        self.llm = Routed()

    def _body(self, text: str) -> dict:
        return {
            "model": self.settings.upstream_chat_model,
            "messages": [{"role": "user", "content": text}],
        }

    def grade(self, **by_name: str) -> None:
        rows = {
            s.id: by_name[s.name] for s in self.store.project().list_sources() if s.name in by_name
        }
        self.store.confirm_source_grades(rows, by="proof")

    def build_job(self, store, settings, **kw):
        return bj.run_build(
            store,
            settings,
            client=self.env["client"],
            extract_backends=ex.Backends(
                settings,
                llm=self.llm,
                judge_llm=self.llm,
                embedder=lambda t: [[1.0, 0.0]] * len(t),
            ),
            align_backends=AlignBackends(
                settings, judge_llm=FakeJudge(), embedder=align_embed, model="fake-embed"
            ),
            writer=ClientWriter(self.env["client"]),
            **kw,
        )

    def build_by_the_worker(self) -> dict:
        queued = self.client.post("/api/runs", json={"kind": "build"})
        assert queued.status_code == 202 and queued.json()["status"] == "queued", queued.text
        run_id = queued.json()["run_id"]
        assert self.up.calls == []  # queueing calls no model
        done = worker_mod.work(
            self.settings,
            once=True,
            jobs=lambda: {"build": self.build_job},
            api=self.api,
        )
        assert done == 1
        time.sleep(0.2)
        return self.client.get(f"/api/runs/{run_id}").json()

    def close(self) -> None:
        self.client.__exit__(None, None, None)
        drop(self.schema)


@pytest.fixture
def make(build_env, monkeypatch, tmp_path):  # noqa: F811
    made: list[Cluster] = []

    def go(**kw) -> Cluster:
        c = Cluster(build_env, monkeypatch, tmp_path, **kw)
        made.append(c)
        return c

    yield go
    for c in made:
        c.close()


def test_a_confidential_build_run_by_the_worker_sends_nothing_to_the_external_model(make):
    c = make()
    c.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    run = c.build_by_the_worker()
    assert run["status"] == "succeeded", run
    assert c.up.external == 0, c.up.calls
    assert c.up.internal > 0, c.up.calls
    assert Accounts(c.store).list_audit(action="model.refused") == []


def test_an_internal_grade_build_run_by_the_worker_goes_external(make):
    c = make()
    c.grade(**{"hanbit": "S", "hanbit-docs": "S"})
    assert c.build_by_the_worker()["status"] == "succeeded"
    assert c.up.internal == 0 and c.up.external > 0, c.up.calls


def test_a_refused_build_of_the_worker_fails_the_run_and_is_audited_by_the_worker(make):
    c = make(internal_chat_model="", internal_base_url="", internal_api_key="")
    c.grade(**{"hanbit": "C", "hanbit-docs": "S"})
    run = c.build_by_the_worker()
    assert run["status"] == "failed" and run["error"].startswith("model_not_allowed"), run
    assert c.up.calls == []  # neither fake was called
    rows = Accounts(c.store).list_audit(action="model.refused")
    assert [r["detail"]["what"] for r in rows] == ["build"], rows
    assert rows[0]["detail"]["grade"] == "C"
