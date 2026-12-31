# Ontology — notes for coding agents

Ontology builds one versioned ontology from structured data (CSV/Excel/Parquet/Postgres)
and unstructured documents (HWP/PDF/Office/Markdown/images) on top of the unmodified
NVIDIA Auto Ontology engine (`vendor/auto-ontology`), with a CLI, a web UI and RDF/OWL,
GraphML, Ossie and OKF exports. It runs locally: Postgres 17 + pgvector, Ollama for
embeddings, and a chat model from Ollama, the user's `claude`/`codex` CLI login, or an
OpenAI-compatible API.

## Set up and run in one command

```bash
scripts/bootstrap.sh --yes --provider claude        # prerequisites, uv sync, init, quickstart demo, UI URL
scripts/bootstrap.sh --yes --fast --provider claude # ~2-min quickstart using recorded sample LLM answers
scripts/bootstrap.sh --dry-run                      # print the plan only
```

If the user asks to set Ontology up, run the bootstrap (or the
`/setup-ontology` skill in `.claude/skills/`). It takes about 10 minutes (up to ~16 on a
first run that downloads the Docker images and `bge-m3`): run it in the
background (always with `--yes`; without a terminal it exits 2) and wait. Exit code 3 means the provider CLI is
not logged in: ask the user to run `claude auth login` (Claude Enterprise/Team: the
organization account) themselves, then run the script again. Exit code 4 names a missing
prerequisite and how to install it (a `claude` that is only a shell alias: set
`ONTOLOGY_CLAUDE_BIN`). `ONTOLOGY_LANG=ko` (or `--lang ko`) prints the
CLI messages in Korean.

## Commands

```bash
uv sync                                              # Python 3.12 deps (uv)
uv run onto init --yes --provider claude             # .env, setup, starts Postgres/Ollama in Docker
#   if missing (ONTOLOGY_COMPOSE_SERVICES), services, quickstart sample (--no-demo skips it)
uv run onto demo --set quickstart --no-open          # up, register samples, build, export
#   --fast: build from recorded model answers (ontology/samples_data/llm_replay); `onto samples try`
#   is the same on the running service (the web UI's "Try with sample data", ~2 min); re-record with
#   scripts/record_sample_replay.py whenever a prompt, schema or sample file changes
uv run onto ui                                       # http://127.0.0.1:7800/ui/ (ONTOLOGY_PORT)
uv run onto doctor [--json]                          # every check with a remedy (--json for CI/scripts)
uv run ontology doctor                               # `onto` is a short alias of `ontology`
uv run onto login --server https://... --token-stdin # save remote server + token (~/.config/ontology/cli.json, 0600);
#   `onto logout`, `onto whoami`, or global `--server URL` / `ONTOLOGY_SERVER` + `ONTOLOGY_TOKEN`
uv run onto verify "<claim>" --json                  # verify one claim against grounded evidence (local or remote)
uv run onto down                                     # stop the services (--containers: also Docker;
#   volumes kept; `onto stop` is the same command; `onto up` restarts the recorded containers)
uv run onto store migrate --to postgres               # copy the SQLite store into Postgres (ONTOLOGY_STORE=postgres);
#   several nodes: `onto up --role api|worker|all`, queue mode (ONTOLOGY_RUN_MODE=queue) runs builds in
#   `onto worker [--once] [--poll SECONDS]` (README "Running on several nodes")
uv run onto ontology concepts -q 계약 --json           # every UI page has commands (--json):
#   ontology revisions|diff|quality|concept|graph|publish|restore, runs show|logs|cancel, source freshness|grade|profile,
#   samples list|load|try, eval items|add|import|remove|sample|run [--revision N --min-accuracy F --max-fabricated N]|runs|show,
#   exports list|show|get|zip, playground chat|sql|sparql|index, verify, login|logout|whoami,
#   settings show|test|set|restart, agent tokens list|create|rotate|revoke, agent usage,
#   project list|show|create|rename|approval|archive|unarchive|delete,
#   user create|list|disable|enable|link|clearance|sso, member list|add|role|remove, audit
#   (docs/GUIDE.md "The same from a terminal"; outside agents: POST /mcp, /agent/v1, /llms.txt, /.well-known/mcp)
uv run onto -p <slug> build                          # --project/-p (or ONTOLOGY_PROJECT) picks
#   the project for any command; API: /api/projects/<slug>/... (/api/... = the default project)
uv run onto user create you@example.com --admin      # first admin (prints an invite link), then
#   ONTOLOGY_AUTH=accounts + ONTOLOGY_PUBLIC_URL in .env and `onto down && onto up`;
#   `onto -p <slug> member add <email> --role viewer|reviewer|editor|owner`, `onto --as <email>` for audit

uv run ruff check . && uv run ruff format --check . && uv run pytest -q   # unit tests
ONTOLOGY_INTEGRATION=1 uv run pytest -m integration  # real Postgres + Ollama
cd ui && pnpm install && pnpm lint && pnpm test && pnpm build            # web UI
uv run onto tools build-ui                           # rebuild the committed bundle in ontology/web/static/dist
```

