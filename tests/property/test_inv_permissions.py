# SPDX-License-Identifier: MIT
"""Invariant 4 -- a project viewer cannot write.

(a) The role table (``ontology/web/projects.py``) against an independent oracle, for every
role x permission: a role has a permission iff its rank in ``ROLE_ORDER`` is at least the
rank of the permission's weakest role; unknown roles and unknown permissions have nothing.

(b) Every route of the app with a write method (POST/PUT/PATCH/DELETE), called with
accounts on as a signed-in *viewer* of the project (a member of ``beta`` and of the
default project, so both ``/api/projects/beta/...`` and the ``/api/...`` aliases pass the
membership check), answers a 4xx: never a 2xx/3xx (the write went through) and never a
5xx. The few write-method routes a viewer may call are listed in :data:`VIEWER_ALLOWED`
with the permission that allows them; they are not called (they would query a source
database or a model).

Safety: no request may leave the process. ``AF_INET``/``AF_INET6`` connects and
``subprocess`` are blocked for the whole test, so a route that tried to reach Postgres
or a service would fail (and show up as a 5xx), never touch the shared server.
"""

from __future__ import annotations

import re
import socket
import subprocess

import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st

from ontology.config import Settings
from ontology.store import accounts as acc
from ontology.store.accounts import Accounts
from ontology.store.db import Store
from ontology.web import app as web
from ontology.web import projects as P
from ontology.web.runs import RunManager
from tests.test_permissions import ROUTES as PERMISSION_ROUTES
from tests.test_permissions import _routes

# --- (a) the role table against an oracle ---------------------------------------------------

#: The oracle, written down independently of the code: the rank of each role, and the
#: weakest role of each project permission (docs/GUIDE.md "Roles").
RANK = {"viewer": 0, "reviewer": 1, "editor": 2, "owner": 3}
WEAKEST = {
    **dict.fromkeys(
        (
            "project.read",
            "exports.read",
            "playground.ask",
            "objects.read",
            "logic.read",
            "functions.call",
        ),
        "viewer",
    ),
    **dict.fromkeys(("review.decide", "review.apply", "action.approve"), "reviewer"),
    **dict.fromkeys(
        (
            "sources.write",
            "runs.start",
            "agent.tokens",
            "playground.manage",
            "logic.edit",
            "action.run",
            "workflow.run",
        ),
        "editor",
    ),
    **dict.fromkeys(
        ("project.manage", "members.manage", "audit.read", "objects.manage", "logic.activate"),
        "owner",
    ),
}
#: what a viewer can do: reading, asking the playground, calling functions -- no write
VIEWER_PERMISSIONS = {p for p, r in WEAKEST.items() if r == "viewer"}


def oracle(role: str | None, permission: str) -> bool:
    if role not in RANK or permission not in WEAKEST:
        return False
    return RANK[role] >= RANK[WEAKEST[permission]]


def test_the_table_is_the_oracle():
    assert tuple(sorted(RANK, key=RANK.get)) == P.ROLE_ORDER
    assert WEAKEST == P.PROJECT_PERMISSIONS
    for role in P.ROLE_ORDER:
        expected = [p for p in P.PROJECT_PERMISSIONS if oracle(role, p)]
        assert P.role_permissions(role) == expected, role
        for permission in P.PERMISSIONS:
            assert P.role_allows(role, permission) is oracle(role, permission), (
                role,
                permission,
            )
    # installation permissions belong to no project role
    for permission in P.INSTALLATION_PERMISSIONS:
        assert not any(P.role_allows(r, permission) for r in P.ROLE_ORDER)


ROLES_ANY = st.one_of(st.sampled_from([*P.ROLE_ORDER, None, "", "admin", "Owner"]), st.text())
PERMS_ANY = st.one_of(st.sampled_from(P.PERMISSIONS), st.text())


