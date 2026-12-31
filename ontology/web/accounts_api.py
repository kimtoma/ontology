# SPDX-License-Identifier: MIT
"""Account management in the REST API: users (admins), project members (owners) and the
audit log.

``/api/users`` (permission ``users.manage``: admins)
    ``GET``  -> ``{users: [user + memberships: [{project_id, slug, role}]]}``
    ``POST`` ``{email, name?, is_admin?, clearance?, send?}`` -> 201 ``{user, invite_link, expires_at,
    mail_sent}``: a new user without a password and an invitation link (mailed when SMTP is
    set up and ``send`` is not false); 409 ``user_exists``, 400 ``invalid_email``.
    ``PATCH /{user_id}`` ``{name?, is_admin?, disabled?, clearance?}`` -> the user (``clearance``
    O|S|C|R, default O for a new user; 400 ``invalid_request`` otherwise; the user records
    carry ``clearance`` only while accounts and data grades are both on); 409 ``last_admin``
    when the change would leave no active admin; disabling ends the user's sessions.
    ``POST /{user_id}/link`` ``{purpose: magic|reset|invite, send?}`` -> ``{email,
    purpose, link, expires_at, mail_sent}`` (a fresh single-use link; earlier unused links
    of that purpose stop working); 409 ``user_disabled``.

``/api/projects/{project}/members`` (``members.manage``: owners and admins)
    ``GET`` -> ``{members: [user + role + member_since]}``
    ``POST`` ``{email, role}`` -> 201 ``{member, created, invite_link?, expires_at?,
    mail_sent}``: an existing active user is added; 409 ``member_exists``. Only an admin
    creates accounts: for an admin an unknown email becomes a new user with an invitation
    link; an owner who is not an admin gets 403 ``admin_required_for_new_user`` for an
    unknown email *and* for a disabled user (one answer: it does not tell an unknown
    address from a disabled account). Adding an existing user does show an owner that
    the address has an account -- accepted: owners pick members among the installation's
    users.
    ``PATCH /{user_id}`` ``{role}`` -> the member; ``DELETE /{user_id}`` -> ``{removed}``;
    409 ``last_owner`` (a project keeps an owner), 404 ``not_a_member``.

``/api/audit?project=&user=&action=&before_id=&limit=``
    ``{entries: [...], next_before_id}``, newest first. Admins see everything; an owner
    sees the projects they own and must name one (``project``; 400 ``project_required``).
    ``user`` is an email or a user id.

``/api/audit/actions?project=``
    ``{actions: [...]}``: the filter options, every action of ``ontology/audit_actions.py``
    plus any other action already in the log (same access as ``/api/audit``).

Every change is in the audit log (``user.invite``, ``user.update``, ``user.link``,
``user.clearance``, ``member.add``, ``member.role``, ``member.remove``).
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request

from ontology.audit_actions import known_actions
from ontology.store.accounts import ROLES, AccountError, Accounts, User

if TYPE_CHECKING:  # pragma: no cover
    from ontology.web.api import Api
    from ontology.web.projects import ProjectContext

LINK_PURPOSES = ("magic", "reset", "invite")


def _api_error(exc: AccountError) -> Exception:
    from ontology.web.api import ApiError

    status = {
        "unknown_user": 404,
        "not_a_member": 404,
        "unknown_project": 404,
        "user_exists": 409,
        "member_exists": 409,
        "last_owner": 409,
    }.get(exc.code, 400)
    return ApiError(status, exc.code, str(exc))


def _bad(detail: str) -> Exception:
    from ontology.web.api import ApiError

    return ApiError(400, "invalid_request", detail)


def _object(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _bad("the body must be a JSON object")
    return body


def _opt_str(body: dict[str, Any], name: str, limit: int) -> str | None:
    value = body.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise _bad(f"{name}: a string of at most {limit} characters")
    return value


def _opt_bool(body: dict[str, Any], name: str) -> bool | None:
    value = body.get(name)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise _bad(f"{name}: true or false")
    return value


def _opt_clearance(body: dict[str, Any]) -> str | None:
    """The body's ``clearance`` (O, S, C or R), None when absent."""
    from ontology import grades

    value = body.get("clearance")
    if value is None:
        return None
    if not grades.valid(value):
        raise _bad(f"clearance: one of {', '.join(grades.CODES)}")
    return str(value)


