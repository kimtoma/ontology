# SPDX-License-Identifier: MIT
"""Publish approval, routes and CLI: the state route, publish/restore with their refusals,
the project switch, the full two-owner scenario, automatic evaluation of a candidate, and
``onto ontology publish|restore`` / ``onto project approval``."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from ontology.cli import app as cli_app
from ontology.config import Settings
from ontology.ontology import model as merged
from ontology.store import accounts as acc
from ontology.store.accounts import Accounts
from ontology.store.db import BASE_FROM_PROJECT, Store
from ontology.store.evaluation import EvalStore
from ontology.web import app as web
from ontology.web import eval_api
from ontology.web.eval_api import wait_runs
from ontology.web.runs import RunManager
from tests.test_agent_api import REST, _auth
from tests.test_verify import FakeLLM, _ids, _say
from tests.test_web_api import _snapshot

API = "/api"
BETA = f"{API}/projects/beta"
runner = CliRunner()


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(acc, "PBKDF2_ROUNDS", 1000)
    monkeypatch.setattr(acc, "_DUMMY_HASH", None)


def _model(settings):
    return merged.build(settings.workspace, structured=[_snapshot()])


def _save(view, settings, *, name=None, user_id=None) -> int:
    run = view.create_run(kind="apply", source_id=None)
    view.update_run(run.id, status="succeeded")
    return view.save_snapshot(
        run.id,
        _model(settings),
        created_by=name,
        created_by_user_id=user_id,
        base_revision=BASE_FROM_PROJECT,
    )


class World:
    """Accounts on, project beta with owners A, (B later) and reviewer C, revision 1."""

    def __init__(self, monkeypatch):
        monkeypatch.setenv("ONTOLOGY_AUTH", "accounts")
        self.settings = Settings.from_env()

        def apply(store, settings, **kw):
            run = store.create_run(kind="apply", source_id=None)
            store.update_run(run.id, status="succeeded")
            store.save_snapshot(
                run.id,
                _model(settings),
                created_by=kw.get("created_by"),
                created_by_user_id=kw.get("created_by_user_id"),
                base_revision=BASE_FROM_PROJECT,
            )

        self.manager = RunManager(
            self.settings, jobs=lambda: {"apply": apply, "build": apply, "export": apply}
        )
        self.app = web.create_app(self.settings, runs=self.manager)
        self.api = self.app.state.api
        self.store = Store.for_home(self.settings.home)
        self.accounts = Accounts(self.store)
        self.view = self.store.create_project("beta")
        self.users = {
            n: self.accounts.create_user(f"{n}@example.com") for n in ("a", "b", "c", "d")
        }
        self.accounts.add_member(self.view.id, self.users["a"].id, "owner")
        self.accounts.add_member(self.view.id, self.users["c"].id, "reviewer")
        _save(self.view, self.settings)  # r1
        self.api.verify_llm_factory = lambda: FakeLLM(
            lambda msgs: _say("supported", _ids(msgs)[0], explanation="ok")
        )

    def client(self, name: str) -> TestClient:
        c = TestClient(self.app)
        raw, _ = self.accounts.create_session(self.users[name].id)
        c.cookies.set("onto_session", raw)
        return c

    def own(self, name: str) -> None:
        self.accounts.add_member(self.view.id, self.users[name].id, "owner")

    def apply(self, name: str) -> int:
        resp = self.client(name).post(f"{BETA}/runs", json={"kind": "apply"})
        assert resp.status_code == 202, resp.text
        self.manager.join(resp.json()["run_id"], 10)
        return self.view.latest_revision()

    def state(self, name: str) -> dict:
        resp = self.client(name).get(f"{BETA}/ontology/publish")
        assert resp.status_code == 200, resp.text
        return resp.json()

    def publish(self, name: str, published, candidate):
        return self.client(name).post(
            f"{BETA}/ontology/publish",
            json={"expected_published": published, "expected_candidate": candidate},
        )


@pytest.fixture
def world(isolated_env, monkeypatch):
    return World(monkeypatch)


def _error(resp, status, code):
    assert resp.status_code == status, resp.text
    assert resp.json()["error"] == code, resp.text
    assert resp.json()["detail"]


def _agent_revision(w: World, token: str) -> int:
    c = TestClient(w.app)
    resp = c.get(f"{REST}/ontology", headers=_auth(token))
    assert resp.status_code == 200, resp.text
    return resp.json()["revision"]


# --- the whole scenario ---------------------------------------------------------------


def test_two_owner_scenario(world):
    w = world
    a, c = w.client("a"), w.client("c")
    # one owner: refused; a reviewer may not switch it
    _error(a.patch(BETA, json={"publish_approval": True}), 409, "needs_two_owners")
    w.own("b")
    assert c.patch(BETA, json={"publish_approval": True}).status_code == 403
    resp = a.patch(BETA, json={"publish_approval": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["publish_approval"] is True and resp.json()["published_revision"] == 1
    token = a.post(f"{BETA}/agent/tokens", json={"name": "t"}).json()["token"]
    assert _agent_revision(w, token) == 1
    # A applies: r2 is a candidate made by A
    assert w.apply("a") == 2
    st = w.state("b")
    assert st["candidate"]["revision"] == 2 and st["candidate"]["created_by"] == "a@example.com"
    assert st["creators"] == [{"revision": 2, "name": "a@example.com"}]
    assert st["can_publish"] is True and st["publish_refusal"] is None
    assert w.state("a")["can_publish"] is False
    assert w.state("a")["publish_refusal"] == "own_candidate"
    assert w.state("c")["publish_refusal"] == "forbidden"
    # A may not publish it, C has no permission, a stale view is a conflict
    _error(w.publish("a", 1, 2), 403, "own_candidate")
    _error(w.publish("c", 1, 2), 403, "forbidden")
    _error(w.publish("b", None, 2), 409, "conflict")
    _error(w.publish("b", 1, 99), 409, "conflict")
    assert _agent_revision(w, token) == 1
    resp = w.publish("b", 1, 2)
    assert resp.status_code == 200 and resp.json() == {"published_revision": 2}
    assert _agent_revision(w, token) == 2
    _error(w.publish("b", 2, 2), 409, "no_candidate")
    # B applies r3 and A publishes it; A applies r4 (a candidate, base r3)
    assert w.apply("b") == 3
    assert w.publish("a", 2, 3).status_code == 200
    assert w.apply("a") == 4
    # A restores r1: r4 was made before the restore
    resp = a.post(f"{BETA}/ontology/restore", json={"revision": 1})
    assert resp.status_code == 200 and resp.json() == {"published_revision": 1}
    assert _agent_revision(w, token) == 1
    _error(a.post(f"{BETA}/ontology/restore", json={"revision": 1}), 409, "already_published")
    _error(a.post(f"{BETA}/ontology/restore", json={"revision": 4}), 409, "not_restorable")
    assert [r["revision"] for r in w.state("a")["restorable"]] == [3, 2]
    # only never-published revisions count: B made the published r3, not r4
    assert w.state("b")["creators"] == [{"revision": 4, "name": "a@example.com"}]
    _error(w.publish("a", 1, 4), 403, "own_candidate")
    _error(w.publish("b", 1, 4), 409, "base_changed")
    # a NEW candidate after the restore, made by A: B publishes it although B made r3
    assert w.apply("a") == 5
    assert w.state("b")["can_publish"] is True
    resp = w.publish("b", 1, 5)
    assert resp.status_code == 200 and resp.json() == {"published_revision": 5}
    assert _agent_revision(w, token) == 5
    # the audit log, oldest first
    rows = [
        (e["action"], e["actor"], e["detail"])
        for e in reversed(w.accounts.list_audit(project_id=w.view.id))
        if e["action"] in ("project.publish_approval", "revision.publish", "revision.restore")
    ]
    assert [(r[0], r[1]) for r in rows] == [
        ("project.publish_approval", "a@example.com"),
        ("revision.publish", "b@example.com"),
        ("revision.publish", "a@example.com"),
        ("revision.restore", "a@example.com"),
        ("revision.publish", "b@example.com"),
    ]
    assert rows[0][2]["published_revision"] == 1
    assert rows[1][2] == {"from": 1, "to": 2, "creator": "a@example.com"}
    assert rows[3][2] == {"from": 3, "to": 1}
    assert rows[4][2] == {"from": 1, "to": 5, "creator": "a@example.com"}


def test_switch_off_and_validation(world):
    w = world
    w.own("b")
    a = w.client("a")
    assert a.patch(BETA, json={"publish_approval": True}).status_code == 200
    assert a.patch(BETA, json={"publish_approval": True}).status_code == 200  # a no-op
    body = a.patch(BETA, json={"publish_approval": False}).json()
    assert "publish_approval" not in body and "published_revision" not in body
    _error(w.publish("b", None, 1), 409, "approval_off")
    _error(a.post(f"{BETA}/ontology/restore", json={"revision": 1}), 409, "approval_off")
    _error(w.publish("b", "x", 1), 400, "invalid_request")
    _error(a.post(f"{BETA}/ontology/restore", json={"revision": "1"}), 400, "invalid_request")
    _error(a.patch(BETA, json={"publish_approval": "yes"}), 400, "invalid_request")
    state = w.state("a")
    assert state["approval"] is False and state["can_enable"] is True
    assert state["candidate"] is None and state["restorable"] == []


def test_state_route_shape_and_warning(world):
    w = world
    w.own("b")
    assert w.client("a").patch(BETA, json={"publish_approval": True}).status_code == 200
    w.accounts.remove_member(w.view.id, w.users["b"].id)
    st = w.state("a")
    assert set(st) == {
        "approval",
        "published_revision",
        "latest_revision",
        "candidate",
        "creators",
        "can_publish",
        "publish_refusal",
        "can_enable",
        "enable_refusal",
        "can_disable",
        "disable_refusal",
        "restorable",
        "evaluation",
        "warnings",
    }
    assert st["approval"] is True and st["published_revision"] == 1
    assert st["enable_refusal"] == "already_on"
    assert [x["code"] for x in st["warnings"]] == ["needs_two_owners"]
    assert st["evaluation"] == {"no_items": True, "candidate": None, "published": None}


def test_off_mode_unchanged_and_switch_needs_accounts(isolated_env):
    with TestClient(web.create_app(Settings.from_env())) as c:
        resp = c.patch(f"{API}/projects/default", json={"publish_approval": True})
        _error(resp, 409, "accounts_off")
        assert "publish_approval" not in c.get(f"{API}/projects/default").json()
        st = c.get(f"{API}/ontology/publish").json()
        assert st["approval"] is False and st["enable_refusal"] == "accounts_off"
        _error(
            c.post(
                f"{API}/ontology/publish",
                json={"expected_published": None, "expected_candidate": 1},
            ),
            409,
            "approval_off",
        )


# --- automatic evaluation ---------------------------------------------------------------


@pytest.fixture
def plain(isolated_env):
    """Accounts off, approval on (stored directly), r1 published; applies by a fake job."""
    settings = Settings.from_env()
    store = Store.for_home(settings.home)
    view = store.project()
    _save(view, settings)
    store.set_publish_approval(True, by="root")

    def apply(s, settings, **kw):
        run = s.create_run(kind="apply", source_id=None)
        s.update_run(run.id, status="succeeded")
        s.save_snapshot(
            run.id,
            _model(settings),
            created_by=kw.get("created_by"),
            created_by_user_id=kw.get("created_by_user_id"),
            base_revision=BASE_FROM_PROJECT,
        )

    manager = RunManager(settings, jobs=lambda: {"apply": apply, "build": apply})
    with TestClient(web.create_app(settings, runs=manager)) as c:
        c.app.state.api.verify_llm_factory = lambda: FakeLLM(
            lambda msgs: _say("supported", _ids(msgs)[0], explanation="ok")
        )
        yield c, store, manager


def _items(c):
    for claim in ("계약은 고객과 맺는 약정이다", "전혀 없는 주장"):
        assert (
            c.post(f"{API}/eval/items", json={"claim": claim, "expected": "not_found"}).status_code
            == 201
        )


def _apply(c, manager) -> None:
    run_id = c.post(f"{API}/runs", json={"kind": "apply"}).json()["run_id"]
    manager.join(run_id, 10)
    assert wait_runs(c.app.state.api, 30)


def _eval_revisions(c) -> list[int]:
    runs = c.get(f"{API}/eval/runs").json()["runs"]
    return sorted(r["revision"] for r in runs)


def test_a_finished_apply_evaluates_the_candidate_once_and_the_published_revision(plain):
    c, _, manager = plain
    _items(c)
    _apply(c, manager)
    assert _eval_revisions(c) == [1, 2]  # the candidate, then the published one (no run yet)
    _apply(c, manager)  # published r1 now has a succeeded run: only the new candidate
    assert _eval_revisions(c) == [1, 2, 3]
    st = c.get(f"{API}/ontology/publish").json()
    ev = st["evaluation"]
    assert ev["no_items"] is False
    assert ev["candidate"]["succeeded"]["run_id"] and ev["candidate"]["running"] is None
    assert set(ev["published"]["succeeded"]) >= {"run_id", "accuracy", "supported_precision"}
    runs = {r["revision"]: r["id"] for r in c.get(f"{API}/eval/runs").json()["runs"]}
    assert ev["candidate"]["succeeded"]["run_id"] == runs[3]
    assert ev["published"]["succeeded"]["run_id"] == runs[1]


def test_a_manual_start_cannot_steal_the_slot_from_the_queued_published_run(plain, monkeypatch):
    """Between a run ending and its queued follow-up starting there is no gap: a manual start
    arriving then gets the normal 409 and the published revision's run still happens."""
    c, _, manager = plain
    _items(c)
    api = c.app.state.api
    real = EvalStore.finish_run
    ended, answers = threading.Event(), {}

    def slow_finish(self, *args, **kwargs):
        real(self, *args, **kwargs)
        if not ended.is_set():
            ended.set()  # the row is finished; the follow-up is not registered yet
            time.sleep(0.4)

    monkeypatch.setattr(EvalStore, "finish_run", slow_finish)

    def manual():
        ended.wait(10)
        answers["resp"] = c.post(f"{API}/eval/runs", json={"revision": 1})

    t = threading.Thread(target=manual)
    t.start()
    run_id = c.post(f"{API}/runs", json={"kind": "apply"}).json()["run_id"]
    manager.join(run_id, 10)
    t.join(15)
    assert wait_runs(api, 30)
    _error(answers["resp"], 409, "run_in_progress")
    assert _eval_revisions(c) == [1, 2]