@given(role=ROLES_ANY, permission=PERMS_ANY, admin=st.booleans())
def test_context_can_matches_the_oracle(role, permission, admin):
    """``ProjectContext.can`` (what ``require`` checks): admins can every project
    permission and every unknown name; otherwise the oracle, for any strings."""
    ctx = P.ProjectContext(store=None, role=role, is_admin=admin)  # type: ignore[arg-type]
    assert P.role_allows(role, permission) is oracle(role, permission)
    assert ctx.can(permission) is (admin or oracle(role, permission))
    perms = set(P.role_permissions(role))
    assert perms == {p for p in WEAKEST if oracle(role, p)}
    if role == "viewer":
        assert perms == VIEWER_PERMISSIONS


# --- (b) every write route refuses a viewer ------------------------------------------------

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

#: Write-method routes any caller reaches (each checks its own credentials): not about
#: project roles. The sign-in routes are for a signed-in user too (logout ends the
#: caller's own session, password changes the caller's own password: test_auth_api.py).
NOT_ROLE_GATED = {
    "/api/auth/login": "sign-in (credentials in the body)",
    "/api/auth/logout": "ends the caller's own session",
    "/api/auth/magic-link": "requests a sign-in link (always 200, no account leak)",
    "/api/auth/magic": "redeems a single-use sign-in link",
    "/api/auth/accept-invite": "redeems a single-use invitation",
    "/api/auth/password": "changes the caller's own password (needs the current one)",
}

#: Write-method routes a viewer may call: (path suffix after the project prefix) -> the
#: viewer permission the route requires. They read (a query, a function evaluation, a
#: spec check) and would reach a source database, the embedder or a chat model, so they
#: are not called here; ``test_viewer_allowed_routes_need_only_viewer_permissions``
#: checks the permission each one names really is a viewer permission.
VIEWER_ALLOWED = {
    "/playground/chat": "playground.ask",
    "/playground/sql": "playground.ask",
    "/playground/sparql": "playground.ask",
    # builds the playground's search index (embeddings): a derived-data write a viewer
    # may start (it reaches the embedder)
    "/playground/index": "playground.ask",
    "/logic/validate": "logic.read",
    "/logic/test": "functions.call",
    "/logic/functions/{name}/test": "functions.call",
    "/logic/functions/{name}/call": "functions.call",
    # route-level objects.read; previewing an action changes nothing (it reads the object)
    "/actions/{name}/preview": "objects.read",
}

PREFIXES = ("/api/projects/{project}", "/api")


def _suffix(path: str) -> str | None:
    for prefix in PREFIXES:
        if path.startswith(prefix + "/"):
            return path[len(prefix) :]
    return None