def _user_body(api: Api, user: User) -> dict[str, Any]:
    """*user*'s public record; ``clearance`` only while clearance is in force (accounts and
    data grades on) and ``sso`` (linked to a sign-on identity, never the identity itself) only
    while SSO is on: off, the answers carry no new key."""
    body = user.to_dict()
    if api.settings.clearance_enabled:
        body["clearance"] = user.clearance
    if api.settings.sso_enabled:
        body["sso"] = bool(user.sso_issuer and user.sso_subject)
    return body


def _role(body: dict[str, Any]) -> str:
    role = body.get("role")
    if role not in ROLES:
        raise _bad(f"role: one of {', '.join(ROLES)}")
    return str(role)


def _actor(api: Api, request: Request) -> Any:
    from ontology.web.api import ApiError
    from ontology.web.projects import request_actor

    actor = request_actor(api, request)
    if actor is None:
        raise ApiError(401, "login_required", "sign in first")
    return actor


def _record(
    api: Api,
    request: Request,
    action: str,
    *,
    project_id: str | None = None,
    target: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    from ontology.web.auth import client_ip
    from ontology.web.projects import audit

    actor = _actor(api, request)
    audit(
        api.store,
        action,
        actor.name,
        actor.user_id,
        actor.via,
        client_ip(request),
        project_id=project_id,
        target=target,
        detail=detail,
    )


def _issue(
    request: Request,
    background: BackgroundTasks,
    user: User,
    purpose: str,
    *,
    send: bool = True,
) -> dict[str, Any]:
    """A fresh link of *purpose* for *user*; mailed (in the background) when SMTP is set
    up and *send*."""
    from ontology.web.auth import _lang, service

    auth = service(request)
    raw, expires = auth.magic.issue(auth.accounts, user, purpose)
    link = auth.magic.link(auth.base_url(request), raw, purpose)
    mail = bool(send and auth.mailer.enabled)
    if mail:
        background.add_task(
            auth.mailer.send_link, purpose, user.email, link, lang=_lang(request), name=user.name
        )
    return {
        "email": user.email,
        "purpose": purpose,
        "link": link,
        "expires_at": expires,
        "mail_sent": mail,
    }


def _active_admins(accounts: Accounts) -> list[User]:
    return [u for u in accounts.list_users() if u.is_admin and u.active]


# --- users --------------------------------------------------------------------------------


def users_router(api: Api, prefix: str) -> APIRouter:
    from ontology.web.api import ApiError
    from ontology.web.projects import require_installation

    router = APIRouter(prefix=f"{prefix}/users")

    def admin(request: Request) -> None:
        require_installation(request, "users.manage")

    @router.get("")
    def list_users(request: Request) -> dict[str, Any]:
        admin(request)
        accounts = Accounts(api.store)
        projects = {p.id: p for p in api.store.list_projects(include_archived=True)}
        rows = []
        for user in accounts.list_users():
            memberships = [
                {"project_id": pid, "slug": projects[pid].slug, "role": role}
                for pid, role in accounts.projects_of(user.id)
                if pid in projects
            ]
            rows.append({**_user_body(api, user), "memberships": memberships})
        return {"users": rows}

    @router.post("", status_code=201)
    def invite_user(
        body: dict[str, Any], request: Request, background: BackgroundTasks
    ) -> dict[str, Any]:
        admin(request)
        body = _object(body)
        email = _opt_str(body, "email", 320)
        if not email:
            raise _bad("email: required")
        name = _opt_str(body, "name", 200) or ""
        is_admin = bool(_opt_bool(body, "is_admin"))
        send = _opt_bool(body, "send") is not False
        # clearance is a field only while it is in force (accounts and data grades on)
        clearance = _opt_clearance(body) if api.settings.clearance_enabled else None
        accounts = Accounts(api.store)
        try:
            user = accounts.create_user(
                email, name=name, is_admin=is_admin, clearance=clearance or "O"
            )
        except AccountError as exc:
            raise _api_error(exc) from exc
        issued = _issue(request, background, user, "invite", send=send)
        _record(api, request, "user.invite", target=user.email, detail={"admin": user.is_admin})
        return {
            "user": _user_body(api, user),
            "invite_link": issued["link"],
            "expires_at": issued["expires_at"],
            "mail_sent": issued["mail_sent"],
        }

    @router.patch("/{user_id}")
    def update_user(user_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        admin(request)
        body = _object(body)
        known = {"name", "is_admin", "disabled"}
        if api.settings.clearance_enabled:
            known.add("clearance")
        unknown = set(body) - known
        if unknown:
            raise _bad(f"unknown fields: {', '.join(sorted(unknown))}")
        name = _opt_str(body, "name", 200)
        is_admin = _opt_bool(body, "is_admin")
        disabled = _opt_bool(body, "disabled")
        clearance = _opt_clearance(body)
        accounts = Accounts(api.store)
        user = accounts.get(user_id)
        if user is None:
            raise ApiError(404, "unknown_user", "unknown user")
        loses_admin = user.is_admin and user.active and (is_admin is False or disabled is True)
        if loses_admin and len(_active_admins(accounts)) <= 1:
            raise ApiError(409, "last_admin", "the installation keeps at least one active admin")
        changes: dict[str, Any] = {}
        if name is not None and name.strip() != user.name:
            user = accounts.set_name(user.id, name)
            changes["name"] = user.name
        if is_admin is not None and is_admin != user.is_admin:
            user = accounts.set_admin(user.id, is_admin)
            changes["is_admin"] = is_admin
        if disabled is not None and disabled == user.active:
            user = accounts.disable(user.id) if disabled else accounts.enable(user.id)
            changes["disabled"] = disabled
        if changes:
            _record(api, request, "user.update", target=user.email, detail=changes)
        if clearance is not None and clearance != user.clearance:
            before = user.clearance
            user = accounts.set_clearance(user.id, clearance)
            _record(
                api,
                request,
                "user.clearance",
                target=user.email,
                detail={"from": before, "to": clearance},
            )
        return _user_body(api, user)

    @router.post("/{user_id}/link")
    def user_link(
        user_id: str, body: dict[str, Any], request: Request, background: BackgroundTasks
    ) -> dict[str, Any]:
        admin(request)
        body = _object(body)
        purpose = body.get("purpose", "magic")
        if purpose not in LINK_PURPOSES:
            raise _bad(f"purpose: one of {', '.join(LINK_PURPOSES)}")
        send = _opt_bool(body, "send") is True
        user = Accounts(api.store).get(user_id)
        if user is None:
            raise ApiError(404, "unknown_user", "unknown user")
        if not user.active:
            raise ApiError(409, "user_disabled", "the user is disabled: enable them first")
        issued = _issue(request, background, user, str(purpose), send=send)
        _record(api, request, "user.link", target=user.email, detail={"purpose": purpose})
        return issued

    return router


# --- members ------------------------------------------------------------------------------


def add_member_routes(router: APIRouter, api: Api, ctx_dep: Any) -> None:
    """``/{project}/members`` on the projects router."""
    from ontology.web.api import ApiError

    Ctx = Depends(ctx_dep)  # noqa: N806

    def member(accounts: Accounts, ctx: ProjectContext, user_id: str) -> dict[str, Any]:
        for row in accounts.list_members(ctx.id):
            if row["id"] == user_id:
                if not api.settings.clearance_enabled:
                    row = {k: v for k, v in row.items() if k != "clearance"}
                return row
        raise ApiError(404, "not_a_member", "not a member of the project")

    @router.get("/{project}/members")
    def list_members(ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("members.manage")
        members = Accounts(api.store).list_members(ctx.id)
        if not api.settings.clearance_enabled:
            members = [{k: v for k, v in m.items() if k != "clearance"} for m in members]
        return {"members": members}

    @router.post("/{project}/members", status_code=201)
    def add_member(
        body: dict[str, Any],
        request: Request,
        background: BackgroundTasks,
        ctx: ProjectContext = Ctx,
    ) -> dict[str, Any]:
        ctx.require("members.manage")
        body = _object(body)
        email = _opt_str(body, "email", 320)
        if not email:
            raise _bad("email: required")
        role = _role(body)
        accounts = Accounts(api.store)
        user = accounts.by_email(email)
        if not ctx.is_admin and (user is None or not user.active):
            raise ApiError(
                403,
                "admin_required_for_new_user",
                "this address has no active account: ask an administrator to invite this person",
            )
        created = user is None
        out: dict[str, Any] = {"created": created, "mail_sent": False}
        try:
            if user is None:
                user = accounts.create_user(email)
            accounts.add_member(ctx.id, user.id, role)
        except AccountError as exc:
            raise _api_error(exc) from exc
        if created:
            issued = _issue(request, background, user, "invite", send=body.get("send") is not False)
            out.update(
                invite_link=issued["link"],
                expires_at=issued["expires_at"],
                mail_sent=issued["mail_sent"],
            )
            ctx.audit("user.invite", target=user.email, detail={"via": "members"})
        ctx.audit("member.add", target=user.email, detail={"role": role})
        out["member"] = member(accounts, ctx, user.id)
        return out

    @router.patch("/{project}/members/{user_id}")
    def set_member_role(
        user_id: str, body: dict[str, Any], ctx: ProjectContext = Ctx
    ) -> dict[str, Any]:
        ctx.require("members.manage")
        role = _role(_object(body))
        accounts = Accounts(api.store)
        before = member(accounts, ctx, user_id)
        try:
            accounts.set_role(ctx.id, user_id, role)
        except AccountError as exc:
            raise _api_error(exc) from exc
        if before["role"] != role:
            ctx.audit(
                "member.role", target=before["email"], detail={"from": before["role"], "to": role}
            )
        return member(accounts, ctx, user_id)

    @router.delete("/{project}/members/{user_id}")
    def remove_member(user_id: str, ctx: ProjectContext = Ctx) -> dict[str, Any]:
        ctx.require("members.manage")
        accounts = Accounts(api.store)
        before = member(accounts, ctx, user_id)
        try:
            accounts.remove_member(ctx.id, user_id)
        except AccountError as exc:
            raise _api_error(exc) from exc
        ctx.audit("member.remove", target=before["email"], detail={"role": before["role"]})
        return {"removed": user_id}


# --- audit --------------------------------------------------------------------------------


def _audit_redactor(api: Api, request: Request) -> Any:
    """``redact(project_id)``: True for an audit row of a project the caller's clearance does
    not reach (its ``target`` and ``detail`` can name ontology content). Account-level rows
    (no project) and the CLI are never redacted; one decision per project and request."""
    from ontology.web.auth import internal_caller
    from ontology.web.projects import project_clearance_refusal

    actor = _actor(api, request)
    internal = internal_caller(api, request) or getattr(request.app.state, "auth", None) is None
    decided: dict[str, bool] = {}

    def redact(project_id: str | None) -> bool:
        if not project_id or internal or not api.settings.clearance_enabled:
            return False
        if project_id not in decided:
            decided[project_id] = project_clearance_refusal(api, project_id, actor.user) is not None
        return decided[project_id]

    return redact


def actor_filter(raw: str | None) -> tuple[str, bool] | None:
    """When *raw* names a non-user audit actor, return ``(needle, is_prefix)``:
    ``agent:`` matches every ``agent:*`` entry; ``agent:<id>`` or ``tok_<id>`` normalizes
    to exact ``agent:<id>``; ``local``, ``system`` and ``cli`` match themselves. Token ids
    are stored in lower case (``tok_`` + hex), so one typed in another case still matches.
    A value with ``@`` is an e-mail address even when it starts with ``tok_``."""
    value = (raw or "").strip()
    if not value:
        return None
    lower = value.lower()
    if lower == "agent:":
        return ("agent:", True)
    if lower.startswith("agent:"):
        ident = value[6:]
        return ("agent:" + (ident.lower() if ident.lower().startswith("tok_") else ident), False)
    if lower.startswith("tok_") and "@" not in value:
        return ("agent:" + lower, False)
    if lower in ("local", "system", "cli"):
        return (lower, False)
    return None


def list_audit_by_actor(
    accounts: Accounts,
    needle: str,
    *,
    prefix: bool = False,
    project_id: str | None = None,
    action: str | None = None,
    before_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Page through ``accounts.list_audit`` keeping rows whose ``actor`` matches *needle*
    (exact match, or ``startswith`` when *prefix*). Works identically on SQLite and Postgres.

    The database narrows the rows first (non-user actors whose stored detail contains
    *needle*), so a rare or unknown actor does not pull the whole log through Python; the
    comparison below still decides (the text may occur in another detail field). The pattern
    is the needle as the stored JSON spells it, with the ``LIKE`` wildcards escaped."""
    matched: list[dict[str, Any]] = []
    cursor = before_id
    spelled = json.dumps(needle, ensure_ascii=False)[1:-1]
    like = "%" + re.sub(r"([!%_])", r"!\1", spelled) + "%"
    batch_size = min(1000, max(limit * 4, 200))
    while len(matched) < limit:
        batch = accounts.list_audit(
            project_id=project_id,
            action=action,
            before_id=cursor,
            limit=batch_size,
            detail_like=like,
        )
        if not batch:
            break
        for entry in batch:
            actor = str(entry.get("actor") or "")
            if actor.startswith(needle) if prefix else actor == needle:
                matched.append(entry)
                if len(matched) >= limit:
                    break
        if len(batch) < batch_size:
            break
        cursor = batch[-1]["id"]
    return matched


def audit_router(api: Api, prefix: str) -> APIRouter:
    from ontology.web.api import ApiError
    from ontology.web.projects import resolve

    router = APIRouter(prefix=prefix)

    def audit_scope(request: Request, project: str | None) -> str | None:
        """The project id the caller may read the log of (None: the whole installation)."""
        actor = _actor(api, request)
        if project:
            # 404 for a non-member; the audit log is management (no project content)
            ctx = resolve(api, project, request, clearance=False)
            if not actor.is_admin:
                ctx.require("audit.read")
            return ctx.id
        if not actor.is_admin:
            raise ApiError(400, "project_required", "name a project you own (?project=)")
        return None

    @router.get("/audit/actions")
    def audit_action_names(
        request: Request, project: str | None = Query(None, max_length=80)
    ) -> dict[str, Any]:
        """The filter options: every registered action plus any other present in the log."""
        project_id = audit_scope(request, project)
        seen = Accounts(api.store).audit_actions(project_id=project_id)
        return {"actions": sorted(set(known_actions()) | set(seen))}

    @router.get("/audit")
    def list_audit(
        request: Request,
        project: str | None = Query(None, max_length=80),
        user: str | None = Query(None, max_length=320),
        action: str | None = Query(None, max_length=100),
        before_id: int | None = Query(None, ge=1),
        limit: int = Query(100, ge=1, le=500),
    ) -> dict[str, Any]:
        project_id = audit_scope(request, project)
        accounts = Accounts(api.store)
        matched_actor = actor_filter(user)
        if matched_actor is not None:
            entries = list_audit_by_actor(
                accounts,
                matched_actor[0],
                prefix=matched_actor[1],
                project_id=project_id,
                action=action or None,
                before_id=before_id,
                limit=limit,
            )
        else:
            user_id = None
            if user:
                found = accounts.get(user) or accounts.by_email(user)
                if found is None:
                    return {"entries": [], "next_before_id": None}
                user_id = found.id
            entries = accounts.list_audit(
                project_id=project_id,
                user_id=user_id,
                action=action or None,
                before_id=before_id,
                limit=limit,
            )
        slugs = {p.id: p.slug for p in api.store.list_projects(include_archived=True)}
        redact = _audit_redactor(api, request)
        for entry in entries:
            entry["project"] = slugs.get(entry["project_id"]) if entry["project_id"] else None
            if redact(entry["project_id"]):  # the trail stays, its content does not
                entry.update(target="", detail={}, redacted=True)
        next_id = entries[-1]["id"] if len(entries) == limit else None
        return {"entries": entries, "next_before_id": next_id}

    return router
