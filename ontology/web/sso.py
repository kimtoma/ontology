# SPDX-License-Identifier: MIT
"""Single sign-on: the provider interface, the OIDC provider and the shared finishing step.

A provider turns a started sign-in into an IdP redirect (``begin``) and the IdP's answer
into a verified :class:`Identity` (``complete``); :func:`finish` maps that identity to a
user (find by (issuer, subject), else link by e-mail, else create for an allowed domain,
else refuse). The routes (``web/auth.py``) own the flow state, the cookies and the audit.

Everything fails closed: any problem raises :class:`SSOError` with a short reason code
(audit row and one log line; never a token, code, assertion, secret or claim text).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from base64 import urlsafe_b64encode
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import quote, unquote, urlencode, urlsplit, urlunsplit

import httpx
import jwt

from ontology.config import Settings
from ontology.store.accounts import AccountError, Accounts, User, normalize_email

log = logging.getLogger("ontology.sso")

#: Seconds a started sign-in stays valid (single use).
STATE_TTL_S = 600
#: Outstanding started sign-ins allowed at once (a flood of ``start`` cannot grow the store).
STATE_LIVE_MAX = 2000
#: Whole-request timeouts of the calls to the IdP and the largest answer read.
HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)
HTTP_MAX_BYTES = 1024 * 1024
DISCOVERY_TTL_S = 3600.0
JWKS_TTL_S = 600.0
#: Allowed ID token signature algorithms (never ``none``, never HS*).
ID_TOKEN_ALGS = ("RS256", "ES256")
LEEWAY_S = 60
NEXT_MAX = 500
SUBJECT_MAX = 255
#: Tests set this to an ``httpx.MockTransport`` (no network).
HTTP_TRANSPORT: httpx.BaseTransport | None = None


class SSOError(Exception):
    """A refused sign-in. ``reason`` is a short code safe to store and log."""

    def __init__(self, reason: str, *, user_id: str | None = None, email: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.user_id = user_id
        self.email = email


@dataclass(frozen=True)
class Identity:
    """What the IdP vouched for. ``email_verified`` is True only when the IdP said so."""

    issuer: str
    subject: str
    email: str
    email_verified: bool
    name: str = ""


class SSOProvider(Protocol):
    """``begin`` adds what it needs to remember to *data* (stored with the state) and
    returns the IdP URL; ``complete`` gets the callback's query/form parameters and that
    data back and returns a verified identity or raises :class:`SSOError`."""

    kind: str

    def begin(self, state: str, data: dict[str, Any]) -> str: ...

    def complete(self, params: Mapping[str, str], data: dict[str, Any]) -> Identity: ...


# --- helpers ----------------------------------------------------------------------------


def safe_next(raw: str | None, default: str = "/ui/") -> str:
    """*raw* when it is a same-site relative path under ``/ui/``, else *default*."""
    if not raw or len(raw) > NEXT_MAX or not raw.isascii():
        return default
    if any(ord(c) < 0x21 or ord(c) == 0x7F for c in raw) or "\\" in raw:
        return default
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc or not (raw == "/ui" or raw.startswith("/ui/")):
        return default
    decoded = unquote(parts.path)
    if "\\" in decoded or any(seg in ("..", ".") for seg in decoded.split("/")):
        return default
    if not (decoded == "/ui" or decoded.startswith("/ui/")):
        return default
    return urlunsplit(("", "", quote(decoded, safe="/%:@!$&'()*+,;=-._~"), parts.query, ""))


def domain_allowed(email: str, domains: tuple[str, ...]) -> bool:
    """Whether the part after the last ``@`` equals one of *domains* (exact; no suffix
    match, so ``evil-example.com`` is not ``example.com``)."""
    if not domains or "@" not in email:
        return False
    return email.rsplit("@", 1)[1].strip().lower() in domains


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _http_ok_url(url: Any, issuer: str) -> bool:
    """An IdP endpoint: https, or http only when the issuer itself is plain-http local."""
    if not isinstance(url, str) or len(url) > 2000:
        return False
    parts = urlsplit(url)
    if not parts.netloc or parts.fragment:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and urlsplit(issuer).scheme == "http"


# --- OpenID Connect ---------------------------------------------------------------------


class OIDCProvider:
    """Authorization code flow with PKCE (S256), ``state`` and ``nonce`` (kept by the
    caller), discovery and JWKS cached in memory (one forced JWKS refresh on an unknown
    ``kid``), the ID token verified with pyjwt."""

    kind = "oidc"

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self.issuer = settings.oidc_issuer  # compared exactly, a trailing slash included
        self.client_id = settings.oidc_client_id
        self._secret = settings.oidc_client_secret
        self.scopes = settings.oidc_scopes
        self.redirect_uri = f"{settings.public_url}/api/auth/sso/callback"
        self._transport = transport
        self._lock = threading.Lock()
        self._discovery: tuple[float, dict[str, Any]] | None = None
        self._jwks: tuple[float, list[dict[str, Any]]] | None = None

    # -- http --

    def _get_json(self, url: str, reason: str) -> dict[str, Any]:
        try:
            with httpx.Client(
                timeout=HTTP_TIMEOUT,
                follow_redirects=False,
                transport=self._transport or HTTP_TRANSPORT,
            ) as client:
                response = client.get(url, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise SSOError(reason) from exc
        return self._json(response, reason)

    @staticmethod
    def _json(response: httpx.Response, reason: str) -> dict[str, Any]:
        if response.status_code != 200 or len(response.content) > HTTP_MAX_BYTES:
            raise SSOError(reason)
        try:
            body = response.json()
        except ValueError as exc:
            raise SSOError(reason) from exc
        if not isinstance(body, dict):
            raise SSOError(reason)
        return body

    # -- discovery and keys --

    def discovery(self) -> dict[str, Any]:
        with self._lock:
            if self._discovery and time.monotonic() - self._discovery[0] < DISCOVERY_TTL_S:
                return self._discovery[1]
        doc = self._get_json(
            f"{self.issuer.rstrip('/')}/.well-known/openid-configuration", "discovery"
        )
        if doc.get("issuer") != self.issuer:  # exact: the mix-up defence of the spec
            raise SSOError("discovery_issuer")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not _http_ok_url(doc.get(key), self.issuer):
                raise SSOError("discovery_endpoint")
        with self._lock:
            self._discovery = (time.monotonic(), doc)
        return doc

    def _keys(self, *, force: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            if not force and self._jwks and time.monotonic() - self._jwks[0] < JWKS_TTL_S:
                return self._jwks[1]
        body = self._get_json(self.discovery()["jwks_uri"], "jwks")
        keys = body.get("keys")
        if not isinstance(keys, list):
            raise SSOError("jwks")
        usable = [k for k in keys if isinstance(k, dict) and k.get("use", "sig") == "sig"]
        with self._lock:
            self._jwks = (time.monotonic(), usable)
        return usable

    def _key_for(self, kid: str | None, alg: str) -> Any:
        kty = "RSA" if alg == "RS256" else "EC"
        for force in (False, True):
            candidates = [k for k in self._keys(force=force) if k.get("kty") == kty]
            if kid is not None:
                candidates = [k for k in candidates if k.get("kid") == kid]
            elif len(candidates) != 1:
                candidates = []
            if len(candidates) == 1:
                try:
                    return jwt.PyJWK(candidates[0], algorithm=alg).key
                except (jwt.PyJWTError, ValueError, TypeError) as exc:
                    raise SSOError("jwks_key") from exc
        raise SSOError("unknown_kid")

    # -- the flow --

    def begin(self, state: str, data: dict[str, Any]) -> str:
        doc = self.discovery()
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        data.update(nonce=nonce, verifier=verifier)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "scope": self.scopes,
                "state": state,
                "nonce": nonce,
                "code_challenge": _s256(verifier),
                "code_challenge_method": "S256",
            }
        )
        base = doc["authorization_endpoint"]
        return base + ("&" if urlsplit(base).query else "?") + query

    def complete(self, params: Mapping[str, str], data: dict[str, Any]) -> Identity:
        if params.get("error"):
            raise SSOError("idp_error")
        code = params.get("code") or ""
        if not code or len(code) > 4096:
            raise SSOError("no_code")
        verifier, nonce = data.get("verifier"), data.get("nonce")
        if not isinstance(verifier, str) or not isinstance(nonce, str) or not nonce:
            raise SSOError("state_data")
        id_token = self._exchange(code, verifier)
        claims = self._verify(id_token, nonce)
        email = claims.get("email")
        if not isinstance(email, str) or not email.strip():
            raise SSOError("no_email")
        verified = claims.get("email_verified") is True
        name = claims.get("name")
        return Identity(
            issuer=self.issuer,
            subject=claims["sub"],
            email=email.strip().lower(),
            email_verified=verified,
            name=name.strip()[:200] if isinstance(name, str) else "",
        )

    def _exchange(self, code: str, verifier: str) -> str:
        doc = self.discovery()
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "client_id": self.client_id,
            "code_verifier": verifier,
        }
        methods = doc.get("token_endpoint_auth_methods_supported")
        post_auth = (
            isinstance(methods, list)
            and "client_secret_basic" not in methods
            and "client_secret_post" in methods
        )
        auth = None
        if post_auth:
            form["client_secret"] = self._secret
        else:  # client_secret_basic, the spec's default (credentials form-encoded first)
            auth = httpx.BasicAuth(quote(self.client_id, safe=""), quote(self._secret, safe=""))
        try:
            with httpx.Client(
                timeout=HTTP_TIMEOUT,
                follow_redirects=False,
                transport=self._transport or HTTP_TRANSPORT,
            ) as client:
                response = client.post(
                    doc["token_endpoint"],
                    data=form,
                    auth=auth,
                    headers={"Accept": "application/json"},
                )
        except httpx.HTTPError as exc:
            raise SSOError("token_endpoint") from exc
        body = self._json(response, "token_endpoint")
        token = body.get("id_token")
        if not isinstance(token, str) or not token or len(token) > 16384:
            raise SSOError("token_endpoint")
        return token

    def _verify(self, token: str, nonce: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise SSOError("id_token_malformed") from exc
        alg = header.get("alg")
        if alg not in ID_TOKEN_ALGS:
            raise SSOError("id_token_alg")
        kid = header.get("kid")
        if kid is not None and not isinstance(kid, str):
            raise SSOError("id_token_malformed")
        key = self._key_for(kid, alg)
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=[alg],
                audience=self.client_id,
                issuer=self.issuer,
                leeway=LEEWAY_S,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise SSOError("id_token_expired") from exc
        except jwt.InvalidIssuerError as exc:
            raise SSOError("id_token_iss") from exc
        except jwt.InvalidAudienceError as exc:
            raise SSOError("id_token_aud") from exc
        except jwt.InvalidSignatureError as exc:
            raise SSOError("id_token_signature") from exc
        except jwt.ImmatureSignatureError as exc:
            raise SSOError("id_token_iat") from exc
        except jwt.PyJWTError as exc:
            raise SSOError("id_token_invalid") from exc
        sent = claims.get("nonce")
        if not isinstance(sent, str) or not hmac.compare_digest(sent.encode(), nonce.encode()):
            raise SSOError("id_token_nonce")
        aud = claims.get("aud")
        azp = claims.get("azp")
        if (isinstance(aud, list) and len(aud) > 1 and azp != self.client_id) or (
            azp is not None and azp != self.client_id
        ):
            raise SSOError("id_token_azp")
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject or len(subject) > SUBJECT_MAX:
            raise SSOError("id_token_sub")
        return claims


def make_provider(settings: Settings) -> SSOProvider | None:
    """The provider for ``ONTOLOGY_SSO`` (None: off, or SAML with an unusable IdP metadata
    file: logged once, ``start`` then answers 503)."""
    if not settings.sso_enabled:
        return None
    if settings.sso_mode == "oidc":
        return OIDCProvider(settings)
    if settings.sso_mode == "saml":
        from ontology.web.saml import SamlConfigError, SAMLProvider

        try:
            return SAMLProvider(settings)
        except SamlConfigError as exc:  # fail closed: no provider, the doctor says why
            log.error("SAML sign-in is unavailable: %s", exc)
            return None
    return None


# --- finishing --------------------------------------------------------------------------


def finish(
    accounts: Accounts, settings: Settings, identity: Identity, *, ip: str = ""
) -> tuple[User, str]:
    """``(user, how)`` -- how is ``found``, ``linked`` or ``created`` -- the user *identity* signs in as: found by (issuer, subject); else the account with
    that e-mail gets the identity linked when its domain is in ``ONTOLOGY_SSO_DOMAINS`` and it
    is no administrator (unless ``onto user sso --allow-link`` permitted it once; an account
    already linked to another subject is refused: no silent relink); else created when the e-mail's domain is in
    ``ONTOLOGY_SSO_DOMAINS`` (no membership, clearance ``O``, not admin, no password); else
    refused. Disabled users are refused. Raises :class:`SSOError`."""
    try:
        email = normalize_email(identity.email)
    except AccountError as exc:
        raise SSOError("invalid_email") from exc
    issuer, subject = identity.issuer, identity.subject
    if not issuer or not subject or len(subject) > SUBJECT_MAX:
        raise SSOError("no_subject", email=email)
    if not identity.email_verified:
        raise SSOError("email_unverified", email=email)

    user = accounts.by_sso(issuer, subject)
    if user is not None:
        if not user.active:
            raise SSOError("disabled", user_id=user.id, email=user.email)
        return user, "found"

    user = accounts.by_email(email)
    if user is not None:
        if not user.active:
            raise SSOError("disabled", user_id=user.id, email=user.email)
        if user.sso_issuer is not None or user.sso_subject is not None:
            raise SSOError("identity_conflict", user_id=user.id, email=email)
        # linking by e-mail trusts the IdP's e-mail claim, so it is as restricted as creation:
        # only the allowed domains, and an administrator only with the operator's one-time
        # permission (`onto user sso <email> --allow-link`) -- an IdP where people edit their
        # own e-mail could otherwise claim an admin account
        if not domain_allowed(email, settings.sso_domains):
            raise SSOError("domain_not_allowed", user_id=user.id, email=email)
        if user.is_admin and not user.sso_link_allowed:
            raise SSOError("admin_link_not_allowed", user_id=user.id, email=email)
        try:
            linked = accounts.link_sso(user.id, issuer, subject)
        except AccountError as exc:
            raise SSOError("identity_conflict", user_id=user.id, email=email) from exc
        return linked, "linked"

    if not domain_allowed(email, settings.sso_domains):
        raise SSOError("no_account", email=email)
    try:
        created = accounts.create_user(
            email, name=identity.name, clearance="O", sso_identity=(issuer, subject)
        )
    except AccountError as exc:
        raise SSOError("create_failed", email=email) from exc
    accounts.record(
        "user.create",
        user_id=created.id,
        target=created.email,
        detail={"via": "sso", "admin": False},
        ip=ip,
    )
    return created, "created"
