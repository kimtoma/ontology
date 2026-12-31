# SPDX-License-Identifier: MIT
"""Per-user clearance: a user whose clearance is below a project's grade (the highest
effective grade of its sources) is refused the project's content, default deny at the
resolver; management routes stay open. Off (accounts or data grades off) changes nothing."""

from __future__ import annotations

import json
import re
import sqlite3

import pytest
from starlette.routing import compile_path
from typer.testing import CliRunner

from ontology import grades
from ontology.cli import app as cli_app
from ontology.config import Settings, internal_headers
from ontology.store import accounts as acc
from ontology.store.accounts import AccountError, Accounts
from ontology.store.db import MIGRATIONS, Store
from tests.test_permissions import API, BETA, ROUTES, Env, _fast, _fill, _routes  # noqa: F401

PREFIX = "/api/projects/{project}"
LOC = json.dumps({"path": "/nonexistent/docs", "recursive": True})

#: The decision for every project-scoped route: "gated" (project content: refused below the
#: grade) or "open" (management: answers whatever the clearance). A new project route fails
#: ``test_every_project_route_has_a_decision`` until it is added here. (method, path after the
#: ``/api/projects/{project}`` prefix).
DECISIONS: dict[tuple[str, str], str] = {
    # project management
    ("GET", ""): "open",
    ("PATCH", ""): "open",
    ("DELETE", ""): "open",
    ("POST", "/archive"): "open",
    ("POST", "/unarchive"): "open",
    ("GET", "/delete-impact"): "open",
    ("GET", "/members"): "open",
    ("POST", "/members"): "open",
    ("PATCH", "/members/{user_id}"): "open",
    ("DELETE", "/members/{user_id}"): "open",
    # sources (the grade is confirmed here) and runs
    ("GET", "/sources"): "open",
    ("POST", "/sources"): "open",
    ("PUT", "/sources/grades"): "open",
    ("DELETE", "/sources/{name}"): "open",
    ("GET", "/sources/freshness"): "open",
    ("POST", "/runs"): "open",
    ("GET", "/runs"): "open",
    ("GET", "/runs/{run_id}"): "open",
    ("POST", "/runs/{run_id}/cancel"): "open",
    ("GET", "/runs/{run_id}/events"): "open",
    # everything else shows project content
    ("GET", "/sources/{name}/profile"): "gated",
    ("GET", "/review"): "gated",
    ("GET", "/review/pending-count"): "gated",
    ("POST", "/review/{item_id:path}/draft"): "gated",
    ("POST", "/review/{item_id:path}/decision"): "gated",
    ("DELETE", "/review/{item_id:path}/decision"): "gated",
    ("GET", "/ontology/confirmations"): "gated",
    ("POST", "/ontology/confirmations"): "gated",
    ("DELETE", "/ontology/confirmations"): "gated",
    ("GET", "/contributors"): "gated",
    ("PUT", "/contributors/experts"): "gated",
    ("PUT", "/contributors/threshold"): "gated",
    ("POST", "/playground/feedback"): "gated",
    ("GET", "/ontology/revisions"): "gated",
    ("GET", "/ontology/quality"): "gated",
    ("GET", "/ontology/diff"): "gated",
    ("GET", "/ontology"): "gated",
    ("GET", "/ontology/graph"): "gated",
    ("GET", "/ontology/graph/neighborhood"): "gated",
    ("GET", "/ontology/graph/tree"): "gated",
    ("GET", "/ontology/concepts"): "gated",
    ("GET", "/ontology/trust"): "gated",
    ("GET", "/ontology/concepts/{concept_id}"): "gated",
    ("GET", "/exports"): "gated",
    ("GET", "/exports/{rev}.zip"): "gated",
    ("GET", "/exports/{rev}/{file_path:path}"): "gated",
    ("GET", "/samples"): "gated",
    ("POST", "/samples/load"): "gated",
    ("POST", "/samples/try"): "gated",
    ("POST", "/verify"): "gated",
    ("GET", "/ontology/publish"): "gated",
    ("POST", "/ontology/publish"): "gated",
    ("POST", "/ontology/restore"): "gated",
    ("GET", "/eval/items"): "gated",
    ("POST", "/eval/items"): "gated",
    ("POST", "/eval/items/import"): "gated",
    ("DELETE", "/eval/items/{item_id}"): "gated",
    ("POST", "/eval/sample"): "gated",
    ("POST", "/eval/runs"): "gated",
    ("GET", "/eval/runs"): "gated",
    ("GET", "/eval/runs/{run_id}"): "gated",
    ("POST", "/eval/runs/{run_id}/cancel"): "gated",
    ("GET", "/agent/tokens"): "gated",
    ("POST", "/agent/tokens"): "gated",
    ("POST", "/agent/tokens/{token_id}/rotate"): "gated",
    ("DELETE", "/agent/tokens/{token_id}"): "gated",
    ("GET", "/agent/usage"): "gated",
    ("GET", "/agent/tools"): "gated",
    ("GET", "/playground/index"): "gated",
    ("POST", "/playground/index"): "gated",
    ("POST", "/playground/chat"): "gated",
    ("GET", "/playground/conversations"): "gated",
    ("GET", "/playground/conversations/{conversation_id}"): "gated",
    ("PATCH", "/playground/conversations/{conversation_id}"): "gated",
    ("POST", "/playground/conversations/turns"): "gated",
    ("DELETE", "/playground/conversations/{conversation_id}"): "gated",
    ("GET", "/playground/checks"): "gated",
    ("POST", "/playground/checks"): "gated",
    ("DELETE", "/playground/checks/{check_id}"): "gated",
    ("POST", "/playground/checks/run"): "gated",
    ("POST", "/playground/sql"): "gated",
    ("GET", "/playground/suggestions"): "gated",
    ("POST", "/playground/route"): "gated",
    ("POST", "/playground/sparql"): "gated",
}
#: Static information of a project route's path that names no project data.
STATIC = {("GET", "/playground/sparql/examples")}


@pytest.fixture
def env(isolated_env, monkeypatch):
    """Accounts and data grades on; beta has one source graded ``S``; the viewer-to-owner
    users have clearance ``O`` (the default) unless a test raises it."""
    e = Env(monkeypatch, ONTOLOGY_DATA_GRADES="1")
    e.source = e.beta.add_source(name="docs", kind="documents", locator=LOC)
    e.beta.confirm_source_grades({e.source.id: "S"}, by="seed")
    return e