def test_no_items_or_approval_off_start_no_run(plain):
    c, store, manager = plain
    _apply(c, manager)
    assert _eval_revisions(c) == []
    assert c.get(f"{API}/ontology/publish").json()["evaluation"]["no_items"] is True
    _items(c)
    store.set_publish_approval(False, by="root")
    _apply(c, manager)
    assert _eval_revisions(c) == []


def test_a_running_evaluation_skips_silently(plain):
    c, _, manager = plain
    _items(c)
    store = c.app.state.api.store.project().evaluation()
    store.start_run(1, 2, "someone", run_id="evr_held")
    eval_api.jobs_of(c.app.state.api).live["evr_held"] = (threading.Event(), None)
    run_id = c.post(f"{API}/runs", json={"kind": "apply"}).json()["run_id"]
    manager.join(run_id, 10)  # includes the after-run hook
    assert [r["id"] for r in c.get(f"{API}/eval/runs").json()["runs"]] == ["evr_held"]


def test_manual_run_may_name_the_published_or_the_candidate_only(plain):
    c, store, manager = plain
    _items(c)
    _apply(c, manager)  # candidate r2, auto runs for r2 and r1 finished
    for revision in (2, 1):
        resp = c.post(f"{API}/eval/runs", json={"revision": revision})
        assert resp.status_code == 202 and resp.json()["run"]["revision"] == revision
        assert wait_runs(c.app.state.api, 30)
    for bad in (7, 0, True, "2"):
        resp = c.post(f"{API}/eval/runs", json={"revision": bad})
        _error(resp, 400, "invalid_revision")
    default = c.post(f"{API}/eval/runs")  # no body: the revision consumers read
    assert default.status_code == 202 and default.json()["run"]["revision"] == 1
    assert wait_runs(c.app.state.api, 30)
    store.set_publish_approval(False, by="root")
    # approval off: the field is ignored, the latest revision is scored (as on the base commit)
    ignored = c.post(f"{API}/eval/runs", json={"revision": 1})
    assert ignored.status_code == 202 and ignored.json()["run"]["revision"] == 2