def _viewer_allowed(path: str) -> bool:
    return _suffix(path) in VIEWER_ALLOWED


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Nothing in this module may open a TCP connection or start a process."""
    real_connect = socket.socket.connect

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6):
            raise ConnectionRefusedError(f"blocked by test_inv_permissions: {address!r}")
        return real_connect(self, address)

    def no_process(*a, **kw):
        raise OSError("blocked by test_inv_permissions: no subprocess")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect)
    monkeypatch.setattr(subprocess, "Popen", no_process)
    monkeypatch.setattr(acc, "PBKDF2_ROUNDS", 1000)
    monkeypatch.setattr(acc, "_DUMMY_HASH", None)
    from ontology.engine import jobs

    monkeypatch.setattr(jobs, "_APPLIED_ENV", jobs._APPLIED_ENV)


class World:
    """Accounts on; ``beta`` with a source, a run and an agent token; a viewer of ``beta``
    and of the default project; an admin."""

    def __init__(self, monkeypatch) -> None:
        monkeypatch.setenv("ONTOLOGY_AUTH", "accounts")
        self.settings = Settings.from_env()
        self.app = web.create_app(self.settings, runs=RunManager(self.settings, jobs=dict))
        self.store = Store.for_home(self.settings.home)
        self.accounts = Accounts(self.store)
        admin = self.accounts.create_user("admin@example.com", is_admin=True)
        self.admin = self._client(admin.id)
        resp = self.admin.post("/api/projects", json={"slug": "beta", "name": "Beta"})
        assert resp.status_code == 201, resp.text
        beta = self.store.project("beta")
        self.viewer_user = self.accounts.create_user("viewer@example.com")
        for project in (beta, self.store.project(self.store.default_project_id)):
            self.accounts.add_member(project.id, self.viewer_user.id, "viewer")
        self.viewer = self._client(self.viewer_user.id)
        # things the paths can name, so a route does not stop at 404 before its check
        beta.add_source(name="docs", kind="documents", locator="/nonexistent/docs")
        self.run_id = beta.create_run(kind="build", source_id=None).id
        tok = self.admin.post("/api/projects/beta/agent/tokens", json={"name": "t"})
        assert tok.status_code == 201, tok.text
        self.token_id = beta.agent_tokens().list_tokens()[0].id
        self.admin_id = admin.id

    def _client(self, user_id: str) -> TestClient:
        c = TestClient(self.app, raise_server_exceptions=False)
        raw, _ = self.accounts.create_session(user_id)
        c.cookies.set("onto_session", raw)
        return c

    def fill(self, path: str, project: str) -> list[str]:
        """Concrete paths for a route template (path parameters filled with things that
        exist where that helps; ``{user_id}`` both as the viewer -- self-promotion -- and
        as the admin)."""
        users = [self.viewer_user.id, self.admin_id] if "{user_id}" in path else [""]
        out = []
        for user in users:
            p = path
            for name, value in (
                ("{project}", project),
                ("{item_id:path}", "un:c1"),
                ("{user_id}", user),
                ("{run_id}", self.run_id),
                ("{token_id}", self.token_id),
                ("{kind}", "function"),
                ("{conversation_id}", "0" * 32),
                ("{type_name}", "term-x"),
            ):
                p = p.replace(name, value)
            if p.endswith("/sources/{name}"):
                p = p.replace("{name}", "docs")
            out.append(re.sub(r"\{[^}]+\}", "x1", p))
        return out


LOGIC_SPEC = {
    "kind": "function",
    "name": "f1",
    "object_type": "x",
    "returns": "number",
    "expr": "1",
}

#: A valid body per write route (by method and the path template after the project
#: prefix, or the whole path outside it), so a route answers what it would to a real
#: request -- not only the 400/422 of ``{}``. The bodies try escalation where they can.
BODIES: dict[tuple[str, str], list[dict]] = {
    ("POST", "/sources"): [{"name": "docs2", "kind": "documents", "locator": "/nonexistent"}],
    ("POST", "/runs"): [{"kind": k} for k in ("apply", "build", "export", "logic")],
    ("POST", "/review/{item_id:path}/decision"): [{"decision": "acknowledge"}],
    ("POST", "/samples/load"): [{"set": "quickstart"}],
    ("PUT", "/objects/types/{type_name}"): [{"key": "id"}],
    ("POST", "/logic"): [{"spec": LOGIC_SPEC}],
    ("POST", "/logic/{kind}/{name}/status"): [{"status": "retired"}, {"status": "active"}],
    ("POST", "/actions/{name}/submit"): [{"key": "k"}],
    ("POST", "/actions/runs/{run_id}/reject"): [{"note": "n"}],
    ("POST", "/agent/tokens"): [{"name": "t2"}],
    ("PATCH", ""): [{"name": "Beta 2"}],
    ("POST", "/members"): [{"email": "viewer@example.com", "role": "owner"}],
    ("PATCH", "/members/{user_id}"): [{"role": "owner"}],
    ("POST", "/api/projects"): [{"slug": "gamma"}],
    ("POST", "/api/users"): [{"email": "new@example.com", "is_admin": True, "send": False}],
    ("PATCH", "/api/users/{user_id}"): [{"is_admin": True}, {"disabled": True}],
    ("POST", "/api/users/{user_id}/link"): [{"purpose": "magic"}],
    ("PUT", "/api/settings"): [{"chat_model": "x"}],
}


def _bodies(method: str, template: str) -> list[dict]:
    """``{}`` plus the route's valid bodies from :data:`BODIES`."""
    if template.startswith(PREFIXES[0]):
        key = template[len(PREFIXES[0]) :]
    elif template.startswith(PREFIXES[1] + "/") and (method, template) not in BODIES:
        key = template[len(PREFIXES[1]) :]
    else:
        key = template
    return [{}, *BODIES.get((method, key), [])]