def _grade_beta(env, grade: str | None) -> None:
    """Confirm the source's grade (None: unconfirmed, so ``R``)."""
    with sqlite3.connect(env.store.path) as conn:
        conn.execute("DELETE FROM source_grades WHERE source_id = ?", (env.source.id,))
    if grade:
        env.beta.confirm_source_grades({env.source.id: grade}, by="test")


def _clear(env, email: str, clearance: str) -> None:
    env.accounts.set_clearance(env.users[email].id, clearance)


def _decision(method: str, path: str) -> str:
    """The decision for a concrete ``/api/projects/beta/...`` request path."""
    path = path.split("?")[0]
    for (m, template), decision in DECISIONS.items():
        if m == method and compile_path(PREFIX + template)[0].match(path):
            return decision
    raise AssertionError(("no decision", method, path))


def _clearance_refused(resp) -> bool:
    return resp.status_code == 403 and resp.json().get("error") == "clearance"


# --- default deny: every route has a decision -------------------------------------------------


def test_every_project_route_has_a_decision(env):
    """A project route added without a clearance decision fails here (default deny keeps it
    gated meanwhile)."""
    found = set()
    for path, methods, _endpoint in _routes(env.app):
        if not path.startswith(PREFIX):
            continue
        rest = path[len(PREFIX) :]
        for method in methods:
            if method != "HEAD" and (method, rest) not in STATIC:
                found.add((method, rest))
    assert found - set(DECISIONS) == set(), "decide gated/open for these routes"
    assert set(DECISIONS) - found == set(), "stale decisions"


def test_every_route_answers_as_decided(env):
    """Probe every route as an owner whose clearance (O) is below the project's grade (S):
    gated routes answer 403 ``clearance``, open ones never do. Aliases (default project)
    follow the same decision."""
    owner = env.client("owner@example.com", role="owner")
    probed = 0
    last = [("POST", "/archive"), ("POST", "/unarchive"), ("DELETE", "")]  # they change beta
    order = [k for k in sorted(DECISIONS) if k not in last] + last
    for method, rest in order:
        decision = DECISIONS[(method, rest)]
        path = _fill(PREFIX + rest)
        resp = owner.request(method, path, json={})
        where = (method, path, resp.status_code, resp.text[:200])
        if decision == "gated":
            assert _clearance_refused(resp), where
            body = resp.json()
            assert body["required"] == "S" and body["clearance"] == "O", where
        else:
            assert not _clearance_refused(resp), where
        probed += 1
    assert probed == len(DECISIONS)


@pytest.mark.parametrize("who", ["owner", "admin"])
def test_permission_matrix_with_clearance_too_low(env, who, monkeypatch):
    """Every route of the permission matrix for a user whose role allows it but whose
    clearance is below the grade: 403 ``clearance`` on content, the normal answer on
    management routes. Installation admins are subject to it too."""

    async def no_test(self, app):
        return {"ok": True}

    monkeypatch.setattr("ontology.web.api.Api.test_provider", no_test)
    c = env.admin if who == "admin" else env.client("owner@example.com", role="owner")
    seen = {"gated": 0, "open": 0}
    for method, path, body, _permission in ROUTES:
        if not path.startswith(BETA):
            continue
        resp = c.request(method, path, json=body)
        decision = _decision(method, path)
        where = (who, method, path, resp.status_code, resp.text[:200])
        if decision == "gated":
            assert _clearance_refused(resp), where
        else:
            assert not _clearance_refused(resp), where
        seen[decision] += 1
    assert seen["gated"] > 20 and seen["open"] > 5


def test_default_project_aliases_are_gated_too(env):
    default = env.store.project()
    source = default.add_source(name="hr", kind="documents", locator=LOC)
    default.confirm_source_grades({source.id: "C"}, by="seed")
    resp = env.admin.get(f"{API}/ontology/trust")
    assert _clearance_refused(resp) and resp.json()["required"] == "C"
    assert env.admin.get(f"{API}/sources").status_code == 200  # management
    assert env.admin.get(f"{API}/playground/suggestions").status_code == 403


def test_installation_routes_are_not_gated(env):
    assert env.admin.get(f"{API}/users").status_code == 200
    assert env.admin.get(f"{API}/status").status_code == 200
    assert env.admin.get(f"{API}/projects").status_code == 200
    assert env.admin.get(f"{API}/audit?project=beta").status_code == 200  # per-project audit


# --- the rule ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("clearance", "grade", "refused"),
    [
        ("O", "O", False),
        ("O", "S", True),
        ("S", "S", False),
        ("S", "C", True),
        ("C", "C", False),
        ("C", "R", True),
        ("R", "R", False),
    ],
)
def test_rank_comparison(env, clearance, grade, refused):
    _grade_beta(env, grade)
    owner = env.client("owner@example.com", role="owner")
    _clear(env, "owner@example.com", clearance)
    resp = owner.get(f"{BETA}/ontology/trust")
    assert _clearance_refused(resp) is refused, resp.text
    if refused:
        assert resp.json() == {
            "error": "clearance",
            "detail": f"this project's data is graded {grade}: your clearance is {clearance}",
            "required": grade,
            "clearance": clearance,
        }


def test_project_without_sources_is_open_to_everyone(env):
    env.store.create_project("empty")
    admin_resp = env.admin.get(f"{API}/projects/empty/ontology/trust")
    assert not _clearance_refused(admin_resp)


def test_unknown_values_fail_closed(env, tmp_path):
    # an unknown clearance counts as O, an unknown grade as R
    assert grades.clearance_rank("X") == grades.clearance_rank(None) == 0
    assert not grades.clearance_allows(None, "S") and grades.clearance_allows(None, "O")
    assert not grades.clearance_allows("C", "weird") and grades.clearance_allows("R", "weird")
    owner = env.client("owner@example.com", role="owner")
    with sqlite3.connect(env.store.path) as conn:
        conn.execute("UPDATE users SET clearance = 'X' WHERE email = 'owner@example.com'")
    assert env.accounts.by_email("owner@example.com").clearance == "O"
    assert _clearance_refused(owner.get(f"{BETA}/ontology/trust"))