# --- CLI --------------------------------------------------------------------------------


def _j(res):
    return json.JSONDecoder().raw_decode(res.output)[0]


def _cli(*args, code=0):
    res = runner.invoke(cli_app, list(args))
    assert res.exit_code == code, res.output
    return res


def test_cli_switch_publish_restore_and_markers(world):
    w = world
    res = _cli("project", "approval", "beta", "on", "--json", code=1)
    assert "needs_two_owners" in res.output
    _cli("project", "approval", "beta", "maybe", code=2)
    w.own("b")
    res = _cli("project", "approval", "beta", "on")
    assert "publish approval is on" in res.output and "r1" in res.output
    # a candidate by a: a may not publish it, b may
    cand = _save(w.view, w.settings, name="a@example.com", user_id=w.users["a"].id)
    assert cand == 2
    res = _cli("--as", "a@example.com", "-p", "beta", "ontology", "publish", "--json", code=1)
    assert _j(res)["error"] == "own_candidate"
    res = _cli("-p", "beta", "ontology", "revisions")
    assert "STATE" in res.output and "candidate" in res.output and "published" in res.output
    rows = json.loads(_cli("-p", "beta", "ontology", "revisions", "--json").output)["revisions"]
    assert [(r["revision"], r["published"], r["candidate"]) for r in rows] == [
        (2, False, True),
        (1, True, False),
    ]
    show = _cli("project", "show", "beta").output
    assert "published: r1" in show and "candidate: r2" in show
    assert "published r1" in _cli("project", "list").output
    res = _cli("--as", "b@example.com", "-p", "beta", "ontology", "publish", "--json")
    assert json.loads(res.output) == {"published_revision": 2}
    res = _cli("--as", "b@example.com", "-p", "beta", "ontology", "publish", "--json", code=1)
    assert _j(res)["error"] == "no_candidate"
    res = _cli("--as", "a@example.com", "-p", "beta", "ontology", "restore", "1")
    assert "restored r1" in res.output
    _cli("-p", "beta", "ontology", "restore", "1", code=1)
    entries = w.accounts.list_audit(project_id=w.view.id)
    seen = [
        (e["action"], e["actor"])
        for e in reversed(entries)
        if e["action"].startswith(("revision.", "project.pub"))
    ]
    assert seen == [
        ("project.publish_approval", "cli"),
        ("revision.publish", "b@example.com"),
        ("revision.restore", "a@example.com"),
    ]
    _cli("project", "approval", "beta", "off")
    assert "STATE" not in _cli("-p", "beta", "ontology", "revisions").output
    assert "published" not in _cli("project", "show", "beta").output


def test_cli_catalogs_have_the_new_messages():
    from ontology.i18n_catalog import ops_en, ops_ko

    assert set(ops_en.MESSAGES) == set(ops_ko.MESSAGES)
