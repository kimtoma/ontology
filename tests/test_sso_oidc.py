# SPDX-License-Identifier: MIT
"""Single sign-on with OpenID Connect: settings, the flow state, the refusals, the finishing
step, the finishing page, password-login-off and the off modes. No network: a fake IdP
answers discovery, JWKS and the token endpoint through an ``httpx.MockTransport``."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from ontology.config import Settings
from ontology.store import accounts as acc
from ontology.store.accounts import Accounts
from ontology.store.db import Store
from ontology.web import app as web
from ontology.web import auth as auth_mod
from ontology.web import sso as sso_mod
from ontology.web.runs import RunManager

ISSUER = "https://idp.example.com"
CLIENT_ID = "onto-client"
SECRET = "client-secret-value-xyz"
PUBLIC = "https://onto.example.com"
KID = "key-1"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
LOGIN_ERROR = "/ui/login?error=sso"
SESSION = "__Host-onto_session"


def _jwk(key, kid=KID) -> dict:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {**jwk, "kid": kid, "use": "sig", "alg": "RS256"}


class FakeIdP:
    """Discovery, JWKS and token endpoint of one IdP."""

    def __init__(self) -> None:
        self.issuer_in_doc = ISSUER
        self.id_token = ""
        self.token_status = 200
        self.token_body: dict | None = None
        self.keys = [_jwk(KEY)]
        self.requests: list[httpx.Request] = []
        self.challenge = ""
        self.fetches = {"jwks": 0, "discovery": 0}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            self.fetches["discovery"] += 1
            return httpx.Response(
                200,
                json={
                    "issuer": self.issuer_in_doc,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/jwks",
                },
            )
        if path == "/jwks":
            self.fetches["jwks"] += 1
            return httpx.Response(200, json={"keys": self.keys})
        if path == "/token":
            form = parse_qs(request.content.decode())
            verifier = form["code_verifier"][0]
            digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            if digest.rstrip(b"=").decode() != self.challenge:
                return httpx.Response(400, json={"error": "invalid_grant"})
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "server_error"})
            return httpx.Response(200, json=self.token_body or {"id_token": self.id_token})
        return httpx.Response(404)


class Env:
    def __init__(self, client, settings, accounts, idp, caplog):
        self.client, self.settings, self.accounts = client, settings, accounts
        self.idp, self.caplog = idp, caplog

    def start(self, next_=None):
        url = "/api/auth/sso/start" + (f"?next={next_}" if next_ is not None else "")
        resp = self.client.get(url)
        assert resp.status_code == 303, resp.text
        query = parse_qs(urlsplit(resp.headers["location"]).query)
        self.idp.challenge = query["code_challenge"][0]
        return resp, query

    def token(self, nonce, *, claims=None, key=KEY, alg="RS256", kid=KID, secret=None) -> str:
        now = int(time.time())
        body = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "sub-1",
            "email": "kim@example.com",
            "email_verified": True,
            "name": "Kim",
            "nonce": nonce,
            "iat": now,
            "exp": now + 300,
        }
        for k, v in (claims or {}).items():
            if v is None:
                body.pop(k, None)
            else:
                body[k] = v
        if alg == "none":
            return jwt.encode(body, None, algorithm="none", headers={"kid": kid})
        if alg == "HS256":
            return jwt.encode(body, secret, algorithm="HS256", headers={"kid": kid})
        return jwt.encode(body, key, algorithm=alg, headers={"kid": kid})

    def login(
        self,
        *,
        claims=None,
        key=KEY,
        alg="RS256",
        kid=KID,
        secret=None,
        state=None,
        nonce=None,
        next_=None,
        params=None,
    ):
        _, query = self.start(next_)
        self.idp.id_token = self.token(
            nonce if nonce is not None else query["nonce"][0],
            claims=claims,
            key=key,
            alg=alg,
            kid=kid,
            secret=secret,
        )
        q = {"code": "the-code", "state": state if state is not None else query["state"][0]}
        q.update(params or {})
        return self.client.get("/api/auth/sso/callback", params=q)

    def audit(self, action="login_failed"):
        return self.accounts.list_audit(action=action)

    def refused(self, resp, reason):
        assert resp.status_code == 303, resp.text
        assert resp.headers["location"] == LOGIN_ERROR
        cookies = "; ".join(v for k, v in resp.headers.multi_items() if k.lower() == "set-cookie")
        assert SESSION not in cookies or f'{SESSION}=""' in cookies
        assert self.client.get("/api/auth/me").json()["authenticated"] is False
        rows = self.audit()
        assert rows, "no login_failed audit row"
        detail = rows[0]["detail"]
        assert detail["method"] == "oidc" and detail["reason"] == reason, detail


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(acc, "PBKDF2_ROUNDS", 1000)
    monkeypatch.setattr(acc, "_DUMMY_HASH", None)
    monkeypatch.setattr(auth_mod, "FAIL_DELAY_S", 0.0)


def _make(isolated_env, monkeypatch, caplog, **extra):
    idp = FakeIdP()
    monkeypatch.setattr(sso_mod, "HTTP_TRANSPORT", httpx.MockTransport(idp.handler))
    env = {
        "ONTOLOGY_AUTH": "accounts",
        "ONTOLOGY_SSO": "oidc",
        "ONTOLOGY_PUBLIC_URL": PUBLIC,
        "ONTOLOGY_OIDC_ISSUER": ISSUER,
        "ONTOLOGY_OIDC_CLIENT_ID": CLIENT_ID,
        "ONTOLOGY_OIDC_CLIENT_SECRET": SECRET,
        "ONTOLOGY_SSO_DOMAINS": "example.com",
        **extra,
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    settings = Settings.from_env()
    app = web.create_app(settings, runs=RunManager(settings, jobs=dict))
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    accounts = Accounts(Store.for_home(settings.home))
    caplog.set_level(logging.DEBUG)
    return Env(client, settings, accounts, idp, caplog)


@pytest.fixture
def env(isolated_env, monkeypatch, caplog):
    return _make(isolated_env, monkeypatch, caplog)


# --- settings ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"ONTOLOGY_AUTH": "off"}, "ONTOLOGY_SSO needs ONTOLOGY_AUTH=accounts"),
        ({"ONTOLOGY_PUBLIC_URL": ""}, "ONTOLOGY_PUBLIC_URL"),
        ({"ONTOLOGY_PUBLIC_URL": "http://onto.example.com"}, "ONTOLOGY_PUBLIC_URL"),
        ({"ONTOLOGY_SSO": "sso"}, "ONTOLOGY_SSO"),
        ({"ONTOLOGY_OIDC_ISSUER": ""}, "ONTOLOGY_OIDC_ISSUER"),
        ({"ONTOLOGY_OIDC_ISSUER": "http://idp.example.com"}, "ONTOLOGY_OIDC_ISSUER"),
        ({"ONTOLOGY_OIDC_ISSUER": "https://idp.example.com/?x=1"}, "ONTOLOGY_OIDC_ISSUER"),
        ({"ONTOLOGY_OIDC_CLIENT_ID": ""}, "ONTOLOGY_OIDC_CLIENT_ID"),
        ({"ONTOLOGY_OIDC_CLIENT_SECRET": ""}, "ONTOLOGY_OIDC_CLIENT_SECRET"),
        ({"ONTOLOGY_OIDC_SCOPES": "email profile"}, "ONTOLOGY_OIDC_SCOPES"),
        ({"ONTOLOGY_PASSWORD_LOGIN": "maybe"}, "ONTOLOGY_PASSWORD_LOGIN"),
        ({"ONTOLOGY_SSO": "saml"}, "ONTOLOGY_SAML_IDP_METADATA"),
    ],
)
def test_sso_settings_are_validated(isolated_env, monkeypatch, caplog, changes, match):
    with pytest.raises(ValueError, match=match):
        _make(isolated_env, monkeypatch, caplog, **changes)


def test_password_login_off_needs_sso(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_AUTH", "accounts")
    monkeypatch.setenv("ONTOLOGY_PASSWORD_LOGIN", "off")
    with pytest.raises(ValueError, match="ONTOLOGY_PASSWORD_LOGIN"):
        Settings.from_env()


def test_settings_values_and_secret_hidden(env):
    s = env.settings
    assert s.sso_enabled and s.oidc_issuer == ISSUER and s.sso_domains == ("example.com",)
    assert s.oidc_scopes == "openid email profile" and s.password_login
    assert SECRET not in repr(s)


def test_http_is_accepted_on_localhost(isolated_env, monkeypatch, caplog):
    e = _make(
        isolated_env,
        monkeypatch,
        caplog,
        ONTOLOGY_PUBLIC_URL="http://127.0.0.1:7800",
        ONTOLOGY_OIDC_ISSUER="http://localhost:8080/realms/x",
    )
    assert e.settings.oidc_issuer == "http://localhost:8080/realms/x"


def test_settings_api_never_prints_the_secret(env):
    from ontology.config import INTERNAL_HEADER, derived_key

    headers = {INTERNAL_HEADER: derived_key(env.settings, "local")}
    for path in ("/api/settings", "/api/status", "/api/auth/me"):
        resp = env.client.get(path, headers=headers)
        assert resp.status_code == 200, path
        assert SECRET not in resp.text


# --- helpers ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/ui/p/x?tab=1", "/ui/p/x?tab=1"),
        ("/ui/", "/ui/"),
        ("/ui", "/ui"),
        ("/api/users", "/ui/"),
        ("//evil.example.com/ui/", "/ui/"),
        ("https://evil.example.com/ui/", "/ui/"),
        ("/\\evil.example.com", "/ui/"),
        ("/ui/../api/users", "/ui/"),
        ("/ui/%2e%2e/api/users", "/ui/"),
        ("/uix", "/ui/"),
        ("ui/", "/ui/"),
        ("/ui/a b", "/ui/"),
        ("/ui/\r\nx", "/ui/"),
        ("", "/ui/"),
        (None, "/ui/"),
    ],
)
def test_next_only_under_ui(raw, expected):
    assert sso_mod.safe_next(raw) == expected


def test_domain_match_is_exact():
    allowed = ("example.com",)
    assert sso_mod.domain_allowed("a@example.com", allowed)
    assert sso_mod.domain_allowed("A@EXAMPLE.COM", allowed)
    assert not sso_mod.domain_allowed("a@evil-example.com", allowed)
    assert not sso_mod.domain_allowed("a@sub.example.com", allowed)
    assert not sso_mod.domain_allowed("a@example.com.evil.io", allowed)
    assert not sso_mod.domain_allowed("a@example.com", ())


# --- happy paths ------------------------------------------------------------------------


def test_start_redirects_with_pkce_state_and_nonce(env):
    resp, query = env.start()
    loc = urlsplit(resp.headers["location"])
    assert f"{loc.scheme}://{loc.netloc}{loc.path}" == f"{ISSUER}/authorize"
    assert query["response_type"] == ["code"] and query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [f"{PUBLIC}/api/auth/sso/callback"]
    assert query["code_challenge_method"] == ["S256"] and query["scope"] == ["openid email profile"]
    assert len(query["state"][0]) >= 32 and len(query["nonce"][0]) >= 32
    cookie = resp.headers["set-cookie"].lower()
    assert "__host-onto_sso=" in cookie and "samesite=lax" in cookie and "httponly" in cookie
    assert "secure" in cookie and "path=/" in cookie
    # only the hash of the state is stored
    raw_state = query["state"][0]
    with env.accounts.store._conn() as conn:
        rows = conn.execute("SELECT id_hash, data_json FROM sso_states").fetchall()
    assert len(rows) == 1 and raw_state not in rows[0]["id_hash"]
    assert query["nonce"][0] in rows[0]["data_json"]  # server side only


def test_existing_user_is_linked_and_signed_in(env):
    user = env.accounts.create_user("kim@example.com", name="Kim")
    resp = env.login(next_="/ui/p/demo")
    assert resp.status_code == 200, resp.text
    assert SESSION in resp.headers["set-cookie"]
    assert "samesite=strict" in resp.headers["set-cookie"].lower()
    assert 'http-equiv="refresh" content="0;url=/ui/p/demo"' in resp.text
    assert "script" not in resp.text.lower()
    csp = resp.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert resp.headers["cache-control"] == "no-store"
    linked = env.accounts.get(user.id)
    assert (linked.sso_issuer, linked.sso_subject) == (ISSUER, "sub-1")
    me = env.client.get("/api/auth/me").json()
    assert me["authenticated"] and me["user"]["email"] == "kim@example.com"
    ok = env.audit("login_ok")[0]
    assert ok["detail"]["method"] == "oidc"
    # the binding cookie is cleared with the answer
    assert "__host-onto_sso=" in resp.headers["set-cookie"].lower()


def test_second_login_matches_the_subject_after_the_email_changed(env):
    user = env.accounts.create_user("kim@example.com")
    assert env.login().status_code == 200
    env.client.cookies.clear()
    resp = env.login(claims={"email": "kim.renamed@example.com"})
    assert resp.status_code == 200, resp.text
    me = env.client.get("/api/auth/me").json()
    assert me["user"]["id"] == user.id
    assert env.accounts.by_email("kim.renamed@example.com") is None


def test_new_user_is_created_only_for_an_allowed_domain(env):
    resp = env.login(claims={"sub": "new-1", "email": "New.Person@Example.com", "name": "New"})
    assert resp.status_code == 200, resp.text
    user = env.accounts.by_email("new.person@example.com")
    assert user is not None and user.name == "New"
    assert user.clearance == "O" and not user.is_admin and not user.has_password
    assert env.accounts.projects_of(user.id) == []
    assert (user.sso_issuer, user.sso_subject) == (ISSUER, "new-1")
    created = env.audit("user.create")[0]
    assert created["detail"]["via"] == "sso"
    assert env.client.get("/api/auth/me").json()["user"]["id"] == user.id


def test_next_is_honoured_only_under_ui(env):
    env.accounts.create_user("kim@example.com")
    resp = env.login(next_="//evil.example.com/ui/")
    assert resp.status_code == 200
    assert 'content="0;url=/ui/"' in resp.text and "evil" not in resp.text


def test_the_token_endpoint_gets_the_pkce_verifier_and_basic_credentials(env):
    env.accounts.create_user("kim@example.com")
    assert env.login().status_code == 200
    token_request = next(r for r in env.idp.requests if r.url.path == "/token")
    assert token_request.headers["authorization"].startswith("Basic ")
    form = parse_qs(token_request.content.decode())
    assert form["grant_type"] == ["authorization_code"] and form["code"] == ["the-code"]
    assert form["redirect_uri"] == [f"{PUBLIC}/api/auth/sso/callback"]
    assert "client_secret" not in form


def test_discovery_and_jwks_are_cached_and_an_unknown_kid_refreshes_once(env):
    env.accounts.create_user("kim@example.com")
    env.accounts.create_user("lee@example.com")
    assert env.login().status_code == 200
    env.client.cookies.clear()
    assert env.login(claims={"sub": "s2", "email": "lee@example.com"}).status_code == 200
    assert env.idp.fetches == {"discovery": 1, "jwks": 1}
    env.client.cookies.clear()
    env.idp.keys = [_jwk(KEY), _jwk(OTHER_KEY, "key-2")]  # rotation
    resp = env.login(claims={"sub": "s3", "email": "kim@example.com"}, key=OTHER_KEY, kid="key-2")
    assert resp.status_code == 303  # kim is linked to sub-1: identity_conflict, key was fine
    assert env.idp.fetches["jwks"] == 2
    env.client.cookies.clear()
    env.login(key=OTHER_KEY, kid="no-such-kid")
    assert env.idp.fetches["jwks"] == 3  # one forced refresh, then refused


# --- refusals ---------------------------------------------------------------------------


def test_bad_signature(env):
    env.accounts.create_user("kim@example.com")
    env.refused(env.login(key=OTHER_KEY), "id_token_signature")


def test_alg_none(env):
    env.accounts.create_user("kim@example.com")
    env.refused(env.login(alg="none"), "id_token_alg")


def test_hs256_signed_with_the_client_secret(env):
    env.accounts.create_user("kim@example.com")
    env.refused(env.login(alg="HS256", secret=SECRET), "id_token_alg")


def test_hs256_signed_with_the_public_key_text(env):
    env.accounts.create_user("kim@example.com")
    env.refused(env.login(alg="HS256", secret=_jwk(KEY)["n"]), "id_token_alg")


@pytest.mark.parametrize(
    ("claims", "reason"),
    [
        ({"iss": "https://evil.example.com"}, "id_token_iss"),
        ({"iss": ISSUER + "/"}, "id_token_iss"),
        ({"iss": None}, "id_token_invalid"),
        ({"aud": "someone-else"}, "id_token_aud"),
        ({"aud": ["someone-else"]}, "id_token_aud"),
        ({"aud": [CLIENT_ID, "other"]}, "id_token_azp"),
        ({"aud": CLIENT_ID, "azp": "other"}, "id_token_azp"),
        ({"exp": int(time.time()) - 3600}, "id_token_expired"),
        ({"exp": None}, "id_token_invalid"),
        ({"iat": int(time.time()) + 3600, "exp": int(time.time()) + 7200}, "id_token_iat"),
        ({"iat": None}, "id_token_invalid"),
        ({"nonce": "not-the-nonce"}, "id_token_nonce"),
        ({"nonce": None}, "id_token_nonce"),
        ({"sub": None}, "id_token_invalid"),
        ({"sub": ""}, "id_token_sub"),
    ],
)
def test_claim_refusals(env, claims, reason):
    env.accounts.create_user("kim@example.com")
    env.refused(env.login(claims=claims), reason)
    assert env.accounts.by_email("kim@example.com").sso_subject is None  # nothing was linked


def test_the_nonce_of_another_flow_is_refused(env):
    env.accounts.create_user("kim@example.com")
    _, other = env.start()
    env.client.cookies.clear()
    env.refused(env.login(nonce=other["nonce"][0]), "id_token_nonce")


def test_azp_matching_with_several_audiences_is_accepted(env):
    env.accounts.create_user("kim@example.com")
    resp = env.login(claims={"aud": [CLIENT_ID, "other"], "azp": CLIENT_ID})
    assert resp.status_code == 200


def test_unknown_state(env):
    env.accounts.create_user("kim@example.com")
    env.refused(env.login(state="unknown-state-value"), "state")
    env.refused(env.login(state=""), "state")


def test_state_cannot_be_reused(env):
    env.accounts.create_user("kim@example.com")
    _, query = env.start()
    env.idp.id_token = env.token(query["nonce"][0])
    params = {"code": "c", "state": query["state"][0]}
    assert env.client.get("/api/auth/sso/callback", params=params).status_code == 200
    env.client.cookies.clear()
    again = env.client.get("/api/auth/sso/callback", params=params)
    env.refused(again, "state")


def test_a_failed_attempt_uses_the_state_up(env):
    env.accounts.create_user("kim@example.com")
    _, query = env.start()
    env.idp.id_token = env.token(query["nonce"][0], key=OTHER_KEY)
    params = {"code": "c", "state": query["state"][0]}
    assert env.client.get("/api/auth/sso/callback", params=params).status_code == 303
    env.idp.id_token = env.token(query["nonce"][0])
    again = env.client.get("/api/auth/sso/callback", params=params)
    env.refused(again, "state")


def test_expired_state(env):
    env.accounts.create_user("kim@example.com")
    _, query = env.start()
    with env.accounts.store._conn() as conn:
        conn.execute("UPDATE sso_states SET expires_at = '2000-01-01T00:00:00Z'")
    env.idp.id_token = env.token(query["nonce"][0])
    resp = env.client.get(
        "/api/auth/sso/callback", params={"code": "c", "state": query["state"][0]}
    )
    env.refused(resp, "state")


def test_a_callback_from_another_browser_is_refused(env):
    """Login CSRF: the state is bound to the browser that started the sign-in."""
    env.accounts.create_user("kim@example.com")
    _, query = env.start()
    env.idp.id_token = env.token(query["nonce"][0])
    env.client.cookies.clear()  # the victim's browser never started it
    resp = env.client.get(
        "/api/auth/sso/callback", params={"code": "c", "state": query["state"][0]}
    )
    env.refused(resp, "binding")


def test_a_wrong_binding_cookie_is_refused(env):
    env.accounts.create_user("kim@example.com")
    _, query = env.start()
    env.idp.id_token = env.token(query["nonce"][0])
    env.client.cookies.clear()
    env.client.cookies.set("__Host-onto_sso", "forged-value", domain="testserver")
    resp = env.client.get(
        "/api/auth/sso/callback", params={"code": "c", "state": query["state"][0]}
    )
    env.refused(resp, "binding")


@pytest.mark.parametrize("claims", [{"email_verified": False}, {"email_verified": None}])
def test_email_must_be_verified(env, claims):
    env.accounts.create_user("kim@example.com")
    env.refused(env.login(claims=claims), "email_unverified")


@pytest.mark.parametrize("value", ["true", 1, "yes"])
def test_email_verified_must_be_the_boolean_true(env, value):
    env.accounts.create_user("kim@example.com")
    env.refused(env.login(claims={"email_verified": value}), "email_unverified")


def test_email_claim_is_required(env):
    env.refused(env.login(claims={"email": None}), "no_email")


def test_domain_not_allowed_creates_nothing(env):
    resp = env.login(claims={"sub": "x", "email": "someone@other.org"})
    env.refused(resp, "no_account")
    assert env.accounts.by_email("someone@other.org") is None


def test_lookalike_domain_creates_nothing(env):
    resp = env.login(claims={"sub": "x", "email": "someone@evil-example.com"})
    env.refused(resp, "no_account")
    assert env.accounts.by_email("someone@evil-example.com") is None


def test_no_domains_means_no_automatic_creation(isolated_env, monkeypatch, caplog):
    e = _make(isolated_env, monkeypatch, caplog, ONTOLOGY_SSO_DOMAINS="")
    e.refused(e.login(claims={"sub": "x", "email": "new@example.com"}), "no_account")
    assert e.accounts.by_email("new@example.com") is None


def test_disabled_user_by_email_and_by_subject(env):
    user = env.accounts.create_user("kim@example.com")
    env.accounts.disable(user.id)
    env.refused(env.login(), "disabled")
    env.accounts.enable(user.id)
    assert env.login().status_code == 200  # linked now
    env.client.cookies.clear()
    env.accounts.disable(user.id)
    env.refused(env.login(), "disabled")


def test_an_existing_account_linked_to_another_subject_is_not_relinked(env):
    user = env.accounts.create_user("kim@example.com")
    assert env.login().status_code == 200
    env.client.cookies.clear()
    env.refused(env.login(claims={"sub": "someone-else"}), "identity_conflict")
    assert env.accounts.get(user.id).sso_subject == "sub-1"


def test_a_subject_linked_to_another_account_is_not_taken_over(env):
    a = env.accounts.create_user("a@example.com")
    b = env.accounts.create_user("b@example.com")
    env.accounts.link_sso(a.id, ISSUER, "shared-sub")
    # the subject finds A even though the IdP now says B's address: B is not touched
    resp = env.login(claims={"sub": "shared-sub", "email": "b@example.com"})
    assert resp.status_code == 200
    assert env.client.get("/api/auth/me").json()["user"]["id"] == a.id
    assert env.accounts.get(b.id).sso_subject is None
    with pytest.raises(acc.AccountError) as exc:
        env.accounts.link_sso(b.id, ISSUER, "shared-sub")
    assert exc.value.code == "sso_identity_taken"


def test_the_link_race_is_refused(env, monkeypatch):
    """The subject is linked elsewhere between the lookup and the link."""
    a = env.accounts.create_user("a@example.com")
    env.accounts.create_user("b@example.com")
    env.accounts.link_sso(a.id, ISSUER, "shared-sub")
    real = Accounts.by_sso
    monkeypatch.setattr(Accounts, "by_sso", lambda self, i, s: None)
    resp = env.login(claims={"sub": "shared-sub", "email": "b@example.com"})
    monkeypatch.setattr(Accounts, "by_sso", real)
    env.refused(resp, "identity_conflict")


def test_token_endpoint_error(env):
    env.accounts.create_user("kim@example.com")
    env.idp.token_status = 500
    env.refused(env.login(), "token_endpoint")


def test_token_endpoint_without_an_id_token(env):
    env.accounts.create_user("kim@example.com")
    env.idp.token_body = {"access_token": "x"}
    env.refused(env.login(), "token_endpoint")


def test_discovery_issuer_mismatch(env):
    env.accounts.create_user("kim@example.com")
    env.idp.issuer_in_doc = "https://evil.example.com"
    resp = env.client.get("/api/auth/sso/start")
    assert resp.status_code == 303 and resp.headers["location"] == LOGIN_ERROR
    row = env.audit()[0]
    assert row["detail"]["reason"] == "discovery_issuer"
    assert env.accounts.sso_live_states() == 0


def test_idp_error_parameter(env):
    env.accounts.create_user("kim@example.com")
    _, query = env.start()
    resp = env.client.get(
        "/api/auth/sso/callback",
        params={"error": "access_denied", "error_description": "no", "state": query["state"][0]},
    )
    env.refused(resp, "idp_error")


def test_missing_code(env):
    _, query = env.start()
    resp = env.client.get("/api/auth/sso/callback", params={"state": query["state"][0]})
    env.refused(resp, "no_code")


# --- rate limits ------------------------------------------------------------------------


def test_start_is_rate_limited(env):
    for _ in range(auth_mod.SSO_START_LIMIT):
        assert env.client.get("/api/auth/sso/start").status_code == 303
    resp = env.client.get("/api/auth/sso/start")
    assert resp.status_code == 429 and "Retry-After" in resp.headers


def test_callback_failures_are_rate_limited(env):
    for _ in range(auth_mod.LOGIN_IP_LIMIT):
        assert env.client.get("/api/auth/sso/callback?state=x&code=y").status_code == 303
    assert env.client.get("/api/auth/sso/callback?state=x&code=y").status_code == 429


# --- me ---------------------------------------------------------------------------------


def test_me_carries_sso_when_on_even_signed_out(env):
    body = env.client.get("/api/auth/me").json()
    assert body["sso"] == {"enabled": True, "label": ""}
    assert body["password_login"] is True


def test_me_label(isolated_env, monkeypatch, caplog):
    e = _make(isolated_env, monkeypatch, caplog, ONTOLOGY_SSO_LABEL="Sign in with Okta")
    assert e.client.get("/api/auth/me").json()["sso"]["label"] == "Sign in with Okta"


# --- password login off -----------------------------------------------------------------


@pytest.fixture
def no_password(isolated_env, monkeypatch, caplog):
    return _make(isolated_env, monkeypatch, caplog, ONTOLOGY_PASSWORD_LOGIN="off")


def test_password_login_off_answers_409(no_password):
    c = no_password.client
    user = no_password.accounts.create_user("kim@example.com", password="correct horse battery")
    raw, _ = no_password.accounts.issue_token(user.id, "invite")
    cases = [
        c.post("/api/auth/login", json={"email": "kim@example.com", "password": "x"}),
        c.post("/api/auth/magic-link", json={"email": "kim@example.com"}),
        c.get("/auth/magic/whatever"),
        c.post("/api/auth/magic", json={"token": "x"}),
        c.post("/api/auth/accept-invite", json={"token": raw, "password": "correct horse battery"}),
        c.post("/api/auth/password", json={"new": "correct horse battery 2"}),
    ]
    for resp in cases:
        assert resp.status_code == 409, resp.request.url
        assert resp.json()["error"] == "password_login_off"
    # the invitation was not used
    assert no_password.accounts.peek_token(raw, ("invite",)) is not None
    body = c.get("/api/auth/me").json()
    assert body["password_login"] is False and body["magic_link_enabled"] is False


def test_password_login_off_leaves_sso_and_the_cli_working(no_password):
    no_password.accounts.create_user("kim@example.com")
    assert no_password.login().status_code == 200
    from typer.testing import CliRunner

    from ontology.cli import app as cli_app

    out = CliRunner().invoke(cli_app, ["user", "create", "cli-made@example.com"])
    # the CLI talks to a running service; without one it fails to connect, never 409
    assert "password_login_off" not in out.output


def test_password_login_on_is_unchanged(env):
    env.accounts.create_user("kim@example.com", password="correct horse battery")
    resp = env.client.post(
        "/api/auth/login", json={"email": "kim@example.com", "password": "correct horse battery"}
    )
    assert resp.status_code == 200


def test_users_list_marks_sso_linked_users_without_the_identity(env):
    kim = env.accounts.create_user("kim@example.com", name="Kim", is_admin=True)
    env.accounts.allow_sso_link(kim.id)  # an administrator links only with the permission
    env.accounts.create_user("lee@example.com", name="Lee")
    assert env.login().status_code == 200
    resp = env.client.get("/api/users")
    rows = {u["email"]: u for u in resp.json()["users"]}
    assert rows["kim@example.com"]["sso"] is True
    assert rows["lee@example.com"]["sso"] is False
    assert "sub-1" not in resp.text and ISSUER not in resp.text and "sso_subject" not in resp.text


# --- off modes --------------------------------------------------------------------------


def test_sso_off_routes_are_unknown_and_me_has_no_sso_key(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_AUTH", "accounts")
    settings = Settings.from_env()
    client = TestClient(web.create_app(settings, runs=RunManager(settings, jobs=dict)))
    for path in ("/api/auth/sso/start", "/api/auth/sso/callback"):
        resp = client.get(path)
        assert resp.status_code == 404 and resp.json()["error"] == "sso_off"
    me = client.get("/api/auth/me").json()
    assert "sso" not in me and "password_login" not in me


def test_users_json_has_no_sso_key_when_sso_is_off(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_AUTH", "accounts")
    settings = Settings.from_env()
    Accounts(Store.for_home(settings.home)).create_user(
        "a@example.com", password="correct horse battery", is_admin=True
    )
    client = TestClient(web.create_app(settings, runs=RunManager(settings, jobs=dict)))
    resp = client.post(
        "/api/auth/login", json={"email": "a@example.com", "password": "correct horse battery"}
    )
    assert resp.status_code == 200, resp.text
    users = client.get("/api/users").json()["users"]
    assert users and all("sso" not in u for u in users)


def test_accounts_off_is_unchanged(isolated_env, monkeypatch):
    settings = Settings.from_env()
    client = TestClient(web.create_app(settings, runs=RunManager(settings, jobs=dict)))
    assert client.get("/api/auth/sso/start").status_code == 404
    me = client.get("/api/auth/me").json()
    assert me["auth"] == "off" and "sso" not in me and "password_login" not in me


def test_saml_mode_has_no_provider_yet(isolated_env, monkeypatch, caplog, tmp_path):
    meta = tmp_path / "idp.xml"
    meta.write_text("<x/>")
    e = _make(
        isolated_env,
        monkeypatch,
        caplog,
        ONTOLOGY_SSO="saml",
        ONTOLOGY_SAML_IDP_METADATA=str(meta),
    )
    assert e.client.get("/api/auth/sso/start").status_code == 503
    assert e.client.get("/api/auth/me").json()["sso"]["enabled"] is False


# --- secrets in logs and bodies ---------------------------------------------------------


def test_no_secret_code_or_token_in_logs_or_bodies(env):
    env.accounts.create_user("kim@example.com")
    ok = env.login(key=OTHER_KEY)  # a refusal logs a line
    token = env.idp.id_token
    bodies = ok.text
    env.client.cookies.clear()
    env.refused_text = bodies
    resp = env.login()  # a success
    bodies += resp.text
    logs = "\n".join(
        r.getMessage() for r in env.caplog.records if not r.name.startswith("httpx2")
    )  # (httpx2 is the test client's own log of the URLs it fetched)
    rows = json.dumps(env.accounts.list_audit(limit=100), default=str)
    for secret in (SECRET, "the-code", token, env.idp.id_token):
        assert secret not in logs
        assert secret not in bodies
        assert secret not in rows
    assert any("sso sign-in refused" in r.getMessage() for r in env.caplog.records)


def test_access_log_drops_the_callback_query():
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", "/api/auth/sso/callback?code=abc&state=def", "1.1", 303),
        None,
    )
    auth_mod.RedactMagicLinks().filter(record)
    line = record.getMessage()
    assert "abc" not in line and "def" not in line and "/api/auth/sso/callback?***" in line


def test_an_issuer_with_a_trailing_slash_is_matched_exactly(isolated_env, monkeypatch, caplog):
    """Some IdPs (Auth0) have an issuer ending in ``/``: it must match as configured."""
    import tests.test_sso_oidc as me

    monkeypatch.setattr(me, "ISSUER", ISSUER + "/")
    e = _make(isolated_env, monkeypatch, caplog, ONTOLOGY_OIDC_ISSUER=ISSUER + "/")
    e.idp.issuer_in_doc = ISSUER + "/"
    e.accounts.create_user("kim@example.com")
    resp = e.login(claims={"iss": ISSUER + "/"})
    assert resp.status_code == 200, resp.text
    discovery = next(r for r in e.idp.requests if "openid-configuration" in r.url.path)
    assert discovery.url.path == "/.well-known/openid-configuration"
    assert e.accounts.by_email("kim@example.com").sso_issuer == ISSUER + "/"


# --- M2: linking an identity to an existing account ----------------------------------------


def test_admin_accounts_are_never_linked_automatically(env):
    admin = env.accounts.create_user("kim@example.com", is_admin=True)
    env.refused(env.login(), "admin_link_not_allowed")
    after = env.accounts.get(admin.id)
    assert after.sso_subject is None and after.is_admin


def test_allow_link_lets_an_admin_link_once_then_is_consumed(env):
    admin = env.accounts.create_user("kim@example.com", is_admin=True)
    assert env.accounts.allow_sso_link(admin.id).sso_link_allowed is True
    assert env.login().status_code == 200
    linked = env.accounts.get(admin.id)
    assert (linked.sso_issuer, linked.sso_subject) == (ISSUER, "sub-1")
    assert linked.sso_link_allowed is False  # consumed by the sign-in that used it
    env.client.cookies.clear()
    assert env.accounts.unlink_sso(admin.id).sso_subject is None
    env.refused(env.login(), "admin_link_not_allowed")  # the permission does not come back


def test_a_domain_that_is_not_allowed_never_links(env):
    user = env.accounts.create_user("kim@other.org")
    env.refused(env.login(claims={"email": "kim@other.org"}), "domain_not_allowed")
    assert env.accounts.get(user.id).sso_subject is None
    # not even with the one-time permission
    env.accounts.allow_sso_link(user.id)
    env.refused(env.login(claims={"email": "kim@other.org"}), "domain_not_allowed")
    assert env.accounts.get(user.id).sso_subject is None


def test_no_domains_means_no_linking_either(isolated_env, monkeypatch, caplog):
    e = _make(isolated_env, monkeypatch, caplog, ONTOLOGY_SSO_DOMAINS="")
    user = e.accounts.create_user("kim@example.com")
    e.refused(e.login(), "domain_not_allowed")
    assert e.accounts.get(user.id).sso_subject is None


def test_unlink_clears_the_identity_and_the_next_sign_in_relinks_a_member(env):
    user = env.accounts.create_user("kim@example.com")
    assert env.login().status_code == 200
    unlinked = env.accounts.unlink_sso(user.id)
    assert unlinked.sso_issuer is None and unlinked.sso_subject is None
    env.client.cookies.clear()
    assert env.login(claims={"sub": "sub-2"}).status_code == 200  # non-admin: automatic
    assert env.accounts.get(user.id).sso_subject == "sub-2"