def _write_routes(app) -> list[tuple[str, str]]:
    out = []
    for path, methods, _endpoint in _routes(app):
        for method in methods:
            if method in WRITE_METHODS:
                out.append((method, path))
    return sorted(set(out))


def test_viewer_allowed_routes_need_only_viewer_permissions():
    """Each exclusion names a viewer permission, and test_permissions.py's matrix agrees
    for the routes it covers (same suffix, same permission)."""
    for suffix, permission in VIEWER_ALLOWED.items():
        assert P.PROJECT_PERMISSIONS[permission] == "viewer", suffix
    pattern = {
        s: re.compile(re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(s)) + "$") for s in VIEWER_ALLOWED
    }
    for _method, path, _body, permission in PERMISSION_ROUTES:
        for suffix, rx in pattern.items():
            if rx.search(path.split("/projects/beta", 1)[-1]):
                assert permission == VIEWER_ALLOWED[suffix], (path, permission)


def test_no_write_route_succeeds_for_a_viewer(isolated_env, monkeypatch):
    world = World(monkeypatch)
    routes = _write_routes(world.app)
    checked, skipped, failures = 0, [], []
    seen_codes: dict[int, int] = {}
    for method, path in routes:
        if path in NOT_ROLE_GATED or _viewer_allowed(path):
            skipped.append((method, path))
            continue
        for concrete in world.fill(path, "beta"):
            for body in _bodies(method, path):
                resp = world.viewer.request(method, concrete, json=body)
                checked += 1
                seen_codes[resp.status_code] = seen_codes.get(resp.status_code, 0) + 1
                if not 400 <= resp.status_code < 500:
                    failures.append((method, concrete, body, resp.status_code, resp.text[:200]))
    assert failures == [], failures
    # every BODIES entry names a real write route (no typo silently sends only {})
    used = {
        (m, key)
        for m, path in routes
        for key in (path, path.removeprefix(PREFIXES[0]), path.removeprefix(PREFIXES[1]))
    }
    assert set(BODIES) <= used, set(BODIES) - used
    # every route was either called or excluded on purpose
    assert checked >= len(routes) - len(skipped)
    called = {r for r in routes if r not in skipped}
    assert len(called) > 50, called
    excluded = {p for _m, p in skipped}
    assert excluded == set(NOT_ROLE_GATED) | {p for _m, p in routes if _viewer_allowed(p)}, excluded
    # a viewer is mostly told "forbidden"; the rest are 401 (/v1, /ingest, /mcp: not a
    # session's routes), 404 (nothing to act on) or 400/405/422
    assert set(seen_codes) <= {400, 401, 403, 404, 405, 409, 422}, seen_codes
    assert seen_codes.get(403, 0) > 50, seen_codes


def test_viewer_writes_change_nothing(isolated_env, monkeypatch):
    """After every refused write the project looks as before: sources, runs, members,
    tokens, the viewer's own role and admin flag."""
    world = World(monkeypatch)
    beta = world.store.project("beta")

    def state():
        return (
            [s.name for s in beta.list_sources()],
            sorted((r.id, r.status) for r in beta.list_runs()),
            world.accounts.role_of(beta.id, world.viewer_user.id),
            world.accounts.get(world.viewer_user.id).is_admin,
            [(t.id, t.to_dict().get("revoked_at")) for t in beta.agent_tokens().list_tokens()],
            sorted(
                (p.slug, p.name, p.archived_at)
                for p in world.store.list_projects(include_archived=True)
            ),
        )

    before = state()
    for method, path in _write_routes(world.app):
        if path in NOT_ROLE_GATED or _viewer_allowed(path):
            continue
        for concrete in world.fill(path, "beta"):
            for body in _bodies(method, path):
                world.viewer.request(method, concrete, json=body)
    assert state() == before
