# SPDX-License-Identifier: MIT
"""Projects in the REST API: the :class:`ProjectContext` dependency every project-scoped
route takes, and the project management routes (``/api/projects``).

Routes
------
Every project-scoped route exists twice, with the same handler:

* canonical: ``/api/projects/{project}/...`` -- ``{project}`` is the project's slug (or
  its id); an unknown one is 404 ``unknown_project``;
* alias: ``/api/...`` -- the default project (the URLs, the CLI and the UI from before
  projects keep working unchanged).

Installation-wide routes have no project: ``/api/status``, ``/api/providers/test``,
``/api/settings`` (models, providers, restart) and the management routes below. The
outside-agent surfaces (``/mcp``, ``/agent/v1``) take the project from the bearer token.

Archived projects are read-only: a write (any method but GET/HEAD/OPTIONS) is 409
``project_archived``, except the routes whose handler is marked
:func:`allowed_when_archived` (matched by the route's endpoint, never by path suffix):
``POST .../archive`` / ``.../unarchive`` and the playground's questions
(``POST .../playground/chat|sql|sparql``), which read the ontology.

Ownership: a route that looks an object up by a store-wide id (a run, a source, a token, a
conversation, a review item) goes through ``ctx.store`` (a
:class:`~ontology.store.db.ProjectStore`), which answers "missing" for another
project's object -- the route answers 404, never 403, so a project cannot probe another
project's ids.

Permissions
-----------
With ``ONTOLOGY_AUTH=off`` (the default) every caller past the host guard may do
everything; :attr:`ProjectContext.actor` is the tailnet login or ``"local"``.

With ``ONTOLOGY_AUTH=accounts`` :func:`resolve` takes the signed-in user (401
``login_required`` without one), their membership in the project (404 ``unknown_project``
for a non-member: a project's existence is not revealed; admins are owners of every
project) and puts the role on the context; ``ctx.actor`` is the user's email (what
``decided_by`` and the audit log record). Routes call :meth:`ProjectContext.require` with a
permission of :data:`PROJECT_PERMISSIONS` (403 ``forbidden``, the body's ``permission``
names it); installation-wide routes call :func:`require_installation` (admins only). The
role table is :data:`PROJECT_PERMISSIONS`: viewer reads, downloads and asks the
playground; reviewer also decides reviews and applies them; editor also changes sources,
starts builds and exports and manages agent tokens; owner also manages the project and its
members and reads its audit log.

Archived projects: playground questions (:func:`playground_question`) stay allowed unless
``ONTOLOGY_ARCHIVED_PLAYGROUND=deny`` (then 409 ``project_archived`` too).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from ontology.store.db import (
    Project,
    ProjectNotFound,
    ProjectStore,
    validate_new_slug,
    validate_slug,
)

if TYPE_CHECKING:  # pragma: no cover - api imports this module
    from ontology.web.api import Api

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
#: Attribute :func:`allowed_when_archived` sets on a route handler.
ARCHIVED_OK_ATTR = "_ontology_allowed_when_archived"
#: Attribute :func:`playground_question` sets on a route handler.
PLAYGROUND_ATTR = "_ontology_playground_question"
#: Attribute :func:`management_route` sets on a route handler.
CLEARANCE_EXEMPT_ATTR = "_ontology_clearance_exempt"

# --- roles and permissions ----------------------------------------------------------------

#: Project roles, weakest first (a role has every permission of the roles before it).
ROLE_ORDER = ("viewer", "reviewer", "editor", "owner")

#: The permission table: each project permission and the weakest role that has it. The one
#: place roles are defined -- :meth:`ProjectContext.require`, ``/api/auth/me`` and the tests
#: read it. Admins are owners of every project.
PROJECT_PERMISSIONS: dict[str, str] = {
    "project.read": "viewer",  # every GET of the project: sources, runs, ontology, review list
    "exports.read": "viewer",  # download exports
    "playground.ask": "viewer",  # chat / SQL / SPARQL, the index, reading conversations
    "review.decide": "reviewer",  # decide and undo review items
    "review.apply": "reviewer",  # apply runs (decisions -> a new revision)
    "sources.write": "editor",  # add / delete sources, load samples
    "runs.start": "editor",  # build and export runs (and cancelling runs)
    "agent.tokens": "editor",  # list / create / rotate / revoke agent tokens, their usage
    "playground.manage": "editor",  # delete playground conversations (no per-user owner yet)
    "project.manage": "owner",  # rename, archive, unarchive
    "members.manage": "owner",  # add / change / remove members
    "sources.grade": "owner",  # confirm the data grade of sources
    "revisions.publish": "owner",  # publish the newest candidate revision, restore a published one
    "audit.read": "owner",  # the project's audit log
}

#: Installation-wide permissions (no project): admins only.
INSTALLATION_PERMISSIONS = (
    "project.create",
    "project.delete",  # delete an archived project for good
    "settings.manage",  # settings, provider test, restart
    "users.manage",  # /api/users
    "audit.read_all",  # the whole audit log
)

#: Every permission (documentation and tests).
PERMISSIONS = (*PROJECT_PERMISSIONS, *INSTALLATION_PERMISSIONS)


def role_permissions(role: str | None) -> list[str]:
    """The project permissions of *role* (None = no access), in table order."""
    if role not in ROLE_ORDER:
        return []
    rank = ROLE_ORDER.index(role)
    return [p for p, least in PROJECT_PERMISSIONS.items() if ROLE_ORDER.index(least) <= rank]


def role_allows(role: str | None, permission: str) -> bool:
    least = PROJECT_PERMISSIONS.get(permission)
    if least is None or role not in ROLE_ORDER:
        return False
    return ROLE_ORDER.index(role) >= ROLE_ORDER.index(least)


def _forbidden(permission: str) -> Exception:
    from ontology.web.api import ApiError

    return ApiError(
        403, "forbidden", f"this needs the {permission!r} permission", permission=permission
    )


@dataclass(frozen=True)
class ProjectContext:
    """The project a request works on, and who asks.

    ``store`` is the project's :class:`ProjectStore` (every read and write limited to
    it); ``actor`` the caller's name (the user's email with accounts on; else the tailnet
    login or ``"local"``) -- it is what ``decided_by`` and the audit log record; ``alias``
    True when the request came through an ``/api/...`` alias of the default project;
    ``role`` the caller's role in the project (admins and accounts-off callers: ``owner``);
    ``user_id`` the signed-in user (None: accounts off, the CLI); ``ip`` the client; ``internal``
    the CLI (the machine administrator)."""

    store: ProjectStore
    actor: str = "local"
    alias: bool = False
    role: str = "owner"
    is_admin: bool = True
    user_id: str | None = None
    ip: str = ""
    via: str = ""
    #: the request carries this installation's local key (the CLI): the machine administrator
    internal: bool = False
    #: the signed-in user's clearance (an unknown one counts as ``O``: fail closed)
    clearance: str = "O"
    clearance_active: bool = False

    def require_cleared_for(self, required: str) -> None:
        """403 ``clearance`` unless the caller's clearance reaches *required* (never for the
        CLI, nor with clearance off). Audited."""
        from ontology import grades

        if self.internal or not self.clearance_active:
            return
        if not grades.clearance_allows(self.clearance, required):
            from ontology.web.api import ApiError

            held = grades.CODES[grades.clearance_rank(self.clearance)]
            self.audit_clearance_refusal(required, held, "confirm_source_grades")
            raise ApiError(
                403,
                "clearance",
                f"this needs clearance {required}: your clearance is {held}",
                required=required,
                clearance=held,
            )

    @property
    def project(self) -> Project:
        return self.store.project

    @property
    def id(self) -> str:
        return self.store.id

    @property
    def slug(self) -> str:
        return self.store.slug

    def can(self, permission: str) -> bool:
        if self.is_admin:
            return True
        return role_allows(self.role, permission)

    def require(self, permission: str) -> None:
        """403 ``forbidden`` (``permission`` names what was missing) unless the caller's
        role has *permission* in this project (see :data:`PROJECT_PERMISSIONS`)."""
        if not self.can(permission):
            raise _forbidden(permission)

    @property
    def permissions(self) -> list[str]:
        return list(PROJECT_PERMISSIONS) if self.is_admin else role_permissions(self.role)

    def audit(self, action: str, target: str = "", detail: dict[str, Any] | None = None) -> None:
        """Record *action* on this project in the audit log (never a secret in *detail*)."""

        audit(
            self.store.store,
            action,
            self.actor,
            self.user_id,
            self.via,
            self.ip,
            project_id=self.id,
            target=target,
            detail=detail,
        )

    def audit_clearance_refusal(self, required: str, clearance: str, what: str) -> None:
        """Record a request refused because the user's clearance is below the project's
        grade (*what*: the route handler's name)."""
        self.audit(
            "clearance.refused",
            target=what,
            detail={"required": required, "clearance": clearance},
        )

    def audit_refusal(self, settings: Any, grade: str, code: str, what: str) -> None:
        """Record that a request was refused because of its data grade (grade routing):
        *code* is ``model_not_allowed`` or ``embedding_not_allowed``; *what* names the
        request (build, chat, sql, draft, verify, eval)."""
        from ontology import model_route

        self.audit(
            "model.refused",
            target=what,
            detail=model_route.refusal_detail(settings, grade, code, what),
        )


def audit(
    store: Any,
    action: str,
    actor: str,
    user_id: str | None,
    via: str = "",
    ip: str = "",
    *,
    project_id: str | None = None,
    target: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    """Append to the audit log: a user's entry carries its ``user_id``; any other caller
    (accounts off, the CLI) its name as ``actor``. The CLI's entries say ``via: cli``."""
    from ontology.store.accounts import Accounts

    body = dict(detail or {})
    if via in ("cli", "internal"):
        body["via"] = "cli"
    Accounts(store).record(
        action,
        user_id=user_id,
        actor=None if user_id else actor,
        project_id=project_id,
        target=target,
        detail=body,
        ip=ip,
    )


def request_actor(api: Api, request: Request) -> Any:
    """The caller of *request* as an :class:`~ontology.web.auth.Actor` (None: signed out
    with accounts on). Without the service's sign-in state (the CLI's in-process app) the
    caller is the trusted CLI: an admin named ``cli`` (or ``X-Ontology-As``)."""
    from ontology.web.auth import Actor, cli_actor, current_user

    if getattr(request.app.state, "auth", None) is None:
        if not api.settings.accounts_enabled:
            return Actor(name=api.decided_by(request), is_admin=True, via="off")
        return cli_actor(api, request)
    return current_user(request)


def require_installation(actor: Any, permission: str) -> None:
    """The installation-wide counterpart of :meth:`ProjectContext.require`: *actor* is the
    request (or an :class:`~ontology.web.auth.Actor`); 401 ``login_required`` when
    signed out, 403 ``forbidden`` unless an admin (accounts off: everyone is)."""
    from ontology.web.api import ApiError
    from ontology.web.auth import Actor

    if isinstance(actor, Request):
        api = actor.app.state.api
        actor = request_actor(api, actor)
        if actor is None:
            raise ApiError(401, "login_required", "sign in first")
    if isinstance(actor, Actor) and not actor.is_admin:
        raise _forbidden(permission)


def allowed_when_archived(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Mark a non-GET route *handler* as allowed on an archived project (it reads only:
    the archive/unarchive routes, the playground's questions). Put it under the route
    decorator, so the marked function is the one registered."""
    setattr(handler, ARCHIVED_OK_ATTR, True)
    return handler


def playground_question(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Mark a playground question route (chat, SQL, SPARQL): allowed on an archived project
    unless ``ONTOLOGY_ARCHIVED_PLAYGROUND=deny``."""
    setattr(handler, PLAYGROUND_ATTR, True)
    return allowed_when_archived(handler)


def is_write(request: Request) -> bool:
    """Whether *request* changes the project (refused on an archived one): every method
    but GET/HEAD/OPTIONS, unless the matched route's handler is
    :func:`allowed_when_archived`."""
    if request.method.upper() in SAFE_METHODS:
        return False
    return not getattr(request.scope.get("endpoint"), ARCHIVED_OK_ATTR, False)


def management_route(handler: Callable[..., Any]) -> Callable[..., Any]:
    """Mark a route *handler* as project **management** (list, add, delete, grade, run,
    member and audit routes): it answers whatever the caller's clearance, because it shows
    no project content. Every other project route is refused with 403 ``clearance`` while
    the user's clearance is below the project's grade (default deny, see :func:`resolve`).
    Put it under the route decorator, like :func:`allowed_when_archived`."""
    setattr(handler, CLEARANCE_EXEMPT_ATTR, True)
    return handler


def _archived_refused(api: Api, request: Request) -> bool:
    if is_write(request):
        return True
    return api.settings.archived_playground == "deny" and bool(
        getattr(request.scope.get("endpoint"), PLAYGROUND_ATTR, False)
    )


def member_role(api: Api, project_id: str, user: Any) -> str | None:
    """*user*'s role in the project: ``owner`` for an admin, None for a non-member."""
    from ontology.store.accounts import Accounts

    if user is None or not user.active:
        return None
    if user.is_admin:
        return "owner"
    return Accounts(api.store).role_of(project_id, user.id)


def project_clearance_refusal(api: Api, project_id: str, user: Any) -> tuple[str, str] | None:
    """``(required grade, the user's clearance)`` when *user* may not read the project's
    content, else None. Only with accounts and data grades on; an unknown or missing clearance
    counts as ``O``. Decided now: a changed source grade or clearance applies at once."""
    from ontology import grades, model_route

    if not api.settings.clearance_enabled:
        return None
    clearance = user.clearance if user is not None else "O"
    if grades.clearance_rank(clearance) >= grades.clearance_rank(grades.TOP):
        return None  # cleared for everything: no need to read the sources
    required = model_route.clearance_grade(api.store, project_id=project_id)
    if grades.clearance_allows(clearance, required):
        return None
    return required, grades.CODES[grades.clearance_rank(clearance)]


def content_redacted(api: Api, ctx: ProjectContext) -> bool:
    """True when the caller's clearance is below the project's grade, on a route that stays
    open for management: such a caller gets progress (steps, statuses), never log text, step
    details or error texts, which carry ontology content. Never for the CLI."""
    if ctx.internal or not api.settings.clearance_enabled:
        return False
    return project_clearance_refusal(api, ctx.id, _ClearanceHolder(ctx.clearance)) is not None


class _ClearanceHolder:
    def __init__(self, clearance: str) -> None:
        self.clearance = clearance


def resolve(
    api: Api,
    ref: str | None,
    request: Request,
    *,
    alias: bool = False,
    clearance: bool = True,
) -> ProjectContext:
    """The :class:`ProjectContext` of *ref* (a slug or id; None = the default project)
    for *request*: 401 ``login_required`` (accounts on, signed out), 404
    ``unknown_project`` (also for a project the user is not a member of), 409
    ``project_archived`` for a write.

    With accounts and data grades on, a user whose clearance is below the project's grade (the
    highest effective grade of its sources) is refused with 403 ``clearance`` (``required``,
    ``clearance``) -- admins too, the CLI (the local key) never. This is the default for every
    project route; only a handler marked :func:`management_route` (or a dependency made with
    ``clearance=False``) skips it."""
    from ontology.web.api import ApiError
    from ontology.web.auth import client_ip, internal_caller

    actor = request_actor(api, request)
    if actor is None:
        raise ApiError(401, "login_required", "sign in first")
    try:
        view = api.store.project(ref)
    except ProjectNotFound as exc:
        raise ApiError(404, "unknown_project", f"unknown project {str(ref)[:80]!r}") from exc
    role = "owner"
    if not actor.is_admin:
        role = member_role(api, view.id, actor.user) or ""
        if not role:  # hide the project's existence
            raise ApiError(404, "unknown_project", f"unknown project {str(ref)[:80]!r}")
    if view.project.archived and _archived_refused(api, request):
        raise ApiError(
            409,
            "project_archived",
            f"project {view.slug!r} is archived: unarchive it to change it",
        )
    ctx = ProjectContext(
        store=view,
        actor=actor.name,
        alias=alias,
        role=role,
        is_admin=actor.is_admin,
        user_id=actor.user_id,
        ip=client_ip(request),
        via=actor.via,
        # the CLI: its key, or its in-process app (no sign-in state at all)
        internal=internal_caller(api, request) or getattr(request.app.state, "auth", None) is None,
        clearance=getattr(actor.user, "clearance", None) or "O",
        clearance_active=api.settings.clearance_enabled,
    )
    ctx.require("project.read")  # every request
    exempt = getattr(request.scope.get("endpoint"), CLEARANCE_EXEMPT_ATTR, False)
    if clearance and not exempt and not ctx.internal:
        refused = project_clearance_refusal(api, view.id, actor.user)
        if refused is not None:
            required, held = refused
            endpoint = request.scope.get("endpoint")
            ctx.audit_clearance_refusal(required, held, getattr(endpoint, "__name__", "request"))
            raise ApiError(
                403,
                "clearance",
                f"this project's data is graded {required}: your clearance is {held}",
                required=required,
                clearance=held,
            )
    return ctx


def path_project(api: Api, *, clearance: bool = True) -> Callable[..., ProjectContext]:
    """Dependency of the canonical routes: ``{project}`` from the path. ``clearance=False``:
    a management route that answers whatever the caller's clearance."""

    def dependency(project: str, request: Request) -> ProjectContext:
        return resolve(api, project, request, clearance=clearance)

    return dependency


def default_project(api: Api, *, clearance: bool = True) -> Callable[..., ProjectContext]:
    """Dependency of the ``/api/...`` aliases: the default project."""

    def dependency(request: Request) -> ProjectContext:
        return resolve(api, None, request, alias=True, clearance=clearance)

    return dependency


# --- management ---------------------------------------------------------------------------


class ProjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(min_length=1, max_length=40)
    name: str = Field("", max_length=200)
    description: str = Field("", max_length=2000)


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str | None = Field(None, min_length=1, max_length=40)
    name: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=2000)
    publish_approval: StrictBool | None = None


def _run_brief(run: Any) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "id": run.id,
        "kind": run.kind,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
    }


def project_dict(api: Api, project: Project) -> dict[str, Any]:
    """One project with its counts (``GET /api/projects`` rows)."""
    view = ProjectStore(api.store, project)
    head = view.latest_snapshot(with_model=False)
    runs = view.list_runs(None, limit=1)
    active = api.runs.busy(project=view.id) is not None or bool(view.active_runs())
    approval: dict[str, Any] = {}
    if project.publish_approval:  # the keys exist only while publish approval is on
        published = project.published_revision
        latest = head.revision if head else None
        approval = {
            "publish_approval": True,
            "published_revision": published,
            "candidate_revision": latest
            if latest is not None and latest > (published or 0) and not head.published_at
            else None,
        }
    return {
        "id": project.id,
        "slug": project.slug,
        "name": project.name,
        "description": project.description,
        "created_at": project.created_at,
        "archived_at": project.archived_at,
        "archived": project.archived,
        "default": view.is_default,
        "latest_revision": head.revision if head else None,
        "latest_revision_at": head.created_at if head else None,
        **approval,
        "sources": len(view.list_sources()),
        "last_build": _run_brief(view.latest_project_run("build")),
        "last_run": _run_brief(runs[0] if runs else None),
        "active": active,
        "api_base": f"/api/projects/{project.slug}",
    }


def _check_switch(api: Api, ctx: ProjectContext, enabled: bool) -> None:
    """Raise the refusal :func:`_switch_approval` would raise, changing nothing."""
    from ontology import publishing
    from ontology.web.publish_api import refusal_error, require_accounts

    view = ctx.store
    on = view.get_publish_state()[0]
    if not enabled and on:
        require_accounts(api, ctx)  # accounts off: switching off is for the terminal
    if enabled and not on:
        refusal = publishing.can_enable(view.store, view, api.settings)
    elif not enabled and on:
        refusal = publishing.check_disable(view, publishing.Actor(ctx.actor, ctx.user_id))
    else:
        refusal = None
    if refusal is not None:
        raise refusal_error(publishing.PublishRefused(refusal))


def _switch_approval(api: Api, ctx: ProjectContext, enabled: bool) -> None:
    """Switch publish approval on or off (a no-op when it already is so): 409 with the
    refusal code when it cannot be switched on."""
    from ontology import publishing
    from ontology.web.publish_api import refusal_error

    actor = publishing.Actor(ctx.actor, ctx.user_id)
    try:
        if enabled and not ctx.store.get_publish_state()[0]:
            publishing.enable(ctx.store, actor, api.settings, audit=ctx.audit)
        elif not enabled and ctx.store.get_publish_state()[0]:
            publishing.disable(ctx.store, actor, audit=ctx.audit)
    except publishing.PublishRefused as exc:
        raise refusal_error(exc) from exc


def _validation(exc: Exception) -> Any:
    from ontology.web.api import ApiError, _validation_text

    return ApiError(400, "invalid_request", _validation_text(exc))


def _slug(slug: str, current: str | None = None) -> str:
    """*slug* when a project may take it (:func:`validate_new_slug`); the project's
    *current* slug, resent unchanged, only needs to be well-formed."""
    from ontology.web.api import ApiError

    try:
        return (validate_slug if slug == current else validate_new_slug)(slug)
    except ValueError as exc:
        raise ApiError(400, "invalid_slug", str(exc)) from exc


def rename_project(api: Api, ctx: ProjectContext, patch: ProjectPatch) -> Project:
    """Apply *patch*; a slug change also renames ``exports/<old>/`` to ``exports/<new>/``,
    both or neither. A slug change is refused (409 ``run_active``) while anything else
    uses the project: it takes the run manager's project claim (this service), then the
    global build gate (``hold_engine``) and the project's ``WORKSPACE_LEASE`` lease (every
    process: a CLI build, export or apply holds them), and checks for active runs."""
    from ontology.engine.build import WORKSPACE_LEASE
    from ontology.engine.jobs import JobError, hold_engine
    from ontology.store.db import SourceBusy
    from ontology.web.api import ApiError
    from ontology.web.runs import WORKSPACE, RunStartError

    store = api.store
    if patch.name is not None and not patch.name.strip():
        raise ApiError(400, "invalid_request", "name: must not be blank")
    new_slug = _slug(patch.slug, ctx.slug) if patch.slug is not None else None
    if new_slug is None or new_slug == ctx.slug:
        try:
            return store.rename_project(ctx.id, name=patch.name, description=patch.description)
        except ValueError as exc:
            raise ApiError(400, "invalid_request", str(exc)) from exc
    if store.get_project(new_slug) is not None:
        raise ApiError(409, "project_exists", f"project {new_slug!r} already exists")
    try:
        api.runs.claim(WORKSPACE, "rename", project=ctx.id)
    except RunStartError as exc:
        raise ApiError(
            409, "run_active", f"{exc}; rename the project when it has finished"
        ) from exc
    try:
        with ExitStack() as held:
            try:
                held.enter_context(hold_engine(ctx.store, "rename"))
                held.enter_context(ctx.store.lease([WORKSPACE_LEASE], "rename"))
            except (JobError, SourceBusy) as exc:
                raise ApiError(
                    409, "run_active", f"{exc}; rename the project when it has finished"
                ) from exc
            return _rename_held(api, ctx, patch, new_slug)
    finally:
        api.runs.release(WORKSPACE, project=ctx.id)


def _rename_held(api: Api, ctx: ProjectContext, patch: ProjectPatch, new_slug: str) -> Project:
    """The slug change itself, with every claim and lease of :func:`rename_project` held."""
    from ontology.engine.export_job import project_exports_dir, rename_project_exports
    from ontology.web.api import ApiError

    store = api.store
    if ctx.store.active_runs():  # a CLI run of this project
        raise ApiError(409, "run_active", "a run of this project is active: try again later")
    old_dir = project_exports_dir(api.settings, ctx.slug)
    new_dir = project_exports_dir(api.settings, new_slug)
    if new_dir.exists() or new_dir.is_symlink():
        raise ApiError(
            409, "exports_conflict", f"the exports folder {new_dir.name!r} already exists"
        )
    moved = old_dir.is_dir() and rename_project_exports(api.settings, ctx.slug, new_slug)
    try:
        return store.rename_project(
            ctx.id, name=patch.name, slug=new_slug, description=patch.description
        )
    except ValueError as exc:
        if moved:  # put the folder back: both or neither
            rename_project_exports(api.settings, new_slug, ctx.slug)
        code = "project_exists" if "already exists" in str(exc) else "invalid_request"
        raise ApiError(409 if code == "project_exists" else 400, code, str(exc)) from exc
    except BaseException:
        if moved:
            rename_project_exports(api.settings, new_slug, ctx.slug)
        raise


def delete_project(api: Api, ctx: ProjectContext, *, force: bool = False) -> dict[str, Any]:
    """Delete the archived project of *ctx* for good (``DELETE /api/projects/{project}``).

    Refused (409) for the default project (``default_project``), a project that is not
    archived (``project_not_archived``) and while anything uses it (``run_active``: the
    same claim, build gate and ``WORKSPACE_LEASE`` as a slug change, then no active run
    -- stale ones are reaped -- and no running evaluation). Then each source is removed
    like ``DELETE /sources/{name}`` (documents sources first: their synonyms come off the
    Terms of the project's structured sources, which must still be registered; a files
    source's ``ontology_src_*`` database is dropped, a database source's own database
    never). A failed removal stops with 409 ``remove_failed``: the project stays archived
    with the sources not yet removed, and a retry continues. Then every row of the
    project goes in one store transaction (:meth:`Store.delete_project`) and, best
    effort, its files (:func:`_delete_project_files`). Returns ``{slug, sources,
    revisions, messages}``."""
    from ontology.engine.build import WORKSPACE_LEASE
    from ontology.engine.jobs import JobError, hold_engine
    from ontology.store.db import SourceBusy
    from ontology.web.api import ApiError
    from ontology.web.runs import WORKSPACE, RunStartError

    if ctx.store.is_default:
        raise ApiError(409, "default_project", "the default project cannot be deleted")
    if not ctx.project.archived:
        raise ApiError(
            409, "project_not_archived", f"archive project {ctx.slug!r} before deleting it"
        )
    busy = "; delete the project when it has finished"
    try:
        api.runs.claim(WORKSPACE, "delete", project=ctx.id)
    except RunStartError as exc:
        raise ApiError(409, "run_active", f"{exc}{busy}") from exc
    try:
        with ExitStack() as held:
            try:
                held.enter_context(hold_engine(ctx.store, "delete"))
                held.enter_context(ctx.store.lease([WORKSPACE_LEASE], "delete"))
            except (JobError, SourceBusy) as exc:
                raise ApiError(409, "run_active", f"{exc}{busy}") from exc
            return _delete_held(api, ctx, force=force)
    finally:
        api.runs.release(WORKSPACE, project=ctx.id)


def delete_impact(api: Api, ctx: ProjectContext) -> dict[str, Any]:
    """What deleting the project of *ctx* affects (``GET .../delete-impact``): its agent
    tokens (the active ones with their calls of the last 30 days; the revoked or expired
    ones counted), its sources by kind (a files source's ``ontology_src_*`` database, a
    database source's masked locator -- that database itself is kept) and the row counts
    of :meth:`Store.project_delete_impact` plus the exported revisions. Reads only."""
    from ontology.structured import pipeline
    from ontology.web.api import export_listing, mask

    tokens = ctx.store.agent_tokens()
    calls = {row["token_id"]: int(row["calls"]) for row in tokens.usage(30)["by_token"]}
    active: list[dict[str, Any]] = []
    inactive = 0
    for token in tokens.list_tokens():
        if token.status != "active":
            inactive += 1
            continue
        active.append(
            {
                "id": token.id,
                "name": token.name,
                "scopes": list(token.scopes),
                "last_used_at": token.last_used_at,
                "expires_at": token.expires_at,
                "calls_30d": calls.get(token.id, 0),
            }
        )
    files: list[dict[str, Any]] = []
    databases: list[dict[str, Any]] = []
    documents = 0
    for source in ctx.store.list_sources():
        if source.kind == "files":
            files.append({"name": source.name, "database": pipeline.catalog_database_name(source)})
        elif source.kind == "database":
            databases.append(
                {"name": source.name, "locator": mask(pipeline.display_locator(source))}
            )
        elif source.kind == "documents":
            documents += 1
    counts = ctx.store.root.project_delete_impact(ctx.id)
    counts["exported_revisions"] = len(export_listing(api.settings, ctx.store))
    return {
        "tokens": {"active": active, "inactive": inactive},
        "sources": {"files": files, "database": databases, "documents": documents},
        "counts": counts,
    }


def _refuse_if_busy(api: Api, ctx: ProjectContext) -> None:
    """409 ``run_active`` while a run of the project (any process; stale ones are reaped
    first) or an evaluation run this service works on is active."""
    from ontology.engine import jobs
    from ontology.web import eval_api
    from ontology.web.api import ApiError

    root = ctx.store.root
    for run in ctx.store.active_runs():
        reason = jobs.stale_reason(root, run)
        if reason is not None and jobs.reap_run(root, run, reason):
            continue
        raise ApiError(
            409, "run_active", f"{run.kind} run {run.id} of this project is active: try later"
        )
    evals = ctx.store.evaluation()
    live = eval_api.jobs_of(api)
    with live.lock:  # a run being started registers under this lock before it commits
        evals.sweep(set(live.live))  # rows of a restarted service are closed
    running = evals.running()
    if running is not None:
        raise ApiError(
            409, "run_active", f"evaluation run {running['id']} is running: cancel it first"
        )


def _delete_held(api: Api, ctx: ProjectContext, *, force: bool) -> dict[str, Any]:
    """The deletion itself, with every claim and lease of :func:`delete_project` held."""
    import shutil

    from ontology.structured import remove
    from ontology.web.api import ApiError, mask

    _refuse_if_busy(api, ctx)
    # re-read: an owner may have unarchived the project since the request started
    fresh = api.store.get_project(ctx.id)
    if fresh is None or not fresh.archived:
        raise ApiError(409, "project_not_archived", f"project {ctx.slug!r} is no longer archived")
    view = ctx.store
    # what the files cleanup needs, read before the rows go: (source name, run id) of
    # every run (a source's runs go with the source)
    names = {s.id: s.name for s in view.list_sources()}
    runs = [(names.get(r.source_id or ""), r.id) for r in view.list_runs(None, limit=1 << 30)]
    messages: list[str] = []
    # documents first: their synonyms come off Terms of the structured sources
    sources = sorted(view.list_sources(), key=lambda s: (s.kind != "documents", s.name))
    for source in sources:
        upload = api.uploads_root(view) / source.name
        is_upload = api._is_upload(source, view)
        try:
            remove.remove_source(
                api.settings,
                view,
                source,
                drop_db=source.kind == "files",  # never a database source's own database
                force=force,
                notify=lambda m, _w: messages.append(mask(m)),
            )
        except remove.RemoveError as exc:
            raise ApiError(409, "remove_failed", mask(str(exc)), messages=messages) from exc
        except Exception as exc:  # a database error mid-teardown: the project stays too
            logging.getLogger("ontology.projects").exception(
                "project delete: removing source %s failed", source.name
            )
            detail = mask(f"removing source {source.name!r} failed: {exc}")
            raise ApiError(409, "remove_failed", detail, messages=messages) from exc
        if is_upload and upload.is_dir() and not upload.is_symlink():
            shutil.rmtree(upload, ignore_errors=True)
    removed = len(sources)
    from ontology.store.db import ProjectNotArchived

    try:
        counts = view.root.delete_project(ctx.id)
    except ProjectNotArchived as exc:
        raise ApiError(409, "project_not_archived", str(exc)) from exc
    with api._freshness_lock:
        api._fresh.pop(ctx.id, None)
    _delete_project_files(api, ctx, runs)
    return {
        "slug": ctx.slug,
        "sources": removed + counts["sources"],
        "revisions": counts["revisions"],
        "messages": messages,
    }


#: A playground Turtle cache file: ``ontology-<project id>-r<rev>-<hash>.ttl``.
_CACHE_TTL = "ontology-{pid}-r"


def _inside(path: Path, root: Path) -> bool:
    """Whether *path*'s folder resolves inside *root* (a symlinked folder on the way that
    leads out of *root* is refused; *path* itself, when a symlink, is only unlinked)."""
    try:
        real_root = root.resolve()
        parent = path.parent.resolve()
    except OSError:
        return False
    return parent == real_root or real_root in parent.parents


def _rm(path: Path, root: Path) -> None:
    """Remove *path* (a folder or a file) when it lies inside *root* (one of the
    installation's top folders); a symlink is unlinked, never followed. Failures are
    logged, never raised."""
    import shutil

    if not (path.exists() or path.is_symlink()) or not _inside(path, root):
        return
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as exc:
        logging.getLogger("ontology.projects").warning(
            "project delete: could not remove %s: %s", path, exc
        )


def _delete_project_files(
    api: Api, ctx: ProjectContext, runs: list[tuple[str | None, str]]
) -> None:
    """Best effort, after the rows are gone: the project's uploads folder
    (``uploads/.projects/<id>/``), its revision folders in ``exports/<slug>/`` (those whose
    ``export.json`` names another project stay; the folder goes once empty), its playground
    Turtle cache, the logs of its runs and the report folders of its source runs
    (``exports/<source>/<run id>/`` -- never the ``<source>`` folder: another project's
    source may have the same name). ``reports/align/<source>/`` is not per project: kept."""
    from ontology.engine.export_job import LEGACY_ENTRY, read_export_metadata
    from ontology.web.runs import RUN_ID_RE, run_log_path

    settings = api.settings
    log = logging.getLogger("ontology.projects")
    home, exports = Path(settings.home), Path(settings.exports_dir)
    try:
        _rm(Path(api.uploads_dir) / ".projects" / ctx.id, Path(api.uploads_dir))
        folder = exports / ctx.slug
        if folder.is_dir() and not folder.is_symlink():
            for entry in folder.iterdir():
                if not LEGACY_ENTRY.fullmatch(entry.name):
                    continue
                meta = read_export_metadata(entry) if entry.is_dir() else None
                if meta and meta.get("project") != ctx.id:
                    continue  # another project's export (exports/ may be shared)
                _rm(entry, exports)
            try:
                folder.rmdir()  # only once empty
            except OSError:
                pass
        cache = home / "cache"
        if cache.is_dir():
            prefix = _CACHE_TTL.format(pid=ctx.id)
            for entry in cache.iterdir():
                if entry.name.startswith(prefix) and entry.name.endswith(".ttl"):
                    _rm(entry, cache)
        if api.store.shared:  # the logs are rows of the store
            api.store.delete_run_logs([run_id for _, run_id in runs if RUN_ID_RE.fullmatch(run_id)])
        for source_name, run_id in runs:
            if not RUN_ID_RE.fullmatch(run_id):
                continue
            _rm(run_log_path(settings, run_id), Path(settings.logs_dir))
            if source_name and "/" not in source_name and not source_name.startswith("."):
                _rm(exports / source_name / run_id, exports)
    except Exception as exc:  # noqa: BLE001 - the project is gone: never fail the request
        log.warning("project delete: files of %s not fully removed: %s", ctx.slug, exc)


def _perms(actor: Any, role: str) -> list[str]:
    return list(PROJECT_PERMISSIONS) if actor.is_admin else role_permissions(role)


def _clearance_view(
    api: Api, request: Request, actor: Any
) -> Callable[[str], dict[str, Any]] | None:
    """With accounts and data grades on: a function giving a project's ``grade`` and
    ``locked`` (the caller's clearance is below it; never for the CLI) for the project list;
    None when the feature is off (the rows then carry neither key)."""
    from ontology import grades, model_route
    from ontology.web.auth import internal_caller

    if not api.settings.clearance_enabled:
        return None
    internal = internal_caller(api, request) or getattr(request.app.state, "auth", None) is None
    held = actor.user.clearance if actor.user is not None else "O"

    def view(project_id: str) -> dict[str, Any]:
        grade = model_route.clearance_grade(api.store, project_id=project_id)
        return {"grade": grade, "locked": not internal and not grades.clearance_allows(held, grade)}

    return view


def build_router(api: Api, prefix: str) -> APIRouter:
    """``/api/projects`` (list, create) and ``/api/projects/{project}`` (show, patch,
    archive, unarchive, delete and its ``delete-impact`` preview). Archive keeps everything; only an archived project can be
    deleted, by an admin (:func:`delete_project`)."""
    from ontology.web.api import ApiError

    router = APIRouter(prefix=f"{prefix}/projects")
    ctx_dep = path_project(api, clearance=False)  # management: no project content

    @router.get("")
    def list_projects(request: Request, include_archived: bool = True) -> dict[str, Any]:
        actor = request_actor(api, request)
        if actor is None:
            raise ApiError(401, "login_required", "sign in first")
        projects = api.store.list_projects(include_archived=include_archived)
        roles: dict[str, str] = {}
        if not actor.is_admin:
            from ontology.store.accounts import Accounts

            roles = dict(Accounts(api.store).projects_of(actor.user_id)) if actor.user else {}
            projects = [p for p in projects if p.id in roles]
        rows = []
        clearance = _clearance_view(api, request, actor)
        for p in projects:
            role = "owner" if actor.is_admin else roles[p.id]
            row = {**project_dict(api, p), "role": role, "permissions": _perms(actor, role)}
            if clearance is not None:  # only with accounts and data grades on
                row.update(clearance(p.id))
            rows.append(row)
        return {"projects": rows, "default": api.store.default_project().slug}

    @router.post("", status_code=201)
    def create_project(body: dict[str, Any], request: Request) -> dict[str, Any]:
        try:
            req = ProjectIn.model_validate(body)
        except ValidationError as exc:
            raise _validation(exc) from exc
        require_installation(request, "project.create")
        slug = _slug(req.slug)
        try:
            view = api.store.create_project(
                slug, name=req.name.strip() or None, description=req.description
            )
        except ValueError as exc:
            raise ApiError(409, "project_exists", str(exc)) from exc
        actor = request_actor(api, request)
        if actor is not None and actor.user is not None:  # the creator owns it
            from ontology.store.accounts import Accounts

            Accounts(api.store).add_member(view.id, actor.user.id, "owner")
        if actor is not None:
            from ontology.web.auth import client_ip

            audit(
                api.store,
                "project.create",
                actor.name,
                actor.user_id,
                actor.via,
                client_ip(request),
                project_id=view.id,
                target=view.slug,
            )
        return project_dict(api, view.project)

    @router.get("/{project}")
    def show_project(ctx: ProjectContext = Depends(ctx_dep)) -> dict[str, Any]:  # noqa: B008
        return {**project_dict(api, ctx.project), "role": ctx.role, "permissions": ctx.permissions}

    @router.patch("/{project}")
    def patch_project(
        body: dict[str, Any],
        ctx: ProjectContext = Depends(ctx_dep),  # noqa: B008
    ) -> dict[str, Any]:
        ctx.require("project.manage")
        try:
            patch = ProjectPatch.model_validate(body)
        except ValidationError as exc:
            raise _validation(exc) from exc
        fields = patch.model_dump(exclude={"publish_approval"})
        switch = patch.publish_approval
        if switch is not None:
            # nothing is applied before everything is known to be acceptable: the switch's
            # own refusal and the name / slug checks come first, the switch comes last
            _check_switch(api, ctx, switch)
            if patch.name is not None and not patch.name.strip():
                raise ApiError(400, "invalid_request", "name: must not be blank")
            if patch.slug is not None:
                _slug(patch.slug, ctx.slug)
            if all(v is None for v in fields.values()):
                _switch_approval(api, ctx, switch)
                return project_dict(api, api.store.get_project(ctx.id) or ctx.project)
        before = ctx.slug
        project = rename_project(api, ctx, patch)
        ctx.audit(
            "project.rename",
            target=project.slug,
            detail={k: v for k, v in fields.items() if v is not None}
            | ({"old_slug": before} if before != project.slug else {}),
        )
        if switch is not None:
            _switch_approval(api, ctx, switch)
            project = api.store.get_project(ctx.id) or project
        return project_dict(api, project)

    @router.post("/{project}/archive")
    @allowed_when_archived
    def archive_project(ctx: ProjectContext = Depends(ctx_dep)) -> dict[str, Any]:  # noqa: B008
        ctx.require("project.manage")
        try:
            project = api.store.archive_project(ctx.id)
        except ValueError as exc:
            raise ApiError(409, "default_project", str(exc)) from exc
        ctx.audit("project.archive", target=ctx.slug)
        return project_dict(api, project)

    @router.post("/{project}/unarchive")
    @allowed_when_archived
    def unarchive_project(ctx: ProjectContext = Depends(ctx_dep)) -> dict[str, Any]:  # noqa: B008
        from ontology.web.runs import WORKSPACE, RunStartError

        ctx.require("project.manage")
        try:  # not while a delete (or build) holds the workspace
            api.runs.claim(WORKSPACE, "unarchive", project=ctx.id)
        except RunStartError as exc:
            raise ApiError(
                409, "run_active", f"{exc}; unarchive the project when it has finished"
            ) from exc
        try:
            project = api.store.unarchive_project(ctx.id)
        finally:
            api.runs.release(WORKSPACE, project=ctx.id)
        ctx.audit("project.unarchive", target=ctx.slug)
        return project_dict(api, project)

    @router.get("/{project}/delete-impact")
    def delete_impact_route(
        request: Request,
        ctx: ProjectContext = Depends(ctx_dep),  # noqa: B008
    ) -> dict[str, Any]:
        require_installation(request, "project.delete")
        return delete_impact(api, ctx)

    @router.delete("/{project}")
    @allowed_when_archived
    def delete_project_route(
        request: Request,
        force: bool = False,
        ctx: ProjectContext = Depends(ctx_dep),  # noqa: B008
    ) -> dict[str, Any]:
        require_installation(request, "project.delete")
        name = ctx.project.name
        body = delete_project(api, ctx, force=force)
        ctx.audit(  # after the delete: the entry keeps the deleted project's id
            "project.delete",
            target=body["slug"],
            detail={"name": name, "sources": body["sources"], "revisions": body["revisions"]},
        )
        return body

    from ontology.web.accounts_api import add_member_routes

    add_member_routes(router, api, ctx_dep)
    return router
