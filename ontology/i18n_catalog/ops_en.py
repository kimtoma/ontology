# SPDX-License-Identifier: MIT
"""English texts of the UI-parity commands (``ontology/cli_ops.py``)."""

MESSAGES: dict[str, str] = {
    "help.playground.sparql.examples": "List the example queries of the Workbench page.",
    "ops.no_such_dir": "no such directory: {path}",
    "help.opt.json": "Print the answer as JSON (the web API's body).",
    "help.opt.limit": "At most this many rows.",
    "help.opt.page": "Page number (from 1).",
    "help.opt.size": "Rows per page.",
    "help.opt.revision": "Snapshot revision (default: the latest).",
    "help.review.limit": "Rows per page (same as --size).",
    "help.review.size": "Rows per page (default: --limit).",
    "help.ontology": (
        "The ontology snapshots: without a subcommand, a summary of the latest one "
        "(or --revision N); revisions, diff, concepts, concept, graph read the store "
        "directly (the service may be down)."
    ),
    "help.ontology.revisions": "List the snapshot revisions, newest first.",
    "help.ontology.publish": "Publish the newest candidate revision (publish approval on; an owner who did not start its run).",
    "help.ontology.publish.expected": "The candidate revision you reviewed (default: the newest now).",
    "help.ontology.restore": "Make a revision that was published before the published one again (publish approval on).",
    "help.ontology.restore.revision": "The revision to restore.",
    "ops.published": "published r{revision}",
    "ops.restored": "restored r{revision} as the published revision",
    "ops.confirmed": "{kind} {id}: confirmed",
    "ops.unconfirmed": "{kind} {id}: confirmation taken back",
    "ops.unconfirmed_still": "{kind} {id}: confirmation taken back (a review decision still confirms it)",
    "ops.contributors": "confirmed: {total}  this week: {week}  expert threshold: {threshold}",
    "ops.confirmed_by": "confirmed by a person: {who}",
    "ops.verified.yes": "yes",
    "ops.verified.expert": "{who} (expert)",
    "ops.verified.stale": "{who} (needs another look)",
    "ops.kind.concept": "concept",
    "ops.kind.term": "Term",
    "ops.kind.relation": "relation",
    "ops.no_candidate_to_publish": "there is no candidate revision to publish",
    "ops.revision_mark.published": "published",
    "ops.revision_mark.candidate": "candidate",
    "ops.revision_mark.was_published": "was published",
    "help.ontology.quality": "How complete the snapshot is: connected, defined, evidenced and grounded concepts.",
    "help.ontology.diff": "What changed between two revisions (default: the previous -> the latest).",
    "help.ontology.diff.from": "Older revision (default: the one before --to).",
    "help.ontology.diff.to": "Newer revision (default: the latest).",
    "help.ontology.concepts": "List or search the concepts (Term classes and document concepts).",
    "help.ontology.concepts.q": "Search text (name, synonyms, definition).",
    "help.ontology.concepts.kind": "Only this kind (term, entity, process, ...).",
    "help.ontology.concepts.origin": "Only this origin: structured | document | aligned.",
    "help.ontology.concepts.source": "Only concepts of this source.",
    "help.ontology.concept": (
        "One concept: definition, synonyms, rejected aliases, alignments with their status, "
        "evidence quotes and review decisions."
    ),
    "help.ontology.confirm": "Confirm a concept, a Term or a relation as a person (--undo takes it back).",
    "help.ontology.confirm.id": "Concept id (term-<id> or concept-<id>), or a relation id with --relation.",
    "help.ontology.confirm.relation": "The id is a relation id (see `ontology concept <id> --json`).",
    "help.ontology.confirm.undo": "Take the confirmation back (the history keeps both).",
    "help.ontology.confirm.note": "A note kept with the confirmation.",
    "help.ontology.contributors": "Who confirmed how much, per source, and the designated experts.",
    "help.ontology.concept.id": "Concept id (term-<id> or concept-<id>, see `ontology concepts`).",
    "help.ontology.graph": "The graph the Graph page draws (nodes and edges).",
    "help.ontology.graph.layer": "all | structured | documents | aligned.",
    "help.ontology.graph.evidence": "Also add the evidence nodes.",
    "help.ontology.graph.out": "Write the graph JSON to this file.",
    "help.runs": (
        "Recent runs and their steps (without a subcommand); show, logs --follow and cancel "
        "talk to the running service."
    ),
    "help.runs.id": "Run id (see `uv run onto runs`).",
    "help.runs.show": "One run with its steps and progress (needs the service).",
    "help.runs.logs": (
        "Print a run's log (masked). --follow streams the live events from the service "
        "until the run ends."
    ),
    "help.runs.logs.follow": "Stream new lines from the service until the run ends.",
    "help.runs.logs.json": "JSON Lines: one event object per line.",
    "help.runs.cancel": "Cancel a run the service is running.",
    "help.sources.freshness": (
        "Which sources changed since their last build: source, kind, stale, reasons, last built."
    ),
    "help.sources.profile": (
        "A source's columns with counts and (for a confirmed O or S source) a few values, "
        "where each table came from, and the concepts each column feeds."
    ),
    "help.sources.profile.name": "The source to describe.",
    "profile.masked": "masked",
    "profile.not_built": "{name}: no profile yet (build the source with data grades on).",
    "profile.stale": "{name}: the source changed since this profile was taken; build it again.",
    "profile.documents": "{name}: a documents source has no columns.",
    "profile.db_no_values": "A database source's values are never read: lineage and concepts only.",
    "profile.unavailable": "lineage unavailable: {reason}",
    "profile.skipped": "not profiled ({reason})",
    "profile.rows": "{table} ({rows} rows)",
    "profile.from": "from: {origin}",
    "profile.derived": "derived from: {tables}",
    "help.sources.grade": (
        "Confirm the data grade of sources (owners): O public, S internal, C confidential, "
        "R restricted. Until confirmed a source counts as restricted."
    ),
    "help.sources.grade.names": "The sources to grade.",
    "help.sources.grade.set": "The grade to confirm: O, S, C or R.",
    "grade.O": "Public",
    "grade.S": "Internal",
    "grade.C": "Confidential",
    "grade.R": "Restricted",
    "grade.confirmed": "{label} (confirmed)",
    "grade.unconfirmed": "{label} (unconfirmed)",
    "grade.unconfirmed_detected": "{label} (unconfirmed, detected {detected})",
    "grade.unconfirmed_incomplete": "{label} (unconfirmed, not checked)",
    "grade.confirmed_higher": "{label} (confirmed; last build detected {detected})",
    "help.sources.refresh": "Accepted for UI parity: the CLI always computes it now.",
    "help.samples": "The bundled sample sets: list them, register one (without building).",
    "help.samples.list": "List the sample sets, their sources and whether they are registered.",
    "help.samples.load": (
        "Register a sample set's sources (no build: run `uv run onto build` next)."
    ),
    "help.samples.load.set": "Sample set: quickstart | hanbit.",
    "help.samples.load.replace": "Replace registered sources of the same name.",
    "help.exports": "The export folders (exports/r<rev>/): list, show, save a file or a zip.",
    "help.exports.list": "List the export folders and their files.",
    "help.exports.show": (
        "List a revision's files, or print one text file (e.g. ossie/validation.json)."
    ),
    "help.exports.rev": "Revision: 3 or r0003.",
    "help.exports.path": "File inside the folder, e.g. report.md or okf/validation.json.",
    "help.exports.get": "Save one export file.",
    "help.exports.out": "Target file (or directory).",
    "help.exports.zip": "Save the whole export folder as one zip.",
    "help.exports.zip.out": "Target .zip file (or directory: ontology-r<rev>.zip).",
    "help.playground": (
        "The Workbench over the running service: chat (RAG with citations), sql, sparql, index."
    ),
    "help.playground.chat": "Ask the ontology a question: streams the answer, then the citations.",
    "help.playground.question": "The question.",
    "help.playground.conversation": "Continue this conversation (its id is printed after an answer).",
    "help.playground.top_k": "Elements to retrieve (1-40).",
    "help.playground.json": "JSON Lines: one SSE event object per line.",
    "help.playground.sql": (
        "Ask the data in natural language (the upstream SQL agent). Rule or definition "
        "questions may be answered without SQL. An English answer to a Korean question is "
        "printed in Korean (ONTOLOGY_SQL_TRANSLATE=0 turns this off; --json has both)."
    ),
    "help.playground.sql.source": "Structured source to query (default: the first one).",
    "help.playground.sql.conversation": "Conversation UUID to continue.",
    "help.playground.sparql": (
        "Run a SPARQL query over the latest snapshot. Prefixes owl, rdfs, rdf, skos, prov, "
        "dcterms, xsd and onto (the ontology's own namespace) are predeclared."
    ),
    "help.playground.sparql.query": "The query (or --file).",
    "help.playground.sparql.file": "Read the query from this file.",
    "help.playground.sparql.limit": "Maximum rows.",
    "help.playground.index": "Show the chat index status; --rebuild (re)builds it.",
    "help.playground.index.rebuild": "Build the index for the latest snapshot now.",
    "help.settings": (
        "The Settings page: show, test and save the model provider; restart the service."
    ),
    "help.settings.show": "What .env selects, where each value comes from, logins, vectors (never the key).",
    "help.settings.test": (
        "Test a candidate without saving it: one chat pong and one embedding (dimension "
        "checked against the stored vectors)."
    ),
    "help.settings.set": (
        "Save a candidate to .env (backup, mode 0600). The API key only through --api-key-stdin."
    ),
    "help.settings.chat_provider": "Chat provider: ollama | claude | codex | openai.",
    "help.settings.chat_model": 'Chat model of that provider ("" = its default).',
    "help.settings.embed_provider": "Embedding provider: ollama | openai.",
    "help.settings.embed_model": 'Embedding model of that provider ("" = its default).',
    "help.settings.base_url": 'OpenAI-compatible base URL ("" removes it).',
    "help.settings.api_key_stdin": (
        "Read the API key as one line from stdin (typed without echo on a terminal)."
    ),
    "help.settings.use_saved_key": "Test with the saved API key (default) or without it.",
    "help.settings.confirm_reingest": (
        "Save although the embedding dimension differs from the stored vectors."
    ),
    "help.settings.restart": (
        "Ask the running service to restart itself and the backend (the Settings page's button)."
    ),
    "help.settings.restart.wait": "Wait until the new service answers and report the result.",
    "help.settings.restart.timeout": "Seconds to wait with --wait.",
    "ops.local_only": (
        "this command works on this machine's installation only, but a remote server is set "
        "({server}). Run it on the server host, or drop --server / ONTOLOGY_SERVER "
        "(a saved login: `onto logout`) to work locally"
    ),
    "ops.eval_gate_needs_wait": (
        "--min-accuracy and --max-fabricated need --wait: without it the run is not checked"
    ),
    "ops.eval_revision_mismatch": (
        "asked for revision {asked} but run {id} scores revision {got}: with publish approval "
        "off the server always scores the latest revision"
    ),
    "ops.service_down": ("the service is not running at {url}: start it with `uv run onto up`"),
    "ops.no_snapshot": "no ontology snapshot yet: run `uv run onto build`",
    "ops.more": "{count} more (--json lists all)",
    "ops.no_concepts": "no matching concepts",
    "ops.page": "page {page}/{pages} ({total} total, revision {revision}; --page N for more)",
    "ops.written": "written: {path}",
    "ops.saved": "saved {path} ({bytes} bytes)",
    "ops.no_run_log": ("no log file for run {run}: runs started from the CLI write to {log}"),
    "ops.cancel_requested": (
        "cancel requested for {run}: it stops at the next step (`uv run onto runs show {run}`)"
    ),
    "ops.no_sources": "no sources (add one with `uv run onto source add`)",
    "ops.stale_count": "{stale} of {total} source(s) stale",
    "ops.sample_replace_hint": (
        "add --replace to replace them (their databases and extracted concepts are deleted)"
    ),
    "ops.samples_next": "next: `uv run onto build`",
    "help.samples.try": "Load a sample and its eval set, build from recorded answers.",
    "ops.try_started": "sample build {id} started",
    "ops.try_progress": "  {status} ({seconds}s)",
    "ops.try_done": "ready: ask a question (`uv run onto playground chat`), run the evaluation (`uv run onto eval run --wait`) or open the UI.",
    "ops.try_failed": "the sample build {status}: see `uv run onto runs logs {id}`",
    "help.samples.try.wait": "Wait for the build to finish (default).",
    "ops.bad_revision": "revision must be a number like 3 or r0003, got {value!r}",
    "ops.no_exports": "no exports yet: run `uv run onto export`",
    "ops.conversation": "conversation {id} (continue with --conversation {id})",
    "ops.error.set_full": "the evaluation set is full (500 items): remove some with `onto eval remove` first",
    "ops.eval_set_full": "the evaluation set is full (500 items): {count} claims were not added",
    "ops.error.no_structured_source": (
        "no_structured_source: this project has no built structured source (CSV, Excel, "
        "Parquet or a database); add one and run `uv run onto build` to ask "
        "questions about data"
    ),
    "ops.notice.conversation_store_missing": (
        "asked without the earlier turns: the upstream conversation store "
        "(frontend schema) is missing"
    ),
    "ops.sql.node.react_sql_agent": "Searching the data and writing SQL",
    "ops.sql.node.format_and_respond": "Formatting the answer",
    "ops.sql.node.unconstructable_sql_response": "SQL could not be constructed",
    "ops.sql.translating": "Translating the answer into Korean",
    "ops.sql.no_sql": "Answered without SQL (a rule or definition question).",
    "ops.sql.unconstructable": (
        "The agent could not write SQL for this question from the data it found; "
        "try naming the table or measure you mean."
    ),
    "ops.sparql_one_of": "give the query as an argument or with --file (one of them)",
    "ops.no_index": "no index yet: `uv run onto playground index --rebuild`",
    "ops.settings_offline": (
        "the service is not running: 'running' shows the settings this shell would start "
        "with (`uv run onto up`)"
    ),
    "ops.restart_required": (
        "the running service uses other settings: `uv run onto settings restart --wait`"
    ),
    "ops.restart_in_progress": "a restart is in progress",
    "ops.key_prompt": "API key (not echoed): ",
    "ops.key_empty": "--api-key-stdin read an empty line: no key given",
    "ops.key_and_clear": "--api-key-stdin and --clear-api-key exclude each other",
    "ops.settings_nothing": "nothing to change: give at least one setting",
    "ops.settings_written": "wrote {keys} to {path}",
    "ops.settings_unchanged": "nothing changed",
    "ops.restart_hint": (
        "restart to use them: `uv run onto settings restart --wait` (or `uv run onto restart`)"
    ),
    "ops.dimension_mismatch": (
        "the new embedding model has {new} dimensions but the stored vectors have {old}: "
        "saving needs --confirm-reingest and a rebuild of every source"
    ),
    "ops.restart_started": (
        "restart {id} started: `uv run onto status` shows when the service is back"
    ),
    "ops.restart_done": "restart {id} done: the service runs again (pid {pid})",
    "ops.restart_not_done": "restart {id}: {state} (logs in {log})",
    "help.agent": (
        "Outside agents (Claude Code, Cursor, scripts): bearer tokens for the MCP endpoint "
        "(/mcp) and the REST API (/agent/v1), and their usage."
    ),
    "help.agent.tokens": "Agent tokens: list, create, rotate, revoke.",
    "help.agent.tokens.list": "List the tokens (never the token itself).",
    "help.agent.tokens.create": "Create a token; it is printed once.",
    "help.agent.tokens.create.name": "A name for the agent, e.g. claude-code.",
    "help.agent.tokens.create.revision": "Serve only this revision (default: the latest).",
    "help.agent.tokens.create.expires": "Expire after 30 or 90 days (default: never).",
    "help.agent.tokens.rotate": "Replace a token: the old one stops at once.",
    "help.agent.tokens.revoke": "Revoke a token (its call history stays).",
    "help.agent.tokens.id": "Token id (tok_..., see `agent tokens list`).",
    "help.agent.usage": "Agent calls: totals by tool, by token and by day.",
    "help.agent.usage.days": "Only the last N days (default: every kept call).",
    "ops.agent_token_once": "This token is shown only once: copy it now.",
    "ops.agent_connect_hint": (
        "connect Claude Code: claude mcp add --transport http ontology "
        '<origin>/mcp --header "Authorization: Bearer <token>"'
    ),
    "ops.agent_no_tokens": "no agent tokens yet: `uv run onto agent tokens create <name>`",
    "ops.agent_no_calls": "no agent calls yet",
    "ops.agent_revoked": "revoked {id} ({name})",
    "ops.agent_bad_expiry": "--expires-days must be 30 or 90, got {value}",
    "ops.agent_usage_total": "{total} call(s), {ok} ok",
    "help.opt.project": "The project to work on (its slug; default: the default project).",
    "project.unknown": "unknown project {project!r}: `uv run onto project list` shows the projects",
    "project.archived": "project {project!r} is archived: `uv run onto project unarchive {project}` first",
    "help.project": "Projects: each has its own sources, builds, revisions, review, exports, playground and agent tokens.",
    "help.project.list": "List the projects with their latest revision, sources and last build.",
    "help.project.archived": "Include archived projects.",
    "help.project.show": "Show one project.",
    "help.project.ref_default": "Project slug (default: --project, else the default project).",
    "help.project.ref": "Project slug.",
    "help.project.create": "Create a project.",
    "help.project.slug": "Slug: 2-24 lower-case letters, digits and '-', starting with a letter.",
    "help.project.name": "Display name.",
    "help.project.description": "Description.",
    "help.project.rename": "Change a project's name, description or slug (a new slug moves its exports folder).",
    "help.project.approval": "Switch publish approval on or off for a project (on needs accounts and two owners).",
    "help.project.approval.state": "on or off.",
    "ops.project_approval_on": "project {slug}: publish approval is on (published: {published})",
    "ops.project_approval_off": "project {slug}: publish approval is off",
    "ops.project_approval_bad_state": "state must be `on` or `off`",
    "ops.project_published": "  published: {published}   candidate: {candidate}",
    "help.project.new_slug": "New slug (refused while a run of the project is active).",
    "help.project.archive": "Archive a project: read-only and hidden from lists; its data stays.",
    "help.project.unarchive": "Make an archived project writable again.",
    "help.project.delete": "Delete an archived project for good: its sources, revisions, review, playground, tokens and files (admins).",
    "help.store": "Administer the job/source store.",
    "help.store.migrate": "Copy the SQLite store into an empty Postgres store (one transaction, verified; the SQLite file is not changed).",
    "help.store.to": "The target store: postgres.",
    "help.store.shared_dir": "Where the shared directory will be (ONTOLOGY_SHARED_DIR): prints the commands that copy uploads/, exports/ and reports/ there (nothing is moved).",
    "ops.store_migrate_shared": "the files go to the shared directory {shared}: run these on a host that sees both, then mount it on every node:",
    "ops.store_migrate_pending": "{count} uploaded source(s) have no files there yet; after copying, `onto doctor` (with ONTOLOGY_STORE=postgres and ONTOLOGY_SHARED_DIR={shared}) must show no FAIL for the shared dir.",
    "ops.store_migrate_verify": "run `ONTOLOGY_STORE=postgres ONTOLOGY_SHARED_DIR={shared} onto doctor` afterwards: every uploaded source's files must exist there.",
    "help.store.yes": "Do not ask for confirmation.",
    "ops.store_migrate_target": "cannot migrate to {target!r}: only --to postgres is supported",
    "ops.store_migrate_no_sqlite": "no SQLite store at {path}: nothing to migrate",
    "ops.store_migrate_service_up": "the service is running: stop it first (`onto down`)",
    "ops.store_migrate_confirm": "Copy {path} into {target}? The SQLite file stays untouched",
    "ops.store_migrate_needs_yes": "migrating the store needs a confirmation: run it in a terminal, or pass --yes",
    "ops.store_migrate_aborted": "aborted: nothing was copied",
    "ops.store_migrate_done": "copied {rows} rows into {target}. Set ONTOLOGY_STORE=postgres and start the service; the SQLite file is your backup.",
    "help.project.yes": "Do not ask to type the project's slug.",
    "help.project.force": "Go on when the services cannot tear a source down (as `source rm --force`).",
    "ops.project_revision": "  latest revision: {revision}",
    "ops.project_sources": "  sources: {sources}",
    "ops.project_last_build": "  last build: {build}",
    "ops.project_archived_at": "  archived at {at}",
    "ops.project_created": "created project {slug} ({name}); use it with `uv run onto -p {slug} ...`",
    "ops.project_renamed": "project {slug} ({name}) updated",
    "ops.project_nothing_to_change": "give --name, --slug or --description",
    "ops.project_archived": "archived project {slug} (read-only; `project unarchive {slug}` undoes it)",
    "ops.project_unarchived": "project {slug} is writable again",
    "ops.project_delete_confirm": "This deletes project {slug} for good ({sources} sources, latest revision {revision}). Type its slug to confirm",
    "ops.project_delete_needs_yes": "deleting a project needs a typed confirmation: run it in a terminal, or pass --yes",
    "ops.project_delete_aborted": "not deleted: the typed text is not {slug}",
    "ops.project_deleted": "deleted project {slug} ({sources} sources and {revisions} revisions removed)",
    "help.user": "Accounts (server-side admin; used when ONTOLOGY_AUTH=accounts): create, list, disable, enable, sign-in links.",
    "help.user.create": "Create a user; without --password-stdin, print a one-time invitation link to set the password.",
    "help.user.list": "List the users.",
    "help.user.disable": "Disable a user: signed out now and refused from then on.",
    "help.user.enable": "Enable a disabled user again.",
    "help.user.link": "Print a one-time link for a user (when mail is not configured).",
    "help.user.email": "The user's email address.",
    "help.user.name": "Display name.",
    "help.user.admin": "Make the user an admin (every project, users, settings).",
    "help.user.password_stdin": "Read the password from standard input (one line, at least 12 characters).",
    "help.opt.as": "Attribute the command in the audit log to this user (email; default: cli).",
    "help.member": "Project members (server-side admin): list, add, role, remove. The project is --project/-p.",
    "help.member.list": "List the project's members and their roles.",
    "help.member.add": "Add a user to the project (an unknown email becomes a new user with an invitation link).",
    "help.member.set_role": "Change a member's role.",
    "help.member.remove": "Remove a member from the project (a project keeps at least one owner).",
    "help.member.role": "owner, editor, reviewer or viewer.",
    "help.audit": "Show the audit log (sign-ins, users, members, tokens, runs, reviews, settings), newest first.",
    "help.audit.project": "Only this project's entries (default: --project/-p, else every project).",
    "help.audit.user": "Only this user's entries (email).",
    "help.audit.action": "Only this action, e.g. member.add or run.start.",
    "help.audit.limit": "At most this many entries.",
    "ops.member_unknown_project": "unknown project {ref!r}",
    "ops.member_bad_role": "the role must be owner, editor, reviewer or viewer, not {role!r}",
    "ops.member_none": "project {slug} has no members yet",
    "ops.member_added": "added {email} to {slug} as {role}",
    "ops.member_role_set": "{email} is now {role} in {slug}",
    "ops.member_removed": "removed {email} from {slug}",
    "ops.audit_none": "no audit entries",
    "help.user.purpose": "magic (sign in), reset (choose a new password) or invite.",
    "ops.user_created": "created user {email}{admin}",
    "ops.user_invite_hint": "Send this invitation link to the user: it sets the password and signs in.",
    "ops.user_link_once": "The link works once and expires at {expires} (UTC). Anyone with it can sign in as the user: send it privately.",
    "ops.user_accounts_off": "note: accounts are off; the link works once ONTOLOGY_AUTH=accounts is set and the service restarted",
    "ops.user_none": "no users yet: `uv run onto user create <email> --admin` creates the first admin",
    "ops.user_unknown": "no user with email {email!r}",
    "ops.user_enabled": "user {email} is enabled",
    "ops.user_disabled": "user {email} is disabled and signed out",
    "ops.user_bad_purpose": "--purpose must be magic, reset or invite, not {purpose!r}",
    "ops.user_is_disabled": "user {email} is disabled: `uv run onto user enable {email}` first",
    "help.user.clearance": "Set a user's clearance: the highest data grade (O, S, C, R) they may read in a project (with accounts and data grades on).",
    "help.user.clearance_set": "The clearance: O (public), S (internal), C (confidential) or R (restricted).",
    "help.user.clearance_initial": "The new user's clearance O, S, C or R (default O: no project data until raised).",
    "help.user.sso": "Manage a user's single sign-on link: --allow-link lets the next SSO sign-in with this e-mail link to the account once (needed for administrators), --unlink clears the linked identity.",
    "help.user.sso_allow_link": "Permit the next successful SSO sign-in with this e-mail to link its identity to the account (one time).",
    "help.user.sso_unlink": "Clear the account's linked SSO identity.",
    "ops.user_sso_choose": "give exactly one of --allow-link or --unlink",
    "ops.user_sso_allowed": "user {email}: the next SSO sign-in with this e-mail may link its identity (once; the domain must be in ONTOLOGY_SSO_DOMAINS)",
    "ops.user_sso_unlinked": "user {email}: the linked SSO identity is cleared",
    "ops.user_sso_off": "note: SSO is off here (ONTOLOGY_SSO); the setting applies once it is on",
    "ops.user_bad_clearance": "--set must be O, S, C or R, not {value!r}",
    "ops.user_clearance_set": "user {email} now has clearance {clearance}",
    "ops.user_clearance_off": "note: clearance is enforced only with ONTOLOGY_AUTH=accounts and ONTOLOGY_DATA_GRADES=1",
    "help.agent.tokens.create.scope": "read (default) or propose (propose_claim and report_conflict). Repeatable.",
    "help.eval": "Batch evaluation of the claim check: a labelled set of claims, run in one go (items, add, import, remove, sample, run, runs, show).",
    "help.eval.items": "List the evaluation set: labelled claims.",
    "help.eval.add": "Add one labelled claim to the evaluation set.",
    "help.eval.claim": "The claim (at most 500 characters).",
    "help.eval.expect": "What the check should say: supported, contradicted or not_found.",
    "help.eval.note": "A note on why (optional).",
    "help.eval.import": "Import claims from a JSON file (a list of {claim, expected, note}) or a CSV file (columns claim,expected,note).",
    "help.eval.file": "The .json or .csv file.",
    "help.eval.remove": "Remove an item from the evaluation set.",
    "help.eval.item_id": "The item id (evi_...).",
    "help.eval.sample": (
        "Load the labelled claims of a sample set (--set; default: the registered sample, "
        "else hanbit's 40) into this project."
    ),
    "help.eval.sample.set": "Sample set: quickstart | hanbit.",
    "help.eval.run": "Run the whole set against the latest revision (through the running service).",
    "help.eval.wait": "Wait for the run to end, printing its progress, then print the metrics.",
    "help.eval.runs": "List recent evaluation runs, newest first.",
    "help.eval.show": "One run: metrics and the per-claim results, with changes since the previous run.",
    "help.eval.run_id": "The run id (evr_...).",
    "ops.eval_none": "no evaluation items (add some with `onto eval add` or load `onto eval sample`)",
    "ops.eval_no_runs": "no evaluation runs",
    "ops.eval_added": "added {added}, skipped {skipped} duplicates, {invalid} invalid ({count} items in the set)",
    "ops.eval_item": "added {id}: {expected}",
    "ops.eval_removed": "removed {id}",
    "ops.eval_started": "evaluation run {id} started on r{revision}: {total} claims",
    "ops.eval_progress": "{done}/{total} claims",
    "ops.eval_metrics": "{status}: accuracy {accuracy} ({correct}/{total}), precision(supported) {precision}, recall(supported) {recall}, fabricated citations {fabricated}, errors {errors}",
    "ops.eval_error": "error: {error}",
    "ops.eval_changed": "{changed} claims changed since {previous}",
    "ops.eval_bad_expected": "expected must be one of supported, contradicted, not_found",
    "ops.eval_bad_file": "cannot read {path}: {reason}",
}
