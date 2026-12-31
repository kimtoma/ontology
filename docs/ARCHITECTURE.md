# Architecture

This document describes how Ontology is put together: its processes, its data flow,
where state lives, how model calls are routed, and where to extend it. The user-facing
overview is in the [README](../README.md).

## Components and ports

| Component | Where | Port | Role |
|---|---|---|---|
| Ontology service | `ontology/web` (FastAPI, uvicorn) | `127.0.0.1:7800` (`ONTOLOGY_PORT`) | REST API under `/api`, SSE run logs, the playground, the web UI under `/ui`, sign-in (`/api/auth`, `/auth/magic`), the outside-agent surfaces (`/mcp`, `/agent/v1`), the `/v1` model router, and the `/ingest` shims the engine calls back. |
| Engine backend | `vendor/auto-ontology` (NVIDIA Auto Ontology, git submodule) | `127.0.0.1:3101` (`BACKEND_PORT`) | Connections, catalog, semantic model, exports and NL-to-SQL, over HTTP `/api/...`. |
| CLI | `ontology/cli.py` (typer), `ontology/onboarding.py` | none | Runs `build` and `export` in-process; `up`/`down` supervise the two servers; `init`, `demo` and `provider` drive the onboarding. |
| Worker (queue mode only) | `ontology/engine/worker.py` (`onto worker`) | none | Runs the builds, exports and applies the service queued (`ONTOLOGY_RUN_MODE=queue`); started by `onto up --role worker` or, in queue mode, `--role all`. See [Store backends and shared mode](#store-backends-and-shared-mode). |
| Postgres 17 + pgvector | `docker compose` (`db`, started by `onto init` when needed) or your own server | `5432` (55432+ when `init` puts the bundled one beside another server) | The engine's catalog and vectors (`ontology`) and one database per file source (`ontology_src_<name>`; `ontology_src_<slug_>__<name>` in a project other than the default one). |
| SQLite store | `<ONTOLOGY_HOME>/ontology.db` | none | Everything Ontology owns: projects, sources, runs, documents, concepts, alignments, snapshots, playground, agent tokens, and (schema v9) accounts and the audit log. (Schema v10 to v12 tables of the removed executable-ontology layer are unused: see [Unused tables](#unused-tables).) A home last used before the rename to Ontology (0.3.0) holds `autoontology.db`: it is renamed to `ontology.db` (with `-wal`/`-shm`) on first open, and schema v13 rewrites the recorded `autoontology_src_*` database names to `ontology_src_*`. Schema v14 gives a playground conversation an owner and a visibility (`private` or `project`) and a message the way it was asked and its result. Schema v15 adds the review decision kind `definition`: a definition a person wrote for a concept (`web/review.py` category `definitions`, drafted on request by `ontology/define.py`), laid in front of the concept's own by `ontology/model.py::_add_decisions`. Schema v16 adds `playground_checks`: stored playground answers asked again on later revisions without a model call (`playground/checks.py`: a SPARQL result must return the same rows, a chat answer's cited concepts must still be retrieved). |
| Model providers | Ollama (`:11434`; native, or the bundled `ollama` container `onto init` starts), an OpenAI-compatible URL, or the user's `claude` / `codex` CLI (chat only) | none | Chat (extraction, judges, playground, engine compile) and embeddings. |
| kordoc (optional) | `<ONTOLOGY_HOME>/kordoc` (npm, Node 20 or newer); OCR models in kordoc's model cache | none | Reads HWP/HWPX/PDF/DOCX/PPTX/XLS/XLSX into Markdown and OCRs images and scanned PDFs (PP-OCRv5 korean), run offline as a subprocess with an argv list. |

`onto up` starts both servers as background processes (`engine/supervisor.py`),
binds them to 127.0.0.1, writes PID files under `<home>/run/` and logs under
`<home>/logs/`, and waits for their health endpoints. The service rejects requests whose
`Host` is not local or whose `Origin` is cross-site. A tailnet hostname listed in
`ONTOLOGY_TAILSCALE_HOSTS` (forwarded by `tailscale serve`) is accepted only with the
`Tailscale-User-Login` identity header, optionally limited to `ONTOLOGY_TAILSCALE_LOGINS`.
With `ONTOLOGY_AUTH=accounts` a sign-in gate runs after this guard (see
[Accounts and permissions](#accounts-and-permissions)).

## Projects

One installation holds several projects (schema v8, `store/db.py`). Each has its own
sources, runs, review decisions, revisions (r1, r2, ... per project), exports,
playground index and conversations, and outside-agent tokens. Rows from before projects
belong to the default project (`prj_default`), whose slug is the workspace's
(`ONTOLOGY_WORKSPACE`, slugified) and can be renamed. A slug is
`^[a-z][a-z0-9-]{1,23}$`; ids (`prj_<hex>`) never change.

- **Store.** `Store.project(ref)` returns a `ProjectStore`: every read and write is
  limited to that project, and an object looked up by a store-wide id (run, source)
  belonging to another project reads as missing. It stands in for a `Store` wherever the
  engine takes one, so a build of a project aligns, merges and snapshots only that
  project's sources.
- **Databases.** A source of the default project keeps `ontology_src_<name>`; a new
  source of another project gets `ontology_src_<slug_>__<name>` (the name budget is
  `46 - len(slug) - 2`). A database belongs to one project: registering the same external
  database in a second project is refused.
- **Exports** live in `exports/<slug>/r<rev:04d>/`. Legacy `exports/rNNNN` folders move
  into the default project's folder once (recorded in `exports/.layout-projects.json`).
  A slug rename (`PATCH /api/projects/{project}`) renames `exports/<old>/` to
  `exports/<new>/` together with the store row (both or neither), and is refused while a
  run of that project is active.
- **Delete.** Only an archived, non-default project, by an admin (`project.delete`;
  `DELETE /api/projects/{project}`, `web/projects.py::delete_project`). Under the same
  claim, engine gate and `WORKSPACE_LEASE` as a slug rename, and only with no active run
  (stale ones reaped) and no running evaluation: (1) each source through `remove_source`,
  documents sources first (their synonyms come off Terms of the project's structured
  sources), then files (`ontology_src_*` dropped via the one `assert_source_database`
  site) and database sources (only the engine connection goes); a failure stops with 409
  `remove_failed` and keeps the project, and a retry continues; (2)
  `Store.delete_project` deletes every row of the project in one transaction
  (`PROJECT_DELETE_TABLES`: child rows without a `project_id` first, the audit log kept);
  (3) best effort, the uploads folder, its `exports/<slug>/` revision folders, the
  playground Turtle cache, its run logs and its runs' `exports/<source>/<run id>/`
  report folders. The slug is free again.
- **Uploads** of the default project stay in `<home>/uploads/<name>/`; other projects'
  go to `<home>/uploads/.projects/<project id>/<name>/`.
- **Locks.** Run-manager keys and store leases are per project; v1 adds a global engine
  gate, so one build, export or apply runs across the installation (another project's run
  is refused with 409, never queued). Queries and the playground run per project.
- **API.** Every project-scoped route is canonical under `/api/projects/{project}/...`
  and kept as an alias under `/api/...` for the default project
  (`web/projects.py`). The `ProjectContext` dependency resolves the slug (404
  `unknown_project`), refuses writes to an archived project (409 `project_archived`) and
  carries the caller (`actor`: the signed-in user's email with accounts on, else the
  tailnet login or `local`) and their role in the project; `require(permission)` checks
  the role table (see [Accounts and permissions](#accounts-and-permissions)). Installation-wide routes
  (`/api/status`, `/api/providers/test`, `/api/settings`) and the management routes
  (`/api/projects`) have no project. The outside-agent surfaces (`/mcp`, `/agent/v1`)
  take the project from the bearer token.
- **CLI.** `--project/-p SLUG` (or `ONTOLOGY_PROJECT`) before the command selects the
  project: store commands use its `ProjectStore`, API commands call its canonical routes.

## Accounts and permissions

Sign-in is off by default (`ONTOLOGY_AUTH=off`): every caller past the Host/Origin
guard is a synthetic admin named after the tailnet login or `local`, exactly as before
accounts. `ONTOLOGY_AUTH=accounts` turns on users, sessions, project memberships and
the audit log (schema v9; `store/accounts.py`, `web/auth.py`, `web/accounts_api.py`,
`web/mailer.py`).

**Who is asking** (`auth.AuthService.resolve`, cached per request by `current_user`):

1. the CLI's local key (`X-Ontology-Internal`, see below): an admin named `cli`, or the
   user named by `X-Ontology-As` (`onto --as <email>`) for audit attribution;
2. the session cookie: a random id whose SHA-256 is the `sessions` row. The cookie is
   `HttpOnly`, `SameSite=Strict`, `Path=/`, no `Domain`, `Max-Age` =
   `ONTOLOGY_SESSION_HOURS` (default 12, 1 to 720). It is `Secure` and named
   `__Host-onto_session` when `ONTOLOGY_PUBLIC_URL` is https, the proxy sends
   `X-Forwarded-Proto: https` or the `Host` is not local; plain-http local use gets
   `onto_session`. A Secure request reads only the `__Host-` name. Every login issues a new id
   and ends the session it replaces; logout clears both names;
3. the Tailscale identity header on a configured tailnet hostname, mapped to the active
   user with that email;
4. else nobody. A disabled user is nobody.

**Passwords and tokens** (`store/accounts.py`): PBKDF2-HMAC-SHA256, 240,000 rounds,
16-byte salt, 12 to 1024 characters; `verify_password` spends one PBKDF2 on every path so
its timing does not reveal whether an account exists. Single-use login tokens
(`login_tokens`, SHA-256 only) have three purposes: `magic` (sign-in, 15 minutes),
`reset` (15 minutes) and `invite` (7 days). Issuing one deletes the user's earlier unused
token of that purpose; disabling a user deletes their sessions and unused tokens.

**Sign-in flows** (`/api/auth/*`, `/auth/magic/*`; public, but behind the Host/Origin
guard, which is what stops login CSRF):

- Password: `POST /api/auth/login` answers 401 `invalid_credentials` for every failure.
  Rate limits are in-memory sliding windows per process: 20 failures a minute per client
  IP and 5 per (email, IP) give 429 `too_many_attempts` with `Retry-After` (attempts in
  flight count). Failures for an email from all addresses never refuse; they only delay
  the failed answer (0.25 s doubling, at most 4 s), so nobody can lock a user out.
- Magic link, two steps: `POST /api/auth/magic-link` always answers 202 and mails a link
  only for an active user when SMTP is configured (5 a minute per IP and per (email, IP),
  20 an hour per email). `GET /auth/magic/<token>` never signs in (mail scanners prefetch
  links): it serves a no-store confirm page whose button posts the token to
  `POST /api/auth/magic`, which consumes it and sets the cookie.
- Invitation and reset: the link is `/ui/invite#token=...&purpose=invite|reset` (the token
  is in the fragment, so it reaches no server log or `Referer`); the page posts it with the
  new password to `POST /api/auth/accept-invite`, which sets the password, ends the user's
  other sessions and signs in. A weak password leaves the token usable.
- `POST /api/auth/password` (`{current, new}`) ends every other session; wrong `current`
  passwords count against the same IP and (email, IP) limits.
- The client IP is the socket peer, or the first `X-Forwarded-For` entry when the peer is
  loopback (the local gateway); no other header is trusted.

**Single sign-on (OIDC)** (`web/sso.py`, routes in `web/auth.py`; `ONTOLOGY_SSO=oidc`
needs accounts and `ONTOLOGY_PUBLIC_URL`, every redirect URL derives from it, never from
request headers). `GET /api/auth/sso/start?next=` stores the flow state in `sso_states`
(SHA-256 of the random `state` only, the `nonce`, the PKCE verifier, the sanitised `next`
and the hash of a binding secret; single use, 10 minutes, pruned on use, at most 2,000 live)
and answers 303 to the IdP with a short-lived `SameSite=Lax` binding cookie
(`__Host-onto_sso` / `onto_sso`, no session in it) so a callback that did not start in this
browser is refused (login CSRF). `GET /api/auth/sso/callback` takes the state first (used up
whatever follows), checks the binding, exchanges the code with httpx (timeouts, no
redirects, size cap, PKCE verifier, `client_secret_basic` unless discovery lists only
`client_secret_post`) and verifies the ID token with pyjwt against the JWKS (cached with a TTL;
one forced refresh on an unknown `kid`): `RS256`/`ES256` only (never `none`/`HS*`), `iss`
exactly the configured issuer (discovery must name it too), `aud` = client id (`azp` must be
the client id when present or when there are several audiences), `exp`, `iat` with 60 s
leeway, `nonce`, `sub`, an `email` and `email_verified` the boolean `true`. `finish` maps the
identity to a user: by (issuer, subject); else the account with that e-mail (case-insensitive)
gets the identity linked when its domain is in `ONTOLOGY_SSO_DOMAINS` and it is not an
administrator, unless `onto user sso <email> --allow-link` set the one-time
`users.sso_link_allowed` (schema v24, consumed by the link; `--unlink` clears identity and flag;
an IdP where people edit their own e-mail could otherwise claim an admin; refusal reasons
`domain_not_allowed`, `admin_link_not_allowed`) (an account already linked to another subject is
refused, never relinked); else an account is created when the part after the last `@` equals a domain in
`ONTOLOGY_SSO_DOMAINS` (exact, no suffix match; no membership, clearance `O`, not admin, no
password; audit `user.create`, `via: sso`); else refused; disabled users are refused. Success
answers 200 with a tiny no-store page (strict CSP, no script) that navigates to `next` by a
meta refresh, because the `SameSite=Strict` session cookie is not sent on a redirect chain
that began at the IdP; every failure is a 303 to `/ui/login?error=sso` with the reason only in
the audit row (`login_failed`, `method: oidc`) and one log line. Callback failures count
against the login IP limit, `start` has its own (30 a minute). The access log drops the
callback's query. With `ONTOLOGY_PASSWORD_LOGIN=off` the login, magic-link, invitation and
password-change routes answer 409 `password_login_off`. `GET /api/auth/me` carries
`sso: {enabled, label}` and `password_login` only when SSO is on; `/api/users` rows (list, invite,
PATCH) carry `sso: true|false` (whether an identity is linked, never the identity) only when SSO is
on. The web UI shows the login button (a plain link to `/api/auth/sso/start?next=/ui/...`, so it is
a full navigation) from `me.sso`, hides the password form, the magic-link button and the Users
page link actions when `password_login` is false, and says one fixed sentence for `?error=sso`.
`sso.SSOProvider`
(`begin(state, data) -> url`, `complete(params, data) -> Identity`) is the seam both
providers plug into.

**Single sign-on (SAML 2.0)** (`web/saml.py`; `ONTOLOGY_SSO=saml`, SP-initiated only). `start`
sends an unsigned AuthnRequest by HTTP-Redirect (`RelayState` = the flow state, the request
`ID` stored in the state). The IdP answers by form POST to `POST /api/auth/sso/acs`. That is
the one cross-site POST in the API, so it is the only route exempt from the cross-origin
check (`api.py`: exact path, POST, SAML mode only; the Host check still applies). It is safe
because the exemption removes only the Origin/`Sec-Fetch-Site` test, and the route itself
requires (1) a live, unused, SAML-kind state (taken first, so a response cannot be replayed),
(2) the browser binding cookie of that flow (for SAML only `SameSite=None; Secure`, an
HttpOnly random nonce valid 10 minutes; a missing cookie or another flow's cookie is login
CSRF and refused; the session cookie stays `Strict`), (3) a signature by a certificate from
the IdP metadata file, and (4) `InResponseTo` equal to the request this browser started.
Verification uses `signxml` (RSA/ECDSA with SHA-256+, SHA-256+ digests, exclusive C14N, one
reference; the certificate embedded in the message is never trusted and a differing one is
refused): the `Signature` must be a direct child of the `Response` or of the single
`Assertion`; the element `signxml` returns is the only source of data (an unsigned `Response`
is read only to refuse more); exactly one assertion in the whole document; comments or
processing instructions anywhere in the signed element are refused (comment-splitting of
NameIDs); DOCTYPE/entities refused (hardened lxml parser, 256 KiB limit); encrypted assertions
are refused (the IdP must send signed, unencrypted assertions over TLS). Then `Destination`,
`Recipient`, `Audience`, `Issuer`, the validity windows (60 s leeway), `InResponseTo`, status
Success, unknown `Conditions` refused, transient NameID refused; assertion ids are remembered
in memory until they expire. `GET /api/auth/sso/metadata` serves the SP metadata. The same
`finish` and finishing page as OIDC follow; `login_failed` rows carry `method: saml`.

Links point at `ONTOLOGY_PUBLIC_URL` (else the request's base URL); `onto doctor` warns
when accounts are on and it is unset or not https. **Mail** (`web/mailer.py`, stdlib
`smtplib`): `ONTOLOGY_SMTP_HOST`, `_PORT` (587, STARTTLS by default; 465 TLS),
`_USER`, `_PASSWORD`, `_FROM`, `_STARTTLS`; English and Korean templates by the request's
`Accept-Language`. Without a host nothing is sent, `GET /api/auth/me` reports
`magic_link_enabled: false` and the UI hides the button; admins copy links from
`/ui/users` or `onto user link`. Neither the SMTP password nor a link is ever logged.

**Where permissions are enforced.**

- Gate (`auth.engine_refusal`, run by the service middleware after the Host/Origin
  guard): every path except `/api/auth`, `/auth/magic`, `/health`, `/mcp`, `/agent/v1`,
  `/ui` and `/` needs a caller (401 `login_required`).
- Project routes: `ProjectContext` (`web/projects.py`) resolves the caller's membership;
  a non-member gets 404 `unknown_project` (a project's existence is not revealed) and
  admins are owners of every project. Each handler calls `ctx.require(permission)` (403
  `forbidden`, the body names the permission). The one role table is
  `PROJECT_PERMISSIONS`: viewer (`project.read`, `exports.read`, `playground.ask`) <
  reviewer (`review.decide`, `review.apply`) < editor (`sources.write`, `runs.start`,
  `agent.tokens`, `playground.manage`) < owner (`project.manage`, `members.manage`,
  `audit.read`).
- Installation routes call `require_installation` (admins only): `project.create`,
  `project.delete` (archived projects), `settings.manage` (settings, provider test, restart), `users.manage`, `audit.read_all`.
- Clearance (`ontology/web/projects.py::resolve`, `grades.clearance_allows`,
  `model_route.sources_grade`; only with `ONTOLOGY_AUTH=accounts` and `ONTOLOGY_DATA_GRADES=1`
  (`Settings.clearance_enabled`)): `resolve()` refuses a user whose `users.clearance` is below
  the project's grade (highest effective grade of its sources from `source_grades`, unconfirmed
  = `R`, no sources = `O`, computed per request, independent of routing; plus, via
  `model_route.clearance_grade`, every source entry of EVERY retained snapshot that is no longer
  registered, at its recorded grade or `R` -- deleting a graded source never opens its snapshots)
  with 403 `clearance`
  (`required`, `clearance`), admins included; the local CLI (internal key) is exempt; a missing
  or unknown clearance counts as `O`, an unknown grade as `R`. **Default deny**: every project
  route is gated unless its handler is marked `@management_route` (or its dependency made with
  `path_project(api, clearance=False)`). The open (management) routes, exhaustively: project
  show/patch/archive/unarchive/delete-impact/delete, sources list/add/delete/`grades`/`freshness`,
  runs start/list/show/cancel/events, members routes, `/api/audit?project=`. Everything else
  (ontology, graph, concepts, trust, review, revisions, diff, quality, exports, samples,
  verify, publish, eval, agent tokens and usage, `sources/{name}/profile`, the whole
  playground) is gated; `tests/test_clearance.py::DECISIONS` pins one decision per route and
  fails for a route without one. Agent/MCP tokens (`AgentService.clearance_refusal`, in `gate()`) follow their
  creator's current clearance: 403 `clearance` on `/mcp` and `/agent/v1`; tokens without a
  creator (the CLI's) count as clearance `O`. Confirming source grades (`PUT sources/grades`)
  needs clearance >= max(current grade, new grade) for every source of the request, all or
  none; run events/logs, step details and run errors are withheld from callers below the grade
  (`content_redacted`); audit rows of such projects are returned with `target`/`detail` blank
  and `redacted: true`. A refusal is audited as `clearance.refused`, a change as
  `user.clearance`. `GET /api/projects` rows carry `grade` and `locked`, `/api/auth/me`'s user,
  `/api/users` and the members rows carry `clearance` only while the feature is active.
- Archived projects refuse writes (409 `project_archived`) except archive/unarchive, delete,
  playground questions and the read-only POST `/verify`;
  `ONTOLOGY_ARCHIVED_PLAYGROUND=deny` refuses the playground questions too.
- Agent evidence (`web/agent_api.py::AgentService.basis`, `ontology/trust.py`): every tool
  result gets `basis` from the project's source freshness (`Api.freshness`), cached per
  (project, revision) for 60 s and never failing the call; concepts get a `status`
  derived from the snapshot model and `review_decisions` only (a Term is `table`; a document
  concept is `confirmed` when an accept/acknowledge/definition decision was applied to a
  revision <= the served one, else `model_verified` when it has evidence and every quote is
  verified, else `model_unverified`). The concept API returns the same `status`.
- Agent proposals (`ontology/proposals.py`, `store/agent_proposals.py` schema v17 table
  `agent_proposals`, tools `propose_claim` / `report_conflict`, REST `/agent/v1/proposals/*`,
  review category `agent`, items `ag:<id>` in `web/review.py`): agents may propose, people
  decide. A proposal is checked fail-closed (concept resolves to a Term for a synonym, a
  document concept for a definition; text normalised, capped and free of control/invisible
  characters; every evidence item `{sha256, quote}` names a stored document of the project
  and a quote found verbatim, after whitespace normalisation, in one of its chunks) and then
  only stored: pending, with token id, the token creator, the served revision and a
  fingerprint (SHA-256 of kind + concept + payload; unique per project among pending rows,
  so a duplicate returns the pending one). A token holds <= 50 pending (`proposal_quota`).
  Deciding is `review.decide`: accepting a synonym writes the existing `alias` decision
  (`<term id>|<alias>`, payload `agent_proposal`; `model._add_decisions` adds it to the
  Term's labels even though it was never among the rejected aliases), a definition the
  existing `definition` decision, a conflict only the status (counted as `open_conflicts`
  by `get_concept`); undo reopens it and deletes the decision it wrote. No tool reads a
  proposal as evidence: `get_concept` and the concept API return `pending_proposals` and
  `open_conflicts` counts only, and `verify_claim` retrieval is unchanged.
- Claim check (`ontology/verify.py`, `web/verify_api.py`; tool `verify_claim`, route
  `POST /api/projects/<slug>/verify`, permission `project.read`): read-only. Retrieval is
  deterministic over the served snapshot (concepts whose name/synonym the statement mentions
  plus the caller's ids, <= 8; relations <= 20; evidence quotes <= 24 with ids `E1`..`En`);
  nothing retrieved, or no quote to cite, answers `not_found` without a model call. One call
  goes through the service's own `/v1` router (`playground/llm.py`: provider setting, deadlines
  and the response cache apply; the prompt is `prompts.VERIFY_SYSTEM_PROMPT`, data is passed as
  JSON strings) and must be `{verdict, citations, explanation}` (pydantic, one retry that shows
  the refusal). Fail closed to `not_found` + `reason`: provider error / bad schema
  (`model_error`), an id that was not retrieved or only unverified quotes
  (`unverifiable_citation`), a verdict without citations (`no_citation`); `stale` when every
  cited source is in `basis.stale_sources`. The agent tool weighs 5 requests in the token's rate
  window (`TOOL_WEIGHTS`); the console route allows `ONTOLOGY_VERIFY_RATE_PER_MIN` (10) per
  user. `scripts/eval_verify.py` + `ontology/samples_data/verify_eval_hanbit.json` is the ship gate
  (precision of `supported` >= 0.9, zero fabricated citations).
- Outside agents keep their bearer tokens; with accounts on a token stops working when
  its `created_by` user is disabled or no longer a member of the token's project (tokens
  without a creator keep working).
- The UI reads `permissions` and `installation_permissions` from `GET /api/auth/me` and
  hides or disables what the caller cannot do (`ui/src/lib/auth.ts`); the server decides.

**Audit log** (`audit_log`, written by `ProjectContext.audit` / `projects.audit` and the
sign-in routes): sign-ins and failures, password changes, users, members, agent tokens,
run starts and cancels, review decisions and undos, sources, samples, settings changes and
restarts, project create/rename/archive/unarchive/delete (written after the delete, with
the deleted project's id), each with the user, project, client IP
and a JSON detail. It has no foreign keys, so it outlives the users and projects it names.
`GET /api/audit` pages newest first (`before_id`); owners must name a project they own,
admins see everything. CLI entries carry `user_id` NULL and `actor: cli` unless `--as`
names a user.

**Local trust: the engine's routes** (`config.py`, "local trust"). With accounts on, the
service keeps a random secret in `<home>/run/internal.key` (0600, created on first use)
and derives one key per purpose with HMAC-SHA256 (`derived_key`), so leaking one opens
only its own door:

| Purpose | Who sends it | Opens |
|---|---|---|
| `engine` | the engine, as its OpenAI API key (`Authorization: Bearer aoe-...`) | `/v1` only |
| `ingest` | the engine, through `INGESTION_SERVICE_URL=http://127.0.0.1:<port>/internal/<key>` (it cannot add headers there); the middleware rewrites the path to `/ingest*` | `/ingest`, `/ingest/delete` only |
| `local` | the CLI, the provider probe and the playground, as `X-Ontology-Internal` | everything, as the admin `cli` |

Anyone else reaches `/v1` and `/ingest*` only with an admin session (403 otherwise); a
wrong `/internal/<key>` is 404. No address or `Host` is trusted for this, because behind a
local gateway every request arrives from 127.0.0.1 with a local `Host`, just like the
engine's. Switching `ONTOLOGY_AUTH` or rotating `internal.key` needs a full restart
(`onto down && onto up`): each process keeps the keys it derived.

**Public deployment behind a gateway.** The service still binds to 127.0.0.1; a gateway on
the same machine (or a tunnel to it) forwards to it. The Host/Origin guard still runs: the
forwarded request carries a local `Host`, and a non-GET request's `Origin` must match it
(or be absent). Set `ONTOLOGY_PUBLIC_URL` to the https address people open (links and
the Secure `__Host-onto_session` cookie depend on it) and send `X-Forwarded-For` /
`X-Forwarded-Proto`. Of the browser's credentials only the session cookie needs to cross
the gateway. At the edge, block `/v1`, `/ingest` and `/internal`, and never forward
`X-Ontology-Internal`, `X-Ontology-As` or, outside `/mcp` and `/agent/v1`,
`Authorization`.

## Offline bundle

`scripts/build-offline-bundle.sh` builds `dist/ontology-<version>-linux-x86_64.tar.gz` in a
`linux/amd64` manylinux_2_28 container (`scripts/offline-bundle/inner-build.sh`, pins in
`pins.env`); `install.sh` inside it installs with no network. The Python dependencies are
wheels for the whole frozen lock (`uv export --frozen`; the sdist-only packages and the git
dependency are built to wheels in the container). `ontology` and `auto-ontology-server` are
not built to wheels: they run from `<prefix>/app` through a `.pth` file, as an editable
install does, because `REPO_ROOT`, `vendor/`, `samples/` and the committed UI bundle are
found relative to the source tree. State lives outside it: the `onto` launcher points
`ONTOLOGY_ENV_FILE` at `<prefix>/ontology.env` and `ONTOLOGY_HOME` at the home, so an
upgrade replaces `app/`, `venv/` and `runtime/` and keeps both. kordoc is copied to
`<home>/kordoc` (its `kordoc.version` file makes `install_kordoc` treat it as installed) and
its OCR models to `<home>/kordoc/models` (`KORDOC_MODEL_CACHE`, set by the launcher). The
tokenizer table goes to `<home>/tiktoken`; `chunker._encoding` sets `TIKTOKEN_CACHE_DIR` to
it when it holds the cache file (SHA-1 of the blob URL) and the operator set none, and
`onto doctor` reports it as the `tokenizer` check. `scripts/verify-offline-bundle.sh` is the
acceptance test (`--network none` install, then the service against pgvector on an
`--internal` Docker network).

## How the engine is embedded

The engine is pinned as an **unmodified** git submodule (`vendor/auto-ontology`, commit
`c96048c`, package 1.3.0) and installed as an editable path dependency
(`auto-ontology-server>=1.3.0`).
Ontology uses it in two ways:

- **Over HTTP** (`engine/client.py`): it creates and updates connections, reads the
  catalog and Terms, fetches the model export (`model.yaml`, the Ossie zip), and relays
  playground NL-to-SQL (`/api/chat/completions`). Every request carries the user header
  `x-auto-ontology-user-id: ontology` (the chat route needs it). That id has no role in the
  engine's user table, so the routes that run `enforce_edit` (`PATCH /api/terms/{id}`) refuse
  it with 403: Term descriptions, like synonyms, are written in-process through the engine's
  DAL (`engine/upstream_terms.py` `set_term_description`). The connection and model-export
  routes Ontology calls check no role.
- **In-process** (`engine/jobs.py`, `engine/upstream_semantic.py`): it runs ingest, the
  PII/rule replay and semantic compilation by importing `auto_ontology` directly, and it
  creates the pgvector tables at the embedder's dimension. The engine hard-codes 2048
  dimensions; Ontology creates the tables first through the engine's own DDL.

The engine reads its environment at import time, so Ontology prepares `os.environ`
(Postgres settings, the expanded model triplets and `INGESTION_SERVICE_URL`) before the
first import. With accounts on, the engine's OpenAI API key for `/v1` and its
`INGESTION_SERVICE_URL` carry keys derived from `<home>/run/internal.key` (see
[Accounts and permissions](#accounts-and-permissions)). Engine internals that Ontology depends on are pinned by tests
(`tests/test_upstream_terms.py` and others), so a submodule bump that changes them fails
loudly.

## Data flow

### Build (`engine/build.py`)

One run of kind `build` covers every registered source, in registration order:

```
structured:<name>:load -> register -> ingest -> compile        (each structured source)
documents:<name>:read  -> extract  -> consolidate              (each documents source)
align:<documents source>                                       (against all built Terms)
merge -> snapshot
```

- **Structured path.**
  - `load` reads the files with DuckDB (CSV/TSV, Parquet, JSON, XLSX, SQLite) or
    python-calamine (XLS), normalizes column names and writes the tables into
    `ontology_src_<name>`. A database URL
    source skips this step and is registered as is.
  - `register` creates or updates the engine connection.
  - `ingest` runs the engine's catalog ingest and embeds the catalog.
  - `compile` runs the engine's semantic compilation, which produces Terms, column
    attributes and semantic foreign keys. Since engine 1.3 it also groups tables repeated
    under several prefixes into term families, attaches suspected FK columns that found no
    target, and ends with one LLM pass that writes a sentence onto every column attribute
    (batches of 15 per Term and table). Ontology's snapshot keeps the column's own
    description first (a source comment or the compiler's column description, often
    Korean) and uses that engine sentence only for a column without one
    (`structured/semantic.py`).
- **Documents path.**
  - `read` uses the native readers (`.md`, `.txt`, `.html`, `.csv`/`.tsv` as one table
    section, Word 97-2003 `.doc` through olefile) or kordoc (with `--ocr` for PDFs; images
    are OCR'd) and produces section-aware chunks (tiktoken). With
    `ONTOLOGY_VISION_MODEL` set, an image first gets an "Image description" section
    from an Ollama vision model (`unstructured/vision.py`). Without kordoc, documents that
    need it are skipped with a run warning, not counted as failed; without the OCR models,
    images and image-only PDFs are skipped the same way. A source whose documents are all
    skipped reads 0 documents and `consolidate` stores an empty ontology for it.
  - `extract` makes one LLM call per chunk and returns concepts, relations and verbatim
    evidence. The output is schema-validated, and evidence quotes are checked against the
    chunk text.
  - `consolidate` merges duplicates across chunks and documents with embedding similarity
    plus an LLM merge judge.
  - **Imported ontologies** (`unstructured/ossie_import.py`). A `.yaml`/`.yml`/`.json`
    file is read as an Apache Ossie semantic model or ontology, or a context graph
    (`structured-context-source/N`: tables, columns, joins, grains, node and edge types),
    and a Markdown file with an OKF concept frontmatter (`type: Business Term`, `Metric`,
    `Business Concept`) as a glossary entry (an OKF `index.md` is not discovered). Each is
    rendered as *fact
    lines* (`concept :: kind :: name :: definition`, `relation :: ...`), one small section
    per dataset, field, metric and relationship; the document's `engine` is `import`.
    `extract` parses the chunks of such documents in-process (step detail `path: import`,
    never a model call, not limited by `--max-chunks`), and the fact line or the definition
    is the verified evidence quote. A source whose chunks are all imported consolidates
    without the embedder and the judge (`config.semantic_merge: false`): by name and
    synonym only. After consolidation, imported concepts whose definition names another
    concept verbatim are linked (`unstructured/mention_links.py`: `depends_on` inside a
    formula, else `related_to`; the definition quote is the evidence; `stats.mention_links`,
    `config.mention_links` is the rules' version). Align, merge and everything later see an
    ordinary documents source. In a folder, a `.yaml`/`.json` file that is not an Ossie
    document is not discovered.
- **Align.** Each documents source is aligned against the union of all structured
  sources' Terms: embedding retrieval, then an LLM judge, then the identity policy
  (`identity-v2.2`, `unstructured/align.py`). Accepted `same` verdicts add the concept's
  names to the Term's synonyms, except instance-like names (record IDs such as `S037`,
  numbers/dates, company names with a legal-form marker) and names equal to a column of
  the Term's own table or an FK column pointing at it (`계약ID`, `부서명`; reason
  `column_name`), which are recorded as `rejected_aliases` (concept detail, and
  `align-report.md`, which every align pass writes to
  `<home>/reports/align/<documents source>/`). An accepted `same` stored before
  v2.2 whose concept name is instance-like still folds on an export-only run (only its
  aliases are filtered) until the next align or `build --resume` re-applies the policy.
- **Merge** (`ontology/model.py`). `MergedOntology` combines Terms, document concepts,
  alignment axioms, relations and evidence into one model under `ONTOLOGY_BASE_IRI`,
  and gives every node an origin (`structured`, `document` or `aligned`).
- **Snapshot.** The model is saved as JSON in `ontology_snapshots` with a new revision.

`--source N` records the other sources' steps as skipped, but align, merge and snapshot
still cover everything. `--resume` reuses the latest build run. Each per-source step
stores an `inputs_sha` (the locator plus the path and sha256 of every input file; for a
documents source also kordoc's availability and, with images or PDFs, the OCR models'
readiness and the vision model; for a database-URL source its live schema
from `information_schema` on Postgres), and `--resume` keeps a step only when that hash is
unchanged. A database source that cannot be read, or is MySQL or Snowflake (no bundled
driver), never matches, so its steps always run again. align, merge and snapshot also run
again when the set of registered sources changed, and a resumed align re-judges a concept
whose candidate Terms changed. A re-run step invalidates the
later steps of its own source and every global step. Failed chunks or documents make the
run `failed` with a `partial` note, but the snapshot is still saved.

Concurrency: a build holds a store lease on its project and on every source, plus the
installation-wide engine gate, reaps runs left by dead processes, and refuses to start
while another build, export or apply is active (in any project).

### Export (`engine/export_job.py`)

```
collect -> serialize -> upstream -> ossie -> okf -> report
```

The export loads a snapshot; it never rebuilds the model. It writes into a temporary
folder and swaps it into `exports/<project slug>/r<rev:04d>/`:

- `serialize` writes `ontology.ttl`, `ontology.jsonld` and `ontology.graphml`. The Turtle
  is checked by a parse round-trip.
- `upstream` fetches each structured source's `model.yaml` and Ossie zip from the backend.
- `ossie` (`export/ossie.py`) merges the upstream semantic models, writes the unified
  ontology and the mapping, validates them against the vendored JSON Schemas
  (`third_party/ossie`, offline `$ref` resolution) and round-trips the semantic model
  through the engine's Ossie converter.
- `okf` (`export/okf.py`) writes the OKF v0.2 bundle and validates it.
- `report` writes `report.md` and `export.json`, whose `files` list names every file the
  exporter wrote.

Replacing an existing revision folder (under `exports/` or `--out`) is refused unless
every file in it, at any depth including `okf/`, `ossie/` and `upstream/`, is on that
list (`check_replaceable`). A folder whose `export.json` has no list, from before the list
existed, is refused with a message to move or delete it. During the swap the previous
folder is renamed to `r<NNNN>.prev-<ts>-<run>` and deleted after the new one is in place;
the run is `succeeded` only after that. GraphML edge ids are `e0`, `e1`, ... and unique
across the file.

`--format` runs only the steps that format needs and carries the other formats' entries
over from the previous export of the same revision. A validation failure writes
`validation.json`, keeps the previous folder untouched and fails the run.

### Operations: review, apply, diff, freshness

A person's decisions on what the build proposed are stored in `review_decisions`
(`store/decisions.py`), one per subject:

| Subject | `subject_key` | Decisions |
|---|---|---|
| alignment (proposal, axiom or automatic fold) | concept id | `accept` with `same`, `related`, `narrower` or `broader`; `reject` |
| alias | `<term id>\|<alias>` | `accept`, `reject` |
| unaligned concept | concept id | `acknowledge` |

A concept holds one decision: an alignment decision replaces its `concept` one and vice
versa. Relation directions: accepting `broader` means the concept is narrower than the
Term (concept ⊑ Term), `narrower` means Term ⊑ concept, `related` is `skos:related`.
`decided_by` is the signed-in user's email with accounts on. With accounts off it is the
tailnet login when the request came through a configured tailnet hostname, else `local`:
attribution for the record, not authentication (a local process can send any Host and
login header).

- **Overlay** (`engine/overlay.py`). A decided concept's `alignments` row carries the
  decision: relation and Term from the decision, `accepted` for an accept, `none` for a
  reject, rationale `human decision: <note>`. The judge's verdict moves to the row's
  `judged_json` and comes back when the decision is removed. The align judge step checks
  for a decision before the resume and cache paths, so a decided concept is never judged
  again (its Term must still exist; otherwise it is judged as usual).
  A `concept/acknowledge` decision (**Keep separate**) is laid over as a rejection
  (`overlay.alignment_decisions`): `none`, never accepted, rationale `kept separate by
  decision`, on the fresh, cached, resumed and apply paths alike.
- **Synonyms upstream.** The align apply step writes the synonyms of a person's accepted
  `same` to the Term whatever its confidence. When a decision rejects or removes a fold
  whose synonyms were already written, the same step takes them off the Term
  (`TermWriter.remove_synonyms`, then `mark_aliases_removed`; the record stays, so the
  alias stays untrusted). It removes the recorded additions the rejected rows account for
  that no accepted `same` of any documents source still accounts for, whichever source
  wrote them. A synonym another fold still protects is handed over to that fold (its row's
  `applied` lists it under `supported`, and `term_alias_additions` names its source), so
  rejecting that fold or removing its source later removes it. Rejection and `source rm`
  share this one ownership model (`engine/align.py`: `alias_supporters`,
  `departing_aliases`, `hand_over_aliases`): the alias log records what Ontology wrote,
  and who still supports a synonym is derived from the accepted folds of every documents
  source when it is about to come off. A synonym Ontology never wrote stays. So the
  Term's `skos:altLabel` and the concept's own class never both carry the name in RDF,
  Ossie or OKF. This runs in a build's align pass and in apply. What to take off is read
  from the rows themselves (`overlay.unfold_pending`): a row keeps the `applied` record of
  its upstream write until the removal succeeds, so a failed removal or a crash between
  judge and apply is completed by the next apply or `build --resume`. The decision counts
  as applied only after that.
- **Model and exports.** An accepted `related`/`narrower`/`broader` row becomes an
  `OAxiom(accepted=True)`, which makes the Term `aligned`; a decided one also has
  `decided=True`. Every alignment axiom carries a status, `proposed`, `accepted` (by the
  judge) or `decided` (by a person):
  - RDF: `onto:alignmentStatus` on the reified statement;
  - OKF: the `is related to` / `is a kind of` lines;
  - Ossie: the `related_to` description.
  A decided axiom's rationale is the decision note followed by the judge's rationale. An
  accepted alias moves from `rejected_aliases` to the Term's `alt_labels`.
  `MergedOntology.decisions` lists the reflected decisions, and OKF marks those concepts
  `stable`.
- **Apply** (`engine/apply.py`, run kind `apply`): `decisions -> merge -> snapshot`. It
  writes the decided rows and restores the rows whose decision was removed, adds and
  removes synonyms upstream as above, then merges and saves a revision. It needs the
  backend but never a model or the LLM proxy. It holds the workspace lease, and build,
  export and apply refuse to start while another of them is active. Every snapshot step
  (build or apply) sets `applied_revision` on the pending decisions the model reflects.

  Apply writes no revision when nothing is pending (`pending_work`: no unapplied
  decision, no removed one). In that case merge and snapshot are recorded `skipped` with
  reason `no pending decisions`, the run succeeds, and `applied_revision` is the latest
  revision. `--force` / `{"force": true}` writes one anyway. A scheduled run therefore adds
  no empty revisions:

  ```
  # crontab: every night, rebuild what changed, then reflect the review decisions
  30 2 * * * cd /path/to/ontology && uv run onto build --resume && uv run onto apply
  ```
- **Review inbox** (`web/review.py`, `/api/review`). Items come from three places:
  - the alignment rows: `al:` refused `same` proposals and `ax:` judge axioms with
    confidence >= 0.6; also `fold:` automatic folds (accepted `same`), listed only with
    `category=folds` and never counted in the badge total;
  - the latest model: `un:` unaligned document classes (new since the previous revision
    first) and `alias:` rejected aliases. An alias decision that was applied and then
    removed is listed as pending again.
  - the freshness cache: `src:` stale sources.

  Ids are stable. A decided item that is no longer current is rebuilt from the copy its
  decision stored. Freshness is computed only for `category=stale_sources` or
  `?sources=1`; every other listing and `/api/review/pending-count` read only the cache.
- **Diff** (`web/revisions.py`, `/api/ontology/diff`). The default `from` is the newest
  revision older than `to`. Nodes are keyed by model local. A node counts as changed when
  its label, kind, definitions, synonyms, tables or relation/property counts differ.
  Axioms and merges are diffed by their ends (named in `subject_name`/`object_name`/
  `term_name`). Each list holds at most 500 entries; `totals` counts all of them.
- **Concept decisions** (`web/concept_decisions.py`). The concept detail
  (`/api/ontology/concepts/{id}`) lists the current decisions about the concept: a
  document concept's alignment, fold and acknowledge decisions, a Term's alias decisions,
  each with `decided_by`, `decided_at`, `applied_revision` and its review `item_id`.
- **Source profile** (`GET /api/sources/{name}/profile`, `onto source profile <name>`,
  `web/source_profile_answer.py`; permission `project.read`, 404 `data_grades_off` when
  `ONTOLOGY_DATA_GRADES` is off). Per table: rows, origin (file names only, never a path),
  `derived_from`, and per column the stored statistics (values only when the source's grade
  is confirmed O or S: `source_profiles.visible`), declared or inferred `references`
  (`semantic_fk` properties of the served snapshot) and the `concepts` whose column attribute
  is that column (Term, folded and aligned document concepts, from the served revision).
  A foreign-key column is no attribute in the model (only its `fk-<target attribute id>-<n>`
  property carries `source_column`), so it takes the concepts of the Term that owns the key;
  the target of an inferred reference is the attribute named in the property id, required to
  sit in its range Term. Stored at build time: the profile and lineage rows. Decided per
  request: value visibility (the grade's confirmation), `inferred` references, concepts.
- **Freshness** (`web/freshness.py`, `/api/sources/freshness`, 60 s cache). For each
  source, the current `input_fingerprint` is compared with the `inputs_sha` of its newest
  succeeded build step. When they differ, the reasons say what changed: files compared
  with the stored documents (path, sha256) or the load manifest, the database schema, or
  the reader settings. A source with no recorded build is `never_built`. Unreadable
  inputs or an unreachable database give `unknown` with the error class (a database is
  read once). The computation runs outside the cache lock, one at a time: a caller that
  arrives meanwhile waits for it and shares its result.

### Human confirmations (`ontology/verified.py`, `store/confirmations.py`, `web/verified_api.py`)

`VerifiedState` answers "did a person confirm this, and does it still hold" for one revision.
A subject is confirmed on two independent tracks, read from its whole history
(`store.confirmations.tracks`): the *explicit* track (rows with `origin: explicit`; it holds
while its last row is a `confirm`) and the *decision* track (an applied review decision that
confirms it, `applied_revision <= revision`; the `origin: decision`/`backfill` row is written
when the decision is made, the mark shows from the apply that carries it). A row of one track
never changes the other: an explicit confirmation survives another person's review decision
and its undo, and taking an explicit confirmation back leaves a decision's mark. Only a
`revoke` with `origin: feedback` (a reviewer found the evidence wrong) takes back whatever
stands, the decision's mark included; such a concept also leaves the `confirmed` trust status
(`trust.load_confirmed`). When both tracks hold, the mark shown is the one that is not stale,
then the newer. Staleness is judged per track against that track's own confirm row. The mark
is computed on read, like the trust tier, and is independent of it. `fingerprint()` hashes what was confirmed
(a document concept: name and evidence quotes; a Term: its tables and columns; a relation: its ends, kind and quotes); a different fingerprint in the
revision being read makes the mark `stale`, which every consumer treats as not confirmed.
`backfill()` writes one `origin: backfill` row per existing confirming decision the first time
a project's contributors are read, so the history is complete for decisions made before v27;
the rows and the done flag (`store_meta`) are one write transaction
(`Confirmations.backfill_rows`), so two workers cannot both copy and a failure writes nothing.
`contributors()` derives per-person and per-area counts from the history, per track: a
*standing* confirmation is a subject on which that person's confirm stands on either track (a
subject can count for the person who pressed Confirm and for the reviewer whose decision
confirms it); *overturned* counts the confirmations somebody else took back.

A Term's confirmation covers its tables and columns only. An evidence quote is marked by the
document concept or the relation that lists it as its own evidence (`VerifiedState.of_quote`), never by the
Term the concept was folded into, so a changed quote always makes its mark stale.

People are returned by an opaque id (`person_key`: the account id, else a hash of the sign-in
name) and a display name (the account's name, else the part of the address before `@`). The
sign-in address itself (`email`) is only in answers to callers with `members.manage`, and
`by` of a `revoke` row in the history likewise. Actors that are not a person (`local`, `cli`)
are counted in the totals and never listed.

Routes (all project routes, clearance-gated): `GET/POST/DELETE /ontology/confirmations`
(`project.read` / `review.decide`), `GET /contributors` (`project.read`; `overturned` only with
`members.manage`), `PUT /contributors/experts` and `PUT /contributors/threshold`
(`members.manage`; a designation needs `threshold` standing confirmations in the area, else
`409 not_eligible`), `POST /playground/feedback` (`playground.ask`). `POST
/ontology/confirmations` takes the `revision` the caller was reading and answers `409
changed_since_viewed` when the subject is not the same in the newest one; `DELETE` takes back
the explicit confirmation that stands and answers `409 decided_in_review` only when a decision
is all that confirms the subject. Audit actions:
`confirmation.confirm`, `confirmation.revoke`, `expert.designate`, `expert.remove`,
`expert.threshold`, `playground.feedback`. A `wrong` feedback is the review category
`feedback` (item id `fb:<id>`): `reject` (the evidence is right) closes it as `dismissed` and
records an explicit confirmation of each picked element by the decider, `accept` (the evidence
is wrong) closes it as `resolved` and writes a `feedback` revoke for each picked element that
is confirmed on either track. The feedback request only names a stored answer
(`conversation_id`, `message_id`) the caller can read and the ids of elements that answer
cited: the question, the answer and the quotes shown to reviewers are read from the
conversation and the model, never from the request (`404 unknown_answer`, `400 not_cited`).
One verdict per person and answer (a repeat returns the first), at most 30 an hour per person
(`429 rate_limited`). The question and the answer of a feedback item are returned to callers
with `review.decide` and to the sender; other members get the item with `redacted: true`. With accounts
off, marks carry no `by`/`by_name`/`expert`.

Weighting: `ElementIndex.search(..., confirmed, boost)` orders by `cosine × (1 + boost)` for
confirmed ids among the retrieved candidates and reports the plain cosine;
`verify.retrieve(..., marks)` sorts confirmed quotes first and `check_claim` appends
`VERIFY_CONFIRMED_NOTE` to the judge prompt. Both prompts are byte-identical to before when no
retrieved element is confirmed or `ONTOLOGY_VERIFIED_BOOST=0`, so the recorded sample answers
(`samples_data/llm_replay`) stay valid.

### Playground (`ontology/playground`)

The scope is always the latest snapshot. The retrieval index (`elements.py`, `index.py`)
embeds one text per Term, concept, rule, process, relation, axiom and evidence node. It is
rebuilt when the snapshot changes. Chat (`service.py`) retrieves the top-k elements,
quotes them inside a delimited context block and streams the answer with citations. SQL
is relayed to the engine, whose text-to-SQL is a ReAct agent since 1.3 (steps
`react_sql_agent`, then `format_and_respond` or `unconstructable_sql_response`; up to
`TEXT_TO_SQL_REACT_MAX_TOOL_CALLS` tool calls per question, each one chat call through
the `/v1` router; the engine's default is 24, Ontology exports
`ONTOLOGY_SQL_MAX_TOOL_CALLS`, default 12, unless the user set the engine variable).
At most `ONTOLOGY_SQL_CONCURRENCY` (default 2) SQL streams run at once (429
`sql_busy`); a slot is released when the stream ends or the client leaves. The SSE events keep the `step` / `sql` / `result` /
`error` shape; an answer that needs no query has `sql_code: ""` and
`sql_response_from_db: null`. SPARQL (`sparql.py`) evaluates against the snapshot's Turtle
with rdflib in up to two spawn-context worker processes, with a semaphore of 2 and a row
cap. Past the 10 s deadline the worker is killed (408), so a query that never reads the
graph also stops; a worker above 1024 MB resident memory exits and the query answers 413
`sparql_memory_limit`. The service parses the graph too, so memory is about twice the
parsed graph, and the first query after a kill pays one process start and one Turtle
parse. A keyword pre-filter and an algebra-level guard refuse `SERVICE`, `FROM` and
`LOAD`.

### Evaluation (`ontology/evaluation.py`, `store/evaluation.py`, `web/eval_api.py`)

A project keeps an evaluation set of labelled claims and runs all of it through the claim
check (`verify_claim`, see Agent scopes) in one batch. `ontology/ontology/evaluation.py` is the
one implementation of the scoring (`score`, `fabricated`, `passed`, `clean_item`); the ship
gate `scripts/eval_verify.py` and the service both call it, and the 40 hanbit claims ship as
package data (`ontology/samples_data/verify_eval_hanbit.json`, loaded by `POST /eval/sample`).

`POST /api/eval/runs` (also under `/api/projects/<slug>`) checks that a revision exists
(400 `not_built`) and that the set is not empty, inserts a `running` row (the store enforces
one per project in an immediate transaction: 409 `run_in_progress`) and starts a daemon
thread. The thread pins the revision, builds one judge from the chat router and calls
`verify_claim` for each item in order, so every claim makes at most one model call and the
LLM response cache applies; after each item it stores the result and advances `done`. It
ends `succeeded` with the metrics, `cancelled` (the cancel route sets an event checked
between items) or `failed` (five claims in a row whose check could not run, or an unexpected
error). A run is a person's action: it is not an agent call and counts against no token.
The jobs live in memory, so a `running` row no job of this process works on (the service
restarted) is closed as failed with `error: "interrupted"` whenever the project's runs are
read, started or cancelled (`EvalStore.sweep`). `GET /eval/runs/{id}` joins each result with
the previous *succeeded* run of the project (`previous_verdict`, `changed`,
`previous_run_id`, `previous_metrics`). Permissions: `playground.ask` reads, `playground.manage`
changes and runs; the audit actions are `eval.item.add`, `eval.item.import`,
`eval.item.delete`, `eval.run.start` and `eval.run.cancel`. The CLI (`onto eval ...`,
`cli_ops.py`) calls the service first and falls back to the in-process routes for reads and
item changes; a run needs the service.

### Publish approval (`ontology/publishing.py`, `web/publish_api.py`)

One module holds every rule; routes, the CLI and the consumers call it and decide nothing
themselves. State is two columns on `projects` and five on `ontology_snapshots` (see the
store table); publishing and restoring move the pointer `projects.published_revision` and
nothing else, so revisions stay `1..n`.

- **The served-revision rule.** `served_revision(view)` is None while approval is off (every
  reader takes the latest, exactly as before) and `published_revision` while it is on;
  `served_head(view)` is the snapshot itself, and fails closed: approval on with nothing
  published, or a pointer naming no snapshot, is `404 no_snapshot` like an empty project,
  never a fall-through to a candidate. `is_served(view, rev)` is true for an existing
  revision that, with approval on, has `published_at`. A *candidate* is a revision above the
  published one that was never published (`published_at` NULL); the publishable one is the
  project's newest revision when it is such a revision (a newest revision that was published
  before and then left by a restore is offered for restore, `no_candidate`). Publishing it
  stamps only that revision; older never-published ones stay unpublished history.
- **Publish** (`revisions.publish`, owners): `check_publish` refuses `approval_off`,
  `no_candidate`, `own_candidate` (the actor started the run of any never-published revision
  in (published, candidate]; admins are not exempt), `base_changed` (the candidate was made
  before a restore); the store then compares and sets inside the write lock, and the caller
  names what it reviewed (`expected_published`, `expected_candidate`), else `conflict`.
  **Restore** needs a revision that has `published_at` and is not the current one, takes
  effect at once and has no own-candidate rule. Both are audited (`revision.publish`,
  `revision.restore`; the switch is `project.publish_approval`).
- **Switching off and the creator.** `check_disable` applies the own-candidate rule to
  `PATCH publish_approval=false` (switching off serves the latest at once, so it would launder
  a creator's own revision); the machine administrator (no user id) is exempt. The refusal
  text of `own_candidate` names who made each revision and who may publish; `GET .../publish`
  reports `can_disable` and the warnings `needs_two_owners`, `no_eligible_publisher`,
  `accounts_off`. The creator of a revision is whoever started its build or apply run
  (`_job_call` passes the request's actor, resuming included); decisions inside an apply are
  not attributed.
- **Accounts off while approval is on.** Fails closed: `served_revision` ignores accounts, so
  consumers keep the published revision; the web refuses publish, restore and switching off
  (`409 accounts_off`, `web_blocked`), the CLI (`ProjectContext.internal`) may do all three.
- **The engine database is not revision-scoped.** It always holds the latest state, a
  candidate's terms included: consumers must read through the API, agent endpoints or
  exports, never the engine database.
- **Candidate evaluation.** A build or apply started through the web service ends with
  `eval_api.auto_evaluate`, which scores the new candidate and, when it has no succeeded run,
  the published revision (one evaluation runs at a time; none without questions).

| Reads the published revision (approval on) | Reads the latest (always) |
|---|---|
| `Api.snapshot()` default and everything built on it: summary, concepts, concept detail, graph, tree, quality, trust, SPARQL, claim check, the Workbench scope (`latest_model`) | the review inbox and pending count, `apply`, `build`, `save_snapshot` |
| agent tokens (MCP and REST): default revision, MCP instructions (`compute_basis` judges source staleness as before, against the newest build, and names only the revision asked for); an explicit request or a pin must name a revision with `published_at`, else `404 unknown_revision`; `list_revisions` and `list_exports` hide never-published ones | the revision list and `diff` default, for people (rows gain `published` / `candidate` / `was_published` only while approval is on) |
| the export default (`export_job.run_export`) and the export zip route for agents | an explicit `?revision=N` by a person with `project.read` (previewing a candidate), their export downloads |
| a manual evaluation run (a body `{"revision": N}` may name the published or the newest candidate) and the data grade of every consumer read | samples-try emptiness check, the apply preflight |

`project_dict` adds `publish_approval`, `published_revision` and `candidate_revision` only
while approval is on, so a project with approval off answers with the same keys as before.
Restoring does not roll back anything outside the snapshots: engine terms and synonyms,
source data and review decisions stay as they are, so SQL questions and the next build use
the latest state.

## Store tables (SQLite, `store/db.py`)

| Table | Holds |
|---|---|
| `schema_version` | Migration level (v1: base schema, v2: snapshots and workspace-scoped playground, v3: `term_alias_additions.source_id`, v4: `term_legacy_descriptions`, v5: `documents.reader_fingerprint`, v6: `review_decisions` and `alignments.judged_json`, v7: `agent_tokens`, `agent_calls`, v8: `projects`, `store_meta` and `project_id` on the tables below, v9: the account tables and `agent_tokens.created_by`, v10: `agent_tokens.scopes`, plus tables that are unused now (see Unused tables), v11 and v12: columns of those unused tables). |
| `projects` | Projects: id, slug, name, description, created and archived times. |
| `sources` | Registered sources (unique per project): name, kind (`files`, `database`, `documents`), locator, catalog database id. |
| `source_leases` | Leases that keep builds, exports and deletes from overlapping. |
| `runs`, `steps` | Build, export and apply runs and their steps, with details, timings and `inputs_sha`. |
| `file_manifests`, `semantic_baselines` | Input manifests and the catalog schema a semantic layer was compiled from. |
| `source_profiles` | Schema v21, one row per source (cascades with it): `profile_json` (per table the row count and per column type, null and distinct counts (exact up to 100,000 rows, approximate above, capped at the non-null count), plus `min`/`max`/`top` values only for columns that pass the storage filter in `ontology/source_profiles.py`: no values for rule-flagged columns or any column whose candidate values embed a resident number, phone or e-mail; `min`/`max` for numeric and date/time columns except identifier-like integers; `top` for scalar columns only, never nested, JSON or BLOB) and `lineage_json` (file, sheet, original header, SQLite foreign keys read with `PRAGMA foreign_key_list` on the original table name; for database sources every table's columns and pg types, foreign keys and the relations each view or materialized view depends on, from `pg_rewrite`/`pg_depend`: catalog queries only, readable by a non-owner, no row is read; `ontology/source_lineage.py`) plus, for files sources, `load_key` (the manifest stamp of the load the profile came from: when it differs from the source's latest successful load the answer is `unavailable: "stale"`), overwritten each build, only with `ONTOLOGY_DATA_GRADES=1`. A whole files source gets 60 s of profiling (10 s per table); the rest is recorded `skipped: timeout`. |
| `source_grades` | Schema v19, one row per source (cascades with it): `detected_grade` and `findings_json` (column or document names and rule keys, never a value) written at build time by `ontology/source_grading.py` (rules in `ontology/grades.py`, only with `ONTOLOGY_DATA_GRADES=1`), and the owner's `confirmed_grade`, `confirmed_by`, `confirmed_at` (`PUT /sources/grades`, permission `sources.grade`). A source without a confirmed grade is treated as Restricted. |
| publish approval | Schema v20, columns only: `projects.publish_approval` / `published_revision` (NULL while off) and, on `ontology_snapshots`, `created_by`, `created_by_user_id` (who started the run), `base_revision` (the published revision when it was made; NULL while approval was off), `published_at`, `published_by` (first time it became the published one). The rules live in `ontology/publishing.py`; publishing and restoring only move the pointer, so revisions stay `1..n`. Permission `revisions.publish` (owner). |
| `documents`, `chunks` | Read documents (sha256, reader) and their chunks. |
| `concepts`, `relations`, `evidence` | Extracted and consolidated document knowledge. |
| `term_embeddings` | Cached Term passage embeddings, by text hash and model. |
| `alignments`, `alignment_previews` | Judge verdicts with the identity policy version, and dry-run proposals. |
| `term_alias_additions`, `term_refresh_pending` | Synonyms Ontology added to Terms (with `source_id`, the documents source whose alignment added them, since v3; NULL on older rows), and Terms awaiting a refresh. `source rm` of a documents source removes that source's additions from the upstream Terms first. |
| `ontology_snapshots` | One row per revision of a project (surrogate `id`, per-project `revision`): the run, sources, counts and the full model JSON. |
| `review_decisions` | A person's decision per review subject (alignment, alias, concept), who made it, and the revision that first reflected it (`applied_revision`). |
| `confirmations`, `area_experts`, `answer_feedback` | Schema v27 (no foreign keys, like `audit_log`; removed with the project by `PROJECT_DELETE_TABLES`). `confirmations` is append-only: one row per `confirm` or `revoke` of a `concept`, `term` or `relation` (`subject_key` = concept id, Term id, or `subject\|kind\|object`), with `origin` (`explicit`, `decision`, `backfill`, and `feedback` for a revoke that takes back every standing confirmation), `actor`/`user_id`, `at`, `revision`, the content `fingerprint`, `area` (the source) and `agent_assisted`. `area_experts`: who an owner designated per area. `answer_feedback`: a reader's `right`/`wrong` on a Workbench answer with the evidence picked, `status` `noted` (right), `pending`, `resolved`, `dismissed`. The expert threshold and the "decisions backfilled" flag are `store_meta` keys per project. |
| `playground_index`, `playground_index_meta` | The element vectors and the snapshot they were built from. |
| `playground_conversations`, `playground_messages` | Stored chats, keyed by project. |
| `eval_items`, `eval_runs`, `eval_results` (v18) | The evaluation set of a project (labelled claims: `claim` <= 500 characters, `expected`, `note`, unique per project and claim), its batch runs (`revision`, `status` `running`/`succeeded`/`failed`/`cancelled`, `done`/`total`, `error`, `metrics_json`; at most one `running` per project) and per-claim results (`claim` copied, `verdict`, `reason`, `citations_json`, `fabricated`, `ms`). |
| `agent_tokens`, `agent_calls` | Outside-agent tokens (SHA-256 only) of a project, and their calls. `agent_tokens.created_by` (v9) is the user who created or last rotated the token (NULL for older tokens and the CLI's). `agent_tokens.scopes` (v10) is a JSON list: `read` always and `propose` (`["read"]` for every older token); `execute` and `action:<name>` entries written by earlier versions are normalised on read (`execute` serves as `propose`, the others are dropped). |
| `users` | Accounts: email (unique, case-insensitive, stored lower-cased), name, PBKDF2 `pw_hash` (NULL until a password is set), `is_admin`, `disabled_at`, `last_login_at`. Schema v22 adds `clearance` (`O`/`S`/`C`/`R`, `NOT NULL DEFAULT 'O'`; the migration sets every existing row to `R` once, a re-run keeps later changes; an unknown value reads as `O`) and `sso_issuer` / `sso_subject` (unique together where both are set; used by SSO). |
| `sessions` | Sign-in sessions: the SHA-256 of the cookie id, user, created/expires/last-seen times (last seen written at most once a minute), IP and user agent. |
| `login_tokens` | Single-use links (`magic`, `invite`, `reset`): SHA-256 only, expiry and `used_at`. |
| `sso_states` | Schema v23: one row per started single sign-on (`id_hash` = SHA-256 of the state, `kind` `oidc`/`saml`, `data_json`, `created_at`, `expires_at`, `used_at`); single use, 10 minutes, pruned on use. |
| `users.sso_link_allowed` | Schema v24: 0/1, the one-time permission (`onto user sso <email> --allow-link`) for the next sign-in to link an identity to that account; cleared by the link or `--unlink`. |
| `memberships` | A user's role in a project (`owner`, `editor`, `reviewer`, `viewer`); a project keeps at least one owner. |
| `audit_log` | Who did what: time, user (NULL for the CLI), project, action, target, JSON detail and client IP. No foreign keys. |

The engine keeps its own state in Postgres: the catalog and semantic model tables in the
`ontology` database, the `vdb.*` vector tables, and each file source's data in
`ontology_src_<name>` (or `ontology_src_<slug_>__<name>`).
`config.validate_pg_database_name` refuses every other
database name.

## Store backends and shared mode

The store has two backends behind one `Store` class (`store/backend.py`): `SqliteBackend`
(`<home>/ontology.db`, the default) and `PostgresBackend` (`ONTOLOGY_STORE=postgres`: the
schema `onto_store` of the catalog database, a psycopg 3 pool of `ONTOLOGY_STORE_POOL`
connections per process).

- **One SQL text.** Both run the same SQL (`?` placeholders; a thin connection wrapper
  turns them into `%s` for Postgres). Whatever differs lives in the backend, in
  `store/pg_schema.py` or in `store/shared.py` (Postgres-only methods). The equivalence test
  (`tests/test_store_schema_equivalence.py`) keeps the two schemas equal apart from the
  documented differences.
- **`rowid` shim.** SQLite's implicit `rowid` is used as an insertion-order tie-break
  (`ORDER BY started_at, rowid`); on Postgres `projects`, `runs` and
  `playground_conversations` carry an identity column named `rowid` for the same purpose.
- **`COLLATE "C"`.** Every text column is binary-collated on Postgres, so ordering and
  comparisons match SQLite's.
- **Baseline and migrations.** SQLite applies `MIGRATIONS` in `store/db.py`. Postgres creates
  the v24 baseline (`PG_BASELINE_V24`) once and then applies `PG_MIGRATIONS` (v25: shared-mode
  state; v26: the `queued` run status and the one-queued-run-per-project partial index).
  Concurrent starters queue on a transaction advisory lock (`MIGRATE_LOCK_KEY`); a node whose
  code expects another schema version than the store has refuses to start.
- **Advisory locks.** The store-wide write lock of `Store._immediate()` (check-then-write
  sequences) is `pg_advisory_xact_lock(WRITE_LOCK_KEY)` on Postgres and `BEGIN IMMEDIATE` on
  SQLite.
- `onto store migrate --to postgres` copies a SQLite store into an empty Postgres one in a
  single transaction (row counts and a sample hash per table are compared first) and leaves the
  SQLite file alone.

With Postgres, several service processes (nodes) share one store. What lives where:

| State | Where it lives in shared mode | Notes |
|---|---|---|
| Runs, steps, snapshots, accounts, audit, sessions | the store | as always |
| Owner and heartbeat of a run (`runs.owner`, `heartbeat_at`) | the store | `<host>:<pid>:<start uuid>`; heartbeats and every staleness decision use the DATABASE clock (`clock_timestamp()`), TTL 120 s (`RUN_HEARTBEAT_TTL_S`) |
| Cancel request (`runs.cancel_requested`) | the store | any node sets it; the owner sees it at its next top-level step |
| Leases (`source_leases`) and claims (upload, rename, delete, restart) | the store | the `*engine*` build gate, `*workspace*` and per-source leases; claims are leases with a heartbeat |
| Run log | the store (`run_logs`) | `web/runlog.py`: batched writer, a closing marker row after the last flush (a stream of a finished run ends once it has read it, or after 5 s when the writer died), retention `ONTOLOGY_RUN_LOG_KEEP` (50 runs per project); SQLite mode keeps `<home>/logs/runs/<id>.log` |
| Failed-sign-in windows, SAML assertion replay | the store (`rate_windows`, `seen_tokens`) | the sign-in limiter's check-then-record is not atomic across nodes |
| Internal key | the store (`store_meta`), cached 0600 in `run/internal.key` per node | every node derives the same local, engine and ingest keys |
| Queued runs | the store (`runs.status = 'queued'`) | see below |
| Worker liveness | `store_meta` key `worker:last_seen` | read by `onto doctor` |
| Uploads, exports, reports | the shared directory (`ONTOLOGY_SHARED_DIR`) | a POSIX file system every node mounts (uploaded sources record `upload`, a path relative to `uploads/`, resolved at read time by `ontology/uploads.py`) |
| `run/` (pid files, grade-scope and cache-bypass markers), `logs/`, `cache/` (`llm.db`), kordoc and tokenizer files, `.env` | the node's own home | the markers that decide model routing stay with the process that opened the scope, so an expired heartbeat can never lower a grade |
| Model and concept indexes, JWKS and playground index caches, thread locks, agent and claim-check rate limits, the playground busy slot | per process | efficiency or per-node limits only |
| Settings | each node's `.env` | the Settings page is read-only in shared mode (409 `managed_settings`) |

### Runner, queue and worker (`engine/runner.py`, `engine/worker.py`)

Everything around one job lives in `engine/runner.py` and is the same for both run modes:
`request_of` / `call_for` describe a build, export or apply (a sample try is a build with
`replay`) as data and rebuild the call from it; `TrackingStore` reports the run id the job
creates or resumes (or, for a queued run, hands out the row a worker claimed); `RunLogHandler`
keeps the run's log lines; `JobRun.run` records how a job that raised ended, and runs the
after-run hooks (`after_run`: the model-routing refusal audit row and the automatic
evaluation of a candidate). `RunManager` (`web/runs.py`) is the inline mode: it runs
`JobRun.run` in a service thread.

With `ONTOLOGY_RUN_MODE=queue` (needs `ONTOLOGY_STORE=postgres`), `POST /runs` and the sample
try call `RunManager.enqueue`: it refuses while a claim (upload, rename, delete, restart)
holds the project (409), then inserts a `queued` row whose `params_json` carries the request
(who asked included, for the audit rows). The partial unique index `runs_queued_project_uidx`
allows one queued run per project; a second answers 409. A resume re-queues the project's
latest build row (the id a follower already has). A queued run counts as active for every guard
(`ACTIVE_RUN_STATUSES`), is never judged stale (no owner), and a cancel turns it `cancelled`
without it ever running.

`onto worker` (`engine/worker.py`) loops: when a run waits it takes the `*engine*` lease
FIRST, then claims the oldest queued run with `UPDATE ... WHERE id = (SELECT ... FOR UPDATE
SKIP LOCKED)` (owner, heartbeat, `running`), and runs it through `runner.execute` while still
holding that lease (`jobs.preheld_engine`: `hold_engine` uses it instead of taking a second
one, so no other worker can slip in). A busy gate means nothing is claimed. The worker node
also runs a local service (for the engine's `/v1` and `/ingest` calls) and an engine backend,
and sweeps stale runs on every cycle. `SIGTERM` sets a stop flag: the run ends `failed`
(`worker_stopped`) at its next step boundary.

**Fencing.** A run's owner heartbeats through the lease heartbeat thread, and every run also has a heartbeat thread of its own (started by `create_run`/a resumed `update_run`, stopped by a terminal status or when the job ends), so a run that holds no lease (an ingest of an unregistered database) is not reaped while alive. When the heartbeat
is older than the TTL, any node may fail the run (`reap_if_stale`, one atomic statement; an
owner that heartbeats right then keeps it). A process that was only paused and wakes up is
stopped by the fence: before each step starts, before the final status and in `save_snapshot`
the store is asked whether the run is still active and owned by this process (`run_still_mine`);
if not, the job aborts and writes nothing more. **Residual risk:** the fence is checked at step
boundaries, so a step that is already running when the process was paused (an extraction call, a
database write by the engine, a model call) finishes its own work before the fence stops it; its
effects outside the store (engine tables, model calls) are not undone. Nothing restarts a reaped
run: the user resumes it.

## Agent scopes

`store/agent_tokens.py::normalize_scopes` checks and orders the scopes of a new token:
`read` always, then `propose`; anything else is refused (`invalid_scope`). `_scopes`
normalises what is stored when a token is read: only `read` and `propose` survive, and
a stored `execute` (a scope earlier versions had) serves as `propose`, so older tokens
keep working as read or propose tokens. `write_mode` is `propose` or none. The write tools
(`WRITE_TOOLS`) are `propose_claim` and `report_conflict`: a `read` token gets
`scope_required`; every call is recorded in `agent_calls`, and a new proposal is audited
too (`proposal.create`). The two proposal tools never change the ontology: a person's
review decision does.

## Unused tables

The executable-ontology layer (object types, objects, functions, actions, workflows, logic
extraction and the skill export built from them) was removed from the code. Its tables are
**not** dropped, so live data is kept and a rollback to the older code still finds them;
the migrations that create them (v9 to v12, `store/db.py`) stay as they are and are
self-contained so fresh installs keep the migration numbering. Nothing reads or writes
them any more:

| Table | Was |
|---|---|
| `object_types` | Classes bound to one source table (proposed, active, broken, retired). |
| `object_edits` | The edit layer over source rows written by actions. |
| `logic_defs`, `logic_def_history` | Function, action and workflow definitions and every version. |
| `logic_candidates` | Definitions a `logic` run proposed from documents. |
| `action_runs` | Action invocations with approvals. |
| `workflow_runs` | Firings of workflows. |

`review_decisions` keeps its CHECK constraint with the old kinds `object` and `logic`;
existing rows of those kinds stay and are ignored (`DecisionStore.list` reads only the
ontology kinds). `runs` rows of kind `logic` stay in the run history. A future migration
may drop all of the above.

## Formats (`ontology/formats.py`)

One module holds every supported extension: `STRUCTURED_SUFFIXES` (and the per-loader sets
the structured loaders import), `DOCUMENT_NATIVE_SUFFIXES`, `DOCUMENT_KORDOC_SUFFIXES` and
`IMAGE_SUFFIXES`. `describe()` groups them by source kind with their engine (`native`,
`kordoc`, `kordoc-ocr`) and a note; `GET /api/status` returns it as `formats`, and the web
UI derives its upload `accept` lists, hints and file-by-file preview from it (a copy in
`ui/src/test/fixtures/formats.json` is checked against it by `tests/test_ui_formats_fixture.py`).

### Recorded answers for the sample build

`web/providers/replay.py`, `POST /api/samples/try`. A build is almost all LLM calls and every
one passes the `/v1` router, so "Try with sample data" replays recorded answers **through a
real build** (sources, Postgres, engine compile, extraction, alignment, merge and snapshot all
run; only the model call is answered from a file).

- **Store**: `ontology/samples_data/llm_replay/<set>.jsonl.gz`, shipped, read-only, one row
  per request: `k` (key), `c` (answer text), `tc` (tool calls). The key is the sha256 of the
  canonical request body minus `NOT_IN_KEY`: no package version, provider, model or endpoint,
  so one file serves every provider (CLI providers rebuild a `ChatResponse`, passthroughs a
  `chat.completion` body, which must pass `passthrough_storable`). Normalised first: UUIDs
  (engine Term ids) become `<id1>`, `<id2>` in order of appearance, and `ontology_src_<slug>__`
  database prefixes `<dbp1>`; stored answers use the same placeholders and get the replayed
  request's own values back. Any prompt or schema change changes the body and misses.
- **Scope**: replay runs only inside `replay_scope(home, set)`, a
  `<home>/run/llm-replay/<pid>` marker (like the no-cache bypass, so it reaches the engine's
  calls and works from the service's run thread or `onto demo --fast`). It also holds the
  counters, logged at the end as `sample build replayed: n/m model calls`. The router order is
  normal cache, then replay, then the live call; `X-Ontology-LLM-Cache: off` and `--no-cache`
  disable replay, streaming requests are never replayed, and a replayed answer is **not**
  written to the normal cache (a rebuild must ask the user's provider). A miss, or an absent
  file, is a live call.
- **Determinism**: the alignment prompt names candidates `t1`..`tN` (`prompt_candidates`) and
  maps the answer back (`restore_term_id`; an unknown id is no match), since engine Term ids
  are random per catalog database. `ALIGN_PROMPT_VERSION` is 3.
- **Recorder**: `ONTOLOGY_LLM_RECORD=<file>` or a `record_scope` marker makes the router append
  every good answer (cache hits too) to a JSONL file; `scripts/record_sample_replay.py` creates
  a throw-away project, loads the set, builds with `--no-cache` under the marker, writes the
  gzip with `write_store` and cleans up.
- **Endpoint**: needs `sources.write`, `runs.start` and `playground.manage` (all editor);
  refuses (nothing changed) an unknown set, a chat provider that is not ready
  (`provider_not_ready`) and a project with sources (`project_not_empty`); then loads the
  set (the same code as `/samples/load`, so a running build is `run_active`), imports
  `samples_data/verify_eval_<set>.json` and starts a build run whose call is wrapped in the
  scope. The UI (`components/sample-onboarding.tsx`) maps step names to seven friendly stages
  (`lib/sample-try.ts`) and keeps the run id per project in `localStorage`.

## Onboarding (`ontology/onboarding.py`)

The logic behind `init`, `demo`, `provider` and the samples API, without prompts (the CLI
in `cli.py` adds the questions and the output):

- `detect_environment` builds a `Detection` from the same checks `doctor` runs
  (`check_postgres`, `check_node`, `check_kordoc`, `check_ocr_models`) plus
  `provider_info` for each chat provider, which asks the provider's own `status()` (the
  check `/api/status` uses). `recommend_provider` picks claude, then codex (when logged in),
  else ollama; `init` keeps a provider already chosen in `.env` or the shell.
- `EnvFile` edits `.env` in place: it replaces an active line or the first commented
  `# KEY=` line, else appends under one `# --- Set by onto init ---` block; every
  other byte stays. Writes are atomic, keep the file mode (0600 for a new file) and copy
  the previous file to `.env.bak-<timestamp>` first. `describe_change` masks
  KEY/PASSWORD/TOKEN/SECRET values.
- Sample sets: `SAMPLE_SETS` (`quickstart`, `hanbit`) is the allowlist under
  `settings.samples_dir` (`ONTOLOGY_SAMPLES_DIR`). A set's `structured/`, `documents/`
  and `images/` folders become the sources `<prefix>`, `<prefix>-docs` and
  `<prefix>-images`. `register_sample_set` keeps a source already registered with the same
  kind and path; a source of the same name holding other data is a `SampleConflict` unless
  `replace=True` (then it is removed, with its database for a files source, and added
  again). `DEMO_DURATIONS` holds the expected first-build time per set and chat provider,
  marked measured or estimated.
- `demo` is `up` + a prune of upstream connections whose database is gone (live ones that
  no source here owns are only reported) + `register_sample_set` + `build` on the set's
  sources + `export` + `ui`.

The web API serves the same functions: `GET /api/samples` (`list_sample_sets`, with each
source's formats and the durations) and `POST /api/samples/load {set, replace?}`, which
holds the workspace through `RunManager.claim_idle` while it registers (409 `run_active`
while a run is active, 409 `sample_conflict` with the conflicting locators).

## Provider routing

The engine picks its LLM client by model name: only names starting with `openai/` use
`ChatOpenAI`. Ontology therefore expands the provider settings
(`config.expand_model_profile`) into the engine's model triplets (`DEFAULT_MODELS_*`,
`REASONING_*`, `NON_REASONING_*`, `RERANK_*`). Every chat triplet points at the service's
own `/v1` router:

```
engine / Ontology LLM call
   model = "openai/qwen3:8b" or "openai/<model>"
          |
          v
  service /v1/chat/completions  (web/providers/router.py)
     ollama provider: forwards to ONTOLOGY_OLLAMA_ENDPOINT unchanged
                      (openai/qwen3:8b is the Ollama alias name) and adds
                      reasoning_effort: none so JSON schemas are enforced
     openai provider: strips one openai/ prefix, sets Authorization: Bearer
                      <ONTOLOGY_OPENAI_API_KEY>, forwards to
                      ONTOLOGY_OPENAI_BASE_URL
     claude provider: model openai/claude:<m> -> `claude -p ... --json-schema`
     codex provider:  model openai/chatgpt:<m> -> `codex exec ... --output-schema`
```

The `claude` and `codex` providers (`web/providers/claude_cli.py`, `codex_cli.py`, shared
machinery in `base.py`'s `CLIProvider`) run the user's logged-in CLI once per request:
argv without a shell, the prompt on stdin, tools/MCP/settings/`@file` mentions off, an
empty temporary working directory, API keys stripped from the child env (so the
subscription login is used), and for codex a private `CODEX_HOME` holding only a symlink
to the user's `auth.json` (a refreshed token is copied back atomically under a lock).
`split_model` routes by the prefix after `openai/`: `claude:`, and `chatgpt:` for codex
(the engine is given `chatgpt:` because LangChain sends model names containing "codex" to
`/v1/responses`; the router also accepts `codex:`); a prefix for a provider the service
does not run is refused with 400 `provider_not_active`. Each request has one
deadline (`ONTOLOGY_PROVIDER_TIMEOUT_S`) covering the wait for one of
`ONTOLOGY_PROVIDER_MAX_INFLIGHT` slots, the call and at most one re-ask when the
answer fails its JSON schema (422 after that); the schema is checked before any call and
the answer is validated in a killable worker process (`schema_worker.py`). A client
disconnect kills the CLI's process group (499). CLI failures map to OpenAI-style errors:
401 `not_logged_in`, 400 `model_not_found`, 429 `usage_limit`, 502 `provider_error` /
`tool_use_refused`, 503 `cli_not_found`, 504 `upstream_timeout`, 413 for a schema too
large for the command line. `expand_model_profile` also raises the engine's
`LLM_INVOKE_TIMEOUT_S` above the router deadline so the router always answers first.

Embeddings (`EMBED_*`) go directly to Ollama or to the OpenAI-compatible base URL. The
router redacts upstream error bodies (keys, bearer tokens) and caps their size.

**Routing by data grade (`ontology/model_route.py`).** With `ONTOLOGY_EXTERNAL_MAX_GRADE`
set (`Settings.model_routing`; an invalid value is `O`) the router decides per request which
model may see the data: `decide(grade, settings)` returns `external` when the grade ranks at
or below the ceiling, `internal` when it ranks above and an internal model is configured
(`ONTOLOGY_INTERNAL_CHAT_MODEL`; a second `OpenAIProvider(name="internal")` in the
`Registry`, at `ONTOLOGY_INTERNAL_BASE_URL`, default the Ollama endpoint's `/v1`), else
`refuse` (403 `model_not_allowed`, nothing is sent). The request's grade comes from two
signals, in this order. (1) The `X-Ontology-Data-Grade` header, which
Ontology's own clients set from the project's or the source's grade (`playground/llm.py`,
`graded()`); it is believed when accounts are off, or with accounts on only for the engine's
bearer key or the local key (a signed-in session may not lower its own grade). (2) Scope
markers, for callers that cannot send a header (the engine's LangChain client and the
backend's SQL agent): `grade_scope()` writes `<home>/run/grade-scope/<pid>-<uuid>` while
`run_build`, the ingest shim or a SQL question runs, and the router reads the highest grade
among markers of live processes (`scoped_grade()`; dead pids are removed, an unreadable
marker counts as `R`). No header and no marker is the top grade, `R`. Markers are
process-wide: a model call that carries no grade is judged by the highest grade among the
builds and SQL questions in progress on that machine, or as Restricted when none is in
progress. A late retry of a finished build can therefore be judged by another job's grade.
Where the client allows it (the engine's LangChain `ChatOpenAI`, via `attach_grade_header()`)
a build sends its grade as a header instead, so it does not depend on the markers; the
backend's own clients (SQL agent) cannot, and the scope stays their mechanism. A build uses
`project_grade()` (the highest effective grade among the sources registered now: unconfirmed is
`R`, no sources `O`, data grades off means `R`); every request that reads a snapshot (chat,
index, checks, claim check, evaluation, draft, `apply`) uses `data_grade()`: that plus the
recorded grade of each snapshot source no longer registered (`R` without a recorded grade). A
SQL question uses `source_grade()` of its target. `run_build` refuses up front
(`model_not_allowed`) when `decide()` refuses the project grade, since the engine swallows
refused model calls; an internal address equal to the external chat address is
`internal_is_external` (refuse). The cache key
includes the provider and its base URL, so an internal and an external answer never mix.
Embeddings bypass the router: `embedding_allowed()` allows Ollama, an endpoint on the same
origin as the internal address, and any grade at or below the ceiling; otherwise `run_build`,
`run_apply` (the backend re-embeds a patched Term), the ingest job and the playground's index,
chat, checks and SQL routes refuse with
`embedding_not_allowed` before any run row or model call. Each refusal is audited as
`model.refused` (`ProjectContext.audit_refusal`; a build refused inside a step is recognised
from its error text by `build_refusal()`). With routing off none of this reads or writes
anything. Proof: `tests/test_model_routing_proof.py`.

**Response cache (`web/providers/cache.py`).** Every chat call of a build passes the
router, so it is the one place to cache: SQLite `<home>/cache/llm.db` (WAL, 0600, LRU to
`ONTOLOGY_LLM_CACHE_MAX_MB`), keyed by sha256 of the canonical JSON of the cache format,
the package version, provider, provider identity (passthrough base URL, codex reasoning
effort), resolved model and the request minus `stream`/`user`/`metadata`. CLI providers
look up before the slot semaphore and store only answers with `schema_checked` (set by
`CLIProvider.complete` after validation) and no `finish_reason` "length"; a hit is
replayed through `to_openai`/`to_sse`. Passthroughs cache non-streaming 200 bodies that
`passthrough_storable` accepts (strict JSON + schema, tool arguments); streaming requests
are relayed uncached. Bypasses: `ONTOLOGY_LLM_CACHE=off`, header `X-Ontology-LLM-Cache:
off`, and `<home>/run/llm-cache-bypass/<pid>` markers that `onto build --no-cache` holds
for its lifetime (the engine's clients freeze their endpoint and headers at import time,
so a marker the router checks is the only switch that reaches them; markers of dead pids
are ignored and removed).

## Settings API and restart (`web/settings_api.py`, `engine/restart.py`)

The engine freezes its model endpoints at import time in both processes (the backend, and
the service, which imports it in-process during builds), so a provider change needs both
to restart. `web/settings_api.py` (installed by `api.install` behind the same Host/Origin
guard) reads the selection from the layers without touching `os.environ`
(`pending_settings`: shell > the current `.env` > defaults, with `config.env_origin` per
key), compares it with the running `Settings` (`restart_required`), tests a candidate
in-process (a throwaway `FastAPI` app with `build_router(candidate)` behind
`httpx.ASGITransport`, plus one `embed_texts` call with explicit `EmbedParams`), and writes
`.env` through `onboarding.EnvFile` (backup, then mode 0600). Keys set in the shell are
refused (`shell_override`); an embedder whose dimension differs from the stored `vdb.*`
vectors (`jobs.vector_table_state`) needs `confirm_reingest`.

`POST /api/settings/restart` refuses while anything runs (runs, claims, CLI runs, the
playground, a provider test) or when the service was not started by `up` (its PID file
must name this process), claims the workspace, writes `run/restart-<id>.json` and starts
`python -m ontology.engine.restart` detached: its own session (so `down`, which kills
the service's process group, does not kill it), stdio to `logs/restart.log`, and an
environment without the keys this process derived or copied from `.env`
(`restart.helper_env`). The helper takes `run/restart.lock`, re-reads `.env`, waits half a
second for the 202 to leave, runs `Supervisor.down()` and `up()`, waits for the old pid to
go, and records `done` (with the new service pid) or `failed` (masked error). The new
service answers `GET /api/settings/restart/{id}`; the UI polls `/health/live`, then that
record until a `done` comes from another pid. `onto restart` runs the same helper
in the foreground. `supervisor.child_env` lists every value it copies from `.env` in
`ONTOLOGY_DERIVED_ENV`, so children treat them as `.env` values, not shell values.
`POSTGRES_*` and `INGESTION_SERVICE_URL` that came from built-in defaults (not from `.env`)
stay in the children's env as if set in the shell, so a later `.env` change to them needs
`down` + `up`. A record whose helper process is gone is marked `failed` ("interrupted")
on the next read instead of blocking later restarts; a failed restart releases the
workspace claim at once; the newest 20 records are kept. The claim does not cover the
playground, so a playground request started during the half-second grace is cut off by
the restart. The saved API key is used only for the base-URL origin it was saved with:
another origin needs a new key (400 `key_required`).

## Web UI (`ui/`)

A React app (Vite, TanStack Query, shadcn/ui) built into `ontology/web/static/dist`
and served under `/ui/`; every non-asset `/ui/*` path gets `index.html`. `ui/src/lib/api.ts`
is the only client of `/api`.

- **Navigation** (`components/nav.ts`): the project switcher
  (`components/project-switcher.tsx`), the **Workspace ↔ Authority** surface switcher, then
  eight Workspace entries: Overview (`/`), Sources, Ontology (`/ontology`, also active on
  `/graph`), Review, Workbench (`/playground`), Evaluation (`/eval`), Agents (`/connect`) and
  Governance (`/governance`); every project page lives under `/ui/p/<slug>/...`. The
  Governance hub (`pages/governance.tsx`) shows Members, Audit log, Settings, System status
  and Setup guide as `?tab=members|audit|settings|status|setup`, each tab only to callers
  with its permission; the direct routes (`/members`, `/audit`, `/settings`, `/status`,
  `/setup`) still work and keep the Governance entry active. The Authority surface
  (`pages/authority.tsx`, `/authority?tab=feed|agents|verify`) has the decision feed, the
  personal-agent pairing cards and the claim-verification card. The earlier pages redirect
  (`lib/routes.ts::legacyTarget`): `/build` and `/runs` to Sources, `/exports` to the Ontology page's exports view,
  `/verify` to Workbench, `/concepts` to Ontology. An entry with a `permission` is shown only
  to callers who have it (with accounts on, Users is admin-only). The Review entry carries the
  pending count (`GET /api/review/pending-count`, polled every 30 s and refreshed after a
  decision or a run). The first-run checklist (`pages/home.tsx`) is `/setup`, the Governance
  hub's Setup guide tab, also in the command menu; `/` (`pages/overview.tsx::IndexPage`) renders it while
  `/api/ontology` answers 404 `no_snapshot` and the dashboard once a snapshot exists. The
  last settled answer decides while the snapshot refetches, so the page does not flicker.
- **Overview** (`pages/overview.tsx`): four blocks over `/api/ontology`, `/api/review?size=5`,
  `/api/ontology/trust` (the trust bar), `/api/sources/freshness`, `/api/runs` and
  `/api/exports`, polled every 30 s; the end of an active run (SSE) invalidates them
  (`hooks/queries.ts::invalidateAfterRun`). The notices (what needs doing, with the apply
  banner) are computed in `lib/ops.ts::opsNotices` (pure, unit-tested).
- **Sources** (`pages/sources.tsx`) has the source list and the run history as two tabs,
  starts a full build and opens the run sheet (`components/run-sheet.tsx`); **Agents**
  (`pages/connect.tsx`, `components/connect-tools.tsx`) has the tokens, the endpoints with
  copy-ready client settings, the MCP tool catalog with its sandbox, the usage and one
  download button: the zip of the latest export (`/api/exports/<dir>.zip`; an export run
  first when the latest revision has none). **Workbench** (`pages/playground.tsx`,
  `components/playground/`) has four modes in the URL (`?mode=ask|sql|sparql|verify`): the
  chat thread with its sources, conversation history and sharing, the NL-to-SQL question
  with its result table, the read-only SPARQL editor and the single-claim check; the index
  stays behind the API and CLI. **Graph** (`pages/graph.tsx`, `components/graph/`) is lazy-loaded
  with three.js, force-graph, cytoscape and d3-force (Explore, Mind map and the 3D map over
  `/api/ontology/graph`, `/graph/neighborhood` and `/graph/tree`). **Status**
  (`pages/status.tsx`, route `/status`, the Governance hub's System status tab) shows
  `GET /api/status`; the header status badge links it for everyone.
- **Evaluation** (`pages/evaluation.tsx`, `lib/evaluation.ts`, client `api.eval`): the claim
  list (add, import JSON or CSV in batches, load the sample set), the run card with progress
  and the scores, the per-claim table with its filters and citations, and the run history; it
  polls the running run and shows the change against the previous run from
  `GET /eval/runs/{id}`. See [Evaluation](#evaluation-ontologyevaluationpy-storeevaluationpy-webeval_apipy).
- **Try with sample data** (`components/sample-onboarding.tsx`, `lib/sample-try.ts`): the
  card on the first-run page and the New project dialog's checkbox call
  `POST /api/samples/try` (see [Recorded answers](#recorded-answers-for-the-sample-build)).
- **Layout stability**: every loading state has the size of what replaces it (skeletons with
  the same structure, a reserved list height, a fixed graph canvas box, a full-frame shell
  loader), numbers use tabular figures, and the fallback font is metric-matched to Geist,
  so nothing moves when the data arrives.
- **Review** (`pages/review.tsx`, `components/review-card.tsx`, `hooks/use-review.ts`):
  one category per tab, 20 items per page, category/status/page in the URL. A decision
  patches the cached item in place (badge and Undo stay where the card was) and refreshes
  the counts, not the list, so the list does not jump; the list is fetched again on a tab,
  filter or page change. The apply banner (`components/apply-banner.tsx`) starts
  `POST /api/runs {kind: "apply"}`, polls the run every second and invalidates every view
  when it ends.
- **Ontology** (`pages/ontology.tsx`, `components/revision-changes.tsx`,
  `components/ontology-exports.tsx`): one view strip (Catalog, Graph, Changes, Quality,
  Exports; Graph is the `/graph` route). `?revision=` reads an older snapshot (summary,
  concepts and the concept sheet); `?changed=1` shows the diff of the shown revision against
  the one before it instead of the concept list.

- **Accounts** (accounts mode only): `pages/login.tsx` (`/ui/login`, back to the page
  asked for), `pages/invite.tsx` (`/ui/invite`, reads the token from the fragment and drops
  it from the history), the account menu in the header, `pages/members.tsx` and
  `pages/audit.tsx` (`/ui/p/<slug>/members|audit`, owners), `pages/users.tsx`
  (`/ui/users`, `/ui/users/audit`, admins). `lib/auth.ts` holds `useMe`, `useCan` and the
  role labels; a 401 sends the browser to sign-in and a 403 `forbidden` shows a toast
  naming the permission. With accounts off none of this renders.

## Internationalisation

Two languages, English and Korean, with no extra dependency on either side.

- **CLI** (`ontology/i18n.py`): `msg(key, **kw)` looks the key up in
  `ontology/i18n_catalog/en.py` or `ko.py` (plain dicts with the same keys; a key
  missing in Korean falls back to English) and fills `{name}` placeholders. The language
  is `ONTOLOGY_LANG` (shell, then `.env`), else `ko` when `LC_ALL` / `LC_MESSAGES` /
  `LANG` starts with `ko`, else `en`. It covers the onboarding commands (`init`, `demo`,
  `provider`, `setup`, `source add/rm`), their `--help` texts and the doctor table.
  Commands, error codes, status words (OK/WARN/FAIL/SKIP), check names and details stay
  English. Doctor `Check` objects and the web API keep English text: `format_checks`
  translates the headers and the known remedy descriptions only when printing
  (`i18n.remedy`), and `source rm` translates the known notices of `structured/remove.py`
  in the CLI (`i18n.notice`). Tables pad by display width (Hangul is double-width).
- **Web UI** (`ui/src/i18n/`): `en.ts` is the key set (it spreads `en.explore.ts`, the
  Ontology, Graph, Status and Workbench strings, `en.ops.ts`, the Overview, Review
  and apply strings, `en.eval.ts`, the Evaluation strings, and `en.onboard.ts`, the
  "Try with sample data" strings) and `ko.ts` is typed as
  `Record<keyof typeof en, string>`, so a missing key fails `tsc`. The current language lives
  in `core.ts`, so pure helpers (label tables, the file classifier, durations) translate
  too; `LangProvider` re-mounts the tree under the query cache when it changes, and
  `useT()` returns `t(key, vars?)` with `{name}` interpolation (`tx` fills placeholders with
  React nodes, `tn` picks `.one`/`.other`). Dates, numbers and durations go through `Intl`
  with the current language. The language comes from
  `?lang=`, then `localStorage["ontology.lang"]`, then `navigator.language` (`ko*`),
  else English; the header's globe menu switches it without a reload and updates
  `<html lang>`. Backend remedy commands and `detail` texts are shown verbatim.

To add a language, add a catalogue on both sides, register it in `CATALOGS` in `i18n.py` and the UI
language list, and add it to the parity tests (`tests/test_i18n.py`,
`ui/src/test/i18n.test.ts`).

## Extension points

| To add | Start here |
|---|---|
| A structured file format | `formats.py` (the suffix sets), then `structured/loaders.py` (the DuckDB and calamine readers). |
| A database type | `structured/pipeline.py` (`connection_for`, `_URL_SCHEMES`); the engine must have a connector for it. |
| A document format | `formats.py` (the suffix sets), then `unstructured/readers.py` (native readers) or `unstructured/kordoc.py`. |
| Extraction behaviour | `unstructured/prompts.py`, `unstructured/schemas.py`, `unstructured/extractor.py`. |
| Alignment policy | `unstructured/align.py` (`apply_identity_policy`, `IDENTITY_POLICY_VERSION`). Bump the version so stored verdicts are re-judged. |
| An export format | A module in `export/`, a step in `engine/export_job.py` (`EXPORT_STEPS`, `EXPORT_ENTRIES`, `FORMAT_ENTRIES`), and `web/runs.py` `TOP_STEPS`. |
| A model provider | `web/providers/` (a `PassthroughProvider`, or a `CLIProvider` for a CLI login), `router.py` (`Registry`, `split_model`), `config.py` (`CHAT_PROVIDERS`, `expand_model_profile`). |
| A sample set | A folder `samples/<set>/{structured,documents,images}` and its name in `onboarding.SAMPLE_SETS` / `SAMPLE_PREFIXES` (and `DEMO_DURATIONS`); for "Try with sample data" also `ontology/samples_data/verify_eval_<set>.json` (registered in `evaluation.SAMPLE_EVAL_SETS`) and a recording made with `scripts/record_sample_replay.py --set <set>`. |
| A UI page | `ui/src/pages` (strings in `ui/src/i18n/en.ts` and `ko.ts`), then `uv run onto tools build-ui` and commit `ontology/web/static/dist`. |