def test_changes_apply_on_the_next_request(env):
    owner = env.client("owner@example.com", role="owner")
    url = f"{BETA}/ontology/trust"
    assert _clearance_refused(owner.get(url))
    _clear(env, "owner@example.com", "S")  # raise the clearance
    assert not _clearance_refused(owner.get(url))
    _grade_beta(env, "C")  # raise the source grade
    assert _clearance_refused(owner.get(url))
    _grade_beta(env, "S")  # lower it again
    assert not _clearance_refused(owner.get(url))
    _clear(env, "owner@example.com", "O")
    assert _clearance_refused(owner.get(url))


def test_unconfirmed_source_counts_as_restricted(env):
    _grade_beta(env, None)
    s_owner = env.client("s@example.com", role="owner")
    r_owner = env.client("r@example.com", role="owner")
    _clear(env, "s@example.com", "S")
    _clear(env, "r@example.com", "R")
    url = f"{BETA}/ontology/trust"
    refused = s_owner.get(url)
    assert _clearance_refused(refused) and refused.json()["required"] == "R"
    assert not _clearance_refused(r_owner.get(url))
    # the S-cleared owner still lists the sources, but cannot classify an unconfirmed source:
    # its current effective grade is R, above their clearance (I1)
    listed = s_owner.get(f"{BETA}/sources")
    assert listed.status_code == 200 and listed.json()["sources"][0]["grade"]["effective"] == "R"
    confirmed = s_owner.put(f"{BETA}/sources/grades", json={"grades": {"docs": "S"}})
    assert _clearance_refused(confirmed) and confirmed.json()["required"] == "R"
    assert _clearance_refused(s_owner.get(url))
    # an R-cleared owner can, after which the content opens for an S-cleared one
    done = r_owner.put(f"{BETA}/sources/grades", json={"grades": {"docs": "S"}})
    assert done.status_code == 200, done.text
    assert not _clearance_refused(s_owner.get(url))


def test_the_cli_actor_is_not_subject(env):
    cli = env.client(None)
    resp = cli.get(f"{BETA}/ontology/trust", headers=internal_headers(env.settings))
    assert not _clearance_refused(resp) and resp.status_code != 401, resp.text


def test_refusals_are_audited(env):
    owner = env.client("owner@example.com", role="owner")
    owner.get(f"{BETA}/ontology/trust")
    rows = env.accounts.list_audit(action="clearance.refused")
    assert len(rows) == 1
    assert rows[0]["actor"] == "owner@example.com" and rows[0]["project_id"] == env.beta.id
    assert rows[0]["target"] == "ontology_trust"
    assert rows[0]["detail"] == {"required": "S", "clearance": "O"}


# --- off = today ----------------------------------------------------------------------------------


def _answers(env) -> dict[str, object]:
    owner = env.client("owner@example.com", role="owner")
    return {
        "me": owner.get(f"{API}/auth/me").json(),
        "users": env.admin.get(f"{API}/users").json(),
        "members": env.admin.get(f"{BETA}/members").json(),
        "projects": env.admin.get(f"{API}/projects").json(),
        "sources": owner.get(f"{BETA}/sources"),
    }


def test_data_grades_off_changes_nothing(isolated_env, monkeypatch):
    e = Env(monkeypatch)  # accounts on, data grades off
    source = e.beta.add_source(name="docs", kind="documents", locator=LOC)
    assert source is not None
    owner = e.client("owner@example.com", role="owner")
    # nobody is refused, however low the clearance
    for url in (f"{BETA}/ontology/trust", f"{BETA}/ontology/revisions", f"{API}/ontology/trust"):
        assert not _clearance_refused(owner.get(url)), url
        assert not _clearance_refused(e.admin.get(url)), url
    me = owner.get(f"{API}/auth/me").json()
    assert "clearance" not in me["user"]
    assert all("clearance" not in u for u in e.admin.get(f"{API}/users").json()["users"])
    assert all("clearance" not in m for m in e.admin.get(f"{BETA}/members").json()["members"])
    for row in e.admin.get(f"{API}/projects").json()["projects"]:
        assert "grade" not in row and "locked" not in row
    patched = e.admin.patch(f"{API}/users/{e.users['owner@example.com'].id}", json={"name": "O"})
    assert patched.status_code == 200 and "clearance" not in patched.json()


