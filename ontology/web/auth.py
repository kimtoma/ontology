# SPDX-License-Identifier: MIT
"""Sign-in: who is asking (:func:`current_user`) and the ``/api/auth`` routes.

Modes (``ONTOLOGY_AUTH``)
-----------------------------
* ``off`` (default): no accounts. Every caller past the host guard is a synthetic
  :class:`Actor` with admin rights named after the tailnet login or ``"local"`` -- the
  behaviour from before accounts, unchanged.
* ``accounts``: a caller is the user of its session cookie, else the user whose
  email is the Tailscale login (``tailscale serve`` identity header, on a configured
  tailnet hostname), else nobody (``current_user`` is None). A disabled user is nobody.

Session cookie: a random id (the store keeps its SHA-256), ``HttpOnly``,
``SameSite=Strict``, ``Path=/``, no ``Domain``, ``Max-Age`` = ``ONTOLOGY_SESSION_HOURS``;
``Secure`` when the request does not come to 127.0.0.1/localhost, when
``ONTOLOGY_PUBLIC_URL`` is https or when the proxy says the request was https
(``X-Forwarded-Proto``). A Secure cookie is named ``__Host-onto_session`` (the browser then
refuses one set by a sibling subdomain or over plain http: no cookie tossing); a cookie for
plain-http local use is ``onto_session``. A request that would get a Secure cookie only reads
``__Host-onto_session``; a local plain-http one prefers it and falls back to ``onto_session``.
Logout clears both. A login always issues a new id (and ends the session it replaces).

The routes work without a session; every non-GET one still passes the service's host and
cross-origin checks (``web/api.py``), which is what stops login CSRF.

``POST /api/auth/login``
    ``{email, password}`` -> 200 the :func:`me` body + cookie; 401 ``invalid_credentials``
    for every failure (unknown email, wrong password, no password, disabled); 429
    ``too_many_attempts`` (``Retry-After``) after :data:`LOGIN_IP_LIMIT` failures a minute
    from one client IP, or :data:`LOGIN_PAIR_LIMIT` for one email from one IP (attempts in
    flight count, so parallel requests cannot overshoot). Failures for an email from any
    IP never refuse a request -- a correct password from another address still signs in
    (no targeted lockout) -- they only slow the failed answers down: an exponential delay
    up to :data:`FAIL_DELAY_MAX_S`. Audit ``login_ok`` / ``login_failed``.
``POST /api/auth/logout``
    200 ``{"ok": true}``, the session ends and the cookie is cleared.
``GET /api/auth/me``
    200 ``{auth, authenticated, user, is_admin, memberships, magic_link_enabled, actor,
    session_expires_at}`` (``user`` null when signed out).
``POST /api/auth/magic-link``
    ``{email}`` -> always 202 ``{"ok": true}``; a link is mailed only when the user exists,
    is active, SMTP is configured and the limits allow it: :data:`MAGIC_LIMIT` a minute per
    client IP and per (email, IP), and a generous :data:`MAGIC_EMAIL_LIMIT` an hour per
    email (so mail cannot be flooded; someone sending requests for an address from many
    IPs can use that hourly cap up -- the user can still sign in with a password).
``GET /auth/magic/{token}``
    never signs in (mail scanners prefetch links): a valid magic token gets a small confirm
    page whose button POSTs it to ``/api/auth/magic`` (``no-store``, no framing); anything
    else -> 303 ``/ui/login?error=link``.
``POST /api/auth/magic``
    ``{token}`` (JSON) -> uses the token, 200 the :func:`me` body + cookie; 400
    ``invalid_token``. The confirm page's form post (urlencoded) gets 303 ``/ui/`` (or
    ``/ui/login?error=link``) instead.
``POST /api/auth/accept-invite``
    ``{token, password}`` (an invite or reset token) -> sets the password, uses the token,
    ends the user's other sessions, signs in: 200 the :func:`me` body + cookie; 400
    ``invalid_token`` / ``weak_password`` (the token stays usable).
``POST /api/auth/password``
    ``{current, new}`` (signed in; ``current`` is ignored for a user without a password)
    -> 200 ``{"ok": true, "revoked_sessions": n}``, every other session ends; 401
    ``login_required``, 403 ``wrong_password``, 400 ``weak_password``; wrong ``current``
    passwords count towards the caller's IP and (email, IP) limits (429), never another
    IP's failures.

``POST /api/auth/sso/acs``, ``GET /api/auth/sso/metadata`` (``ONTOLOGY_SSO=saml``)
    SAML: the assertion consumer service (the only cross-site POST allowed, see ``api.py``;
    state, binding cookie, signature and ``InResponseTo`` all required, ``web/saml.py``) and
    the SP metadata XML; in any other mode both answer as if SSO were off.

``GET /api/auth/sso/start?next=``, ``GET /api/auth/sso/callback`` (``ONTOLOGY_SSO=oidc``)
    single sign-on (``web/sso.py``): ``start`` -> 303 to the IdP (the flow state is kept
    server-side, SHA-256 only, single use, 10 minutes, and bound to the browser by a
    short-lived ``SameSite=Lax`` cookie so a victim cannot be signed in with an attacker's
    code); ``callback`` verifies everything, signs in and answers 200 with a tiny page that
    navigates to the target (a ``SameSite=Strict`` cookie is not sent on a redirect chain
    that began cross-site). Every failure -> 303 ``/ui/login?error=sso`` (reason only in
    the audit row and one log line). With SSO off both answer 404 ``sso_off``. With
    ``ONTOLOGY_PASSWORD_LOGIN=off`` the password, magic-link, invitation and password-change
    routes answer 409 ``password_login_off``.

``GET /api/auth/me`` also lists ``permissions`` (``{slug: [permission, ...]}``, admins:
every project) and ``installation_permissions`` (see ``web/projects.py``).

Enforcement (:func:`engine_refusal`, run by the service middleware with accounts on): every
path but the public ones (:data:`PUBLIC_PREFIXES`) needs a signed-in user; ``/v1`` and
``/ingest`` take the engine's keys (``config.py``, "local trust"), the CLI's local key or an
admin.

With ``ONTOLOGY_AUTH=off`` the sign-in routes answer 409 ``accounts_off`` (``me`` and
``logout`` still answer, ``/auth/magic/...`` redirects to ``/ui/``).
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import logging
import math
import re
import secrets
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs

from fastapi import APIRouter, BackgroundTasks, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from ontology.config import (
    INTERNAL_AS_HEADER,
    INTERNAL_HEADER,
    INTERNAL_INGEST_PREFIX,
    LOCAL_HOSTS,
    derived_key,
    engine_api_key,
    host_name,
)
from ontology.store.accounts import PASSWORD_MAX, AccountError, Accounts, User, token_hash
from ontology.web import saml as saml_mod
from ontology.web import sso as sso_mod
from ontology.web.mailer import Mailer

if TYPE_CHECKING:  # pragma: no cover - api imports this module
    from ontology.web.api import Api

log = logging.getLogger("ontology.auth")

#: The session cookie: ``__Host-onto_session`` when Secure, ``onto_session`` on plain-http
#: local use (see the module docstring).
COOKIE = "onto_session"
HOST_COOKIE = "__Host-onto_session"
#: Failed logins (and wrong current passwords) allowed within :data:`LOGIN_WINDOW_S` per
#: client IP (shared offices sit behind one address) and per (email, client IP). Both
#: refuse with 429; failures for one email from all addresses only add delay.
LOGIN_IP_LIMIT = 20
LOGIN_PAIR_LIMIT = 5
LOGIN_WINDOW_S = 60.0
#: A failed login answers after ``FAIL_DELAY_S * 2**(failures - 1)`` seconds, at most
#: :data:`FAIL_DELAY_MAX_S` (failures: the most of the IP's, the pair's and the email's).
FAIL_DELAY_S = 0.25
FAIL_DELAY_MAX_S = 4.0
#: Magic-link requests allowed per client IP and per (email, IP) within the window, and per
#: email within :data:`MAGIC_EMAIL_WINDOW_S`.
MAGIC_LIMIT = 5
MAGIC_EMAIL_LIMIT = 20
MAGIC_EMAIL_WINDOW_S = 3600.0
EMAIL_FIELD_MAX = 320
#: Where the browser goes after a magic link (and after a bad one).
UI_HOME = "/ui/"
UI_LOGIN_ERROR = "/ui/login?error=link"
#: Where a refused single sign-on goes (a generic code: no detail leaks).
UI_SSO_ERROR = "/ui/login?error=sso"
#: The cookie binding a started single sign-on to the browser that started it (``Lax``: it
#: must come back on the IdP's top-level redirect; it carries no session).
SSO_COOKIE = "onto_sso"
SSO_HOST_COOKIE = "__Host-onto_sso"
#: ``start`` requests allowed per client IP within :data:`LOGIN_WINDOW_S`.
SSO_START_LIMIT = 30
#: The UI page an invitation / password-reset link opens; the token is in the fragment
#: (never sent to a server, never in a Referer): ``/ui/invite#token=...&purpose=invite``.
UI_INVITE = "/ui/invite"
MAGIC_PATH_RE = re.compile(r"(/auth/magic/|/internal/)[^\s?\"/]+")
#: ``/api/auth/sso/callback?code=...&state=...``: the query is dropped from access logs.
SSO_CALLBACK_RE = re.compile(r"(/api/auth/sso/callback)\?[^\s\"]*")
#: ``/internal/<ingest key>/ingest[/delete]``: the engine's ingestion callbacks.
INTERNAL_INGEST_RE = re.compile(r"^/internal/([A-Za-z0-9_-]{1,128})(/ingest(?:/delete)?)$")
#: Paths anyone may reach with accounts on (each checks what it needs itself): sign-in,
#: magic links, health probes, the outside-agent surfaces (bearer tokens) and the UI shell.
PUBLIC_PREFIXES = ("/api/auth", "/auth/magic", "/health", "/mcp", "/agent/v1", "/ui")
#: Paths only the local engine (its keys), the CLI or an admin may reach with accounts on.
ENGINE_PREFIXES = ("/v1", "/ingest")


# --- who asks ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Actor:
    """The caller. ``user`` None = the synthetic actor of ``ONTOLOGY_AUTH=off`` (or the
    CLI), which has admin rights; ``name`` is the user's email, the tailnet login or
    ``"local"``; ``via`` is how it was recognised (``session``, ``tailscale``, ``off``)."""

    name: str
    is_admin: bool
    user: User | None = None
    via: str = "off"
    session_expires_at: str | None = None

    @property
    def user_id(self) -> str | None:
        return self.user.id if self.user else None


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def internal_caller(api: Api, request: Request) -> bool:
    """Whether *request* carries this installation's local key (``X-Ontology-Internal``:
    the CLI, the provider probe, the playground)."""
    sent = request.headers.get(INTERNAL_HEADER) or ""
    if not sent or len(sent) > 200:
        return False
    return hmac.compare_digest(sent.encode(), derived_key(api.settings, "local").encode())


def cli_actor(api: Api, request: Request) -> Actor:
    """The trusted CLI: an admin named ``cli``; ``X-Ontology-As`` (``onto --as``) names an
    existing user the audit entries are attributed to."""
    name = (request.headers.get(INTERNAL_AS_HEADER) or "").strip().lower()
    if name:
        user = Accounts(api.store).by_email(name)
        if user is not None:
            return Actor(name=user.email, is_admin=True, user=user, via="cli")
    return Actor(name="cli", is_admin=True, via="cli")


def engine_refusal(api: Api, request: Request) -> Response | None:
    """With accounts on: the answer to a request the gate refuses, else None (and the
    engine's ``/internal/<key>/ingest*`` path is rewritten to ``/ingest*``).

    * ``/v1/*`` (the chat router -- it spends the chat provider): the engine's key
      (``Authorization: Bearer``, :func:`~ontology.config.engine_api_key`), the local
      key, or a signed-in admin;
    * ``/ingest*`` (the engine's callbacks; ``/ingest/delete`` drops data): reached by the
      engine through ``/internal/<ingest key>/...``; else the local key or a signed-in
      admin;
    * every other path but :data:`PUBLIC_PREFIXES` (and ``/``): a signed-in user (the
      routes check roles); 401 ``login_required`` otherwise.

    No header, address or Host is trusted for this: behind the local gateway every request
    comes from 127.0.0.1 with ``Host: 127.0.0.1`` just like the engine's."""
    settings = api.settings
    if not settings.accounts_enabled:
        return None
    path = request.scope.get("path") or ""
    found = INTERNAL_INGEST_RE.match(path)
    if found:
        if hmac.compare_digest(found.group(1).encode(), derived_key(settings, "ingest").encode()):
            request.scope["path"] = found.group(2)
            request.scope["raw_path"] = found.group(2).encode()
            return None
        return JSONResponse({"error": "not_found", "detail": "Not Found"}, status_code=404)
    if path.startswith(INTERNAL_INGEST_PREFIX + "/"):
        return JSONResponse({"error": "not_found", "detail": "Not Found"}, status_code=404)
    if path in ("", "/") or _under(path, PUBLIC_PREFIXES):
        return None
    if internal_caller(api, request):
        return None
    if _under(path, ENGINE_PREFIXES):
        if path.startswith("/v1"):
            scheme, _, raw = (request.headers.get("authorization") or "").partition(" ")
            if scheme.lower() == "bearer" and hmac.compare_digest(
                raw.strip().encode(), engine_api_key(settings).encode()
            ):
                return None
        actor = current_user(request)
        if actor is None:
            return JSONResponse(
                {"error": "login_required", "detail": "sign in first"}, status_code=401
            )
        if not actor.is_admin:
            return JSONResponse(
                {"error": "forbidden", "detail": "the engine's routes are for admins only"},
                status_code=403,
            )
        return None
    if current_user(request) is None:
        return JSONResponse({"error": "login_required", "detail": "sign in first"}, status_code=401)
    return None


#: One lock for every limiter: :func:`reserve` checks and records several keys at once.
_LIMIT_LOCK = threading.RLock()


class RateLimiter:
    """Events per key in a sliding window (in memory, per process, thread-safe)."""

    def __init__(self, limit: int, window_s: float) -> None:
        self.limit, self.window_s = limit, window_s
        self._events: dict[str, deque[float]] = {}
        self._lock = _LIMIT_LOCK
        #: shared mode: the store keeping the counts (``rate_windows``) so every node
        #: sees the same attempts; None = in memory, per process
        self._store: Any = None
        self._name = ""

    def bind(self, store: Any, name: str) -> None:
        """Count in the shared store (``ONTOLOGY_STORE=postgres``) under *name*."""
        self._store, self._name = store, name

    def _skey(self, key: str) -> str:
        return f"{self._name}|{key}"

    def _prune(self, key: str, now: float) -> deque[float]:
        events = self._events.setdefault(key, deque())
        while events and events[0] <= now - self.window_s:
            events.popleft()
        return events

    def _shared_used(self, key: str) -> tuple[int, float]:
        """``(attempts, seconds until the window ends)`` from the store. The estimate is
        rounded UP: the shared limit is never looser than the in-memory one, so the attempt
        refused at N+1 on one node is refused at N+1 here too."""
        used, ends_in = self._store.rate_count(self._skey(key), self.window_s)
        return math.ceil(used - 1e-9), ends_in

    def count(self, key: str) -> int:
        if self._store is not None:
            return self._shared_used(key)[0]
        with self._lock:
            return len(self._prune(key, time.monotonic()))

    def retry_after(self, key: str) -> int:
        """Seconds until *key* is under the limit again (0 = it is)."""
        if self._store is not None:
            used, ends_in = self._shared_used(key)
            return 0 if used < self.limit else max(1, math.ceil(ends_in) + 1)
        with self._lock:
            now = time.monotonic()
            events = self._prune(key, now)
            if len(events) < self.limit:
                return 0
            return max(1, int(events[len(events) - self.limit] + self.window_s - now) + 1)

    def hit(self, key: str, now: float | None = None) -> int:
        """Record an event; the count in the window."""
        if self._store is not None:
            self._store.rate_hit(self._skey(key), self.window_s)
            return self.count(key)
        with self._lock:
            now = time.monotonic() if now is None else now
            events = self._prune(key, now)
            events.append(now)
            if len(self._events) > 10_000:  # forget idle keys
                for stale in [k for k, v in self._events.items() if not v][:5000]:
                    del self._events[stale]
            return len(events)

    def forget(self, key: str, stamp: float) -> None:
        """Drop the event recorded at *stamp* (a reservation that turned out fine)."""
        if self._store is not None:
            self._store.rate_forget(self._skey(key), self.window_s)
            return
        with self._lock:
            events = self._events.get(key)
            if events is not None:
                try:
                    events.remove(stamp)
                except ValueError:
                    pass

    def reset(self, key: str) -> None:
        if self._store is not None:
            self._store.rate_reset(self._skey(key))
            return
        with self._lock:
            self._events.pop(key, None)


def reserve(slots: list[tuple[RateLimiter, str]]) -> tuple[int, float]:
    """Check and record one attempt on every ``(limiter, key)`` at once: ``(retry, stamp)``
    -- ``retry`` > 0 (seconds) when one of them is at its limit (nothing is recorded),
    else 0 and the attempt is recorded at ``stamp`` (an attempt in flight counts, so
    parallel requests cannot get past a limit). :func:`release` takes it back."""
    with _LIMIT_LOCK:
        retry = max(limiter.retry_after(key) for limiter, key in slots)
        if retry:
            return retry, 0.0
        stamp = time.monotonic()
        for limiter, key in slots:
            limiter.hit(key, stamp)
        return 0, stamp


def release(slots: list[tuple[RateLimiter, str]], stamp: float) -> None:
    """Take back an attempt :func:`reserve` recorded (it succeeded)."""
    with _LIMIT_LOCK:
        for limiter, key in slots:
            limiter.forget(key, stamp)


#: Peers whose ``X-Forwarded-For`` is believed: the local gateway (and Starlette's test
#: client, which is not an address a socket can have).
TRUSTED_PEERS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "testclient"})
_IP_RE = re.compile(r"^[0-9A-Fa-f.:]{2,45}$")


def _valid_ip(value: str) -> str | None:
    if not _IP_RE.match(value):
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def client_ip(request: Request) -> str:
    """The caller's IP. Behind the local gateway (the peer is loopback) the first
    ``X-Forwarded-For`` entry when it is an IP address; no other header is trusted (a
    peer that is not loopback could set any of them)."""
    peer = request.client.host if request.client else ""
    if peer in TRUSTED_PEERS:
        first = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        forwarded = _valid_ip(first) if first else None
        if forwarded:
            return forwarded
    return peer or "-"


def _lang(request: Request) -> str:
    accept = (request.headers.get("accept-language") or "").lower()
    return "ko" if accept.startswith("ko") else "en"


# --- providers --------------------------------------------------------------------------


class PasswordProvider:
    """Email + password (PBKDF2, see :mod:`ontology.store.accounts`)."""

    name = "password"

    def authenticate(self, accounts: Accounts, email: str, password: str) -> User | None:
        return accounts.verify_password(email, password)


class MagicLinkProvider:
    """Single-use links: ``magic`` signs in (``/auth/magic/<token>``); ``invite`` and
    ``reset`` open the UI's set-a-password page (``/ui/invite#token=...``)."""

    name = "magic_link"

    def issue(self, accounts: Accounts, user: User, purpose: str) -> tuple[str, str]:
        """``(raw token, expires_at)``."""
        return accounts.issue_token(user.id, purpose)

    @staticmethod
    def link(base_url: str, raw: str, purpose: str) -> str:
        base = base_url.rstrip("/")
        if purpose == "magic":
            return f"{base}/auth/magic/{raw}"
        return f"{base}{UI_INVITE}#token={raw}&purpose={purpose}"

    def redeem(self, accounts: Accounts, raw: str) -> User | None:
        return accounts.consume_token(raw, ("magic",))


# --- service state ----------------------------------------------------------------------


@dataclass
class AuthService:
    """Sign-in state shared by the routes: the store's accounts, the rate limiters, the
    mailer and the providers."""

    api: Api
    mailer: Mailer = field(default_factory=Mailer)
    login_ip: RateLimiter = field(
        default_factory=lambda: RateLimiter(LOGIN_IP_LIMIT, LOGIN_WINDOW_S)
    )
    login_pair: RateLimiter = field(
        default_factory=lambda: RateLimiter(LOGIN_PAIR_LIMIT, LOGIN_WINDOW_S)
    )
    #: failures per email from every address: only the delay, never a refusal
    login_email: RateLimiter = field(
        default_factory=lambda: RateLimiter(LOGIN_PAIR_LIMIT, LOGIN_WINDOW_S)
    )
    magic_ip: RateLimiter = field(default_factory=lambda: RateLimiter(MAGIC_LIMIT, LOGIN_WINDOW_S))
    magic_pair: RateLimiter = field(
        default_factory=lambda: RateLimiter(MAGIC_LIMIT, LOGIN_WINDOW_S)
    )
    magic_email: RateLimiter = field(
        default_factory=lambda: RateLimiter(MAGIC_EMAIL_LIMIT, MAGIC_EMAIL_WINDOW_S)
    )
    sso_start: RateLimiter = field(
        default_factory=lambda: RateLimiter(SSO_START_LIMIT, LOGIN_WINDOW_S)
    )
    #: the single sign-on provider (None: SSO off, or a mode not available in this build)
    sso_provider: sso_mod.SSOProvider | None = None
    password: PasswordProvider = field(default_factory=PasswordProvider)
    magic: MagicLinkProvider = field(default_factory=MagicLinkProvider)

    def __post_init__(self) -> None:
        # shared mode: the limits are counted in the store, so a client cannot multiply
        # its attempts by spreading them over the nodes (a check-then-record race between
        # two nodes can let a few extra attempts through; one node is exact)
        if getattr(self.api.store, "shared", False):
            for name in (
                "login_ip", "login_pair", "login_email",
                "magic_ip", "magic_pair", "magic_email", "sso_start",
            ):  # fmt: skip
                getattr(self, name).bind(self.api.store, name)

    @property
    def accounts(self) -> Accounts:
        return Accounts(self.api.store)

    @property
    def enabled(self) -> bool:
        return self.api.settings.accounts_enabled

    def login_slots(self, email: str, ip: str) -> list[tuple[RateLimiter, str]]:
        """The limits a password attempt counts against: the client IP, the (email, IP)."""
        return [(self.login_ip, f"ip:{ip}"), (self.login_pair, f"pair:{email}|{ip}")]

    @property
    def magic_link_enabled(self) -> bool:
        return self.enabled and self.mailer.enabled and self.api.settings.password_login

    def base_url(self, request: Request | None = None) -> str:
        """Where links point: ``ONTOLOGY_PUBLIC_URL``, else the request's base URL,
        else the local service URL."""
        if self.api.settings.public_url:
            return self.api.settings.public_url
        if request is not None:
            return str(request.base_url).rstrip("/")
        return self.api.settings.service_url

    def secure_cookie(self, request: Request) -> bool:
        if self.api.settings.public_url.startswith("https://"):
            return True
        if (request.headers.get("x-forwarded-proto") or "").strip().lower() == "https":
            return True
        return host_name(request.headers.get("host") or "") not in LOCAL_HOSTS

    def session_cookie(self, request: Request) -> str | None:
        """The session id the request carries: ``__Host-onto_session``; on a plain-http
        local request also ``onto_session``. A Secure request never reads the unprefixed
        name, which a sibling subdomain or a plain-http page could have planted."""
        raw = request.cookies.get(HOST_COOKIE)
        if raw:
            return raw
        if self.secure_cookie(request):
            return None
        return request.cookies.get(COOKIE) or None

    def sso_cookie(self, request: Request) -> str | None:
        """The binding cookie of a started single sign-on (the same naming rule as the
        session cookie: a Secure request reads only the ``__Host-`` name)."""
        raw = request.cookies.get(SSO_HOST_COOKIE)
        if raw:
            return raw
        if self.secure_cookie(request):
            return None
        return request.cookies.get(SSO_COOKIE) or None

    def set_sso_cookie(
        self, response: Response, request: Request, raw: str, *, cross_site: bool = False
    ) -> None:
        """The binding cookie. SAML's answer is a cross-site POST, where a ``Lax`` cookie is
        not sent: for it only (short-lived, HttpOnly, a random nonce) ``SameSite=None`` with
        ``Secure`` (browsers accept Secure cookies on http://localhost too). The session
        cookie stays ``Strict``."""
        secure = self.secure_cookie(request)
        response.set_cookie(
            SSO_HOST_COOKIE if secure else SSO_COOKIE,
            raw,
            max_age=sso_mod.STATE_TTL_S,
            path="/",
            httponly=True,
            samesite="none" if cross_site else "lax",
            secure=secure or cross_site,
        )

    def clear_sso_cookie(
        self, response: Response, request: Request, *, cross_site: bool = False
    ) -> None:
        samesite = "none" if cross_site else "lax"
        response.delete_cookie(
            SSO_HOST_COOKIE, path="/", httponly=True, samesite=samesite, secure=True
        )
        response.delete_cookie(
            SSO_COOKIE,
            path="/",
            httponly=True,
            samesite=samesite,
            secure=self.secure_cookie(request) or cross_site,
        )

    def set_cookie(self, response: Response, request: Request, raw: str) -> None:
        secure = self.secure_cookie(request)
        # __Host- requires Secure, Path=/ and no Domain (the browser enforces it)
        response.set_cookie(
            HOST_COOKIE if secure else COOKIE,
            raw,
            max_age=int(self.api.settings.session_hours * 3600),
            path="/",
            httponly=True,
            samesite="strict",
            secure=secure,
        )

    def clear_cookie(self, response: Response, request: Request) -> None:
        """Clear both names (a cookie set before a switch to https, or the other way)."""
        response.delete_cookie(HOST_COOKIE, path="/", httponly=True, samesite="strict", secure=True)
        response.delete_cookie(
            COOKIE,
            path="/",
            httponly=True,
            samesite="strict",
            secure=self.secure_cookie(request),
        )

    def start_session(self, request: Request, user: User) -> str | None:
        """A new session for *user*; the session the request's cookie names ends. None
        when the user was disabled (or removed) since the caller checked it: the caller
        answers as for invalid credentials (no user enumeration)."""
        accounts = self.accounts
        old = self.session_cookie(request)
        if old:
            accounts.revoke_session(old)
        try:
            raw, _ = accounts.create_session(
                user.id,
                hours=self.api.settings.session_hours,
                ip=client_ip(request),
                user_agent=request.headers.get("user-agent") or "",
            )
        except AccountError:
            return None
        return raw

    def resolve(self, request: Request) -> Actor | None:
        """The caller of *request* (see the module docstring), or None."""
        settings = self.api.settings
        if not settings.accounts_enabled:
            name = self.api.decided_by(request)
            return Actor(name=name, is_admin=True, via="off")
        if internal_caller(self.api, request):
            return cli_actor(self.api, request)
        found = self.accounts.lookup_session(self.session_cookie(request))
        if found is not None:
            session, user = found
            return Actor(
                name=user.email,
                is_admin=user.is_admin,
                user=user,
                via="session",
                session_expires_at=session.expires_at,
            )
        login = self.api.decided_by(request)
        if login != "local":  # a tailnet login on a configured tailnet hostname
            user = self.accounts.by_email(login)
            if user is not None and user.active:
                return Actor(name=user.email, is_admin=user.is_admin, user=user, via="tailscale")
        return None

    def _user_body(self, user: User) -> dict[str, Any]:
        """The signed-in user's record; ``clearance`` only while clearance is in force."""
        body = user.to_dict()
        if self.api.settings.clearance_enabled:
            body["clearance"] = user.clearance
        return body

    def me(self, actor: Actor | None) -> dict[str, Any]:
        settings = self.api.settings
        body: dict[str, Any] = {
            "auth": settings.auth_mode,
            "authenticated": actor is not None,
            "actor": actor.name if actor else None,
            "via": actor.via if actor else None,
            "user": self._user_body(actor.user) if actor and actor.user else None,
            "is_admin": bool(actor and actor.is_admin),
            "memberships": [],
            "magic_link_enabled": self.magic_link_enabled,
            "session_expires_at": actor.session_expires_at if actor else None,
        }
        if settings.sso_enabled:  # absent otherwise: SSO off answers as it always did
            body["sso"] = {"enabled": self.sso_provider is not None, "label": settings.sso_label}
            body["password_login"] = settings.password_login
        from ontology.web.projects import (
            INSTALLATION_PERMISSIONS,
            PROJECT_PERMISSIONS,
            role_permissions,
        )

        projects = {p.id: p for p in self.api.store.list_projects(include_archived=True)}
        if actor is not None and actor.user is not None:
            body["memberships"] = [
                {
                    "project_id": pid,
                    "slug": projects[pid].slug,
                    "name": projects[pid].name,
                    "archived": projects[pid].archived,
                    "role": role,
                    "permissions": role_permissions(role),
                }
                for pid, role in self.accounts.projects_of(actor.user.id)
                if pid in projects
            ]
        # what the caller may do, per project slug (admins: owner of every project) and
        # installation-wide -- the UI hides what is not allowed; the routes decide
        if actor is None:
            body["permissions"], body["installation_permissions"] = {}, []
        elif actor.is_admin:
            body["permissions"] = {p.slug: list(PROJECT_PERMISSIONS) for p in projects.values()}
            body["installation_permissions"] = list(INSTALLATION_PERMISSIONS)
        else:
            body["permissions"] = {m["slug"]: m["permissions"] for m in body["memberships"]}
            body["installation_permissions"] = []
        return body


def service(request: Request) -> AuthService:
    return request.app.state.auth


def current_user(request: Request) -> Actor | None:
    """FastAPI dependency: the caller (cached on the request), None when signed out in
    ``accounts`` mode."""
    if not hasattr(request.state, "actor"):
        request.state.actor = service(request).resolve(request)
    return request.state.actor


def require_user(request: Request) -> Actor:
    """FastAPI dependency: the caller, 401 ``login_required`` when there is none."""
    from ontology.web.api import ApiError

    actor = current_user(request)
    if actor is None:
        raise ApiError(401, "login_required", "sign in first")
    return actor


# --- routes -----------------------------------------------------------------------------

_MAGIC_TEXT = {
    "en": ("Sign in to Ontology", "Continue to sign in", "This link works once."),
    "ko": ("Ontology 로그인", "로그인 계속", "이 링크는 한 번만 쓸 수 있습니다."),
}


def magic_confirm_page(token: str, lang: str) -> str:
    """The page ``GET /auth/magic/<token>`` serves: one button that POSTs the token."""
    import html

    title, button, note = _MAGIC_TEXT.get(lang, _MAGIC_TEXT["en"])
    return (
        '<!doctype html><html lang="' + lang + '"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>body{{font-family:system-ui,sans-serif;display:grid;"
        "place-items:center;min-height:90vh;margin:0 16px}main{max-width:360px;text-align:"
        "center}button{font-size:1rem;padding:.6rem 1.4rem;cursor:pointer}p{color:#666}"
        "</style></head><body><main>"
        f"<h1>{title}</h1>"
        '<form method="post" action="/api/auth/magic">'
        f'<input type="hidden" name="token" value="{html.escape(token, quote=True)}">'
        f'<button type="submit">{button}</button></form><p>{note}</p>'
        "</main></body></html>"
    )


def _str_field(body: dict[str, Any], name: str, limit: int) -> str:
    from ontology.web.api import ApiError

    value = body.get(name)
    if not isinstance(value, str) or len(value) > limit:
        raise ApiError(400, "invalid_request", f"{name}: a string of at most {limit} characters")
    return value


def _accounts_on(auth: AuthService) -> None:
    from ontology.web.api import ApiError

    if not auth.enabled:
        raise ApiError(409, "accounts_off", "accounts are off (ONTOLOGY_AUTH=off)")


def _password_login_on(auth: AuthService) -> None:
    from ontology.web.api import ApiError

    if not auth.api.settings.password_login:
        raise ApiError(
            409, "password_login_off", "password sign-in is off (ONTOLOGY_PASSWORD_LOGIN=off)"
        )


def _sso_provider(auth: AuthService, kind: str | None = None) -> sso_mod.SSOProvider:
    from ontology.web.api import ApiError

    if not auth.api.settings.sso_enabled:
        raise ApiError(404, "sso_off", "single sign-on is off")
    if auth.sso_provider is None:
        raise ApiError(503, "sso_unavailable", "single sign-on is not available")
    if kind is not None and auth.sso_provider.kind != kind:
        raise ApiError(404, "sso_off", "single sign-on is off")  # this route is not for the mode
    return auth.sso_provider


_SSO_TEXT = {
    "en": ("Signing you in", "Continue"),
    "ko": ("로그인 중", "계속"),
}
SSO_PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    ),
}


def sso_done_page(target: str, lang: str) -> str:
    """The 200 page the single sign-on callback serves: it navigates to *target* itself
    (a meta refresh, no script: a same-site navigation sends the ``SameSite=Strict``
    session cookie, a redirect that began at the IdP does not)."""
    import html

    title, button = _SSO_TEXT.get(lang, _SSO_TEXT["en"])
    url = html.escape(target, quote=True)
    return (
        '<!doctype html><html lang="' + lang + '"><head><meta charset="utf-8">'
        f'<meta http-equiv="refresh" content="0;url={url}">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{title}</title><style>body{{font-family:system-ui,sans-serif;display:grid;"
        "place-items:center;min-height:90vh;margin:0 16px}</style></head><body><main>"
        f'<p>{title}&hellip;</p><p><a href="{url}">{button}</a></p>'
        "</main></body></html>"
    )


def _too_many(retry: int) -> JSONResponse:
    return JSONResponse(
        {"error": "too_many_attempts", "detail": "too many attempts: try again later"},
        status_code=429,
        headers={"Retry-After": str(retry)},
    )


def _invalid_credentials() -> JSONResponse:
    return JSONResponse(
        {"error": "invalid_credentials", "detail": "wrong email or password"}, status_code=401
    )


def _fail_delay(failures: int) -> float:
    return min(FAIL_DELAY_S * 2 ** max(0, failures - 1), FAIL_DELAY_MAX_S)


def build_router(api: Api) -> APIRouter:
    router = APIRouter()

    @router.post("/api/auth/login")
    async def login(body: dict[str, Any], request: Request) -> Response:
        auth = service(request)
        _accounts_on(auth)
        _password_login_on(auth)
        email = _str_field(body, "email", EMAIL_FIELD_MAX).strip().lower()
        password = _str_field(body, "password", PASSWORD_MAX)
        ip = client_ip(request)
        slots = auth.login_slots(email, ip)
        retry, stamp = reserve(slots)
        if retry:
            return _too_many(retry)
        user = await run_in_threadpool(auth.password.authenticate, auth.accounts, email, password)
        if user is None:
            # the reservation stays as the failure; the email's own count only slows down
            failures = max(
                auth.login_ip.count(slots[0][1]),
                auth.login_pair.count(slots[1][1]),
                auth.login_email.hit(f"email:{email}"),
            )
            auth.accounts.record("login_failed", target=email[:200], ip=ip)
            await asyncio.sleep(_fail_delay(failures))
            return _invalid_credentials()
        release(slots, stamp)
        auth.login_pair.reset(slots[1][1])
        raw = auth.start_session(request, user)
        if raw is None:  # disabled since the password check: the same answer as a failure
            auth.accounts.record("login_failed", target=email[:200], ip=ip)
            return _invalid_credentials()
        accounts = auth.accounts
        accounts.record("login_ok", user_id=user.id, detail={"method": "password"}, ip=ip)
        accounts.purge_expired()
        actor = Actor(name=user.email, is_admin=user.is_admin, user=user, via="session")
        found = accounts.lookup_session(raw)
        if found is not None:
            actor = Actor(
                name=user.email,
                is_admin=user.is_admin,
                user=found[1],
                via="session",
                session_expires_at=found[0].expires_at,
            )
        response = JSONResponse(auth.me(actor))
        auth.set_cookie(response, request, raw)
        return response

    @router.post("/api/auth/logout")
    def logout(request: Request) -> Response:
        auth = service(request)
        if auth.enabled:
            for raw in {request.cookies.get(HOST_COOKIE), request.cookies.get(COOKIE)} - {None}:
                found = auth.accounts.lookup_session(raw)
                if auth.accounts.revoke_session(raw) and found is not None:
                    auth.accounts.record("logout", user_id=found[1].id, ip=client_ip(request))
        response = JSONResponse({"ok": True})
        auth.clear_cookie(response, request)
        return response

    @router.get("/api/auth/me")
    def me(request: Request) -> dict[str, Any]:
        auth = service(request)
        return auth.me(current_user(request))

    @router.post("/api/auth/magic-link", status_code=202)
    def magic_link(
        body: dict[str, Any], request: Request, background: BackgroundTasks
    ) -> dict[str, Any]:
        auth = service(request)
        _accounts_on(auth)
        _password_login_on(auth)
        email = _str_field(body, "email", EMAIL_FIELD_MAX).strip().lower()
        answer = {
            "ok": True,
            "detail": "if the address has an account, a sign-in link is on its way",
        }
        if not auth.mailer.enabled:
            return answer
        ip = client_ip(request)
        retry, _ = reserve(
            [
                (auth.magic_ip, f"ip:{ip}"),
                (auth.magic_pair, f"pair:{email}|{ip}"),
                (auth.magic_email, f"email:{email}"),
            ]
        )
        if retry:
            return answer
        user = auth.accounts.by_email(email)
        if user is None or not user.active:
            return answer
        raw, _ = auth.magic.issue(auth.accounts, user, "magic")
        link = auth.magic.link(auth.base_url(request), raw, "magic")
        auth.accounts.record("magic_link_sent", user_id=user.id, ip=ip)
        background.add_task(
            auth.mailer.send_link, "magic", user.email, link, lang=_lang(request), name=user.name
        )
        return answer

    @router.get("/auth/magic/{token}", include_in_schema=False)
    def magic_page(token: str, request: Request) -> Response:
        # Never signs in by itself (a mail scanner may prefetch the link): a valid token
        # gets a page whose button POSTs it to /api/auth/magic; anything else the login page.
        auth = service(request)
        if not auth.enabled:
            return RedirectResponse(UI_HOME, status_code=303)
        _password_login_on(auth)
        if auth.accounts.peek_token(token, ("magic",)) is None:
            return RedirectResponse(UI_LOGIN_ERROR, status_code=303)
        return HTMLResponse(
            magic_confirm_page(token, _lang(request)),
            headers={
                "Cache-Control": "no-store",
                # `no-referrer` would make the browser send `Origin: null` on the page's
                # own form POST, which the cross-origin guard refuses. `strict-origin`
                # keeps the real Origin and sends at most the bare origin as Referer, so
                # the token in this page's path never leaves it; the page loads nothing
                # (CSP) and its form can only post to this host.
                "Referrer-Policy": "strict-origin",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": (
                    "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                    "frame-ancestors 'none'; base-uri 'none'"
                ),
            },
        )

    @router.post("/api/auth/magic")
    async def redeem_magic(request: Request) -> Response:
        auth = service(request)
        _accounts_on(auth)
        _password_login_on(auth)
        form = (request.headers.get("content-type") or "").startswith(
            "application/x-www-form-urlencoded"
        )
        if form:  # the confirm page's button: answer with redirects
            data = await request.form()
            token = data.get("token")
            token = token if isinstance(token, str) and len(token) <= 200 else ""
        else:
            try:
                body = await request.json()
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return JSONResponse(
                    {"error": "invalid_request", "detail": "a JSON object {token}"},
                    status_code=400,
                )
            token = _str_field(body, "token", 200)
        user = await run_in_threadpool(auth.magic.redeem, auth.accounts, token)
        raw = auth.start_session(request, user) if user is not None else None
        if raw is None:  # also a user disabled since the link was checked
            if form:
                return RedirectResponse(UI_LOGIN_ERROR, status_code=303)
            return JSONResponse(
                {"error": "invalid_token", "detail": "this link is invalid, used or expired"},
                status_code=400,
            )
        accounts = auth.accounts
        accounts.record(
            "login_ok", user_id=user.id, detail={"method": "magic_link"}, ip=client_ip(request)
        )
        if form:
            response: Response = RedirectResponse(UI_HOME, status_code=303)
        else:
            found = accounts.lookup_session(raw)
            response = JSONResponse(
                auth.me(
                    Actor(
                        name=user.email,
                        is_admin=user.is_admin,
                        user=found[1] if found else user,
                        via="session",
                        session_expires_at=found[0].expires_at if found else None,
                    )
                )
            )
        response.headers["Referrer-Policy"] = "no-referrer"
        auth.set_cookie(response, request, raw)
        return response

    @router.post("/api/auth/accept-invite")
    def accept_invite(body: dict[str, Any], request: Request) -> Response:
        from ontology.web.api import ApiError

        auth = service(request)
        _accounts_on(auth)
        _password_login_on(auth)
        token = _str_field(body, "token", 200)
        password = _str_field(body, "password", PASSWORD_MAX)
        accounts = auth.accounts
        try:
            user = accounts.consume_token(token, ("invite", "reset"), new_password=password)
        except AccountError as exc:
            raise ApiError(400, exc.code, str(exc)) from exc
        if user is None:
            raise ApiError(400, "invalid_token", "this link is invalid, used or expired")
        accounts.revoke_all_for_user(user.id)
        raw = auth.start_session(request, user)
        if raw is None:  # disabled since the link was checked: as for a used link
            raise ApiError(400, "invalid_token", "this link is invalid, used or expired")
        ip = client_ip(request)
        accounts.record("password_set", user_id=user.id, detail={"method": "link"}, ip=ip)
        accounts.record("login_ok", user_id=user.id, detail={"method": "invite"}, ip=ip)
        found = accounts.lookup_session(raw)
        actor = Actor(
            name=user.email,
            is_admin=user.is_admin,
            user=user,
            via="session",
            session_expires_at=found[0].expires_at if found else None,
        )
        response = JSONResponse(auth.me(actor))
        auth.set_cookie(response, request, raw)
        return response

    @router.post("/api/auth/password")
    def change_password(body: dict[str, Any], request: Request) -> dict[str, Any]:
        from ontology.web.api import ApiError

        auth = service(request)
        _accounts_on(auth)
        _password_login_on(auth)
        actor = require_user(request)
        assert actor.user is not None  # accounts mode: a signed-in actor is a user
        current = _str_field(body, "current", PASSWORD_MAX) if "current" in body else ""
        new = _str_field(body, "new", PASSWORD_MAX)
        accounts = auth.accounts
        ip = client_ip(request)
        slots = auth.login_slots(actor.user.email, ip)
        retry, stamp = reserve(slots)
        if retry:
            return _too_many(retry)  # type: ignore[return-value]
        if actor.user.has_password and accounts.verify_password(actor.user.email, current) is None:
            accounts.record("password_change_failed", user_id=actor.user.id, ip=ip)
            raise ApiError(403, "wrong_password", "the current password is wrong")
        release(slots, stamp)
        try:
            accounts.set_password(actor.user.id, new)
        except AccountError as exc:
            raise ApiError(400, exc.code, str(exc)) from exc
        revoked = accounts.revoke_all_for_user(
            actor.user.id,
            except_raw=auth.session_cookie(request) if actor.via == "session" else None,
        )
        accounts.record(
            "password_change",
            user_id=actor.user.id,
            detail={"revoked_sessions": revoked},
            ip=client_ip(request),
        )
        return {"ok": True, "revoked_sessions": revoked}

    def sso_refused(
        auth: AuthService, request: Request, provider: sso_mod.SSOProvider, exc: sso_mod.SSOError
    ) -> Response:
        """Audit and log a refused sign-in (a short reason code, nothing from the IdP) and
        send the browser to the login page with a generic code."""
        ip = client_ip(request)
        auth.accounts.record(
            "login_failed",
            user_id=exc.user_id,
            target=exc.email[:200],
            detail={"method": provider.kind, "reason": exc.reason},
            ip=ip,
        )
        log.warning("sso sign-in refused (%s): %s", provider.kind, exc.reason)
        response = RedirectResponse(UI_SSO_ERROR, status_code=303)
        response.headers["Cache-Control"] = "no-store"
        auth.clear_sso_cookie(response, request, cross_site=provider.kind == "saml")
        return response

    @router.get("/api/auth/sso/start", include_in_schema=False)
    def sso_start(request: Request, next: str | None = Query(None, max_length=2000)) -> Response:
        auth = service(request)
        provider = _sso_provider(auth)
        retry, _ = reserve([(auth.sso_start, f"ip:{client_ip(request)}")])
        if retry:
            return _too_many(retry)
        accounts = auth.accounts
        if accounts.sso_live_states() >= sso_mod.STATE_LIVE_MAX:
            return _too_many(30)
        state, binding = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        data: dict[str, Any] = {"next": sso_mod.safe_next(next), "bind": token_hash(binding)}
        try:
            url = provider.begin(state, data)
        except sso_mod.SSOError as exc:
            return sso_refused(auth, request, provider, exc)
        accounts.sso_put_state(
            state, provider.kind, data, ttl=timedelta(seconds=sso_mod.STATE_TTL_S)
        )
        response = RedirectResponse(url, status_code=303)
        response.headers["Cache-Control"] = "no-store"
        auth.set_sso_cookie(response, request, binding, cross_site=provider.kind == "saml")
        return response

    def sso_finish_flow(
        auth: AuthService,
        request: Request,
        provider: sso_mod.SSOProvider,
        params: Mapping[str, str],
        state: str,
        early: sso_mod.SSOError | None = None,
    ) -> Response:
        """The shared tail of the OIDC callback and the SAML ACS: use the state up, check
        the browser binding, let the provider verify, find/link/create the user, start the
        session and answer the finishing page (or the generic error redirect)."""
        ip = client_ip(request)
        slots = [(auth.login_ip, f"ip:{ip}")]
        retry, stamp = reserve(slots)
        if retry:
            return _too_many(retry)
        accounts = auth.accounts
        try:
            if early is not None:
                raise early
            # the state is used up first: whatever follows, it cannot be replayed
            data = accounts.sso_take_state(state, provider.kind)
            if data is None:
                raise sso_mod.SSOError("state")
            sent = auth.sso_cookie(request)
            bound = data.get("bind")
            if (
                not sent
                or not isinstance(bound, str)
                or not hmac.compare_digest(token_hash(sent), bound)
            ):
                raise sso_mod.SSOError("binding")
            identity = provider.complete(params, data)
            user, how = sso_mod.finish(accounts, auth.api.settings, identity, ip=ip)
            raw = auth.start_session(request, user)
            if raw is None:  # disabled since the check above
                raise sso_mod.SSOError("disabled", user_id=user.id, email=user.email)
        except sso_mod.SSOError as exc:
            return sso_refused(auth, request, provider, exc)
        except Exception as exc:  # fail closed; the class only: messages may echo input
            log.warning("sso sign-in failed unexpectedly: %s", type(exc).__name__)
            return sso_refused(auth, request, provider, sso_mod.SSOError("internal"))
        release(slots, stamp)
        accounts.record(
            "login_ok", user_id=user.id, detail={"method": provider.kind, "how": how}, ip=ip
        )
        accounts.purge_expired()
        target = sso_mod.safe_next(str(data.get("next") or ""))
        response = HTMLResponse(sso_done_page(target, _lang(request)), headers=SSO_PAGE_HEADERS)
        auth.set_cookie(response, request, raw)
        auth.clear_sso_cookie(response, request, cross_site=provider.kind == "saml")
        return response

    @router.get("/api/auth/sso/callback", include_in_schema=False)
    def sso_callback(request: Request) -> Response:
        auth = service(request)
        provider = _sso_provider(auth, "oidc")
        params = {k: request.query_params[k] for k in request.query_params}
        return sso_finish_flow(auth, request, provider, params, params.get("state", ""))

    @router.post("/api/auth/sso/acs", include_in_schema=False)
    async def sso_acs(request: Request) -> Response:
        """SAML assertion consumer service: the IdP's answer, a form POST from the IdP's
        page (cross-site: the one POST exempt from the cross-origin check, see api.py; the
        browser binding cookie, ``InResponseTo`` and the single-use state still apply)."""
        auth = service(request)
        provider = _sso_provider(auth, "saml")
        params: dict[str, str] = {}
        early: sso_mod.SSOError | None = None
        body = bytearray()
        too_big = False
        async for chunk in request.stream():
            body += chunk
            if len(body) > saml_mod.BODY_MAX_BYTES:
                too_big = True
                break
        if too_big:
            early = sso_mod.SSOError("too_large")
        elif (request.headers.get("content-type") or "").split(";")[0].strip().lower() != (
            "application/x-www-form-urlencoded"
        ):
            early = sso_mod.SSOError("malformed")
        else:
            try:
                fields = parse_qs(
                    body.decode("utf-8"),
                    keep_blank_values=True,
                    strict_parsing=False,
                    max_num_fields=10,
                )
            except (UnicodeDecodeError, ValueError):
                early = sso_mod.SSOError("malformed")
            else:
                params = {k: v[0] for k, v in fields.items() if k in ("SAMLResponse", "RelayState")}
        return await run_in_threadpool(
            sso_finish_flow, auth, request, provider, params, params.get("RelayState", ""), early
        )

    @router.get("/api/auth/sso/metadata", include_in_schema=False)
    def sso_metadata(request: Request) -> Response:
        auth = service(request)
        provider = _sso_provider(auth, "saml")
        return Response(
            provider.sp_metadata(),  # type: ignore[attr-defined]
            media_type="application/samlmetadata+xml",
            headers={"Cache-Control": "no-store"},
        )

    return router


# --- logging ----------------------------------------------------------------------------


def _redact(text: str) -> str:
    return SSO_CALLBACK_RE.sub(r"\1?***", MAGIC_PATH_RE.sub(r"\1***", text))


class RedactMagicLinks(logging.Filter):
    """Drop the token from ``/auth/magic/<token>`` and the code and state from the single
    sign-on callback's query in uvicorn's access log lines."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_redact(a) if isinstance(a, str) else a for a in record.args)
        if isinstance(record.msg, str):
            record.msg = _redact(record.msg)
        return True


_FILTER = RedactMagicLinks()


def install(app: Any, api: Api) -> AuthService:
    """Mount the routes and put the :class:`AuthService` on ``app.state.auth``."""
    auth = AuthService(
        api,
        mailer=Mailer.from_settings(api.settings),
        sso_provider=sso_mod.make_provider(api.settings),
    )
    app.state.auth = auth
    app.include_router(build_router(api))
    access = logging.getLogger("uvicorn.access")
    if _FILTER not in access.filters:
        access.addFilter(_FILTER)
    if api.settings.accounts_enabled:
        from ontology.store.accounts import _dummy_hash

        _dummy_hash()  # the first unknown-email login must cost what the others do
    return auth
