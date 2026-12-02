# SPDX-License-Identifier: MIT
"""``POST /api/samples/try``: sample + evaluation set + a replayed build in one call, and
``POST /api/eval/sample`` per sample set."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ontology.config import Settings
from ontology.store.db import Store
from ontology.web import app as web
from ontology.web.providers import replay
from ontology.web.providers.base import ProviderStatus
from ontology.web.providers.router import Registry
from ontology.web.runs import RunManager
from tests.test_web_api import API, FakeJobs


class ReadyProvider:
    name = "ollama"

    def __init__(self, ok=True):
        self.ok = ok

    def status(self):
        return ProviderStatus(
            "ollama",
            self.ok,
            self.ok,
            "" if self.ok else "not logged in",
            "run `claude auth login`",
        )


class ReplayAwareJobs(FakeJobs):
    """The build job records whether a replay scope was active while it ran."""

    def __init__(self):
        super().__init__()
        self.scopes = []

    def build(self, store, settings, **kw):
        scope = replay.active_scope(settings.home)
        self.scopes.append(scope.set_name if scope else None)
        return super().build(store, settings, **kw)

    def table(self):
        return {"build": self.build, "export": self.export}


def _make(isolated_env, monkeypatch, ready=True):
    root = Path(isolated_env) / "samples"
    (root / "quickstart" / "structured").mkdir(parents=True)
    (root / "quickstart" / "structured" / "customers.csv").write_text("id\n1\n2\n")
    (root / "quickstart" / "documents").mkdir()
    (root / "quickstart" / "documents" / "규정.md").write_text("# 규정\n본문\n", encoding="utf-8")
    monkeypatch.setenv("ONTOLOGY_SAMPLES_DIR", str(root))
    settings = Settings.from_env()
    jobs = ReplayAwareJobs()
    manager = RunManager(settings, jobs=jobs.table)
    registry = Registry(settings, providers={"ollama": ReadyProvider(ready)})
    app = web.create_app(settings, runs=manager, providers=registry)
    return TestClient(app), settings, manager, jobs


@pytest.fixture
def client(isolated_env, monkeypatch):
    return _make(isolated_env, monkeypatch)


def _wait(manager, run_id):
    thread = manager._threads.get(run_id)
    if thread is not None:
        thread.join(10)


def test_try_loads_the_set_and_the_eval_set_and_builds_with_replay(client):
    c, settings, manager, jobs = client
    resp = c.post(f"{API}/samples/try", json={"set": "quickstart"})
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["set"] == "quickstart" and body["run_id"]
    assert [s["name"] for s in body["sources"]] == ["quick", "quick-docs"]
    assert body["eval"] == {"added": 20, "skipped": 0}
    _wait(manager, body["run_id"])
    assert jobs.scopes == ["quickstart"]  # the replay scope was open during the build
    assert replay.active_scope(settings.home) is None  # and is closed after it
    items = c.get(f"{API}/eval/items").json()
    assert items["count"] == 20
    kinds = [i["expected"] for i in items["items"]]
    assert (kinds.count("supported"), kinds.count("contradicted"), kinds.count("not_found")) == (
        8,
        6,
        6,
    )
    run = c.get(f"{API}/runs/{body['run_id']}").json()
    assert run["kind"] == "build"


def test_try_needs_an_empty_project(client):
    c, settings, manager, jobs = client
    first = c.post(f"{API}/samples/try", json={"set": "quickstart"})
    _wait(manager, first.json()["run_id"])
    again = c.post(f"{API}/samples/try", json={"set": "quickstart"})
    assert again.status_code == 409 and again.json()["error"] == "project_not_empty"


def test_try_refuses_while_another_run_is_active(client):
    c, settings, manager, _ = client
    manager.claim("*workspace*", "build")
    try:
        resp = c.post(f"{API}/samples/try", json={"set": "quickstart"})
    finally:
        manager.release("*workspace*")
    assert resp.status_code == 409 and resp.json()["error"] == "run_active"
    assert Store.for_home(settings.home).list_sources() == []


def test_try_checks_the_provider_before_changing_anything(isolated_env, monkeypatch):
    c, settings, *_ = _make(isolated_env, monkeypatch, ready=False)
    resp = c.post(f"{API}/samples/try", json={"set": "quickstart"})
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["error"] == "provider_not_ready" and "claude auth login" in body["remedy"]
    assert Store.for_home(settings.home).list_sources() == []
    assert c.get(f"{API}/eval/items").json()["count"] == 0


@pytest.mark.parametrize("body", [{"set": "secret"}, {"set": 3}, {}])
def test_try_unknown_set_is_400(client, body):
    c, *_ = client
    resp = c.post(f"{API}/samples/try", json=body)
    assert resp.status_code == 400 and resp.json()["error"] == "unknown_sample_set"


def test_try_needs_a_json_object(client):
    c, *_ = client
    resp = c.post(f"{API}/samples/try", content="[1]", headers={"content-type": "application/json"})
    assert resp.status_code == 400 and resp.json()["error"] == "invalid_body"


# --- eval/sample per set ------------------------------------------------------------------


def test_eval_sample_takes_a_set_and_infers_it_from_registered_samples(client):
    c, *_ = client
    assert c.post(f"{API}/eval/sample").json()["added"] == 40  # nothing registered: hanbit
    only = c.post(f"{API}/eval/sample", json={"set": "quickstart"}).json()
    assert only["added"] + only["skipped"] == 20  # a few claims repeat hanbit's
    assert only["count"] == 40 + only["added"]
    bad = c.post(f"{API}/eval/sample", json={"set": "nope"})
    assert bad.status_code == 400 and bad.json()["error"] == "unknown_sample_set"


def test_eval_sample_infers_quickstart_when_it_is_registered(client):
    c, *_ = client
    assert c.post(f"{API}/samples/load", json={"set": "quickstart"}).status_code == 200
    assert c.post(f"{API}/eval/sample").json()["added"] == 20


def test_shipped_eval_sets_are_valid_and_balanced():
    from ontology.ontology import evaluation as core

    claims = core.load_claims(core.sample_path("quickstart"))
    assert len(claims) == 20 and len({c["claim"] for c in claims}) == 20
    assert all(c["note"] for c in claims)
    with pytest.raises(ValueError):
        core.sample_path("nope")


# --- a build start that fails after the sources were registered ----------------------------


def test_try_can_be_retried_after_the_build_could_not_start(client, monkeypatch):
    from ontology.web.runs import RunStartError

    c, settings, manager, jobs = client
    real = manager.start
    calls = []

    def gate_taken(*a, **kw):
        calls.append(1)
        if len(calls) == 1:  # another project took the global build gate in between
            raise RunStartError("the engine already has an active build", status=409)
        return real(*a, **kw)

    monkeypatch.setattr(manager, "start", gate_taken)
    first = c.post(f"{API}/samples/try", json={"set": "quickstart"})
    assert first.status_code == 409 and first.json()["error"] == "run_active"
    assert len(Store.for_home(settings.home).list_sources()) == 2  # registered, not built
    retry = c.post(f"{API}/samples/try", json={"set": "quickstart"})
    assert retry.status_code == 202, retry.text
    assert retry.json()["eval"] == {"added": 0, "skipped": 20}  # imported the first time
    _wait(manager, retry.json()["run_id"])
    audits = [e for e in c.get(f"{API}/audit").json()["entries"] if e["action"] == "samples.try"]
    outcomes = sorted(e["detail"]["outcome"] for e in audits)
    assert outcomes == ["failed", "started"]


def test_try_retry_is_refused_once_something_else_is_there(client):
    c, settings, manager, _ = client
    first = c.post(f"{API}/samples/try", json={"set": "quickstart"})
    _wait(manager, first.json()["run_id"])  # built: a revision exists
    again = c.post(f"{API}/samples/try", json={"set": "quickstart"})
    assert again.status_code == 409 and again.json()["error"] == "project_not_empty"