def test_accounts_off_changes_nothing(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1")
    from fastapi.testclient import TestClient

    from ontology.web import app as web
    from ontology.web.runs import RunManager

    settings = Settings.from_env()
    c = TestClient(web.create_app(settings, runs=RunManager(settings, jobs=dict)))
    assert not settings.clearance_enabled
    assert not _clearance_refused(c.get(f"{API}/ontology/trust"))
    assert c.get(f"{API}/sources").status_code == 200
    for row in c.get(f"{API}/projects").json()["projects"]:
        assert "grade" not in row and "locked" not in row
    assert "clearance" not in (c.get(f"{API}/auth/me").json().get("user") or {})


def test_answers_carry_clearance_only_when_active(env):
    out = _answers(env)
    assert out["me"]["user"]["clearance"] == "O"
    users = {u["email"]: u for u in out["users"]["users"]}
    assert users["owner@example.com"]["clearance"] == "O"
    assert {m["email"]: m["clearance"] for m in out["members"]["members"]} == {
        "admin@example.com": "O",
        "owner@example.com": "O",
    }
    rows = {p["slug"]: p for p in out["projects"]["projects"]}
    assert rows["beta"]["grade"] == "S" and rows["beta"]["locked"] is True  # the admin is at O
    assert rows["default"]["grade"] == "O" and rows["default"]["locked"] is False
    # the list stays a list for a low-clearance member: the project is shown, locked
    viewer = env.client("v@example.com", role="viewer")
    mine = {p["slug"]: p for p in viewer.get(f"{API}/projects").json()["projects"]}
    assert mine["beta"]["locked"] is True and mine["beta"]["grade"] == "S"
    _clear(env, "v@example.com", "S")
    again = {p["slug"]: p for p in viewer.get(f"{API}/projects").json()["projects"]}
    assert again["beta"]["locked"] is False


def test_cli_actor_sees_projects_unlocked(env):
    resp = env.client(None).get(f"{API}/projects", headers=internal_headers(env.settings))
    rows = {p["slug"]: p for p in resp.json()["projects"]}
    assert rows["beta"]["grade"] == "S" and rows["beta"]["locked"] is False


# --- changing a clearance ----------------------------------------------------------------------------


def test_only_users_manage_may_change_clearance(env):
    owner = env.client("owner@example.com", role="owner")
    target = env.users["owner@example.com"].id
    resp = owner.patch(f"{API}/users/{target}", json={"clearance": "R"})
    assert resp.status_code == 403 and resp.json()["permission"] == "users.manage"
    assert env.accounts.get(target).clearance == "O"
    # a project owner cannot raise it through the members routes either
    assert owner.patch(f"{BETA}/members/{target}", json={"role": "owner", "clearance": "R"})
    assert env.accounts.get(target).clearance == "O"
    ok = env.admin.patch(f"{API}/users/{target}", json={"clearance": "C"})
    assert ok.status_code == 200 and ok.json()["clearance"] == "C"
    assert env.accounts.get(target).clearance == "C"
    rows = env.accounts.list_audit(action="user.clearance")
    assert len(rows) == 1 and rows[0]["target"] == "owner@example.com"
    assert rows[0]["detail"] == {"from": "O", "to": "C"}
    # unchanged: no second audit row
    env.admin.patch(f"{API}/users/{target}", json={"clearance": "C"})
    assert len(env.accounts.list_audit(action="user.clearance")) == 1


@pytest.mark.parametrize("bad", ["X", "", "r", 3, True, ["R"]])
def test_invalid_clearance_is_refused(env, bad):
    target = env.users["admin@example.com"].id
    resp = env.admin.patch(f"{API}/users/{target}", json={"clearance": bad})
    assert resp.status_code == 400 and resp.json()["error"] == "invalid_request", resp.text
    resp = env.admin.post(f"{API}/users", json={"email": "n@example.com", "clearance": bad})
    assert resp.status_code == 400
    assert env.accounts.by_email("n@example.com") is None


def test_invite_takes_a_clearance_default_o(env):
    plain = env.admin.post(f"{API}/users", json={"email": "p@example.com", "send": False})
    assert plain.status_code == 201 and plain.json()["user"]["clearance"] == "O"
    cleared = env.admin.post(
        f"{API}/users", json={"email": "c@example.com", "clearance": "C", "send": False}
    )
    assert cleared.status_code == 201 and cleared.json()["user"]["clearance"] == "C"
    assert env.accounts.by_email("c@example.com").clearance == "C"
    added = env.admin.post(f"{BETA}/members", json={"email": "m@example.com", "role": "viewer"})
    assert added.status_code == 201, added.text
    assert (
        added.json()["member"]["clearance"] == "O"
    )  # a member added by an owner/admin starts at O


# --- store --------------------------------------------------------------------------------------------


def _v21_store(tmp_path):
    """A store at schema v21 (users without the v22 columns) holding two users."""
    store = Store(tmp_path / "ontology.db")
    Accounts(store).create_user("old@example.com", is_admin=True)
    Accounts(store).create_user("old2@example.com")
    with sqlite3.connect(store.path) as conn:
        conn.execute("DROP INDEX users_sso_idx")
        for column in ("clearance", "sso_issuer", "sso_subject"):
            conn.execute(f"ALTER TABLE users DROP COLUMN {column}")
        conn.execute("DELETE FROM schema_version WHERE version >= 22")
    return store


def test_v22_migration_sets_existing_users_to_restricted(tmp_path):
    store = _v21_store(tmp_path)
    assert MIGRATIONS[-1][0] >= 22
    assert store.migrate() == MIGRATIONS[-1][0]
    accounts = Accounts(store)
    assert {u.email: u.clearance for u in accounts.list_users()} == {
        "old@example.com": "R",
        "old2@example.com": "R",
    }
    with sqlite3.connect(store.path) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
        assert {"clearance", "sso_issuer", "sso_subject"} <= cols
        index = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'users_sso_idx'")
        assert "UNIQUE" in index.fetchone()[0]
    assert accounts.create_user("new@example.com").clearance == "O"  # new users start at O


def test_v22_is_safe_to_rerun_and_keeps_later_changes(tmp_path):
    store = _v21_store(tmp_path)
    store.migrate()
    accounts = Accounts(store)
    user = accounts.by_email("old2@example.com")
    accounts.set_clearance(user.id, "S")
    with sqlite3.connect(store.path) as conn:
        conn.execute("DELETE FROM schema_version WHERE version >= 22")
    store.migrate()
    assert accounts.by_email("old2@example.com").clearance == "S"  # not reset to R again
    assert accounts.by_email("old@example.com").clearance == "R"


def test_sso_identity_is_unique_when_set(tmp_path):
    store = Store(tmp_path / "ontology.db")
    accounts = Accounts(store)
    a, b = accounts.create_user("a@example.com"), accounts.create_user("b@example.com")
    with sqlite3.connect(store.path) as conn:
        conn.execute("UPDATE users SET sso_issuer='i', sso_subject='s' WHERE id=?", (a.id,))
        conn.execute("UPDATE users SET sso_issuer=NULL, sso_subject=NULL WHERE id=?", (b.id,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE users SET sso_issuer='i', sso_subject='s' WHERE id=?", (b.id,))


def test_set_clearance_validates(tmp_path):
    accounts = Accounts(Store(tmp_path / "ontology.db"))
    user = accounts.create_user("a@example.com")
    assert user.clearance == "O"
    assert accounts.set_clearance(user.id, "C").clearance == "C"
    with pytest.raises(AccountError) as err:
        accounts.set_clearance(user.id, "X")
    assert err.value.code == "invalid_clearance"
    with pytest.raises(AccountError):
        accounts.create_user("b@example.com", clearance="Z")
    with pytest.raises(AccountError) as unknown:
        accounts.set_clearance("usr_nope", "S")
    assert unknown.value.code == "unknown_user"
    assert "clearance" not in user.to_dict()  # the API adds it only while active


def test_shared_project_grade_ignores_routing(env):
    from ontology import model_route

    assert env.settings.model_routing is False
    assert model_route.project_grade(env.store, env.settings, project_id=env.beta.id) == ""
    assert model_route.sources_grade(env.store, project_id=env.beta.id) == "S"
    _grade_beta(env, None)
    assert model_route.sources_grade(env.store, project_id=env.beta.id) == "R"
    assert model_route.sources_grade(env.store, project_id=env.store.project().id) == "O"


# --- agent tokens and MCP ----------------------------------------------------------------------------


def _token(env, email: str) -> str:
    c = env.client(email, role="owner")
    _clear(env, email, "S")  # enough to create it ...
    made = c.post(f"{BETA}/agent/tokens", json={"name": "t"})
    assert made.status_code in (200, 201), made.text
    return made.json()["token"]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_agent_token_follows_its_creators_clearance(env):
    token = _token(env, "owner@example.com")
    c = env.client(None)
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    call["params"] = {"name": "get_ontology_summary", "arguments": {}}
    ok = c.post("/mcp", json=call, headers=_bearer(token))
    assert ok.status_code == 200, ok.text
    assert c.get("/agent/v1/ontology", headers=_bearer(token)).status_code != 403
    _clear(env, "owner@example.com", "O")  # lowered: applies at once
    for resp in (
        c.post("/mcp", json=call, headers=_bearer(token)),
        c.get("/agent/v1/ontology", headers=_bearer(token)),
        c.get("/agent/v1/exports", headers=_bearer(token)),
        c.get("/agent/v1/revisions", headers=_bearer(token)),
    ):
        assert resp.status_code == 403, resp.text
        assert resp.json()["error"] == "clearance"
        assert resp.json()["required"] == "S" and resp.json()["clearance"] == "O"
    # OpenAPI metadata contains no tenant data and stays public
    assert c.get("/agent/v1/openapi.json").status_code == 200
    rows = env.accounts.list_audit(action="clearance.refused")
    assert len(rows) == 4 and all(r["actor"] == f"agent:{rows[0]['actor'][6:]}" for r in rows)
    assert rows[0]["project_id"] == env.beta.id
    assert {k: rows[0]["detail"][k] for k in ("required", "clearance")} == {
        "required": "S",
        "clearance": "O",
    }
    assert token not in json.dumps(rows)
    _clear(env, "owner@example.com", "S")
    assert c.post("/mcp", json=call, headers=_bearer(token)).status_code == 200


def test_agent_token_opens_when_the_grade_is_lowered(env):
    token = _token(env, "owner@example.com")
    _clear(env, "owner@example.com", "O")
    c = env.client(None)
    assert c.get("/agent/v1/ontology", headers=_bearer(token)).status_code == 403
    _grade_beta(env, "O")
    assert c.get("/agent/v1/ontology", headers=_bearer(token)).status_code != 403


def test_agent_tokens_with_clearance_off_are_unchanged(isolated_env, monkeypatch):
    e = Env(monkeypatch)  # data grades off
    c = e.client("owner@example.com", role="owner")
    token = c.post(f"{BETA}/agent/tokens", json={"name": "t"}).json()["token"]
    resp = e.client(None).get("/agent/v1/ontology", headers=_bearer(token))
    assert resp.status_code != 403, resp.text


# --- CLI ------------------------------------------------------------------------------------------------


runner = CliRunner()


@pytest.fixture
def cli_accounts(isolated_env, monkeypatch):
    monkeypatch.setattr(acc, "PBKDF2_ROUNDS", 1000)
    monkeypatch.setattr(acc, "_DUMMY_HASH", None)
    return lambda: Accounts(Store.for_home(Settings.from_env().home))


def test_cli_sets_clearance_and_audits(cli_accounts):
    cli_accounts().create_user("a@example.com")
    res = runner.invoke(cli_app, ["user", "clearance", "a@example.com", "--set", "C"])
    assert res.exit_code == 0, res.output
    assert cli_accounts().by_email("a@example.com").clearance == "C"
    audit = cli_accounts().list_audit(action="user.clearance")
    assert audit[0]["actor"] == "cli" and audit[0]["detail"]["from"] == "O"
    assert audit[0]["detail"]["to"] == "C" and audit[0]["target"] == "a@example.com"
    as_json = runner.invoke(cli_app, ["user", "clearance", "a@example.com", "--set", "S", "--json"])
    assert json.loads(as_json.stdout)["clearance"] == "S"


def test_cli_clearance_refusals(cli_accounts):
    cli_accounts().create_user("a@example.com")
    bad = runner.invoke(cli_app, ["user", "clearance", "a@example.com", "--set", "X"])
    assert bad.exit_code == 2 and "O, S, C or R" in bad.output
    unknown = runner.invoke(cli_app, ["user", "clearance", "nobody@example.com", "--set", "S"])
    assert unknown.exit_code == 1
    assert cli_accounts().by_email("a@example.com").clearance == "O"


def test_cli_list_shows_clearance_only_when_active(cli_accounts, monkeypatch):
    cli_accounts().create_user("a@example.com", clearance="C")
    off = runner.invoke(cli_app, ["user", "list"])
    assert "CLEARANCE" not in off.output
    assert (
        "clearance"
        not in json.loads(runner.invoke(cli_app, ["user", "list", "--json"]).stdout)["users"][0]
    )
    monkeypatch.setenv("ONTOLOGY_AUTH", "accounts")
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1")
    on = runner.invoke(cli_app, ["user", "list"])
    assert "CLEARANCE" in on.output and re.search(r"a@example\.com.*\bC\b", on.output)
    users = json.loads(runner.invoke(cli_app, ["user", "list", "--json"]).stdout)["users"]
    assert users[0]["clearance"] == "C"


def test_cli_create_takes_an_initial_clearance(cli_accounts):
    res = runner.invoke(cli_app, ["user", "create", "n@example.com", "--clearance", "S"])
    assert res.exit_code == 0, res.output
    assert cli_accounts().by_email("n@example.com").clearance == "S"
    assert runner.invoke(cli_app, ["user", "create", "m@example.com"]).exit_code == 0
    assert cli_accounts().by_email("m@example.com").clearance == "O"
    bad = runner.invoke(cli_app, ["user", "create", "z@example.com", "--clearance", "Q"])
    assert bad.exit_code == 2 and cli_accounts().by_email("z@example.com") is None


# --- C1: deleting a graded source must not open the snapshots built from it ----------------------


def _seed_snapshot(env, sources=None):
    from ontology.ontology import model as merged
    from tests.test_web_api import _snapshot

    model = merged.build(
        env.settings.workspace, structured=[_snapshot()], base=env.settings.base_iri
    )
    run = env.beta.create_run(kind="build", source_id=None)
    env.beta.update_run(run.id, status="succeeded")
    return env.beta.save_snapshot(run.id, model, sources=sources)


def test_editor_deletes_graded_source_then_reads(env):
    _seed_snapshot(env, sources=[{"name": "docs", "kind": "documents", "grade": "S"}])
    ed = env.client("ed@example.com", role="editor")  # clearance O, project graded S
    assert _clearance_refused(ed.get(f"{BETA}/ontology/concepts"))
    assert ed.delete(f"{BETA}/sources/docs").status_code in (200, 204)
    after = ed.get(f"{BETA}/ontology/concepts")
    assert _clearance_refused(after) and after.json()["required"] == "S"
    # the project list agrees, for the older revision too
    assert _clearance_refused(ed.get(f"{BETA}/ontology/concepts?revision=1"))
    row = {p["slug"]: p for p in ed.get(f"{API}/projects").json()["projects"]}["beta"]
    assert row["grade"] == "S" and row["locked"] is True


def test_deleted_source_without_a_recorded_grade_counts_as_restricted(env):
    _seed_snapshot(env)  # sources without a grade
    ed = env.client("ed@example.com", role="editor")
    _clear(env, "ed@example.com", "C")
    ed.delete(f"{BETA}/sources/docs")
    after = ed.get(f"{BETA}/ontology/concepts")
    assert _clearance_refused(after) and after.json()["required"] == "R"


def test_a_new_source_under_a_deleted_name_does_not_hide_the_old_data(env):
    _seed_snapshot(env, sources=[{"name": "docs", "kind": "documents", "grade": "S"}])
    env.beta.delete_source(env.source.id)
    again = env.beta.add_source(name="docs", kind="documents", locator=LOC)
    env.beta.confirm_source_grades({again.id: "O"}, by="seed")
    from ontology import model_route

    assert model_route.clearance_grade(env.store, project_id=env.beta.id) == "S"


def test_clearance_grade_ignores_registered_older_snapshot_entries(env):
    from ontology import model_route

    _seed_snapshot(env, sources=[{"name": "docs", "kind": "documents", "grade": "R"}])
    # "docs" is registered (and existed when the snapshot was built): its CURRENT grade counts
    assert model_route.clearance_grade(env.store, project_id=env.beta.id) == "S"


# --- I1: an under-cleared owner cannot lower a grade (or classify) and read ----------------------


def _grades_put(client, grades_map):
    return client.put(f"{BETA}/sources/grades", json={"grades": grades_map})


def test_owner_regrades_down_then_reads(env):
    ow = env.client("ow@example.com", role="owner")  # clearance O, source graded S
    resp = _grades_put(ow, {"docs": "O"})
    assert _clearance_refused(resp) and resp.json()["required"] == "S"
    assert _clearance_refused(ow.get(f"{BETA}/ontology/concepts"))
    assert env.beta.get_source_grade(env.source.id)["confirmed"] == "S"
    rows = env.accounts.list_audit(action="clearance.refused")
    assert "confirm_source_grades" in {r["target"] for r in rows}


def test_owner_may_change_grades_within_their_clearance(env):
    ow = env.client("ow@example.com", role="owner")
    _clear(env, "ow@example.com", "C")
    assert _grades_put(ow, {"docs": "C"}).status_code == 200  # raise within clearance
    assert _grades_put(ow, {"docs": "S"}).status_code == 200  # lower: current C <= clearance C
    assert env.beta.get_source_grade(env.source.id)["confirmed"] == "S"
    # raising above one's clearance is refused too
    resp = _grades_put(ow, {"docs": "R"})
    assert _clearance_refused(resp) and resp.json()["required"] == "R"


def test_bulk_grade_request_with_one_forbidden_source_changes_nothing(env):
    other = env.beta.add_source(name="notes", kind="documents", locator=LOC)
    env.beta.confirm_source_grades({other.id: "C"}, by="seed")
    ow = env.client("ow@example.com", role="owner")
    _clear(env, "ow@example.com", "S")
    resp = _grades_put(ow, {"docs": "O", "notes": "S"})  # notes is currently C
    assert _clearance_refused(resp) and resp.json()["required"] == "C"
    assert env.beta.get_source_grade(env.source.id)["confirmed"] == "S"
    assert env.beta.get_source_grade(other.id)["confirmed"] == "C"


def test_the_cli_actor_may_classify_any_source(env):
    resp = env.client(None).put(
        f"{BETA}/sources/grades",
        json={"grades": {"docs": "O"}},
        headers=internal_headers(env.settings),
    )
    assert resp.status_code == 200, resp.text


# --- I2: run logs, step details and errors carry ontology content -------------------------------

SENTINEL = "ZZ-SENTINEL-Invoice-계약id"


def _run_with_content(env):
    from ontology.web.runs import run_log_path

    run = env.beta.create_run(kind="build", source_id=None)
    env.beta.start_step(run.id, "snapshot")
    env.beta.finish_step(run.id, "snapshot", status="succeeded", detail={"term": SENTINEL})
    env.beta.update_run(run.id, status="failed", error=f"boom {SENTINEL}")
    path = run_log_path(env.settings, run.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"INFO Term {SENTINEL}: 1 synonym(s)\n")
    return run


def test_under_cleared_caller_gets_progress_without_log_content(env):
    run = _run_with_content(env)
    viewer = env.client("v@example.com", role="viewer")
    events = viewer.get(f"{BETA}/runs/{run.id}/events")
    assert events.status_code == 200
    assert SENTINEL not in events.text and "event: log" not in events.text
    assert "event: step" in events.text and "run_failed" in events.text
    for url in (f"{BETA}/runs/{run.id}", f"{BETA}/runs"):
        body = viewer.get(url)
        assert body.status_code == 200 and SENTINEL not in body.text, url
    one = viewer.get(f"{BETA}/runs/{run.id}").json()
    assert one["status"] == "failed" and one["error"] == "run_failed"
    assert all(s["detail"] == {} for s in one["steps"]) and one["steps"]


def test_cleared_caller_and_cli_still_see_the_log(env):
    run = _run_with_content(env)
    cleared = env.client("c@example.com", role="viewer")
    _clear(env, "c@example.com", "S")
    for resp in (
        cleared.get(f"{BETA}/runs/{run.id}/events"),
        env.client(None).get(
            f"{BETA}/runs/{run.id}/events", headers=internal_headers(env.settings)
        ),
    ):
        assert SENTINEL in resp.text and "event: log" in resp.text
    assert SENTINEL in cleared.get(f"{BETA}/runs/{run.id}").text


# --- I3: audit rows carry content --------------------------------------------------------------


def _plant_content_audit(env):
    from ontology.web.projects import audit

    audit(
        env.store,
        "review.decide",
        "cleared@x",
        None,
        "session",
        "",
        project_id=env.beta.id,
        target="df:http://example.org/onto#SecretMergerTarget",
        detail={"decision": "accept"},
    )
    audit(env.store, "login_ok", "cleared@x", None, "session", "", detail={"method": "password"})


def test_eval_item_add_never_audits_the_expected_answer(env):
    owner = env.client("ow@example.com", role="owner")
    _clear(env, "ow@example.com", "R")
    made = owner.post(
        f"{BETA}/eval/items",
        json={"claim": "Q3 revenue of client ACME was 4.2bn", "expected": "contradicted"},
    )
    assert made.status_code in (200, 201), made.text
    rows = env.accounts.list_audit(action="eval.item.add")
    assert len(rows) == 1
    assert "ACME" not in json.dumps(rows) and "4.2bn" not in json.dumps(rows)
    assert rows[0]["target"] == made.json()["id"]
    # `expected` is a verdict enum value (clean_item rejects anything else), not content
    assert rows[0]["detail"] == {"expected": "contradicted"}


def test_owner_reads_eval_expected_in_audit(env):
    from ontology.web.projects import audit

    audit(
        env.store,
        "eval.item.add",
        "cleared@x",
        None,
        "session",
        "",
        project_id=env.beta.id,
        target="ev1",
        detail={"expected": "Q3 revenue of client ACME was 4.2bn"},
    )
    _plant_content_audit(env)
    ow = env.client("ow@example.com", role="owner")
    for params in ({"project": "beta"},):
        body = ow.get(f"{API}/audit", params=params)
        assert body.status_code == 200
        assert "ACME" not in body.text and "SecretMergerTarget" not in body.text
        rows = body.json()["entries"]
        assert [r["action"] for r in rows if r["action"] == "review.decide"] == ["review.decide"]
        for r in rows:
            assert r["redacted"] is True and r["target"] == "" and r["detail"] == {}
    # the same trail for an admin below the grade: rows stay visible, content blanked;
    # account-level rows are untouched
    adm = env.admin.get(f"{API}/audit")
    assert "SecretMergerTarget" not in adm.text
    rows = adm.json()["entries"]
    login = [r for r in rows if r["action"] == "login_ok" and r["actor"] == "cleared@x"]
    assert login and login[0]["detail"]["method"] == "password" and "redacted" not in login[0]


def test_cleared_caller_and_the_cli_read_the_audit_unredacted(env):
    _plant_content_audit(env)
    _clear(env, "admin@example.com", "S")
    body = env.admin.get(f"{API}/audit", params={"project": "beta"})
    assert "SecretMergerTarget" in body.text and "redacted" not in body.text


# --- M1: clearance is accepted only while it is in force ----------------------------------------


def test_clearance_fields_are_refused_while_grades_are_off(isolated_env, monkeypatch):
    e = Env(monkeypatch)  # accounts on, data grades off
    u = e.accounts.create_user("x@example.com")
    before = len(e.admin.get(f"{API}/audit").json()["entries"])
    r = e.admin.patch(f"{API}/users/{u.id}", json={"clearance": "R"})
    assert r.status_code == 400 and "unknown fields: clearance" in r.json()["detail"]
    assert e.accounts.get(u.id).clearance == "O"
    assert e.accounts.list_audit(action="user.clearance") == []
    assert len(e.admin.get(f"{API}/audit").json()["entries"]) == before
    # the invite ignores the field as it did before (nothing stored for a later switch-on)
    made = e.admin.post(
        f"{API}/users", json={"email": "n@example.com", "clearance": "R", "send": False}
    )
    assert made.status_code == 201 and "clearance" not in made.json()["user"]
    assert e.accounts.by_email("n@example.com").clearance == "O"
    # an invalid value is not validated either: it is not a known field
    bad = e.admin.post(
        f"{API}/users", json={"email": "m@example.com", "clearance": "X", "send": False}
    )
    assert bad.status_code == 201


# --- M3: a token without a creator counts as clearance O ----------------------------------------


def _cli_token(env) -> str:
    made = env.client(None).post(
        f"{BETA}/agent/tokens", json={"name": "cli"}, headers=internal_headers(env.settings)
    )
    assert made.status_code in (200, 201), made.text
    return made.json()["token"]


def test_a_token_without_a_creator_is_refused_above_o(env):
    token = _cli_token(env)
    c = env.client(None)
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    call["params"] = {"name": "get_ontology_summary", "arguments": {}}
    for resp in (
        c.post("/mcp", json=call, headers=_bearer(token)),
        c.get("/agent/v1/ontology", headers=_bearer(token)),
    ):
        assert resp.status_code == 403, resp.text
        body = resp.json()
        assert body["error"] == "clearance" and body["required"] == "S"
        assert body["clearance"] == "O"
    rows = env.accounts.list_audit(action="clearance.refused")
    assert len(rows) == 2
    assert {k: rows[0]["detail"][k] for k in ("required", "clearance")} == {
        "required": "S",
        "clearance": "O",
    }
    _grade_beta(env, "O")  # a project graded O stays readable
    assert c.get("/agent/v1/ontology", headers=_bearer(token)).status_code != 403


# --- no open (management) route carries project content -------------------------------------------

LEAK = "ZZLEAK-Secret-Merger-Target"


def _plant_leak(env):
    """The sentinel in concept labels and comments, an evaluation claim, a run log and a step
    detail, an error text, and an audit row's target and detail."""
    from ontology.ontology import model as merged
    from ontology.structured.semantic import StructuredSnapshot
    from ontology.unstructured.align import TermInfo
    from ontology.web.projects import audit
    from ontology.web.runs import run_log_path

    term = TermInfo(
        "t-leak",
        LEAK,
        f"comment {LEAK}",
        [f"alias {LEAK}"],
        attributes=[
            {
                "id": "a1",
                "name": f"col {LEAK}",
                "datatype": "text",
                "column": f"col_{LEAK}",
                "schema": "public",
                "table": "t",
            }
        ],
        tables=[{"id": "tb", "name": "t", "schema": "public"}],
    )
    snap = StructuredSnapshot("src", "db1", "ontology_src_src", [term], [])
    model = merged.build(env.settings.workspace, structured=[snap], base=env.settings.base_iri)
    run = env.beta.create_run(kind="build", source_id=None)
    env.beta.start_step(run.id, "snapshot")
    env.beta.finish_step(run.id, "snapshot", status="succeeded", detail={"term": LEAK})
    env.beta.update_run(run.id, status="failed", error=f"boom {LEAK}")
    env.beta.save_snapshot(
        run.id, model, sources=[{"name": "docs", "kind": "documents", "grade": "S"}]
    )
    log = run_log_path(env.settings, run.id)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(f"INFO Term {LEAK}: 1 synonym(s)\n")
    env.store.project(env.beta.id).evaluation().add_item(f"claim about {LEAK}", "supported")
    audit(
        env.store,
        "review.decide",
        "x@x",
        None,
        "session",
        "",
        project_id=env.beta.id,
        target=f"df:http://example.org/onto#{LEAK}",
        detail={"decision": "accept", "note": LEAK},
    )
    audit(
        env.store,
        "eval.item.add",
        "x@x",
        None,
        "session",
        "",
        project_id=env.beta.id,
        target="ev1",
        detail={"claim": LEAK},
    )


def test_no_open_route_carries_project_content_for_an_under_cleared_member(env):
    _plant_leak(env)
    # the control: the content is really there for a cleared member, behind the gated routes
    cleared = env.client("cleared@example.com", role="owner")
    _clear(env, "cleared@example.com", "S")
    assert LEAK in cleared.get(f"{BETA}/ontology/concepts").text
    assert LEAK in cleared.get(f"{BETA}/eval/items").text
    owner = env.client("owner@example.com", role="owner")  # clearance O, project graded S
    last = [
        ("POST", "/archive"),
        ("POST", "/unarchive"),
        ("DELETE", ""),
        ("DELETE", "/sources/{name}"),
    ]
    probed = 0
    for method, rest in [k for k in sorted(DECISIONS) if k not in last] + last:
        if DECISIONS[(method, rest)] != "open":
            continue
        resp = owner.request(method, _fill(PREFIX + rest), json={})
        where = (method, rest, resp.status_code)
        assert LEAK not in resp.text and LEAK not in json.dumps(dict(resp.headers)), where
        probed += 1
    assert probed >= 10
    # the run routes and the audit routes by name, with real ids
    run = env.beta.latest_project_run("build")
    for url in (
        f"{BETA}/runs/{run.id}",
        f"{BETA}/runs/{run.id}/events",
        f"{BETA}/runs",
        f"{BETA}/members",
        f"{BETA}/sources",
        f"{API}/projects",
        f"{API}/audit?project=beta",
        f"{API}/audit/actions?project=beta",
    ):
        resp = owner.get(url)
        assert resp.status_code == 200, (url, resp.status_code)
        assert LEAK not in resp.text, url


# --- N1: the snapshot half of the clearance grade is memoized, never stale ------------------------


def _grade(env):
    from ontology import model_route

    return model_route.clearance_grade(env.store, project_id=env.beta.id)


def test_clearance_grade_second_call_reads_no_snapshots(env, monkeypatch):
    _seed_snapshot(env, sources=[{"name": "gone", "kind": "documents", "grade": "C"}])
    assert _grade(env) == "C"
    reads = []
    real = Store.list_snapshot_sources

    def counted(self, *a, **k):
        reads.append(1)
        return real(self, *a, **k)

    monkeypatch.setattr(Store, "list_snapshot_sources", counted)
    assert _grade(env) == "C"
    assert reads == []


def test_clearance_cache_follows_delete_add_and_new_snapshot(env):
    _seed_snapshot(env, sources=[{"name": "docs", "kind": "documents", "grade": "S"}])
    live = _grade(env)
    assert _grade(env) == live  # warm
    env.beta.delete_source(env.source.id)
    assert _grade(env) == "S"  # warm cache must see the removal
    again = env.beta.add_source(name="docs", kind="documents", locator=LOC)
    env.beta.confirm_source_grades({again.id: "O"}, by="seed")
    assert _grade(env) == "S"  # re-added under the same name: does not cover the old entry
    env.beta.delete_source(again.id)
    assert _grade(env) == "S"
    _seed_snapshot(env, sources=[{"name": "other", "kind": "documents", "grade": "C"}])
    assert _grade(env) == "C"
    _seed_snapshot(env, sources=[{"name": "nograde", "kind": "documents"}])
    assert _grade(env) == "R"  # a new snapshot invalidates; no recorded grade counts R


# --- run start errors carry no text for an under-cleared caller ----------------------------------


def test_run_start_error_text_is_fixed_for_an_under_cleared_editor(env, monkeypatch):
    from ontology.web.runs import RunManager, RunStartError

    def refuse(self, *a, **k):
        raise RunStartError(f"workspace busy {SENTINEL}", status=409)

    monkeypatch.setattr(RunManager, "start", refuse)
    under = env.client("under@example.com", role="editor")  # clearance O, project graded R
    resp = under.post(f"{BETA}/runs", json={"kind": "build"})
    assert resp.status_code == 409 and resp.json()["error"] == "run_active"
    assert SENTINEL not in resp.text
    cleared = env.client("cl@example.com", role="editor")
    _clear(env, "cl@example.com", "R")
    again = cleared.post(f"{BETA}/runs", json={"kind": "build"})
    assert again.status_code == 409 and SENTINEL in again.text
