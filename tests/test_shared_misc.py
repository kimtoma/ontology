# SPDX-License-Identifier: MIT
"""Shared mode, item 4: the shared directory and its doctor check, the internal key kept in
the store, managed settings, the login rate limiter and SAML replay across nodes, and the
grade-scope markers staying on the node's own disk."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from conftest import PG_PORT, PG_UP
from shared_nodes import drop, make_node, new_schema

from ontology import config, doctor
from ontology.config import Settings

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")


@pytest.fixture
def two(tmp_path, monkeypatch):
    schema = new_schema()
    a = make_node(monkeypatch, tmp_path, schema, "node-a")
    b = make_node(monkeypatch, tmp_path, schema, "node-b")
    try:
        yield a, b
    finally:
        drop(schema)


# --- shared dir ---------------------------------------------------------------------------


def test_uploads_and_reports_live_under_the_shared_dir_but_run_stays_local(two, tmp_path):
    a, b = two
    shared = tmp_path / "shared"
    assert a.settings.uploads_dir == b.settings.uploads_dir == shared / "uploads"
    assert a.settings.reports_dir == shared / "reports"
    assert a.settings.run_dir != b.settings.run_dir  # node-local
    assert not a.settings.run_dir.is_relative_to(shared)
    assert a.settings.logs_dir.is_relative_to(a.settings.home)


def test_sqlite_mode_ignores_the_shared_dir(tmp_path, monkeypatch, isolated_env):
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ONTOLOGY_SHARED_DIR", str(tmp_path / "shared"))
    monkeypatch.delenv("ONTOLOGY_STORE", raising=False)
    s = Settings.from_env()
    assert s.shared_dir is None and s.uploads_dir == tmp_path / "home" / "uploads"
    assert doctor.check_shared_dir(s) is None


def test_doctor_checks_the_shared_dir(two, tmp_path):
    a, _ = two
    (tmp_path / "shared").mkdir(exist_ok=True)
    ok = doctor.check_shared_dir(a.settings)
    assert ok.status == "OK"
    import dataclasses

    missing = dataclasses.replace(a.settings, shared_dir=tmp_path / "nowhere")
    assert doctor.check_shared_dir(missing).status == "FAIL"
    unset = dataclasses.replace(a.settings, shared_dir=None)
    assert doctor.check_shared_dir(unset).status == "WARN"
    # a shared dir that contains <home>/run would serve one node's grade markers to another
    around = dataclasses.replace(a.settings, shared_dir=a.settings.home)
    assert doctor.check_shared_dir(around).status == "FAIL"


def test_grade_scope_markers_are_written_under_the_node_home_not_the_shared_dir(two, tmp_path):
    from ontology import model_route

    a, b = two
    import dataclasses

    routed = dataclasses.replace(a.settings, external_max_grade="S")
    assert routed.model_routing
    with model_route.grade_scope(routed, "R"):
        markers = list((a.settings.run_dir / "grade-scope").iterdir())
        assert len(markers) == 1
        assert not list((tmp_path / "shared").rglob("grade-scope"))
        # the other node sees no marker: its scoped grade stays empty
        assert model_route.scoped_grade(b.settings.home) is None
        assert model_route.scoped_grade(a.settings.home) == "R"


# --- internal key ---------------------------------------------------------------------------


def test_both_nodes_derive_the_same_internal_key(two):
    a, b = two
    config._SECRETS.clear()
    key_a = config.internal_secret(a.settings)
    config._SECRETS.clear()
    key_b = config.internal_secret(b.settings)
    assert key_a == key_b and len(key_a) >= 32
    # each node keeps a 0600 cache copy under its own run/
    for node in (a, b):
        cache = node.settings.run_dir / config.INTERNAL_KEY_FILE
        assert cache.read_bytes().strip() == key_a and (cache.stat().st_mode & 0o077) == 0
    # a local header signed on one node is valid on the other
    assert config.internal_headers(a.settings) == config.internal_headers(b.settings)


# --- managed settings -------------------------------------------------------------------------


def test_settings_are_read_only_in_shared_mode(two):
    a, _ = two
    got = a.client.get("/api/settings")
    assert got.status_code == 200 and got.json()["managed"] is True
    put = a.client.put("/api/settings", json={"chat_provider": "ollama"})
    assert put.status_code == 409 and put.json()["error"] == "managed_settings"
    restart = a.client.post("/api/settings/restart")
    assert restart.status_code == 409 and restart.json()["error"] == "managed_settings"


def test_settings_are_not_managed_on_sqlite(isolated_env, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from ontology.web import app as web
    from ontology.web.runs import RunManager

    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ONTOLOGY_STORE", raising=False)
    settings = Settings.from_env()
    client = TestClient(web.create_app(settings, runs=RunManager(settings, jobs=dict)))
    assert client.get("/api/settings").json()["managed"] is False


# --- rate limiter ----------------------------------------------------------------------------


def test_login_attempts_are_counted_across_nodes(tmp_path, monkeypatch):
    from ontology.web import auth

    schema = new_schema()
    try:
        a = make_node(monkeypatch, tmp_path, schema, "node-a", auth="accounts")
        b = make_node(monkeypatch, tmp_path, schema, "node-b", auth="accounts")
        la = a.app.state.auth.login_ip
        lb = b.app.state.auth.login_ip
        key = "ip:203.0.113.9"
        for _ in range(auth.LOGIN_IP_LIMIT):
            la.hit(key)
        # node B sees node A's failures: it is at the limit too, and reset on one clears both
        assert lb.count(key) == auth.LOGIN_IP_LIMIT and lb.retry_after(key) > 0
        slots = [(lb, key)]
        retry, _ = auth.reserve(slots)
        assert retry > 0
        la.reset(key)
        assert lb.count(key) == 0 and lb.retry_after(key) == 0
        retry, stamp = auth.reserve(slots)
        assert retry == 0 and la.count(key) == 1
        auth.release(slots, stamp)  # a success takes the reservation back
        assert la.count(key) == 0
    finally:
        drop(schema)


def test_limiters_stay_in_memory_on_sqlite():
    from ontology.web.auth import RateLimiter

    limiter = RateLimiter(2, 60)
    limiter.hit("k")
    limiter.hit("k")
    assert limiter.retry_after("k") > 0 and limiter._store is None


# --- SAML replay ---------------------------------------------------------------------------------


def test_a_saml_assertion_used_on_one_node_is_refused_on_the_other(two):
    from ontology.web.saml import SAMLProvider
    from ontology.web.sso import SSOError

    a, b = two
    end = datetime.now(timezone.utc) + timedelta(minutes=5)

    class Bare(SAMLProvider):
        def __init__(self, settings):  # no IdP metadata needed to test the replay memory
            import threading

            self._settings, self._lock, self._seen = settings, threading.Lock(), {}

    pa, pb = Bare(a.settings), Bare(b.settings)
    pa._remember("_assertion-1", end)
    with pytest.raises(SSOError) as err:
        pb._remember("_assertion-1", end)
    assert "replay" in str(err.value)
    with pytest.raises(SSOError):
        pa._remember("_assertion-1", end)
    pb._remember("_assertion-2", end)  # another assertion is fine


def test_the_shared_limit_is_never_looser_than_the_in_memory_one(tmp_path, monkeypatch):
    """The sequence refused at attempt N+1 on one node inline is refused at N+1 (or sooner)
    in shared mode, and an estimate with a fraction counts as the next whole attempt."""
    from ontology.store.db import Store
    from ontology.store.shared import hash_key
    from ontology.web.auth import RateLimiter, release, reserve

    limit = 5

    def refusals(limiter):
        out = []
        for _ in range(limit + 2):
            retry, _stamp = reserve([(limiter, "ip:1.2.3.4")])
            out.append(retry > 0)
        return out

    inline = refusals(RateLimiter(limit, 3600))
    assert inline.index(True) == limit  # refused at attempt N+1

    schema = new_schema()
    try:
        a = make_node(monkeypatch, tmp_path, schema, "node-a", auth="accounts")
        shared = RateLimiter(limit, 3600)
        shared.bind(a.app.state.api.store, "t-sequence")
        assert refusals(shared).index(True) <= limit
        # the previous window held N attempts: a fraction (4.15) must still count as 5
        store: Store = a.app.state.api.store
        window = 10**10  # start 0: the previous window is [-1e10, 0), overlap about 0.83
        far = RateLimiter(limit, window)
        far.bind(store, "t-fraction")
        with store._conn() as conn:
            conn.execute(
                "INSERT INTO rate_windows (key, window_start, count) VALUES (?, ?, ?)",
                (hash_key("t-fraction|k"), -window, limit),
            )
        assert far.retry_after("k") > 0 and far.count("k") == limit
        _ = release
    finally:
        drop(schema)


def test_a_store_error_in_the_shared_limiter_fails_closed():
    from ontology.web.auth import RateLimiter, reserve

    class Broken:
        def rate_count(self, *a, **k):
            raise RuntimeError("store down")

    limiter = RateLimiter(5, 60)
    limiter.bind(Broken(), "x")
    with pytest.raises(RuntimeError):
        reserve([(limiter, "ip:1")])  # never "0 = allowed" on an error