## Layout

- `ontology/` — the Python package: `cli.py` (Typer), `config.py` (`.env` + shell),
  `onboarding.py` (init/demo), `structured/`, `unstructured/`, `ontology/`, `export/`,
  `engine/` (upstream client), `web/` (FastAPI service, `/api`, `/v1` chat router,
  `providers/`), `doctor.py`, `i18n.py`.
- `ui/` — the React web UI (Vite, pnpm), including the Workspace pages (`/`, `/sources`,
  `/ontology`, `/graph`, `/review`, `/playground` Workbench, `/eval`, `/connect` Agents,
  `/governance` hub) and the Authority (BYOA) surface (`/authority`); its build is committed
  under `ontology/web/static/dist`.
- `samples/` — sample sets `quickstart` and `hanbit` (Korean content, fictional company).
- `vendor/auto-ontology` — the upstream engine as a git submodule. Read-only.
- `docs/` — `GUIDE.md` (domain experts), `QUICKSTART.md` (5-minute tour), `ARCHITECTURE.md`; `scripts/` — bootstrap and generators.
- `site/` — the public product page: `python3 site/build.py` writes `site/dist/` (Korean `/`, English `/en/`, media under `/_site/`); text lives in `site/src/index.html` (Korean) and `site/src/en.json`, the install prompts in `site/src/prompts/`. The page has a light and a dark theme (system setting, or the header button); `scripts/site_media.py --base <instance URL>` regenerates `site/media/` and `docs/screenshots/` from an instance holding the quickstart sample.

## Rules

- Never edit anything under `vendor/`. Work around engine behaviour in `ontology/` and
  pin it with a test.
- Every new Python file starts with `# SPDX-License-Identifier: MIT`.
- Code, comments, commit messages and docs are in English; sample data and prompts may
  stay Korean. Keep `README.md`/`README.ko.md` and `docs/GUIDE.md`/`GUIDE.ko.md` in step.
- Databases: only create or drop `ontology` and `ontology_src_<name>`. The Postgres
  server may be shared with other applications; never touch other databases.
- Secrets: never write API keys or tokens into tracked files, logs or test output; `.env`
  and `.env.bak-*` are git-ignored. The claude/codex providers use the user's own CLI login,
  never an API key.
- Tests first for behaviour changes; integration tests stay behind `ONTOLOGY_INTEGRATION=1`.
- Accounts (`ONTOLOGY_AUTH=off|accounts`, default off) must leave off mode unchanged. A
  new route needs a permission from `PROJECT_PERMISSIONS` in `ontology/web/projects.py`
  (`ctx.require`) or `require_installation`, covered in `tests/test_permissions.py`
  (sign-in: `tests/test_auth_api.py`, store: `tests/test_accounts.py`, CLI:
  `tests/test_cli_users.py`). Never log passwords, session ids or login links.
- If `ui/` changes, rebuild and commit the bundle in the same change.
