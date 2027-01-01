# Ontology

**English** | [한국어](README.ko.md)

Ontology builds **one ontology** from your tables and your documents together. Point it
at spreadsheets, database exports or a Postgres database, and at the policies, manuals,
minutes, slide decks and scans that explain them (HWP/HWPX, PDF, Word, PowerPoint, Excel,
Markdown, HTML, images through OCR). It finds the business concepts in both, matches the
document concepts to the tables' Terms, and saves one versioned snapshot you can browse,
query and export as RDF/OWL, GraphML, [Apache Ossie](https://github.com/apache/ossie) and
[Open Knowledge Format (OKF)](https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md).
It is built on [NVIDIA Auto Ontology](https://github.com/NVIDIA/auto-ontology), which
compiles tables into business Terms, and runs on your machine with Postgres + pgvector and
a model of your choice: local Ollama, your Claude or ChatGPT subscription, or any
OpenAI-compatible API.

**New here? Read the [step-by-step guide](docs/GUIDE.md)** ([한국어](docs/GUIDE.ko.md)). It is
written for domain experts with no data-engineering background: words explained, a
checklist, the 10-minute path, how to prepare your own files, and a troubleshooting table.
To see the whole product in five minutes on the sample, take the
[5-minute tour](docs/QUICKSTART.md) ([한국어](docs/QUICKSTART.ko.md)).
What shipped for running Ontology in an organization, and what may come next, is in the
[roadmap](docs/ROADMAP.md) ([한국어](docs/ROADMAP.ko.md)).

![Overview page](docs/screenshots/overview.png)

The web UI's sidebar starts with the **project switcher** and the **Workspace ↔ Authority**
surface switcher. **Workspace** has eight pages: **Overview** (release readiness strip, what
needs doing, what waits for a person, clickable trust bar, freshness of each source),
**Sources** (register data and documents, start a build, view **Runs** history and inspect
source column profiles/lineage), **Ontology** (unified **Catalog**, **Graph** at `/ui/graph`,
**Changes**, **Quality** and **Exports** views), **Review** (confirm what models and agents
proposed, with high-confidence batch accept), **Workbench** (`/ui/playground`: **Ask**
grounded chat, **SQL**, **SPARQL** and **Verify** claim proof), **Evaluation** (run labelled
claims in one batch and verify failed rows in the Workbench), **Agents** (`/ui/connect`:
MCP/REST endpoints, tokens, MCP Tool Catalog, interactive Tool Sandbox, usage and latest
export download) and **Governance** (`/ui/governance`: unified hub with **Members**, **Audit
log**, **Settings**, **System status** and **Setup guide** tabs, filtered by role). With
[accounts](#accounts) on, **Users** appears for admins only. Switching to **Authority (BYOA)**
(`/ui/authority`) opens a calm 3-tab surface: **Decision feed**, **Personal agents** pairing
and **Claim verification**. Before the first build, Overview is the five-step **Get started**
checklist; afterwards it stays under **Governance → Setup guide** (`/ui/governance?tab=setup`,
also `/ui/setup`). The header provides a visible **`⌘K`** search button (jump to pages or
search concepts live) and the coloured **status badge**, which opens **Governance → System
status** (`/ui/governance?tab=status`).

## Quickstart

**Fastest path, about 2 minutes to a working ontology:**

1. `uv sync && uv run onto init --no-demo`, then `uv run onto ui`.
2. On the empty project click **Try with sample data** (a card on the first-run page; the New
   project dialog has the same as **Start with sample data**). It registers the quickstart
   sample, loads 20 labelled claims and builds with recorded model answers (a real build).
3. When it says *Your sample ontology is ready*: **Ask a question** in the Workbench,
   **Run evaluation** to see how well the ontology backs the 20 claims, or **Explore** the
   ontology. Terminal: `uv run onto samples try` or `uv run onto demo --fast`.

The full build with your own provider (below) takes about 9 minutes instead.

```
git clone --recurse-submodules https://github.com/kimtoma/ontology.git && cd ontology
uv sync
uv run onto init        # starts Postgres/Ollama in Docker when needed, picks a model, writes
                        # .env, runs setup, starts the services and builds the quickstart sample
```

You need:

- Python 3.12 with [uv](https://docs.astral.sh/uv/);
- **either** Docker (Docker Desktop, [OrbStack](https://orbstack.dev) or
  [colima](https://github.com/abiosoft/colima)), **or** your own Postgres 17 with
  [pgvector](https://github.com/pgvector/pgvector) (set `POSTGRES_*` in `.env`);
- [Ollama](https://ollama.com) is optional: `init` uses a native Ollama when one answers,
  and otherwise starts one in Docker for the embeddings. On macOS a native Ollama is
  recommended, because Docker there has no GPU (fine for embeddings, very slow as a chat
  model);
- for HWP/PDF/Office documents and images, Node.js 20 or newer.

The [guide](docs/GUIDE.md#3-before-you-start) has a checklist with "how to check" commands.

- `init` goes through nine numbered steps:
  1. **Postgres**: uses the server in `POSTGRES_*` (default `localhost:5432`). When none
     answers on this machine and Docker is running, it starts the bundled `db` service of
     `docker-compose.yml` (Postgres 17 + pgvector). When another Postgres on that port
     refuses the login, it is left alone: the bundled one goes on the first free port from
     55432 and `init` writes `POSTGRES_*` into `.env`. Without Docker it prints how to
     install or start it on your OS and stops (exit 2; without `--yes` it
     first offers to retry).
  2. **Chat provider**: detects which ones you can use and suggests the first ready one
     (claude, codex, ollama).
  3. **Embeddings**: `bge-m3` on the Ollama that answers; otherwise it starts the bundled
     `ollama` service (compose profile `ollama`), and `setup` pulls `bge-m3` into it over
     HTTP. On macOS it warns that Ollama in a container runs on the CPU only.
  4. **Documents**: kordoc and its OCR models when Node.js 20+ is present.
  5. **`.env`**: writes only the keys it needs and backs up an existing file to
     `.env.bak-<timestamp>`. It never asks for an API key.
  6. **Setup**: database, migrations and models (`onto setup`).
  7. **Services**: the containers, the engine backend and the service (`onto up`), then a
     table of the postgres, ollama and chat checks; a FAIL stops `init` with its remedy.
  8. **Quickstart sample**: builds the quickstart sample set (`onto demo` without the
     browser). It asks first; `--yes` or `--demo` builds without asking, `--no-demo` skips
     it, and a sample that is already built is not rebuilt.
  9. **Summary**: Postgres, chat, embeddings, documents, vision, the containers, the UI URL
     and the `.env` path, then a "Bring your own data" block with the `onto source add`
     commands for a documents folder, a spreadsheet and a Postgres database.

  `--yes` takes the detected defaults (and starts containers without asking);
  `--provider`, `--chat-model`, `--docs/--no-docs`, `--vision-model` and
  `--demo/--no-demo` preset the answers. Running it again is safe: it keeps the provider
  already in `.env`, reuses the running containers and skips a built sample.
- The containers `init` started are recorded in `ONTOLOGY_COMPOSE_SERVICES` (`db`,
  `ollama`). `onto up` starts them again before the services (after a reboot, for
  example); `onto down` stops only the services, and `onto down --containers` also stops
  the containers. `onto stop` is the same command as `down`. Stopping keeps the volumes
  (`ontology-pgdata` with the database, `ontology-ollama` with the models).
- A first run takes longer than the build itself: on macOS with colima and the claude
  provider, `uv run onto init --yes` took about 16 minutes (2026-11-29), with the image
  downloads, pulling `bge-m3` (1.2 GB) into the container and the quickstart build (about
  9 minutes of it). Port 5432 belonged to another Postgres there, so the bundled one went
  to 55432.
- You can still start the database yourself: `docker compose up -d` starts only `db`, as
  before, or point `POSTGRES_*` at your own server. `init` then uses it and does not record
  it, so you start and stop it yourself.
- Open the result with `uv run onto ui` (the last line of `init` says so).
- `demo` (step 8 runs it without the browser) starts the services, registers the sample set (`quick`, `quick-docs`; with
  `--set hanbit`: `hanbit`, `hanbit-docs`, `hanbit-images`), prints the expected build
  time per provider, builds with the time of every step, exports and opens the web UI.
  `--resume` continues an interrupted build, `--replace` replaces sources of the same name
  that hold other data, and `--no-open` keeps the browser closed. Then look at
  **Ontology → Graph → Workbench**.
- **Try with sample data** (about 2 minutes): on an empty project the setup page has one
  card, **Try with sample data**, and the New project dialog has a **Start with sample data**
  checkbox. It registers the quickstart sample, loads its 20 labelled claims and builds with
  the model calls answered from recorded answers (a real build, so the result is
  yours to rebuild; calls without a recording go to your chat provider). When it is done
  you can ask a question, run the evaluation or explore the ontology. The same from a
  terminal: `uv run onto samples try` (on the running service) or `uv run onto demo --fast`.
  Recorded answers are not cached: **Build again** asks your own provider. Maintainers
  record the file with `scripts/record_sample_replay.py` (see
  [ARCHITECTURE](docs/ARCHITECTURE.md#recorded-answers-for-the-sample-build)).

<details>
<summary>Manual steps (what init/demo do)</summary>

```
docker compose up -d            # Postgres (`--profile ollama up -d` adds Ollama), or your own server
cp .env.example .env            # then edit the provider settings
uv run onto setup       # add --docs for HWP/PDF/DOCX/PPTX/XLSX and image OCR via kordoc
uv run onto up
uv run onto source add samples/quickstart/structured --name quick
uv run onto source add samples/quickstart/documents --name quick-docs --kind documents
uv run onto build
uv run onto export
uv run onto ui
```

- `up` starts the engine backend on :3101 and the service on :7800, both in the
  background. `down` stops them, and `status` shows them.
- Without kordoc (`setup` without `--docs`), `build` skips the `.pdf`, `.hwp` and `.docx`
  sample documents, prints a warning naming them and the install command, and still
  succeeds (exit 0). kordoc's availability is part of the documents source's fingerprint,
  so after `uv run onto tools install-kordoc` the next `build` (or
  `build --resume`) reads them.
- `export` prints the folder it wrote, for example `exports/r0001/`; `ui` opens
  http://127.0.0.1:7800/ui/.

</details>

### Language

The web UI speaks English and Korean: pick one with the globe menu at the foot of the sidebar (with accounts on, in the account menu under your name; or open
`/ui/?lang=ko`). The choice is remembered in the browser; without one the UI follows the
browser language. The onboarding commands (`init`, `demo`, `provider`, `setup`, `doctor`)
print Korean when `ONTOLOGY_LANG=ko` is set (shell or `.env`) or the locale (`LANG`,
`LC_ALL`) is Korean; `ONTOLOGY_LANG=en` forces English. Commands and error codes stay
the same in both languages.

### Design and brand assets

The web UI uses the Geist design language (tokens, type scale, materials) with self-hosted
Geist and Pretendard fonts (SIL OFL 1.1); [`docs/DESIGN.md`](docs/DESIGN.md) has the tokens,
component rules, graph colours and contrast ratios. The brand mark and icons live in
`ui/public/brand/` (served at `/ui/brand/`); swap those files to rebrand.

## Start with one prompt

With [Claude Code](https://docs.claude.com/en/docs/claude-code/overview) you can skip
the commands above: paste one prompt and Claude clones the repository, checks the
prerequisites, installs everything, configures the Claude provider (your own Claude login,
no API key), builds the quickstart sample set and gives you the UI URL. Behind the prompt
is [`scripts/bootstrap.sh`](scripts/bootstrap.sh); the repository's
[`CLAUDE.md`](CLAUDE.md) / [`AGENTS.md`](AGENTS.md) and the project skill
[`setup-ontology`](.claude/skills/setup-ontology/SKILL.md) tell the agent how to
handle each outcome.

**Claude Code in the terminal.** Start `claude` in your home folder and paste:

```text
Clone https://github.com/kimtoma/ontology into ~/ontology and run `scripts/bootstrap.sh --yes --provider claude` there. It takes about 10 minutes: run it in the background and wait for it to finish. Then open the UI URL it prints and tell me what was built.
```

`--yes` makes it non-interactive: it installs uv with the official installer if it is
missing, accepts `init`'s defaults and replaces earlier `quick`/`quick-docs` sample sources
(and their database). Drop `--yes` to be asked first, and run the script in your own
terminal then. A measured run from an empty folder took 9 min 34 s (Apple M4 Mac mini,
2026-10-29, uv cache warm; the quickstart build itself 547 s).

In Korean:

```text
https://github.com/kimtoma/ontology 를 ~/ontology 에 클론하고 그 폴더에서 `scripts/bootstrap.sh --yes --provider claude --lang ko` 를 실행해 줘. 약 10분 걸리니 백그라운드로 실행하고 끝날 때까지 기다려 줘. 끝나면 출력된 UI 주소를 열고 무엇이 만들어졌는지 한국어로 설명해 줘.
```

**Claude desktop app.** Open the **Code** tab (Claude Code in the desktop app), choose
your home folder as the working folder with the local environment (the services must run
on your computer, not in a cloud sandbox), and paste the same prompt. The Claude provider
uses the `claude` command-line tool, so install Claude Code (CLI) and log in with `claude
auth login` on that computer even if you use the desktop app. Cowork has not been tested
for this setup and may not be able to reach Docker, Postgres or Ollama on your computer.

Already cloned? Open Claude Code in the repository and type `/setup-ontology`, or run
`scripts/bootstrap.sh --yes --provider claude` yourself (add `--fast` for a ~2-minute
quickstart using recorded sample LLM answers). `--dry-run` prints the plan
without changing anything; `--provider codex|ollama|openai`, `--set hanbit`, `--fast`, `--no-demo`
and `--lang ko` change the defaults. The script is safe to run again in the same folder (a second checkout on the same
Postgres replaces the first one's sample databases, `ontology_src_quick*`). Ports
given as `ONTOLOGY_PORT`/`BACKEND_PORT` in the shell are saved into `.env`. Its exit code
says what to do next: 3 means the provider CLI is not logged in, 4 names a missing
prerequisite (Docker or your own Postgres via `POSTGRES_*`; Ollama or Docker for the
embeddings; uv, git) with its install hint. With Docker running, `onto init` starts
the bundled Postgres and Ollama containers itself; a first run that downloads their images
and `bge-m3` takes longer (about 16 minutes in our measured run, see [Quickstart](#quickstart)).

**Claude Enterprise (and Team, Pro, Max).** No API key is needed: Ontology calls the
`claude` CLI you are logged in to. Only the claude.ai login is supported; Claude Code set
up through Amazon Bedrock, Google Vertex AI or an API key reports `loggedIn: false` here.

- Log in once with `claude auth login` and pick your **organization account**; check it
  with `claude auth status` (`loggedIn: true`). The script stops with exit 3 and this hint
  when you are not logged in.
- What is sent to Anthropic: the build's prompts, which contain your table and column
  names, sample values and document text, under your organization's terms. Everything
  else stays on your computer: Postgres, the embeddings (Ollama), the files, the
  snapshots and the exports.
- Usage counts against your organization's plan limits like any other Claude Code use;
  the quickstart build made 139 calls in our measured run, the full hanbit sample about 520.
- If your administrator restricts Claude Code, the login or the calls fail; `uv run
  onto doctor` shows the `chat provider` row with the remedy.

**Without Claude Code**, run the same script directly. Read it first
([`scripts/bootstrap.sh`](scripts/bootstrap.sh)); piping a script from the internet into
`bash` runs whatever it contains:

```bash
curl -fsSL https://raw.githubusercontent.com/kimtoma/ontology/main/scripts/bootstrap.sh | bash -s -- --yes --fast --provider claude
```

It clones into `./ontology` (change it with `--dir`; omit `--fast` for a full live build with your provider).

## Choose a provider

The chat provider is the model that compiles the tables, extracts the document concepts
and judges the matches. Embeddings (finding similar concepts) always use Ollama's `bge-m3`
(1.2 GB) or an OpenAI-compatible embedding endpoint.

| Provider | `ONTOLOGY_CHAT_PROVIDER` | Cost | Data leaves the machine | quickstart / hanbit first build | Set up with |
|---|---|---|---|---|---|
| Ollama, local `qwen3:8b` | `ollama` (default) | free | no | 46 min / 4-5 h (estimate) | Ollama installed; `init` pulls the models |
| Claude subscription (Claude Code CLI) | `claude` | your plan's usage limits | yes, to Anthropic | 8-11 min / 37 min | `claude auth login` |
| ChatGPT subscription (Codex CLI) | `codex` | your plan's usage limits | yes, to OpenAI | ~15 min (estimate) / ~75 min (estimate) | `codex login` |
| Any OpenAI-compatible API | `openai` | per use | yes, unless the endpoint runs on your own machine | depends on the endpoint | base URL, model, key in `.env` |

Times were measured on an Apple M4 Mac mini (16 GB) from a fresh clone on 2026-10-29
(see [Sample sets](#sample-sets)); "estimate" marks the ones we did not run.
`uv run onto provider status` shows every provider (available, logged in, model,
last test, what to do), `provider test` makes one test call, and `provider use <name>`
switches the provider in `.env` (then restart with `uv run onto restart`, or
`uv run onto down && uv run onto up`).

### Settings page

The web UI's **Settings** tab under **Governance** (`/ui/governance?tab=settings`, also
directly at `/ui/settings`) does the same
from any browser that can open the UI, including another device over
[Tailscale](#remote-access-over-tailscale): pick the chat provider (Ollama, Claude
subscription, Codex/ChatGPT subscription, OpenAI-compatible API) and its model, the
embedding provider and model, and for an OpenAI-compatible API the base URL and the API
key. **Test** checks the choice without applying it (one test call and one embedding).
**Save and restart** writes `.env` (other lines kept, mode 0600 from the first byte, a
0600 backup `.env.bak-<time>` next to it in which secret values read `***`; set
`ONTOLOGY_ENV_BACKUP_SECRETS=1` to keep them) and restarts the service and the engine backend; the page waits and reconnects,
which took about 5-6 s on an Apple M4 Mac mini.

- **A restart is required**: the engine reads its model endpoints once, at start-up, so a
  provider change only applies after both processes restart. The page does it for a
  service started with `uv run onto up`; otherwise run
  `uv run onto restart` (or `down` and `up`) yourself. It refuses while a build,
  export, upload, test or playground request is running.
- **The API key** is accepted only in the test and save requests, stored only in `.env`,
  and never shown again, logged or returned (the page shows "Saved ✓"; type a new key to
  replace it, or remove it). A saved key is only ever sent to its own endpoint: after
  changing the base URL to another host, enter that endpoint's key (400 `key_required`).
- **Logins stay on the server**: `claude auth login` / `codex login` must be run once in a
  terminal on the computer that runs Ontology; the page shows whether each CLI is
  installed and logged in.
- Values set in the service's shell environment win over `.env`; the page shows them
  read-only.
- Changing the embedding model to one with another dimension needs a confirmation: a
  build cannot re-embed while the old vectors exist, so remove every source
  (`uv run onto source rm <name> --drop-db`) and add it again, or keep the previous
  model (see [Troubleshooting](#troubleshooting)).

### Using your Claude or ChatGPT subscription

Ontology can send its chat calls through the `claude` (Claude Code) or `codex`
(Codex CLI) command-line tool you are already logged in to, so a Claude or ChatGPT
subscription is used instead of an API key. Ontology runs the CLI as a subprocess
for every call and never sends or logs the login tokens; for codex it only links the
login file into a private codex home and, after codex refreshes the token there, copies
that file back to your `auth.json` (mode 0600, atomic replace).

1. Install the CLI and log in once, as the user that runs Ontology:
   - Claude: `claude auth login` (or start `claude` and type `/login`). `claude auth
     status` should report `loggedIn: true`.
   - ChatGPT: `codex login` (choose the ChatGPT account). `codex login status` should say
     `Logged in using ChatGPT`.
2. Select it in `.env` and restart (`uv run onto down && uv run onto up`):

   ```
   ONTOLOGY_CHAT_PROVIDER=claude          # or codex
   # ONTOLOGY_CLAUDE_MODEL=claude-sonnet-5-5
   # ONTOLOGY_CODEX_MODEL=gpt-6-astra
   # If `claude` / `codex` on PATH is a wrapper or shim, name the real binary:
   # ONTOLOGY_CLAUDE_BIN=/path/to/claude
   # ONTOLOGY_CODEX_BIN=/path/to/codex
   ```
3. Check it: `uv run onto doctor` shows a `chat provider` row (FAIL with the login
   command when the CLI is missing or logged out) and a `chat endpoint` row (one test
   call). With the service up, `curl -X POST http://127.0.0.1:7800/api/providers/test`
   runs the same test through the service.

What to know:

- **Your data leaves the machine.** Prompts contain your table and column names, sample
  values and document text; they go to Anthropic (claude) or OpenAI (codex) under your
  account's terms. Use Ollama when the data must stay local.
- **Usage limits apply.** Every call counts against your plan's limits. When a limit is
  reached the router answers 429 `usage_limit`; wait for the reset or switch provider.
  The quickstart build made 139 calls (measured on 2026-10-29), the full hanbit sample about 520.
- **Embeddings still need Ollama or an OpenAI-compatible endpoint**
  (`ONTOLOGY_EMBED_PROVIDER=ollama` with `bge-m3`, the default, or `openai`). `setup`
  then pulls only the embedding model.
- **No streaming.** A `stream: true` request gets the whole answer as one chunk.
- Each call runs with tools, MCP servers, settings files, `@file` mentions and the user's
  personal instructions switched off, in an empty temporary directory; codex runs with a
  private `CODEX_HOME` that only links your `auth.json`. At most
  `ONTOLOGY_PROVIDER_MAX_INFLIGHT` (2) calls run at once, each within
  `ONTOLOGY_PROVIDER_TIMEOUT_S` (120 s).

### Using an OpenAI-compatible API

Set these in `.env`. Type the key into the file yourself; never paste it into a chat or
commit it. The example uses NVIDIA's hosted endpoints; the model id is a placeholder.

```
ONTOLOGY_CHAT_PROVIDER=openai
ONTOLOGY_OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1
ONTOLOGY_OPENAI_API_KEY=your-api-key-here
ONTOLOGY_OPENAI_CHAT_MODEL=<chat model id from build.nvidia.com>
# keep local embeddings (bge-m3 via Ollama) ...
ONTOLOGY_EMBED_PROVIDER=ollama
# ... or embed through the same endpoint:
# ONTOLOGY_EMBED_PROVIDER=openai
# ONTOLOGY_OPENAI_EMBED_MODEL=<embedding model id>
```

Then run `uv run onto doctor` to check the configuration, and restart with
`down` / `up`. With both providers set to `openai`, `setup` skips Ollama entirely. Write
model ids as the endpoint knows them; Ontology adds the `openai/` prefix the engine
needs and strips it again in the router. The embedding dimension is fixed once the first
source has been ingested (see Troubleshooting).

## Sample sets

The sample data is a fictitious Korean trading company, "한빛상사" (Hanbit Trading); the
content is in Korean. `demo --set <set>` (or **Get started → Load sample data** in the web
UI) registers a set; [samples/README.en.md](samples/README.en.md)
([한국어](samples/README.md)) describes every file and the relations between the tables.

| Set | Sources | Tables | Documents | Images | Document chunks | First build: ollama | claude | codex |
|---|---|---|---|---|---|---|---|---|
| `quickstart` | `quick`, `quick-docs` | 3 CSV files, 155 rows | 5 (MD, PDF, DOCX, HWP) | - | 28 (9 without kordoc) | 46 min | 8-11 min | ~15 min (estimate) |
| `hanbit` | `hanbit`, `hanbit-docs`, `hanbit-images` | 9 files in 7 formats, 11 tables, 5,603 rows | 15 in 12 formats | 6 (OCR) | 132 + 9 from images (42 without kordoc) | 4-5 h (estimate) | 37 min | ~75 min (estimate) |

Each set also ships a labelled evaluation set for the [Evaluation](#evaluation) page
(`ontology/samples_data/verify_eval_<set>.json`: `quickstart` 20 claims, `hanbit` 40), and
`quickstart` ships recorded model answers (`ontology/samples_data/llm_replay/quickstart.jsonl.gz`).
**Try with sample data**, `onto samples try` and `onto demo --fast` replay them through a real
build: **about 100 s** for the quickstart set (147 of its 150 model calls answered from the
recording, 2026-12-03), against the 8-11 minutes below with the claude provider. The
`hanbit` set has no recording, so it always builds with your provider.

How the times were measured (Apple M4 Mac mini, 16 GB, 2026-10-29, first build, kordoc and
OCR installed, `bge-m3` embeddings through Ollama):

- **quickstart / ollama, 46 min**: a fresh clone, `init --yes --provider ollama --docs`
  (7 s), then `demo --set quickstart`: build 2,732 s, of which compile 126 s, document
  extraction 2,322 s (28 chunks, about 83 s each), consolidation 41 s and alignment 237 s;
  demo total 2,748 s. Rehearsal B ran on the same machine at the same time for most of it.
- **quickstart / claude, 8-11 min**: build 461 s (demo 479 s) and 637 s in two runs in
  working copies (the slower one also re-matched a stale documents source).
- **hanbit / claude, 37 min**: a fresh clone, `init --yes --provider claude --docs` (9 s),
  then `demo --set hanbit`: compile 97 s (11 tables), extraction 734 s (132 chunks) + 39 s
  (images), consolidation 360 s + 36 s, alignment 645 s + 228 s; 2,164 s until the
  subscription's 5-hour usage limit stopped the last 3 of 58 image-concept judgments, then
  `demo --resume` finished them in 34 s. About 520 model calls in total.
- **codex**: `provider test` answered in 6.8 s; compiling the 3 quickstart tables took 53 s
  (claude about 25 s, ollama 126 s) and its judgments about 7 s each (claude about 3.5 s). The
  codex rows are estimates scaled from that.

## Supported formats

The kind of the source decides how a file is read, not its extension: a `.csv` in a
structured source is a table; in a documents source it is a document. `GET /api/status`
returns the same list as `formats`.

| Source kind | Extensions | Read by | Notes |
|---|---|---|---|
| structured | `.csv` `.tsv` `.parquet` `.pq` `.json` `.jsonl` `.ndjson` `.sqlite` `.sqlite3` `.db` | DuckDB / sqlite3 | One table per file (SQLite: per table). |
| structured | `.xlsx` `.xlsm` `.xls` | openpyxl / python-calamine | One table per sheet (`<file>_<sheet>`, or `<file>` for a single sheet); the first row is the header. |
| documents | `.md` `.markdown` `.txt` `.html` `.htm` | native | Heading tree; text as UTF-8 or CP949. |
| documents | `.csv` `.tsv` | native | One table section; the first row is the header; at most `ONTOLOGY_DOC_TABLE_MAX_ROWS` rows, then a "… N more rows (M total)" line. |
| documents | `.doc` | native (olefile) | Word 97-2003 text and tables, no images. Encrypted or unreadable files fail with a remedy: save as `.docx`. |
| documents | `.yaml` `.yml` `.json` | native (import) | An existing ontology as an Apache Ossie semantic model or ontology, or a context graph (`structured-context-source`): datasets, fields, metrics, relationships, grains and node/edge types become concepts and relations with verified evidence, without a model call. In a folder, files that are none of these are ignored. An OKF glossary concept (`.md` with `type: Business Term` or `Metric`) is imported the same way. |
| documents | `.hwp` `.hwpx` `.hml` `.hwpml` `.pdf` `.docx` `.pptx` `.xls` `.xlsx` | kordoc | Needs Node.js 20+ and `tools install-kordoc`. PDFs run with `--ocr`: scanned pages are recognised. |
| documents | `.png` `.jpg` `.jpeg` `.webp` | kordoc OCR | Needs the OCR models (`tools install-kordoc`). With `ONTOLOGY_VISION_MODEL` set, an Ollama vision model adds an "Image description" section before the OCR text. |

Images and image-only (scanned) PDFs skipped because the OCR models are missing are a
warning, like documents that need kordoc: the build succeeds, and the next build after
`uv run onto tools install-kordoc` reads them. Scanned pages inside a PDF that
also has a text layer yield no text until then. Setting `ONTOLOGY_VISION_MODEL` later
re-reads the images already stored so they get a description.

## What the build does

```
 tables: CSV, TSV, XLSX, XLS, JSON,                 documents: HWP/HWPX, PDF, DOCX, PPTX,
 Parquet, SQLite, or a database URL                 XLS/XLSX, DOC, CSV, MD, TXT, HTML; images
            |                                                    |
   load -> register -> ingest -> compile               read -> extract -> consolidate
   (into    (engine     (catalog  (LLM: Terms,          (native,  (LLM: concepts,  (merge
   Postgres) connection) + vectors) semantic FKs)        kordoc,   relations,       duplicates)
            |                                           OCR)      verbatim quotes)  |
            +------------------ align: embeddings + LLM judge + identity policy ----+
                                             |
                                   merge -> snapshot (revision N)
                                             |
                  web UI: Ontology, Graph, Workbench      export -> exports/rNNNN/
                                                           (TTL, JSON-LD, GraphML, Ossie, OKF)
```

`uv run onto build` (or **Build the ontology** on the Sources page) runs every registered source
in one run and saves one snapshot. Each step's time is shown live in the CLI and in the
run sheet of the web UI.

1. **Terms (structured).** Each structured source is loaded into its own Postgres
   database. The engine ingests the catalog and compiles a semantic layer: business Terms
   with descriptions, column attributes and semantic foreign keys between Terms.
2. **Document concepts.** Documents are read (natively, or with kordoc), split into
   section-aware chunks, and sent to the chat model. It extracts concepts (entity,
   attribute, metric, process, rule, other), typed relations and verbatim evidence. Consolidation
   merges duplicates across chunks and documents using embedding similarity plus an LLM
   merge judge.
3. **Alignment.** Each alignable document concept (entity, metric, attribute) retrieves its
   top 5 Terms by embedding cosine (floor `ONTOLOGY_ALIGN_MIN_SIM`). An LLM judge
   returns `same`, `broader`, `narrower`, `related` or `none`, with a confidence and a
   rationale, and the verdict is validated fail-closed.
4. **Identity policy `identity-v2.2`.** A `same` verdict is accepted only with confidence
   ≥ max(`ONTOLOGY_ALIGN_MIN_CONF`, 0.90) **and** an exact match between a whole
   alias of the concept (name, English name, synonyms) and a trusted alias of the Term.
   Aliases are compared after NFKC normalization, case folding and whitespace removal. An
   all-Latin alias longer than 3 characters also matches as its English singular
   (`Contracts` = `Contract`, `categories` = `category`; words ending in `-ss`, `-us` or `-is`
   are kept as they are). A stop-list of pairs that are different words keeps them apart:
   goods/good, customs/custom, news/new, arms/arm, glasses/glass and means/mean. It applies
   to whole aliases and to the last word of a multi-word alias (`Trade Goods` is not
   `Trade Good`). Substrings never count. Instance-like names (record IDs such as `S037`,
   numbers/dates, company names with a legal-form marker such as `주식회사`, `㈜` or `Inc.`)
   are never evidence or synonyms (they are listed as rejected), and a concept named like
   one is never `same`. A `same` that fails any of these checks is downgraded to `related`
   and kept as a review proposal.
5. **Merge.** An accepted `same` **folds** the concept into its Term: the concept's names
   become synonyms (`skos:altLabel`) of the Term, and its document definition and evidence
   attach to the Term. A `broader` verdict makes the concept a subclass of the Term
   (concept extends Term), a `narrower` verdict makes the Term a subclass of the concept
   (Term extends concept), and `related` becomes a `related_to` (`skos:related`) link.
   Other entity, metric and attribute concepts become their own classes; rules and
   processes become individuals of `onto:BusinessRule` and `onto:Process`. Every node gets an
   origin: `document`, `structured` (a Term untouched by documents), or `aligned` (a Term
   with a folded concept or an accepted alignment axiom).
6. **Snapshot.** The merged model is stored as JSON in `ontology_snapshots` with a new
   revision. The UI, the playground and every export read snapshots; nothing is rebuilt on
   read.

With the samples, the judge accepts 계약 → Contracts, 고객 → Customers and
청구서 → Invoices, so all three Terms show as `aligned`.

### Resuming a build

`build --resume` keeps a step only while its inputs are unchanged:

- Files and documents are hashed. A documents source's fingerprint also includes whether
  kordoc is available and, when it holds images or PDFs, whether the OCR models are ready.
- A database-URL source's fingerprint includes its live schema, read from
  `information_schema` for Postgres. If the database cannot be read, or it is MySQL or
  Snowflake (no bundled driver), its steps always run again.
- align, merge and snapshot also run again when the set of registered sources changed.
- align runs again when the upstream Terms changed (a name, description, synonym or table
  edited, or a Term added or removed; its own synonym and description writes do not count),
  and judges again only the concepts whose candidate Terms changed.

### Reviewing and applying decisions

`onto review list` (or `GET /api/review`) lists the items to review, and
`onto review accept|reject|acknowledge <id>` records a decision (`acknowledge` is
**Keep separate** in the UI; `ag:<id>` items are agent proposals, see
[Connect outside agents](#connect-outside-agents)). A decision overrides the align judge on every later pass.
`onto apply` writes a new revision with the decisions, and makes no model call.
When nothing is pending it writes no revision (pass `--force` to write one anyway), so a
scheduled run adds no empty revisions:

```bash
# crontab: every night, rebuild what changed, then reflect the review decisions
30 2 * * * cd /path/to/ontology && uv run onto build --resume && uv run onto apply
```

### Confirmed by a person

What a person checked is marked apart from what the model produced, on every surface: a blue
check next to the name and a second line `Confirmed: <name> · <date>` (list rows, the concept
sheet, graph nodes, review cards, relation chips, Workbench citations, the claim check, the
Agent API, MCP and the CLI). The mark is the `human_verified` object
(`{by, by_name, at, expert, stale, origin, agent_assisted}`, `null` when nobody confirmed; `by`
is an opaque id of the person and `by_name` their display name, never the sign-in address) on
concepts, Terms and relations. It is independent of the trust tier: a Term keeps the tier
`table` and can carry the mark as well.

- **How a mark is made.** A review decision that confirms a concept (once applied), or the
  explicit **Confirm** on a concept, a Term or a relation (`onto ontology confirm <id>`,
  `POST /api/ontology/confirmations`; permission `review.decide`). An agent's proposal never
  carries the mark until a person accepts it; the mark then says `agent_assisted`.
- **History is append-only.** Every confirmation and every taking-back is one row of
  `confirmations` (who, when, revision, the content fingerprint). **Take back** adds a row; it
  deletes nothing. An explicit confirmation and a review decision are kept apart: undoing one
  never removes the other person's mark. `POST` takes the `revision` you were reading and is
  refused (`409 changed_since_viewed`) when the subject changed since. `GET /api/ontology/confirmations?kind=&id=` returns the history.
- **Needs another look.** A confirmation records a fingerprint of what was confirmed (a document
  concept: its name and evidence quotes; a Term: its tables and columns; a relation: its two
  ends, kind and quotes). When a later build
  changes that content the mark turns `stale` (a dashed gray check, no blue) and stops counting
  as confirmed until someone confirms again.
- **Weight.** Workbench retrieval ranks a confirmed element as `cosine × (1 +
  ONTOLOGY_VERIFIED_BOOST)` (the reported score stays the cosine; an element the search did not
  retrieve is never pulled in), and the claim check lists person-confirmed quotes first and tells
  the judge which ones they are, to prefer them when quotes disagree. A quote counts as
  confirmed through the document concept or relation it belongs to, not through a Term that concept was
  folded into. `0` turns both off: the retrieval, the prompt and the order of the citations are
  then exactly the unweighted ones, and the marks are only reported. The
  answer text is always the model's synthesis: the UI marks the evidence, never the sentence,
  and says `Based on confirmed evidence` only when every citation is confirmed and the answer
  rests on it (not when the answer says the ontology has no basis for the question, `no_basis`, or for
  part of it, `partial_basis`, in the chat stream and the stored message, nor when a claim check is not `supported`)
  (`evidence_basis: {total, confirmed, basis: confirmed|mixed|model}` in the API).
- **Contributors and experts.** `GET /api/contributors` (`onto ontology contributors`) gives
  per person and per area (an area is a source) the standing confirmations, and per area the
  share of its concepts a person confirmed. A member with `20` standing confirmations in one
  area (a project setting, `PUT /api/contributors/threshold`) is *eligible*; an owner
  (`members.manage`) then designates the expert in **Governance › Members**
  (`PUT /api/contributors/experts`). Nobody is promoted automatically. Counts are visible to
  project members, the number of a person's confirmations others took back to owners only. With
  accounts off the mark reads `Confirmed by a person`, without a name or an expert.
- **Answer feedback.** Under a Workbench answer **Right** / **Wrong**: *Right* is stored as a
  signal only; *Wrong* asks which cited evidence is wrong (or "the evidence is right, the answer
  is wrong") and creates a review item (`POST /api/playground/feedback`, permission
  `playground.ask`, so viewers can send it). A reviewer then answers **Evidence is right
  (confirm)**, which confirms the picked evidence in their name, **Edit evidence**, or
  **Reject evidence**, which takes back every confirmation of it (an explicit one and a
  review decision's). The request carries only `conversation_id`, `message_id` and the ids of
  the cited elements picked: the service reads the question, the answer and the quotes from the
  stored conversation, so a reviewer never reads text the sender made up. The sender must be
  able to read that answer; one verdict per person and answer, at most 30 an hour. Reviewers
  and the sender read the question and the answer; other members see the item without them.

## Offline (air-gapped) install

For a Linux x86_64 server (glibc 2.28 or newer: RHEL/Rocky 8+, Ubuntu 20.04+) with no
internet access. One file, `ontology-<version>-linux-x86_64.tar.gz` (about 0.7 GB), holds the
application, every Python dependency as a wheel, a standalone Python 3.12, uv, Node.js 22,
kordoc with its OCR models, and the tokenizer table. Installing it uses no network.

**Not in the bundle** (yours, reached over the internal network): PostgreSQL 17 with the
pgvector extension, and the model server (an OpenAI-compatible chat and embedding endpoint,
or Ollama). The `claude` and `codex` providers need internet access and are not for this
setup. Docker and the Ollama container are not used.

1. **Build it** on a machine with internet access, Docker and git (Apple Silicon works, but
   emulation makes it slow, about 5 minutes after the images are pulled):
   ```bash
   scripts/build-offline-bundle.sh            # -> dist/ontology-<version>-linux-x86_64.tar.gz
   scripts/verify-offline-bundle.sh           # optional: installs it with --network none and starts it
   ```
   The build refuses a dirty tree (`--allow-dirty` builds HEAD anyway). Pinned inputs
   (build image digest, uv, CPython, Node) are in `scripts/offline-bundle/pins.env` and
   recorded with their SHA-256 in the bundle's `MANIFEST`.
2. **Copy** the file (and `.sha256`) to the server and unpack it.
3. **Install**: `./install.sh --prefix /opt/ontology` (`--home DIR` moves the data
   directory, default `<prefix>/home`). It verifies `SHA256SUMS`, creates the Python
   environment from the wheels (`--no-index`), places kordoc, the OCR models and the
   tokenizer table under the home, writes `<prefix>/bin/onto` and
   `<prefix>/.env.example-offline`, and runs `onto doctor`.
4. **Configure**: `cp /opt/ontology/.env.example-offline /opt/ontology/ontology.env` and set
   the Postgres variables and the OpenAI-compatible endpoints. Create the database role
   with `CREATEDB` (or both databases and `CREATE EXTENSION vector` yourself), then run
   `/opt/ontology/bin/onto setup --skip-models` once (creates the databases, runs the
   migrations).
5. **Check and start**: `/opt/ontology/bin/onto doctor` (every check with its remedy;
   `tokenizer`, `node`, `kordoc` and `ocr models` should read OK), then
   `/opt/ontology/bin/onto up`. The service listens on `127.0.0.1:7800`: publish it through
   your gateway as described in `docs/ARCHITECTURE.md` ("Public deployment behind a
   gateway") and switch accounts on (`ONTOLOGY_AUTH=accounts`).
6. **Upgrade**: run the `install.sh` of a newer bundle with the same `--prefix` and
   `--home`. The application and environment are replaced; the home and `ontology.env` are
   kept. Run `onto down` first and `onto up` afterwards.

The bundle never touches the network: `install.sh` sets `UV_OFFLINE=1`, `PIP_NO_INDEX=1` and
the `onto` launcher sets `KORDOC_OFFLINE=1`. Ontology looks for the tokenizer table in
`<home>/tiktoken` before it would download it. The install location is fixed once made (the
Python environment records it): to move it, install again with the new `--prefix`.

## Running on several nodes

One installation can run on several machines: several **API nodes** behind a load balancer
(so one can fail or be upgraded alone) and a separate **worker** that runs builds, so a
build cannot slow the API down. It is off by default; nothing below applies to a normal
single-machine install.

What it is **not**: more builds at once. The engine allows one build, export or apply per
installation (the `*engine*` lease), and the worker keeps that rule: queued runs wait their
turn, across all projects.

```
                  load balancer  (forwards the local Host, SSE unbuffered)
                  /            \
        API node 1              API node N              worker node
   [service + engine       [service + engine      [onto worker + local service
        backend]                backend]            (127.0.0.1) + engine backend]
                  \            |            /
                   +-----  one PostgreSQL  -----+     (the store: schema onto_store;
                   |                                    the engine's own databases)
                   +-----  one shared directory  ---+   (uploads, exports, reports;
                                                         every node mounts it)
```

Each node keeps its own home (`ONTOLOGY_HOME`) for what must stay local: `run/` (pid files and
the markers that decide model routing by data grade), `logs/` and `cache/`. Nodes on ONE host
need a different `ONTOLOGY_HOME`, `ONTOLOGY_PORT` and `BACKEND_PORT` each, or the second `onto up`
fails with "port 3101 is already in use".

| Setting | Default | Meaning |
|---|---|---|
| `ONTOLOGY_STORE` | `sqlite` | `postgres` puts the store in the `onto_store` schema of the catalog database; every node must use the same Postgres (`POSTGRES_*`). |
| `ONTOLOGY_STORE_POOL` | `10` | Most Postgres connections one process keeps for the store. |
| `ONTOLOGY_SHARED_DIR` | the home | Directory every node mounts (a POSIX file system); uploads, exports and reports live under it. Needs `ONTOLOGY_STORE=postgres`. |
| `ONTOLOGY_RUN_MODE` | `inline` | `inline`: a build, export or apply runs in a thread of the service (as always). `queue`: it is queued in the store and `onto worker` runs it; needs `ONTOLOGY_STORE=postgres`. |
| `ONTOLOGY_RUN_LOG_KEEP` | `50` | Runs per project that keep their logs (in the store, so any node shows them). |

**Moving an existing installation.** Upgrade the code, run `onto doctor` once (it migrates the
SQLite store to the current schema; `onto store migrate` refuses an older one), stop the
services, copy the store, set the variables, start:

```bash
uv run onto doctor                          # once, after upgrading the code
uv run onto down
uv run onto store migrate --to postgres     # copies ontology.db into the onto_store schema
# .env of every node: ONTOLOGY_STORE=postgres, ONTOLOGY_SHARED_DIR=/mnt/ontology,
#   ONTOLOGY_RUN_MODE=queue (when you use a worker), and the same POSTGRES_*
uv run onto up
```

The SQLite file is left untouched: it is the way back (set `ONTOLOGY_STORE=sqlite` again; what
was done on Postgres since is not copied back). The migration keeps the SQLite installation's
`run/internal.key` as the shared internal key (replacing one a node had already created), so keys
derived from it keep working; a target that holds only what a shared-mode start creates itself
(that key, the worker beat) still counts as empty.

**Every node must mount the shared directory.** It can be mounted at any path, on each node
separately: an uploaded source records its files relative to the uploads directory (`uploads/`
under `ONTOLOGY_SHARED_DIR`), so the stored absolute path is not used once it lies under a known
uploads root (the old `<home>/uploads` or the current one). Move the existing folders there
yourself; `onto store migrate --to postgres --shared-dir /mnt/ontology` prints the exact commands
(`mkdir -p` and `cp -a` for `uploads/`, `exports/` and `reports/`) and how many uploaded sources
still have no files there; it moves nothing. Afterwards run
`ONTOLOGY_STORE=postgres ONTOLOGY_SHARED_DIR=/mnt/ontology onto doctor`: the "shared dir" check
fails and names every uploaded source whose files are missing. A source added by path (not
uploaded) keeps its absolute path, which must exist on every node.

**Starting the nodes.** On an API node: `onto up --role api` (service and engine backend). On the
worker node: `onto up --role worker` (the service on 127.0.0.1, which the engine's `/v1` and
`/ingest` calls need, the engine backend, and `onto worker`). `onto up` without `--role` is
`--role all`: service and backend, and in queue mode the worker too, which is the one-machine
setup. `onto down`, `onto status` and `onto doctor` know the worker. In queue mode `onto doctor`
warns when no worker has reported in the last two minutes ("runs will stay queued").

**Queued runs.** In queue mode `POST /api/runs` (build, export, apply) and "Try with sample data"
return at once with the run `queued` ("Queued" / "대기 중" in the UI). One run waits per project:
a second request is answered `409` like a busy project. A queued run can be cancelled and then
never runs; a running one stops at its next step (the engine cannot interrupt a step already
under way). A queued run keeps its project busy: deleting, renaming or uploading is refused
until it has run or been cancelled. `onto build` queues the build and follows it until it ends
(`--local` runs it in the CLI process instead). The worker takes the engine lease first, then
the oldest queued run; when the engine is busy it claims nothing and tries again.
`onto worker --once` runs at most one run and exits; `--poll SECONDS` sets how often it looks.
`SIGTERM` finishes the current step, marks the run `failed` with `worker_stopped` and exits 0.
If a worker dies, its run's heartbeat stops and every service process sweeps stale runs every
30 seconds, so within about two and a half minutes (120 s heartbeat TTL plus the sweep) any node
marks the run `failed`; nothing restarts it. Continue it with `onto build --resume` (or the UI's resume),
which queues it again.

**The load balancer** forwards requests with a local `Host`, exactly like a gateway in front of
a single node: see [Behind a gateway](#behind-a-gateway) and `docs/ARCHITECTURE.md` ("Public
deployment behind a gateway"). Sticky sessions are not needed (sessions are in the store). The
run event stream is Server-Sent Events: turn response buffering off and allow long idle
timeouts for `/api/.../runs/<id>/events`.

**Backup.** `pg_dump --schema=onto_store ...` plus the shared directory (copy them at the same
moment, or stop the nodes). Restore both, then start. The engine's own databases (`ontology`
catalog tables and the `ontology_src_*` file copies) are not in that schema: back them up as you
do other databases, or run `onto build` after a restore.

**Connections.** Every service process and every worker keeps up to `ONTOLOGY_STORE_POOL`
store connections, and the engine backend has its own: nodes x pool size + engine connections
must stay below Postgres `max_connections`.

**Upgrades.** Stop every node, upgrade the code, start one node first (it migrates the store),
then the others. A node on older code refuses to start against a newer schema.

**Limits.**
- The Settings page is read-only (`409 managed_settings`): change each node's `.env` and restart.
- The agent and claim-check rate limits and the Workbench's busy slot are per node. The
  failed-sign-in limiter is shared, but counting is not atomic across nodes, so a few extra
  attempts can slip through.
- A worker that is paused (not killed) finishes the engine step it is in before the fence stops
  it; once its run was reaped it writes nothing more (no snapshot, no status).
- The shared directory must be a POSIX file system that every node mounts (tested on a local
  directory only). `run/`, `logs/` and `cache/` stay on each node; `cache/llm.db` (the model
  answer cache) is per node.
- PostgreSQL text cannot hold NUL bytes: they are removed from run log lines.

## Operating

After the first build the ontology is something you run, not a one-off export. The cycle:

1. **Add or change sources.** Drop new files into a source's folder or change a database.
   The **Overview** lists each source's freshness in plain words ("3 files added, 1
   changed").
2. **Rebuild what changed.** The Overview's **Rebuild changed** button at the top (or
   `onto build --resume`) rebuilds only what changed and keeps every other step.
3. **Review.** The models propose; a person confirms. The **Review** page (with the count
   on its sidebar entry) groups what waits for a person: *Proposals* (a document concept
   the model thinks means the same as a table Term, which the policy did not fold by
   itself), *Relations* (related, broader or narrower), *Unaligned* concepts, *Synonyms*
   kept off a Term, and stale *Sources*. Accept (choosing same, related, narrower or
   broader), reject, keep separate (unaligned) or undo; `j`/`k` move and `a`/`r` decide. From the
   command line: `onto review list`, `review accept <id>`, `review reject <id>`.
4. **Apply.** **Apply** on the banner (or `onto apply`) writes the decisions into
   a new revision: decisions, merge and snapshot, with no model call (under a second on
   the quickstart set). With nothing pending it writes no revision. Decisions also hold on
   every later build: the align judge never overrides them. The **Merged** tab lists the
   automatic folds, so a person can reject one; it is not counted in the badge.
5. **Export.** The Overview says when the latest export is behind the latest revision.

The Ontology page shows any revision and what changed in it (**Changed in r{n}**); a
concept's sheet says who accepted or rejected it and when. For an unattended nightly run,
see [Reviewing and applying decisions](#reviewing-and-applying-decisions).

![Review page](docs/screenshots/review.png)

### Projects

One installation can hold several **projects**. Each has its own sources, builds,
revisions (r1, r2, ... per project), review decisions, exports (`exports/<slug>/r<rev>/`),
playground conversations and outside-agent tokens; a build of one project never sees
another project's sources. Everything from before projects is the **default project**
(its slug is the workspace name), so existing URLs, commands and agent tokens keep
working unchanged.

```bash
uv run onto project create contracts --name "Contracts"   # a slug: a-z, 0-9, '-', 2-24 chars (not r<digits>)
uv run onto -p contracts source add ./data/contracts --name contracts
uv run onto -p contracts build && uv run onto -p contracts export
uv run onto project list                                  # revision, sources, last build
export ONTOLOGY_PROJECT=contracts                   # the same as -p for every command
```

A project can be renamed (`project rename <slug> --name N --slug S`; a new slug also
moves its exports folder and is refused while one of its runs is active) and archived
(`project archive <slug>`: read-only and hidden from lists, its data stays; `unarchive`
undoes it). An admin can delete an archived project for good (`project delete <slug>` asks
you to type the slug; `--yes` skips that): its sources are removed first (a files source's
`ontology_src_*` database is dropped, a database source's own database is never touched),
then every row of the project and its uploads, exports, run logs and caches; the audit log
keeps its entries and the slug can be used again. One build, export or apply runs at a time
across the installation (one engine backend); queries and the playground run per project.
The same external database cannot be registered in two projects.

### Data grades

Set `ONTOLOGY_DATA_GRADES=1` in `.env` and restart (`onto down && onto up`) to label how sensitive each source is. There are four grades: Public, Internal, Confidential and Restricted (in Korean 공개, 내부, 대외비, 극비). Every build checks each source and records a detected grade; rules are in `ontology/grades.py`:

| Source | What is checked |
|---|---|
| files | column names and a sample of values |
| database | column names only; rows are not read |
| documents | the text of each document |

Resident registration numbers, card or account numbers, and passport or driving licence numbers give Restricted. Phone numbers, subscriber identifiers (IMSI, IMEI, ICCID), e-mail addresses, person names, addresses and dates of birth give Confidential. A document marked "대외비" or "confidential" is Confidential, one marked "내부용" or "사내한" is Internal. Grade detection stores only names, grades and rule keys; no cell value or document text (column summaries are separate, see below). A source that could not be checked (a document could not be read, a table could not be sampled, or there was nothing to check) is not graded and stays Restricted; the Sources page says "Could not be checked". If a later build detects a higher grade than the one you confirmed, the Sources page and `onto source list` warn about it. A build resumed with `--resume` reuses finished steps and does not check again; run a normal build to check.

Detection is a proposal. Until a project owner confirms a grade, the source counts as Restricted whatever was detected; the owner may confirm any grade, also one lower than detected. A confirmed grade stays through later builds and is dropped with the source (adding a removed source again starts over). The Sources page shows a grade chip per source; owners tick sources and confirm them together (**Confirm detected grades** or **Set grade to...**), and a click on a source's name opens a panel with the columns or documents that matched a rule and why. From a terminal: `onto source grade <name>... --set O|S|C|R [--json]`, and `onto source list` gains a GRADE column. Each confirmation is audited as `source.grade` (previous, new and detected grade), and each revision records the grade its sources had when it was built.

### Clearance

With `ONTOLOGY_AUTH=accounts` and `ONTOLOGY_DATA_GRADES=1`, every user has a **clearance** (Public, Internal, Confidential or Restricted; `O`, `S`, `C`, `R`): the highest data grade they may read. A project's grade is the highest of (a) the effective grade of its sources (an unconfirmed source counts as Restricted, a project without sources is Public), read live, and (b) for every revision the store still holds (latest, published, any `?revision=`), each source that revision was built from and that is no longer registered, with the grade recorded in that revision (Restricted when none was recorded). **Deleting a graded source therefore does not open the data already built from it**: the project stays locked for as long as any retained revision holds that source, and opens only after the revisions that hold it are gone. A new source added under the name of a deleted one does not hide the old data. A user whose clearance is below the project's grade is refused the project's **content** (ontology, graph, concepts, trust, review, playground, verify, evaluation, exports, publishing, agent tokens, source profiles): HTTP 403 `clearance` with `required` and `clearance`, for admins too. **Management** stays open so the project can be fixed: the project list and details, rename, archive and delete, sources (list, add, delete, confirm grades, freshness), runs, members, the project's audit log. Agent and MCP tokens follow their creator's clearance. Defaults: a new user starts at Public; **existing users become Restricted on upgrade**, so nobody loses access until an admin lowers it. Raising a clearance or lowering a source grade opens the project on the next request. **Changing a source's grade needs clearance for it**: confirming grade G on a source whose current grade is E (unconfirmed counts as Restricted) needs a clearance of at least the higher of E and G, otherwise 403 `clearance` (all or nothing for a bulk request, audited). So an unconfirmed or new source can only be classified by someone cleared for Restricted, or from the server's CLI; a user cannot lower a grade they may not read. **Run logs and errors** (`/runs/<id>/events`, `/runs`, `/runs/<id>`) stay open for progress, but a caller below the project's grade gets steps and statuses only: no log lines, no step details, and run errors replaced by the code `run_failed`. **Audit rows** of a project the caller is not cleared for come back with `target` and `detail` blanked and `"redacted": true` (the trail stays visible; login and user rows are untouched), and evaluation items are audited by id and length only. `clearance` in `PATCH /api/users/<id>` and in the invitation is accepted only while clearance is in force (accounts and data grades on); otherwise it is an unknown field as before. **An agent or MCP token without a creator** (one issued from the server's CLI) counts as clearance Public: it is refused on any project graded above Public, so re-issue such tokens from the web UI as a cleared user. An admin changes it with `PATCH /api/users/<id>` (`{"clearance": "S"}`, permission `users.manage`) or `onto user clearance <email> --set O|S|C|R`; `onto user create --clearance` sets the first one, `onto user list` shows the column. Changes are audited as `user.clearance`, refusals as `clearance.refused`. The local CLI (the machine administrator) is not subject to it. With accounts or data grades off nothing changes.

### Column summaries and lineage

Clicking a structured source's name on the Sources page opens its side panel with every column's
type, share of empty values, number of distinct values, table origin and the concepts that use
each column. This works whether `ONTOLOGY_DATA_GRADES` is on or off: when `ONTOLOGY_DATA_GRADES=0`,
schema, counts and lineage are shown while raw/PII sample values stay masked (files that changed
since the last build are not profiled: the panel says so until the next build); with
`ONTOLOGY_DATA_GRADES=1`, value summaries also appear once an owner confirms the source as
Public or Internal, alongside per-column grades.

- **Files sources** are summarised once per build, while the files are loaded: the origin (file, sheet, original header, SQLite foreign keys), the column types, counts and values below. Columns the engine linked by name are shown as references marked *inferred*; the concepts come from the served revision (the published one when publish approval is on).
- **Database sources**: lineage only (columns, foreign keys, and for views and materialized views the tables they depend on, from the Postgres dependency catalog, so it works for a role that does not own them). No row is read, no statistics or values are shown. MySQL and Snowflake have no lineage yet and say so.
- **Masking**, in four rules: (1) a column that a personal-data rule grades above Public never gets a value (shown as masked, with the rule); (2) `min`/`max` exist only for numeric and date or time columns, never text, and not for identifier-like integer columns (nearly every value different, such as a subscriber number); (3) the most frequent values (`top`, up to 5, each cut to 40 characters) exist only for text, numeric, boolean and date or time columns (never nested or JSON ones) with at most 20 distinct values and at most half as many as rows (at most 16 for tables over 100,000 rows, where the count is approximate); a column any of whose candidate values embeds a resident number, phone number or e-mail address is masked by rule and keeps no value; (4) values are shown only while the source's grade is **confirmed** as Public or Internal. Unconfirmed sources count as Restricted, so every column reads "masked (grade not confirmed)" until an owner confirms a grade; confirming (or lowering) the grade changes the panel at once, without a rebuild. Counts and types are always shown.
- If the source's files changed after its columns were last read (a later build ran with grades off, or with grades off the files changed after they were loaded), the panel and `onto source profile` say the source changed and has not been rebuilt; build it again.
- A files source gets at most 60 seconds of profiling per build (10 seconds per table); a table that exceeds it is marked skipped and never delays the build.

From a terminal: `onto source profile <name> [--json]` prints the same answer (`GET /api/projects/<slug>/sources/<name>/profile`, permission `project.read`).

### Model routing by data grade

With `ONTOLOGY_EXTERNAL_MAX_GRADE` set to `O`, `S`, `C` or `R` (an invalid value counts as `O`), data graded above that limit never goes to the external chat model: it goes to an internal model instead (`ONTOLOGY_INTERNAL_CHAT_MODEL`, at `ONTOLOGY_INTERNAL_BASE_URL`: Ollama, or any OpenAI-compatible address such as vLLM; empty means the Ollama address). A source with no confirmed grade counts as Restricted. With no internal model, the request is refused (403 `model_not_allowed`), never sent anywhere else. Leave the limit unset and nothing changes. Also turn on `ONTOLOGY_DATA_GRADES=1`: without it no grade can be confirmed, so every source counts as Restricted.

A build, a Workbench chat question, a definition draft, a claim check and an evaluation run use the project's grade, the highest among its sources. A Workbench SQL question uses the grade of the source it asks. Embeddings do not go through the router: Ollama counts as on-premises, and an external embedding address (`ONTOLOGY_EMBED_PROVIDER=openai` with an external base URL) is refused for data above the limit (403 `embedding_not_allowed`; a build is refused before it starts). An embedding address equal to the internal address is allowed. `onto apply` and the Workbench SQL question embed through the backend too and are refused the same way. A question reads the latest build, so the data of a source removed since then still counts, with the grade it had at that build (Restricted when it had none). A build whose model calls would all be refused (above the limit, no internal model) is refused before it starts (403 `model_not_allowed`, `onto build` exits non-zero) instead of finishing with degraded output. An internal address that is the same as the external chat address counts as no internal model (Settings refuses to save it). With routing on and no internal model, the sample quick-try and `onto demo --fast` are refused until the sample sources' grades are confirmed at or below the limit. A build uses the grade computed when it starts, so a grade changed mid-build applies from the next build.

Known limit: A model call that carries no grade is judged by the highest grade among the builds and SQL questions in progress on that machine, or as Restricted when none is in progress. A late retry of a finished build can therefore be judged by another job's grade. (A build's own in-process model clients send the grade as a header, so they do not depend on this.) Every refusal is written to the audit log as `model.refused` (grade, limit, reason and what was refused). Settings has a "Data-grade routing" group, and Status, `onto status` and `onto doctor` show the limit, the internal model and warnings (data grades off, no internal model, internal address equal to the external one, external embeddings, invalid limit).

### Publish approval and restore

By default every new revision is read by agents, exports and the Workbench as soon as a build or apply writes it. Turn on **publish approval** on a project (edit dialog, or `onto project approval <slug> on`) and a new revision stays a **candidate** until an owner publishes it: agent tokens, the Workbench, exports and the default Ontology page keep reading the **published** revision, while project members can still open a candidate by revision (`?revision=N`, the revision menu) and the review inbox works on the latest. Turning it on needs accounts (`ONTOLOGY_AUTH=accounts`) and at least two owners (admins count as owners); the current latest revision becomes the published one. Turning it off makes the latest revision live at once.

An owner publishes the newest candidate (`onto ontology publish`, `POST /api/ontology/publish` with `expected_published` and `expected_candidate`, so only what was reviewed goes live), unless they started the run of any revision that was never published up to that candidate (403 `own_candidate`): another owner has to. If two owners each made a revision that is waiting (r2 by A, r3 by B), neither may publish: another owner who made none of them can, or the machine administrator from the terminal (`onto ontology publish` without `--as`); `GET /api/ontology/publish` warns `no_eligible_publisher` when no owner can. The creator of a revision is the person who started the build or apply run that wrote it (resuming a run counts as starting it); review decisions inside an apply are not attributed to their authors. The same rule keeps that creator from switching approval off while it waits (403 `own_candidate`, `can_disable` in the state), since that would serve it unapproved; the machine administrator (`onto project approval <slug> off`) may. Refusals: `approval_off`, `no_candidate`, `base_changed` (the candidate was made before a restore: apply or build again), `conflict` (the published revision or the candidate changed meanwhile: reload and retry).

A **candidate** is a revision above the published one that was never published. After a restore, newer revisions that were published before are not candidates: they show as "was published" and can be restored again. If accounts are switched off while approval is on, consumers keep reading the published revision, the web refuses publish, restore and switching approval off (409 `accounts_off`, with a warning in the state), and the terminal can still do all three. The engine's own database always holds the latest state, including a candidate's terms: do not give consumers direct access to it; they read through the API, the agent endpoints and the exports.

**Restore** makes a revision that was published before the published one again (`onto ontology restore <rev>`, `POST /api/ontology/restore`), immediately and without the own-candidate rule; the revision you leave stays in the list as "was published". Restore moves the pointer only. It does not roll back engine terms and synonyms, source data or review decisions: SQL questions and the next build use the latest state.

While approval is on, a build or apply started in the web UI evaluates the new candidate (and the published revision, if it has no finished run) when the project has evaluation questions; the Ontology page shows both scores next to the **Publish** button. From the CLI nothing starts by itself: `POST /api/eval/runs` with `{"revision": N}` (the published or the newest candidate) runs one. `GET /api/ontology/publish` returns the state, scores and who may publish. The audit log records `project.publish_approval`, `revision.publish` and `revision.restore` with the actor.

## Reference

### Architecture

```
                 browser (/ui/)                  ontology CLI
                       |                                |
                       v                                v
  +--------------------------------------------------------------------------+
  | Ontology service  127.0.0.1:7800   (FastAPI, ontology.web)       |
  |   /api  REST + SSE   /api/playground   /ui  React app   /v1 model router |
  |   in-process: build pipeline, SQLite store (data/ontology.db),       |
  |               exporters (RDF, GraphML, Ossie, OKF), SPARQL (rdflib)      |
  +--------------------------------------------------------------------------+
        | HTTP /api/...         | imports auto_ontology        | /v1/chat/completions
        v                       v  (ingest, compile, vectors)  v
  +-----------------------+   +-----------------------+   +-------------------------+
  | NVIDIA Auto Ontology  |   | Postgres 17+pgvector  |   | Ollama :11434, an       |
  | backend 127.0.0.1:3101|-->| ontology (catalog)|   | OpenAI-compatible API,  |
  | (vendor/auto-ontology)|   | ontology_src_<n>  |   | or the claude / codex   |
  |                       |   |                       |   | CLI (chat only)         |
  +-----------------------+   +-----------------------+   +-------------------------+
```

The engine is an unmodified git submodule (NVIDIA Auto Ontology `c96048c`, 1.3.x). Ontology calls it over HTTP for
connections, exports and NL-to-SQL, and imports it in-process for ingest, semantic
compilation and the vector tables. Both the backend and the service send their chat calls
through the service's `/v1` router, which forwards them to Ollama, to the configured
OpenAI-compatible endpoint, or to the logged-in `claude` / `codex` CLI. Details are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### CLI reference

`onto` is a short alias of `ontology`: every command below also runs as `onto …` (e.g. `uv run onto ontology concepts -q contract --json`).

`--project SLUG` (`-p`, or `ONTOLOGY_PROJECT`) before the command selects the
project every command below works on (`uv run onto -p contracts runs`); without it, the
default project. `--server URL` (or `ONTOLOGY_SERVER`, or credentials saved by `onto login`)
targets a remote Ontology server over HTTP (proxy-safe `trust_env=True`; an `aok_` agent token
automatically routes read/verify/SPARQL/export calls through `/agent/v1`). Commands that work on
this machine's installation only (`init`, `demo`, `build`, `export`, `apply`, `source add|list|rm`, `review`,
`provider`, `user`, `member`, `store migrate`) refuse with exit code 2 while a remote server is
set, instead of changing the local installation: run them on the server host, or drop `--server` /
`ONTOLOGY_SERVER` (a saved login: `onto logout`). `onto whoami` shows the server's sign-in mode
(`auth`) and whether the caller is signed in (`authenticated`). `doctor` and `status`
are installation-wide and list the projects.

| Command | What it does |
|---|---|
| `onto init [--provider ollama\|claude\|codex\|openai] [--chat-model M] [--docs/--no-docs] [--vision-model M] [--demo/--no-demo] [--yes] [--env PATH]` | Step-by-step setup in nine steps: Postgres (starts the bundled `db` container when none answers locally and Docker runs; on the first free port from 55432 when another Postgres holds the port and refuses the login), chat provider, embeddings (starts the bundled `ollama` container when no Ollama answers), documents, `.env` (other lines kept, previous file backed up), `setup`, the services with a check table, the quickstart sample (`--demo` builds, `--no-demo` skips; default: ask, build with `--yes`, skip when already built) and a summary with the UI URL and the commands to add your own data. Started containers are recorded in `ONTOLOGY_COMPOSE_SERVICES`. A provider and embeddings choice already in `.env` is kept (the recommendation is shown as a hint). `--yes` asks nothing; exits 2 with the fix when Postgres or Ollama is missing and Docker cannot start it, or the chosen CLI is not logged in. |
| `onto demo [--set quickstart\|hanbit] [--no-open] [--resume] [--replace] [--fast]` | Starts the services (and prunes upstream connections whose `ontology_src_*` database is gone; live ones no source here owns are only reported, since another checkout may share the catalog), registers the sample set's sources (already registered ones are kept; a source with the same name but other data is replaced only after you confirm, or with `--replace`, because its database and extracted concepts are deleted), prints the expected build time per provider, builds with per-step times, exports and opens the web UI. `--fast` answers the build's model calls from the recorded answers of the set when it has any (about 2 minutes instead of 9; a call without a recording goes to your chat provider) and ends with how many were replayed. |
| `onto provider status` / `test [--provider P]` / `use <ollama\|claude\|codex\|openai> [--chat-model M] [--embed ollama\|openai] [--embed-model M] [--base-url URL] [--openai-chat-model M]` | Shows every chat provider (available, logged in, model, last test, remedy), runs one test call, or switches the providers in `.env` (warns when a shell variable overrides the file; the API key is never taken on the command line). |
| `onto setup [--docs] [--skip-models] [--force-alias] [--skip-ocr-models]` | Idempotent preparation: creates the catalog database and the `vector` and `pg_trgm` extensions, runs the migrations, pulls the Ollama models (and `ONTOLOGY_VISION_MODEL` when set) and builds the `openai/qwen3:8b` alias, and with `--docs` installs kordoc and its OCR models (`--skip-ocr-models` leaves the models out). |
| `onto doctor [--skip-models] [--json]` | Checks Postgres, pgvector, migrations, model endpoints, the vector tables, the ports and (with the services up) orphaned upstream connections (`--json` outputs structured results for scripts/CI). |
| `onto login --server URL [--token TOKEN \| --token-stdin] [-p SLUG] [--json]` / `logout` / `whoami` | Saves, removes or displays remote Ontology CLI credentials in `~/.config/ontology/cli.json` (mode `0600`). Prefer `--token-stdin` or `ONTOLOGY_TOKEN` over `--token` to keep tokens out of shell history. |
| `onto verify "<claim>" [--revision N] [--concept ID ...] [--json]` | Verifies a claim against the ontology and its grounded evidence (works locally or against a remote server with an agent or user token). |
| `onto up` / `down [--containers]` / `stop [--containers]` / `status` | Starts, stops or shows the engine backend and the service. `up` first starts the containers in `ONTOLOGY_COMPOSE_SERVICES`; `down --containers` also stops them (volumes are kept, `up` brings them back). `stop` is the same command as `down`. |
| `onto restart [--only backend]` | Restarts the service and the backend so both load the current `.env` (what the Settings page does after a save). Like `down` + `up`, it does not wait for a running build (the Settings page refuses then). |
| `onto ui [--no-browser]` | Prints the web UI URL and opens it. |
| `onto source add <path\|db-url> --name N [--kind structured\|documents] [--recursive]` | Registers a source. Structured sources are loaded into `ontology_src_<name>`. |
| `onto source list` | Lists the sources (with data grades on, a GRADE column). |
| `onto source grade <name>... --set O\|S\|C\|R [--json]` | Confirms the data grade of the named sources in one step (Public, Internal, Confidential, Restricted). Owners only; needs `ONTOLOGY_DATA_GRADES=1`. |
| `onto source rm N [--drop-db] [--force]` | Removes a source; `--drop-db` also drops its database. For a documents source it first removes, from the upstream Terms, the synonyms that source's alignments added (manual aliases, other sources' aliases and aliases still covered by another source's accepted `same` alignment are kept). This needs the engine database; if it fails, the source is kept unless `--force` is given. When `--force` cannot delete the upstream connection (backend down), `--drop-db` keeps the database and tells you to run `tools prune-connections <database> --include-unowned --drop-db` later. |
| `onto build [--source N ...] [--resume] [--no-cache]` | Builds every source into one snapshot. `--source` rebuilds only the named sources (align, merge and snapshot still cover all of them). `--resume` continues the latest build and keeps steps whose inputs did not change (see [Resuming a build](#resuming-a-build)). `--no-cache` asks the model again for every call of this build: the service's LLM response cache is neither read nor written while it runs (the engine's own calls included; other builds running at the same time bypass it too). |
| `onto ontology [--revision R] [--json]` | Shows a snapshot (default: the latest): revision, sources and counts. |
| `onto ontology revisions [--limit N]` / `diff [--from R] [--to R]` | Lists the revisions; what changed between two of them (default: previous -> latest). |
| `onto ontology publish [--expected N]` / `restore <rev>` | Publishes the newest candidate (`--expected` names the candidate you reviewed) or makes an earlier published revision the published one again; both need approval on and an owner (`--as <email>` applies the same rules to that user; plain CLI acts as `cli`). See [Publish approval and restore](#publish-approval-and-restore). |
| `onto ontology concepts [-q TEXT] [--kind K] [--origin structured\|document\|aligned] [--source S] [--revision R] [--page P] [--size N]` | Lists or searches the concepts, a page at a time (the Ontology page's table). |
| `onto ontology concept <id> [--revision R]` | One concept: definitions, synonyms, rejected aliases, alignments with their status, evidence quotes and review decisions. |
| `onto ontology confirm <id> [--relation] [--undo] [--note TEXT]` | Confirms a concept, a Term or (with `--relation`, the id `subject\|kind\|object`) a relation in your name; `--undo` takes it back. The history keeps both. |
| `onto ontology contributors` | Who confirmed how much per area (source), each area's experts and the expert threshold. |
| `onto ontology graph [--layer all\|structured\|documents\|aligned] [--evidence] [--revision R] [--out FILE]` | The graph's nodes and edges (`--out` writes the JSON). |
| `onto review list [--category C] [--status pending\|decided\|all] [--page P] [--size N] [--json]` | Lists the review inbox (proposals, axioms, unaligned, aliases, stale sources), a page at a time. |
| `onto review accept <id> [--relation same\|related\|narrower\|broader] [--term T] [--note N]` / `reject <id>` / `acknowledge <id>` / `undo <id>` | Records or removes a person's decision on one item. |
| `onto apply [--force]` | Writes the pending decisions into a new revision (decisions, merge, snapshot) without any model call; with nothing pending it writes none (`--force` writes one anyway). |
| `onto runs [--limit N] [--json]` | Shows recent runs and their steps. |
| `onto runs show <id>` / `logs <id> [--follow]` / `cancel <id>` | One run's steps and progress, its log (masked; `--follow` streams the live events until the run ends) and cancelling it. `show`, `logs --follow` and `cancel` need the service (`up`); without it they exit 2. |
| `onto source profile <name> [--json]` | Columns, types, counts, table origin and the concepts that use each column (works with `ONTOLOGY_DATA_GRADES=0` with raw sample values masked, or with `ONTOLOGY_DATA_GRADES=1` showing value summaries once confirmed Public or Internal). |
| `onto source freshness [--refresh] [--json]` | Which sources changed since their last build, and why (`--refresh` bypasses the 60 s cache; also `sources freshness`). |
| `onto samples list` / `load <set> [--replace]` / `try [<set>] [--wait/--no-wait]` | Lists the sample sets; registers one set's sources without building (a source of the same name with other data is replaced only with `--replace`); `try` is the web UI's **Try with sample data** on the running service: registers the set (default `quickstart`), loads its evaluation set and builds on an empty project with recorded model answers, then follows the run. |
| `onto exports list` / `show <rev> [PATH]` / `get <rev> <PATH> --out FILE` / `zip <rev> --out FILE` | Lists the export folders; lists one revision's files or prints a text file (e.g. `ossie/validation.json`, `okf/validation.json`); saves a file; saves the whole revision folder as one zip (`--out` a directory: `ontology-r0003.zip`). |
| `onto playground chat "<question>" [--conversation ID] [--top-k N]` / `sql "<question>" [--source S]` / `sparql <QUERY>\|--file F\|--examples [--limit N]` / `index [--rebuild]` | The Workbench through the running service: the RAG answer streamed with its citations, the NL-to-SQL agent, a SPARQL query over the latest snapshot, the chat index. |
| `onto eval items` / `add "<claim>" --expect supported\|contradicted\|not_found [--note T]` / `import <file.json\|file.csv>` / `remove <id>` / `sample [--set S]` / `run [--wait] [--revision N] [--min-accuracy FLOAT] [--max-fabricated INT]` / `runs` / `show <run-id>` | The Evaluation page: the evaluation set of labelled claims (JSON list of `{claim, expected, note}` or CSV with the header `claim,expected,note`), a sample set's claims (default: every registered sample set's, else the 40 hanbit ones), a batch run through the running service (`--wait` prints progress, metrics and diff against the previous run; `--min-accuracy` and `--max-fabricated` fail with exit code 1 when thresholds are missed, for CI gates) and its results. |
| `onto settings show` / `test [...]` / `set [...]` / `restart [--wait]` | The Settings page: the selection and where each value comes from (never the key), a candidate test (chat pong and embedding dimension), saving to `.env` (`--chat-provider`, `--chat-model`, `--embed-provider`, `--embed-model`, `--base-url`, `--api-key-stdin`, `--clear-api-key`, `--confirm-reingest`; the key only from stdin), and the service's self-restart. |
| `onto agent tokens list` / `create <name> [--revision R] [--expires-days 30\|90] [--scope read\|propose]` / `rotate <id>` / `revoke <id>` | Bearer tokens for outside agents (see [Connect outside agents](#connect-outside-agents)): `create` and `rotate` print the token once (only its SHA-256 is stored; rotating stops the old token at once), `revoke` keeps the token's call history. `--revision` pins the token to one snapshot. `--scope propose` lets the agent propose synonyms, definitions and conflicts (see *Agent proposals* below). |
| `onto agent usage [--days N]` | Agent calls by tool, by token (MCP and REST) and by day. |
| `onto export [--revision R] [--format all\|rdf\|ossie\|okf] [--out DIR]` | Writes a snapshot to `exports/<project slug>/r<rev>/` (or `DIR/r<rev>/`). |
| `onto tools install-kordoc [--version V] [--omit-optional] [--force] [--skip-ocr-models]` | Installs kordoc into `<home>/kordoc` with npm, then downloads its OCR models (PP-OCRv5 korean, about 18 MB, into kordoc's model cache; the only kordoc call allowed to use the network). Running it again fetches missing models. |
| `onto tools build-ui` | Rebuilds the web UI into `ontology/web/static/dist` (needs pnpm). |
| `onto tools status` | Shows the kordoc engine and the Node binary in use. |
| `onto tools clear-llm-cache` | Empties the service's LLM response cache (`<home>/cache/llm.db`) and prints how many answers and MB it removed; the next build asks the model again for every call. `doctor` shows its size in the `llm cache` row. |
| `onto tools prune-connections [NAME ...] [--dry-run] [--include-unowned [--drop-db]]` | Deletes upstream connections named `ontology_src_*` whose database is gone. Connections whose database exists but that no source in this checkout owns are listed and deleted only with `--include-unowned` (another checkout sharing the catalog may use them); `--drop-db` then also drops their databases. |
| `onto project approval <slug> on\|off` | Turns publish approval on (accounts and two owners needed) or off. `project show` and `list` then show the published and candidate revisions. |
| `onto project list [--no-archived]` / `show [SLUG]` / `create <slug> [--name N] [--description D]` / `rename <slug> [--name N] [--slug S] [--description D]` / `archive <slug>` / `unarchive <slug>` / `delete <slug> [--yes] [--force]` | Lists the projects (latest revision, sources, last build, state), shows one (default: `--project`, else the default project), creates one, changes its name, description or slug (a new slug renames `exports/<slug>/`; 409 while one of its runs is active), archives it (read-only, hidden from lists) or makes it writable again, or deletes an archived project for good (admins; asks you to type the slug unless `--yes`; `--force` as in `source rm`). Changes go through the running service when it is up. |
| `onto version` | Prints the version. |

Every command that prints a table also takes `--json` (the web API's body). The commands
under `ontology`, `source freshness`, `samples`, `exports`, `agent`, `settings show|test|set` and
`runs logs` (without `--follow`) read the local store and files, so they work with the
service down; the others call the running service and exit 2 with a hint when it is not
up. With `--json` a failure also prints `{"error": <code>, "detail": <text>, ...}` on stdout
(exit 1 for an API error, 2 for a usage error or a service that is down); `runs logs`,
`playground chat` and `playground sql` stream JSON Lines (one event object per line).
Path arguments (run and concept ids, export paths) are validated and URL-encoded, so an id
taken from data can never reach another endpoint. `settings set|test` and `samples load`
go through the running service when it is up (its shell decides which keys are locked, its
run manager whether a load may run) and run in-process only when it is down. [The guide](docs/GUIDE.md#the-same-from-a-terminal) maps every UI page to its commands.

`build` exits 1 when a run is partial (for example a document failed to read or a chunk
failed to extract), and prints a `--resume` hint. A partial run still saves its snapshot.
Documents skipped only because kordoc is not installed are a warning, not a failure: the
run succeeds and exits 0.

### HTTP API

The service listens on `http://127.0.0.1:7800`. All JSON routes live under `/api`. Every
error has the shape `{"error": <code>, "detail": <message>}`.

**Projects.** Every project-scoped route below (sources, runs, review, ontology,
freshness, exports, samples, playground, agent tokens and usage) is canonical under
`/api/projects/{project}/...` (e.g. `GET /api/projects/contracts/ontology/revisions`) and
kept under `/api/...` as an alias of the default project. An unknown project is 404
`unknown_project`; a write to an archived project is 409 `project_archived` (the
playground's questions still work); an id of another project's run, token, conversation
or review item is 404. `/api/status`, `/api/providers/test` and `/api/settings` are
installation-wide.

| Method and path | Purpose |
|---|---|
| `GET /api/projects[?include_archived=false]` | `{projects: [{id, slug, name, description, created_at, archived_at, archived, default, latest_revision, latest_revision_at, sources, last_build, last_run, active, api_base}], default}`. |
| `POST /api/projects` | `{slug, name?, description?}` creates a project: 201 with its row; 400 `invalid_slug`, 409 `project_exists`. |
| `GET /api/projects/{project}`, `PATCH /api/projects/{project}` | One project; `{name?, description?, slug?}` changes it (a new slug renames `exports/<slug>/` too; 409 `run_active`, `project_exists`, `exports_conflict`). |
| `POST /api/projects/{project}/archive`, `…/unarchive` | Archives a project (read-only, hidden with `include_archived=false`; 409 `default_project` for the default one) or undoes it. |
| `GET /api/projects/{project}/delete-impact` | What deleting the project affects (admins: `project.delete`), for the delete dialog: `{tokens: {active: [{id, name, scopes, last_used_at, expires_at, calls_30d}], inactive}, sources: {files: [{name, database}], database: [{name, locator}], documents}, counts: {revisions, exported_revisions, review_decisions, playground_conversations, eval_items, agent_proposals, members}}` (locators masked). |
| `DELETE /api/projects/{project}[?force=true]` | Deletes an archived project for good (admins: `project.delete`): its sources (documents first; a files source's database is dropped), every row and its files; `{slug, sources, revisions, messages}`. 409 `default_project`, `project_not_archived`, `run_active`, or `remove_failed` (the project stays archived with the sources not yet removed: try again). Audited as `project.delete`. |
| `GET /api/status` | Version, backend and Postgres health, Ollama models, `kordoc_available`, `ocr_ready`, `vision_model`, `formats` (every supported extension by source kind, with its engine) and a provider summary (never the key): `providers.chat` (`name`, `model`, `available`, `logged_in`, `detail`, `remedy`, `last_test`) and `providers.embed`. |
| `POST /api/providers/test` | One test call (`{"answer": "pong"}`) through the active chat provider; 409 while another test runs. The result is kept as `last_test`. |
| `GET /api/settings` | The provider choice `.env` (and the shell) hold now, with each key's origin (`shell`, `.env`, `default`), `locked_keys` (shell-set), the CLI logins, Ollama's models, the stored vectors, `running` (what this process uses), `restart_required` and `service_pid`. Never the API key: `openai.api_key_set`. |
| `POST /api/settings/test` | Tests a candidate (only the changed fields: `chat_provider`, `chat_model`, `embed_provider`, `embed_model`, `openai_base_url`, `api_key`) without applying it: one test call and one embedding (`dimension`, `mismatch_with_store`); 409 `test_in_progress`. |
| `PUT /api/settings` | Writes the candidate to `.env` (backup, mode 0600): `{written, backup, restart_required}`. 400 `invalid_settings` or `shell_override`; 409 `embedding_dimension_changed` unless `confirm_reingest: true`; `clear_api_key: true` removes the key. |
| `POST /api/settings/restart` | 202 `{restart_id, previous_pid}`: a detached helper restarts the service and the backend. 409 `run_active`, `restart_in_progress` or `not_supervised` (the service was not started by `up`). |
| `GET /api/settings/restart/{id}` | That restart's state (`running`, `done`, `failed`), its error and log tail, answered by the new service. |
| `GET /api/samples` | The sample sets in `samples/` (`quickstart`, `hanbit`): `[{set, path, sources: [{name, kind, path, files, bytes, formats}], registered, eval_claims, durations}]`; `eval_claims` is the number of labelled evaluation claims the set ships (0: none); `durations` is the expected first-build time per chat provider, `{provider: {text, measured}}`. |
| `POST /api/samples/try` | `{"set": "quickstart"}` (the web UI's **Try with sample data**): registers the set, imports its evaluation set and starts a build run (202 `{run_id, ...}`) whose model calls are answered from the recorded answers where there are any (a miss is a live call). Needs `sources.write`, `runs.start` and `playground.manage`; 400 `unknown_sample_set`, 409 `provider_not_ready`, `project_not_empty` or `run_active`, all before anything changes. |
| `POST /api/samples/load` | `{"set": "quickstart"}` registers that set's sources like `onto demo` (returns them with `action`: `created`, `kept` or `replaced`); 400 for an unknown set or a body that is not a JSON object, 409 while a run is active, and 409 `sample_conflict` (with `conflicts`: the differing locators) when a source with a sample name holds other data, unless the body has `"replace": true`. |
| `GET /api/sources` | Lists the sources (with `ONTOLOGY_DATA_GRADES=1`, each carries a `grade`). |
| `PUT /api/sources/grades` | `{"grades": {"<name>": "C"}}` (codes `O`, `S`, `C`, `R`): confirms the data grades of the named sources, all or none. Needs `sources.grade` (owner); 404 `data_grades_off` while `ONTOLOGY_DATA_GRADES` is off. |
| `POST /api/sources` | Adds a source: JSON `{name, kind: files\|database\|documents, locator, recursive?}`, or a multipart upload. |
| `DELETE /api/sources/{name}` | Removes a source (`?drop_db=true` also drops its database; `&force=true` removes it locally even when the engine's graph deletion or the alias cleanup fails or does not finish, like `source rm --force`). A documents source's alias additions are removed from the upstream Terms first, as with `source rm`. |
| `POST /api/runs` | Starts a run: `{kind: "build", sources?, resume?}`, `{kind: "export", revision?, format?}` or `{kind: "apply", force?}` (the review decisions into a new revision, no model call; merge and snapshot are skipped when nothing is pending; 404 `no_snapshot` before the first build). |
| `GET /api/runs`, `GET /api/runs/{id}` | Lists runs; shows one run with its steps. |
| `GET /api/runs/{id}/events` | Server-sent events: the live log and step updates of a run. |
| `POST /api/runs/{id}/cancel` | Cancels a run. |
| `GET /api/ontology[?revision=]` | Snapshot header: revision, `run_kind` (what made it: `build` or `apply`), workspace, base IRI, sources and counts (404 `no_snapshot` before the first build). |
| `GET /api/ontology/graph?layer=all\|structured\|documents\|aligned&evidence=&revision=` | The unified graph. Every node has an `origin`. |
| `GET /api/ontology/graph/neighborhood?id=&depth=1..3&rel=&limit=&revision=` | Every node within `depth` links of one node over the `rel` relations (comma list of `document,related,isa,fk,same,evidence`; default all but `evidence`), from the whole ontology even when `/ontology/graph` is truncated; nearest first, at most `limit` (default 1500) nodes. Same shape as the graph, plus `degree` per node; 404 `unknown_node`. |
| `GET /api/ontology/graph/tree?group=source\|term\|isa&revision=` | The mind map hierarchy of the whole ontology: source → kind → concept, Term → linked concepts → evidence documents, or broader → narrower. Each node has `count` (concepts below it). |
| `GET /api/ontology/concepts?q=&kind=&origin=&source=&page=&size=&revision=` | Terms and document concepts in one paged list. |
| `GET /api/ontology/concepts/{term-…\|concept-…}[?revision=]` | One concept: definition, synonyms, columns, alignments, relations, evidence and `decisions` (who accepted or rejected it, when, and the revision that applied it). |
| `GET /api/ontology/revisions[?limit=]` | The snapshots, newest first: revision, time, run kind (`build`, `apply`), counts and sources. |
| `GET /api/ontology/publish` / `POST /api/ontology/publish` / `POST /api/ontology/restore` | Publish approval (`revisions.publish` for the POSTs, owners): the state (`approval`, `published_revision`, `candidate`, `can_publish`, `publish_refusal`, `restorable`, `evaluation`); publish body `{expected_published, expected_candidate}`; restore body `{revision}`. Errors: 403 `own_candidate`, 409 `conflict`, `approval_off`, `no_candidate`, `base_changed`, `not_restorable`, `already_published`. Audited. |
| `GET /api/ontology/quality[?revision=]` | How complete the snapshot is: per check (`connected`, `defined`, `evidenced`, and `grounded` when there is structured data) the concepts that pass out of those it applies to, and the first 50 that do not. Computed from the snapshot; no model call. |
| `GET /api/ontology/diff[?from=&to=]` | What changed between two revisions (default: the latest against the one before): classes added, removed and changed (with the fields), axioms, merges, sources and the change in counts. |
| `GET /api/review?category=&status=pending\|decided\|all&page=&size=` | The review inbox: `counts` per category, `unapplied`, and the items with concept, Term, relation, confidence, rationale, evidence and `decision`. `category=folds` lists the automatic merges (not in the badge); freshness is computed only for `category=stale_sources` or `?sources=1`. |
| `GET /api/review/pending-count` | `{pending, counts, unapplied}` (the sidebar badge). |
| `POST /api/review/{id}/decision`, `DELETE /api/review/{id}/decision` | Records `{decision: accept\|reject\|acknowledge, relation?, term_id?, note?}` on an item, or removes it. A `df:` item (`category=definitions`: a concept whose definition is still to write) takes `{decision: accept, text, drafted?}`. |
| `POST /api/review/df:{concept id}/draft` | A first version of that definition from the chat model, made only from what the ontology holds about the concept: `{text, grounded, provider, model}`. Nothing is saved. |
| `GET /api/sources/freshness[?refresh=1]` | Per source: `state` (`fresh`, `stale`, `never_built`, `unknown`) and the reasons (files added, changed or removed, schema or reader changed), cached 60 s. |
| `GET /api/exports` | The export folders and their files. |
| `GET /api/exports/{rev}/{path}` | One exported file (`?inline=true` for a preview). |
| `POST /api/playground/chat` | Chat with the ontology (SSE, with citations). |
| `GET /api/playground/conversations[/{id}]`, `PATCH …/{id}`, `DELETE …/{id}` | Stored conversations: the caller's own and the ones shared with the project. `PATCH` `{title?, visibility?: private\|project}` renames or shares one (its owner only). |
| `GET /api/playground/checks`, `POST /api/playground/checks` `{conversation_id, message_id}`, `DELETE /api/playground/checks/{id}`, `POST /api/playground/checks/run` | Check questions: a stored answer kept as a check (a whole SPARQL SELECT result, or the concepts a chat answer cited), and a run that asks every check again on the latest revision without a model call and records `pass` / `fail` / `error` with what differs. Adding, deleting and running need the editor role. |
| `POST /api/playground/conversations/turns` | `{conversation_id?, mode: sql\|sparql, question, answer?, payload}` keeps a data question or a query and its result in a conversation of the caller (a new one without an id). |
| `GET` / `POST /api/playground/index` | State of the retrieval index; rebuilds it. |
| `POST /api/playground/sql` | Natural language to SQL through the engine (SSE): `{question, source?}`. |
| `GET /api/playground/suggestions?lang=en\|ko` | Example questions, input hints and SPARQL examples written from the project's own snapshot (no model call). |
| `POST /api/playground/route` | `{text}` answers `{mode: chat\|sql\|sparql, reason, sql_available}`: which way of asking fits the input (rules only). |
| `GET /api/playground/sparql/examples` | Example queries. |
| `POST /api/playground/sparql` | `{query, limit?}` runs a read-only SPARQL query against the snapshot. |
| `GET /api/agent/tokens` | The outside-agent tokens: `{tokens: [{id, name, status: active\|revoked\|expired, revision_pin, expires_at, created_at, created_by, last_used_at, revoked_at}]}` (never a token or its hash). |
| `POST /api/agent/tokens` | `{name, revision_pin?, expires_days?: 30\|90\|null}` creates a token: 201 `{token, record, note}`; the raw `token` is returned only here. 404 `unknown_revision` for a pin no snapshot has. |
| `POST /api/agent/tokens/{id}/rotate`, `DELETE /api/agent/tokens/{id}` | A new token for the same record (`{token, record, note}`; the old one stops at once; 409 `token_revoked`/`token_expired`), or revoke it (the record, with its call history, stays). |
| `GET /api/agent/usage[?days=]` | Agent calls: `{days, total, ok, by_tool: [{tool, calls, ok, avg_ms}], by_day: [{day, calls}], by_token: [{token_id, name, calls, ok, by_surface: {mcp, rest}, last_call_at}]}`. |
| `GET /api/agent/tools` | Full agent tool catalog (`tools[]` with `name`, `description`, `scope`, `rate_weight`, `annotations`, `inputSchema`), `write_tools`, `scopes`, `protocol`, `mcp_path`, `rest_base`, `rate_per_min`, `max_body_bytes`. |
| `POST /mcp`, `/agent/v1/*` | The outside-agent surface (bearer token required, except `GET /agent/v1/openapi.json` which is public): see [Connect outside agents](#connect-outside-agents). |
| `GET /llms.txt`, `GET /.well-known/mcp` | Public, unauthenticated machine-readable product/API summary and MCP discovery manifest (no secrets or tenant data). |
| `POST /v1/chat/completions`, `GET /v1/models` | The model router used by the engine; not meant for clients. |
| `POST /ingest`, `POST /ingest/delete?database_name=` | Internal: callbacks from the engine when a connection is registered or deleted. They queue an ingest or a graph deletion; not meant for clients. |
| `GET /health/live`, `GET /health` | Liveness and readiness. |

### Connect outside agents

Other agents -- Claude Code, Claude Desktop, Cursor or your own scripts -- can read the
built ontology through an MCP endpoint and a small REST API, and, with a token that has
the `propose` scope, propose changes to it. Both need a bearer token, also from
`localhost`:

```bash
uv run onto agent tokens create claude-code          # prints aok_... once
claude mcp add --transport http ontology http://127.0.0.1:7800/mcp \
  --header "Authorization: Bearer <token>"
```

For clients configured with JSON (`mcpServers`), the same server is:

```json
{
  "mcpServers": {
    "ontology": {
      "type": "http",
      "url": "http://127.0.0.1:7800/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

Replace `http://127.0.0.1:7800` with the origin the agent reaches the service on (for
example your Tailscale hostname). The tools, the same over MCP and REST, are
`list_revisions`, `get_ontology_summary`, `search_concepts`, `get_concept` (by id, name or
synonym), `verify_claim` (check one statement against the evidence; see below), `sparql_query` (the Workbench's read-only SPARQL checks, timeout and row cap)
`list_exports`, and the write tools `propose_claim` and `report_conflict` (they only
propose: see *Agent proposals* below). Every result carries the `revision` it was answered from and a `basis`:
`{revision, revision_created_at, stale_sources, stale}`, where `stale_sources` names the
sources whose files or tables changed since that revision was built (the Sources page's
freshness, reused for 60 s per revision; on a revision older than the latest, also the
sources rebuilt after it; if it cannot be had, `stale` and `stale_sources` are `null` and
`basis_error` says why, and the call still succeeds; an unknown basis is never cached and a
`supported` verdict is not a statement that the sources are current). A Term whose name
another project or source already uses is stored with its table (`Contract
(ontology_src_....public.contracts)`): `name` stays that stored name (it is what SPARQL
labels and the exports hold, and `get_concept` takes it back), `display_name` is added with
the plain name, and `get_concept` also finds a concept by its plain name when only one has
it. `search_concepts`
items and `get_concept` also carry a trust `status` and their evidence entries (document
title and `sha256`, page, quote, `verified`): `confirmed` (a person's accept or
acknowledge decision was applied to this revision or earlier), `table` (a Term from a
table or column), `model_verified` (extracted from documents, every quote found verbatim
in its document) or `model_unverified`. `GET /api/ontology/concepts[/{id}]` returns the
same `status`, and its evidence entries the document `sha256`.
`get_concept`'s `decisions` show the current review state, also when an older revision is
asked; `pending_proposals` and `open_conflicts` are counts of what agents proposed about the
concept (counts only: a proposal is never evidence). Every MCP tool carries `2025-06-18`
`annotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`), and
`tools/list` is scope-filtered (`read` tokens only see read tools; `propose_claim` and
`report_conflict` appear only for `propose` tokens). An MCP request may batch at most 20 messages, and every tool call in a batch counts
towards the token's rate limit.

**Claim check.** `verify_claim` (`{statement, concept_ids?, revision?}`, a statement of 1 to
500 characters) answers "does the ontology's own evidence back this up?" without writing
anything. It retrieves, deterministically at one revision, the concepts whose name or
synonym the statement mentions (plus `concept_ids`, at most 8 concepts; a name of several
words also matches when every word is in the statement), their relations (20) and their
evidence quotes (24, each with an id `E1`..`En`; the quotes closest to the statement first,
the same sentence from two copies of a document once), then makes **one** call to the
configured chat provider (through the LLM response cache; no call when nothing was
retrieved). The model is told the retrieved text is untrusted data and must answer
`{verdict, citations, explanation}`. The result has `verdict` `supported`, `contradicted`,
`not_found` or `stale` (every cited source changed since the build), `explanation`,
`citations` (id, concept, the stored `quote`, `document`, `sha256`, `page`, `verified`,
`status`), the matched `concepts`, `basis`, `model_called` and, when the check fails
closed, a `reason`: `no_match`, `no_evidence` (no model call), `model_error` (provider
error or an answer off the schema after one retry), `unverifiable_citation` (an id that was
not retrieved, or only unverified quotes) or `no_citation`; all of them are `not_found`.
`not_found` means the evidence does not settle the statement, not that it is false. Concepts
that come only from tables have no quotes to cite. A call counts as 5 requests in the
token's rate limit. The service route is `POST /api/projects/<slug>/verify` (`/api/verify`
for the default project; `{statement, concept_ids?}`, needs `project.read`, 10 checks a
minute per user across projects, `ONTOLOGY_VERIFY_RATE_PER_MIN`). In the web UI,
**Workbench → Verify** (`/ui/playground?mode=verify`) and **Authority → Claim verification**
(`/ui/authority?tab=verify`) check a single claim with 1-click **Add to evaluation**, while
**Evaluation** runs the same check over a whole set (see [Evaluation](#evaluation)); from a
terminal, `onto verify "<claim>" [--json]` runs it locally or remotely. `scripts/eval_verify.py` scores the check on
40 labelled claims about the hanbit sample (`ontology/samples_data/verify_eval_hanbit.json`): it
fails below 0.9 precision of `supported` or on any fabricated citation.

| Method and path | Tool |
|---|---|
| `POST /mcp` | MCP over Streamable HTTP (JSON-RPC 2.0, protocol `2025-06-18`, JSON answers, no SSE stream or session): `initialize`, `ping`, `tools/list`, `tools/call`. |
| `GET /agent/v1/revisions[?limit=]` | `list_revisions` |
| `GET /agent/v1/ontology[?revision=]` | `get_ontology_summary` |
| `GET /agent/v1/concepts?q=&limit=&kind=&revision=` | `search_concepts` (`limit` at most 50) |
| `GET /agent/v1/concepts/{id}[?revision=]` | `get_concept` |
| `POST /agent/v1/verify` | `verify_claim`: `{statement, concept_ids?, revision?}` |
| `POST /agent/v1/proposals/claim`, `POST /agent/v1/proposals/conflict` | `propose_claim`: `{kind: synonym\|definition, concept, value, evidence, note?}`; `report_conflict`: `{concept, statement, evidence, note?}` (propose scope) |
| `POST /agent/v1/sparql` | `sparql_query`: `{query, limit?, revision?}` |
| `GET /agent/v1/exports`, `GET /agent/v1/exports/{rev}.zip` | `list_exports`; one revision folder as a zip |
| `GET /agent/v1/openapi.json` | Public (unauthenticated, rate-limit-exempt) OpenAPI 3.1 schema with full response schemas (`TrustEnvelope`, `Basis`, `VerifyResult`, etc.) |
| `GET /llms.txt` | Public plain-text summary of agent endpoints, scopes, trust envelope and tools |
| `GET /.well-known/mcp` | Public JSON MCP discovery manifest (protocol versions, Streamable HTTP transport, auth scopes, REST & `llms.txt` links) |

**Agent proposals: agents may propose, people decide.** A token with the `propose`
scope may call `propose_claim` (a *synonym* of at most 80 characters for a Term, or a
*definition* of 12 to 600 characters for a document concept) and `report_conflict` (a
statement of at most 500 characters that stored evidence contradicts a concept). A `read` token
is refused (403 `scope_required`). Every proposal needs 1 to 5 evidence
items `{sha256, quote}`: the `sha256` must be a stored document of the project (the
fingerprint evidence entries carry) and the quote (12 to 400 characters, whitespace
normalised: shorter is 400 `quote_too_short`) must appear verbatim in one stored chunk of it,
else 400 `unverifiable_evidence` and nothing is stored. A synonym must itself appear in one of
the cited quotes (400 `value_not_in_evidence`), and a suggestion a person already rejected is
409 `already_rejected`. Text with control or invisible characters is
refused (`invalid_value`). The result is `{proposal, duplicate}`: an identical pending
proposal is returned (`duplicate: true`) instead of a second one, and a token holds at most
50 pending proposals (429 `proposal_quota`). A proposal is stored in the `agent_proposals`
table and nothing else happens: it appears under **Review → Agent proposals** with its
quotes, the token's name and the revision the agent was served. **Accept** a synonym and it
becomes the same alias decision a person's accept of a rejected alias is (the next apply puts
it among the Term's synonyms); **Accept** a definition and it becomes the definition decision
of the Definitions tab (the next apply puts it in front of the concept's definitions);
**Accept** a conflict only records it, and the concept then shows an open conflict
(`open_conflicts`). **Reject** records the refusal (with an optional note); **Undo** reopens
it and removes the decision it made. A proposal is never evidence: `verify_claim` and
`get_concept` never read one (only `pending_proposals` and `open_conflicts` counts), and
nothing in a proposal or in a quote is ever treated as an instruction. Deciding needs the
reviewer role. Each new proposal is audited (`proposal.create`, `via: agent`, `token_id`).

A missing, wrong, revoked or expired token is answered 401 `{"error": "unauthorized"}`. A
token created with `--revision R` answers every call from that revision and refuses another
one (403 `revision_pinned`). Each token may make 120 requests a minute
(`ONTOLOGY_AGENT_RATE_PER_MIN`; then 429 with `Retry-After`), and request bodies are
capped at 1 MB (413). Every tool call is recorded (`agent usage`); tokens are never logged
and only their SHA-256 is stored. The Host and cross-origin checks of the service still
apply. The web UI's **Agents** page (`/ui/connect`) does the same without a terminal:
it shows these endpoints, manages tokens in a table with token IDs (linking straight to each
token's audit trail), creator attribution and `MCP · REST` surface call counts, fills
integration snippets (including **Remote CLI (`onto`)**) with a new token the one time it is
shown, lists the full **MCP Tool Catalog**, provides an interactive **Tool Sandbox** (preview
via your session without a token, or run live MCP `tools/call` with a pasted token), charts
usage (`by_surface` and errors), and has a **Download latest revision** button that downloads
the latest export as a zip (it exports first when the latest revision has no export yet).

**Token scopes.** Every token reads (`read`). `propose` also lets the agent propose
synonyms, definitions and conflicts (above). A token can never do more than its creator's
current role. Scopes an earlier version stored (`execute`, `action:<name>`) are normalised
when a token is read: `execute` serves as `propose`, the others are dropped, so such
tokens keep working as read or propose tokens.

### Export formats

`onto export` writes everything below into `exports/r<rev:04d>/`, together with
`export.json`, a marker that records the workspace, the revision, which export run
wrote each format, and a `files` list of every file the exporter wrote.

| File | Format | What it contains |
|---|---|---|
| `ontology.ttl` | [RDF 1.1 Turtle](https://www.w3.org/TR/turtle/) | OWL classes for Terms and document concepts, object and datatype properties, individuals (rules, processes), `rdfs:subClassOf` and `skos:related` axioms, `skos:altLabel` synonyms, and evidence nodes with quotes, all under the `onto:` namespace (`ONTOLOGY_BASE_IRI`). It is checked by a parse round-trip. |
| `ontology.jsonld` | [JSON-LD 1.1](https://www.w3.org/TR/json-ld11/) | The same graph as JSON-LD. |
| `ontology.graphml` | [GraphML](http://graphml.graphdrawing.org/specification.html) | Nodes and edges with string attributes, for Gephi, yEd or networkx. Edge ids are `e0`, `e1`, ... and unique across the file. |
| `ossie/semantic_model.yaml`, `ossie/ontology.yaml`, `ossie/mapping.yaml` | [Apache Ossie](https://github.com/apache/ossie) spec 0.2.0.dev0 | The structured sources' datasets merged into one semantic model; the unified ontology (Terms and document concepts as `EntityType`s, column and document relationships with verbalizations, `extends` for subclass axioms); object mappings for Terms whose dataset declares a key. `validation.json` holds the JSON Schema results, structural checks and the round-trip through the engine's Ossie converter. |
| `okf/` | [OKF v0.2](https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md) | A Markdown bundle with YAML frontmatter: `index.md`, `log.md`, `concepts/*.md` (type `Business Concept`), `tables/<source>.<table>.md` (type `Table`) and `documents/*.md` (type `Document`), with relationships as bundle links and evidence as footnotes. `validation.json` holds the conformance report. |
| `report.md` | Markdown | A human-readable summary: counts, sources, merged concepts and every file with its sha256. |
| `upstream/<source>.model.yaml`, `upstream/<source>.ossie.zip` | Engine native | The engine's own exports per structured source, fetched at export time. |
| `export.json` | JSON | The marker: workspace, revision, the export run that wrote each format, `files`, the list of every file the exporter wrote, and `file_sha256`, each file's hash. |

Options:

- `--format rdf|ossie|okf` rewrites only that format (`rdf` covers ttl, jsonld, graphml and
  `upstream/`) and keeps the other formats' files from the previous export of the same
  revision.
- `--out DIR` writes `DIR/r<rev>/`.

Re-exporting a revision replaces its folder only when every file in it, at any depth
(inside `okf/`, `ossie/` and `upstream/` too), is on the `files` list of its
`export.json` with the content it recorded (`file_sha256`). This holds under `exports/` as well as under `--out`. A folder with any other
file, without `export.json`, or whose `export.json` has no `files` list (an export from
before this list existed) is refused, and nothing in it is removed. During the swap the
previous folder is renamed to `r<NNNN>.prev-<timestamp>-<run>` and deleted once the new
one is in place; the export run is `succeeded` only after that (a backup that cannot be
deleted is left with a warning). An export interrupted between the two renames is restored
from its `.prev-*` backup when the service starts, or by the next export.

### Workbench (Playground)

The web UI's **Workbench** page (`/ui/playground`) unites four modes under one tab bar
(`?mode=ask|sql|sparql|verify`): **Ask** (grounded chat with conversation history, sharing and
side concept inspector), **SQL** (NL-to-SQL with generated SQL and result table), **SPARQL**
(read-only graph queries with pre-built examples) and **Verify** (single-claim verification
with verbatim quotes and 1-click add to Evaluation). All four plus the chat index are also
available from the CLI and HTTP API.

- **Ask** answers questions about the latest snapshot. It retrieves the most relevant
  elements (Terms, concepts, rules, relations, evidence) and cites them; each citation
  opens the concept beside the answer, and citations pointing to `model_unverified` concepts
  show an amber notice. Its system prompt answers in Korean, like the sample data.
  Conversations are stored per project.
- **SQL** turns a question into SQL through the engine's NL-to-SQL agent, runs it against
  a structured source and shows the generated SQL and result table.
- **SPARQL** runs read-only queries with rdflib over the snapshot's Turtle in up to two
  worker processes (spawn context). The limits are 10 s per query, 500 rows and 2
  concurrent queries. Past the deadline the worker is killed and the query answers 408, so
  a query that never reads the graph also stops. A worker above 1024 MB resident memory
  exits, and the query answers 413 `sparql_memory_limit`. `SERVICE`, `FROM` and
  `LOAD` are refused. Example:

  ```bash
  curl -s http://127.0.0.1:7800/api/playground/sparql -H 'content-type: application/json' \
    -d '{"query": "SELECT ?class ?label WHERE { ?class a owl:Class ; rdfs:label ?label } LIMIT 5"}'
  ```

### Evaluation

![Evaluation page](docs/screenshots/eval.png)

The **Evaluation** page runs a project's evaluation set, a list of labelled claims, through
the claim check in one batch against the latest revision. A claim is a sentence a person has
checked, with the answer the ontology should give: `supported`, `contradicted` or
`not_found`. A run is a person's action in the service's background (one at a time per
project, items one after the other, progress as `done/total`; each claim makes at most one
model call and the LLM response cache applies). It scores the same way as
`scripts/eval_verify.py` (`ontology/ontology/evaluation.py`) and compares each claim with the
project's previous succeeded run. A run left `running` when the service restarts is marked
failed (`interrupted`) the next time the runs are read or started.

Tables (schema v18): `eval_items` (unique per project and claim), `eval_runs` (revision,
status, `done`/`total`, `metrics_json`) and `eval_results` (the claim text is copied, so
deleting an item keeps old runs readable). All routes need `playground.ask` to read and
`playground.manage` (editor) to change or run; an archived project refuses the changes.

| Method and path (under `/api/projects/{project}`; `/api/...` for the default project) | Purpose |
|---|---|
| `GET /eval/items` | `{items: [{id, claim, expected, note, created_by, created_at}], count}`. |
| `POST /eval/items` | `{claim, expected, note?}` (claim 1-500 characters): 201 with the item; 400 `invalid_item`, 409 `duplicate_claim`, 409 `set_full` (a project keeps at most 500 claims). |
| `POST /eval/items/import` | `{items: [{claim, expected, note?}]}` (at most 500; 400 `too_many_items`): `{added, skipped, invalid: [{index, detail, code?}], count}`; duplicates are skipped, claims past the 500-claim cap of a project come back in `invalid` with `code: "set_full"`. |
| `DELETE /eval/items/{id}` | `{deleted}`; 404 `unknown_item`. |
| `POST /eval/sample` | `{set?}`: loads the labelled claims of a sample set (`hanbit`: 40, `quickstart`: 20, from `ontology/samples_data/verify_eval_<set>.json`); without `set`, those of every registered sample set, else hanbit's. Same answer as the import. |
| `POST /eval/runs` | 202 `{run}`; 400 `not_built` (no revision) or `no_items`, 409 `run_in_progress` (`run_id`). |
| `GET /eval/runs` | `{runs}`, newest first: `id`, `revision`, `status` (`running`, `succeeded`, `failed`, `cancelled`), `done`, `total`, `error`, `metrics`. |
| `GET /eval/runs/{id}` | `{run, results, previous_run_id, previous_metrics, changed}`; each result has `claim`, `expected`, `verdict`, `reason`, `citations`, `fabricated`, `ms`, `correct`, `previous_verdict`, `changed`. |
| `POST /eval/runs/{id}/cancel` | The run stops after the claim in progress; 409 `not_running`. |

The metrics are `total`, `correct`, `accuracy`, the precision and recall of `supported`
(`supported_precision` is how many `supported` verdicts were right, `supported_recall` how
many expected-`supported` claims were found), `fabricated_citations` (a quote or document
hash that is not in the revision: always 0), `errors`, `model_calls` and the counts per
expected answer and per verdict. A run stops as failed after five claims in a row whose
check could not run (for example a provider that is down). The CLI is
`onto eval items|add|import|remove|sample|run|runs|show`.

### Configuration

Copy `.env.example` to `.env`. Every value has a default. Precedence is: shell environment,
then `.env`, then the built-in default. The names before 0.3.0 (`AUTOONTOLOGY_*`) are still
read when the `ONTOLOGY_*` name is unset, with a deprecation warning: rename them.

| Variable | Default | Meaning |
|---|---|---|
| `ONTOLOGY_HOME` | `<repo>/data` | Data directory: SQLite store, logs, PID files, kordoc, uploads. |
| `ONTOLOGY_EXPORTS_DIR` | `<repo>/exports` | Export root (one `r<rev>/` folder per revision). |
| `ONTOLOGY_ENV_FILE` | `<repo>/.env` | Which `.env` to load (set it in the shell). |
| `ONTOLOGY_WORKSPACE` | `default` | Name of the one ontology this home builds. |
| `ONTOLOGY_BASE_IRI` | `http://example.com/ontology#` | Namespace of every minted IRI (prefix `onto:`). |
| `ONTOLOGY_PORT` | `7800` | Service port (UI, `/api`, `/v1`). |
| `BACKEND_PORT` | `3101` | Engine backend port. |
| `INGESTION_SERVICE_URL` | derived | Always derived from `ONTOLOGY_PORT`; a value you set is overridden. |
| `APP_URL` | unset | Read only by the engine's own web frontend, which Ontology does not run. |
| `ONTOLOGY_UPLOAD_MAX_MB` | `200` | Web UI upload limit per request. |
| `ONTOLOGY_ENV_BACKUP_SECRETS` | off | `1` keeps secret values (keys, passwords, tokens) in the `.env.bak-*` backups that `init`, `provider use` and the Settings page write; by default they read `***`. |
| `ONTOLOGY_GRAPH_MAX_NODES` | `1500` | Most nodes the graph view receives (the best-connected nodes are kept). |
| `ONTOLOGY_VERIFIED_BOOST` | `0.05` | Extra weight of what a person confirmed: Workbench retrieval ranks a confirmed element as `cosine × (1 + boost)` and the claim check prefers person-confirmed quotes. `0` turns it off; at most `0.5`. |
| `ONTOLOGY_DEBUG` | `0` | `1` prints full tracebacks for unexpected CLI errors. |
| `ONTOLOGY_LOCK_TIMEOUT_S` | `300` | Maximum wait for the Postgres advisory lock around vector-table setup. |
| `ONTOLOGY_STORE_LOCK_TIMEOUT_S` | `120` | Maximum total wait for a SQLite store lock. |
| `ONTOLOGY_STORE` | `sqlite` | `sqlite` keeps the store in `<home>/ontology.db`; `postgres` keeps it in the `onto_store` schema of the catalog database (move an existing store with `onto store migrate --to postgres`). |
| `ONTOLOGY_STORE_POOL` | `10` | Most Postgres connections one process keeps for the store (only with `ONTOLOGY_STORE=postgres`). |
| `ONTOLOGY_SHARED_DIR` | the home | Directory every node mounts for uploads, exports and reports (only with `ONTOLOGY_STORE=postgres`); see [Running on several nodes](#running-on-several-nodes). |
| `ONTOLOGY_RUN_MODE` | `inline` | `inline` runs a build, export or apply in a thread of the service; `queue` queues it for `onto worker` (needs `ONTOLOGY_STORE=postgres`). |
| `ONTOLOGY_RUN_LOG_KEEP` | `50` | Runs per project that keep their logs in the store (only with `ONTOLOGY_STORE=postgres`). |
| `POSTGRES_HOST` / `POSTGRES_PORT` | `localhost` / `5432` | Postgres server. `init` sets the port (55432 or the next free one) when it starts the bundled Postgres beside another server. |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` | `ontology` / `ontology` | Postgres credentials; this user needs permission to create databases. |
| `POSTGRES_DATABASE` | `ontology` | Catalog database. Source databases are `ontology_src_<source>`; Ontology refuses any other name. The catalog name may not start with `ontology_src_` (reserved for source databases); such a value is refused when settings load. |
| `ONTOLOGY_COMPOSE_SERVICES` | unset | The `docker-compose.yml` services `init` started (`db`, `ollama`; comma list). `up` starts them again, `down --containers` stops them. Empty: you run Postgres and Ollama yourself. |
| `ONTOLOGY_CHAT_PROVIDER` | `ollama` | `ollama`, `openai` (any OpenAI-compatible endpoint), `claude` or `codex` (your logged-in CLI, see above). |
| `ONTOLOGY_EMBED_PROVIDER` | `ollama` | `ollama` or `openai`. |
| `ONTOLOGY_OLLAMA_ENDPOINT` | `http://localhost:11434/v1` | Ollama's OpenAI-compatible endpoint. The bundled Ollama container is published on this port; `init` moves it to 11435 or the next free port when something that is not Ollama holds 11434. |
| `ONTOLOGY_OLLAMA_CHAT_MODEL` | `openai/qwen3:8b` | Chat model: an alias of `qwen3:8b` with `num_ctx` 16384 and thinking off, built by `setup`. The `openai/` prefix is part of the alias name. |
| `ONTOLOGY_OLLAMA_EMBED_MODEL` | `bge-m3` | Embedding model (1024 dimensions). |
| `ONTOLOGY_OLLAMA_NO_THINK` | `1` | The router adds `reasoning_effort: none`, so Ollama enforces JSON schemas. |
| `ONTOLOGY_OPENAI_BASE_URL` | unset | Base URL including `/v1`. |
| `ONTOLOGY_OPENAI_API_KEY` | unset | API key (masked everywhere). |
| `ONTOLOGY_OPENAI_CHAT_MODEL` | unset | Chat model id as the endpoint knows it. |
| `ONTOLOGY_OPENAI_EMBED_MODEL` | unset | Embedding model id (with `ONTOLOGY_EMBED_PROVIDER=openai`). |
| `ONTOLOGY_OPENAI_TIMEOUT_S` | `180` | Whole-request timeout of the router's openai passthrough. |
| `ONTOLOGY_CLAUDE_BIN` / `ONTOLOGY_CODEX_BIN` | `claude` / `codex` on PATH | The CLI the claude / codex provider runs. |
| `ONTOLOGY_CLAUDE_MODEL` | `claude-sonnet-5-5` | Also `claude-opus-5-5`, `claude-fable-5-1`, `claude-haiku-5-5`, `sonnet`, `opus`, `fable`, `haiku`. |
| `ONTOLOGY_CODEX_MODEL` | `gpt-6-astra` | Also `gpt-5.5`. |
| `ONTOLOGY_CODEX_REASONING_EFFORT` | unset | Passed to codex as `model_reasoning_effort` when set. |
| `ONTOLOGY_PROVIDER_TIMEOUT_S` | `120` | One claude/codex request's deadline (waiting for a slot, the call and one schema re-ask). |
| `ONTOLOGY_PROVIDER_MAX_INFLIGHT` | `2` | Concurrent claude/codex calls in the service. |
| `ONTOLOGY_LLM_CACHE` | `on` | The service's chat router keeps every good answer in `<home>/cache/llm.db` and replays it when exactly the same request comes again (key: provider, endpoint, model, messages, schema, tools, `max_tokens`, sampling settings, Ontology version), so a rebuild only asks the model for what changed. Errors, answers cut at `max_tokens`, answers that fail their JSON schema and streamed Ollama/OpenAI answers are never stored. A request with the header `X-Ontology-LLM-Cache: off` bypasses it, as does `onto build --no-cache`. The file holds model output derived from your data: protect it like the data directory. `off` turns it off. |
| `ONTOLOGY_LLM_CACHE_MAX_MB` | `256` | Size cap of the LLM response cache; the least recently used answers go first. |
| `ONTOLOGY_LLM_RECORD` | unset | A file path: the router appends every good answer to it (normalised, one JSON line each). Only for `scripts/record_sample_replay.py`, which writes the shipped `ontology/samples_data/llm_replay/<set>.jsonl.gz` from it; leave it unset otherwise (the file holds model output derived from your data). |
| `ONTOLOGY_LLM_REPLAY_DEBUG` | unset | A directory: the router appends the normalised text of every request to `<dir>/calls.jsonl`, to diff two builds when the recorded answers miss. It holds prompts and data; a debugging aid, off by default. |
| `ONTOLOGY_SCHEMA_VALIDATION_TIMEOUT_S` | `2` | Budget for validating one answer against its JSON schema (in a separate process). |
| `LLM_INVOKE_TIMEOUT_S` / `LLM_MAX_INFLIGHT` / `SEMANTIC_LLM_MAX_INFLIGHT` | `180` / `2` / `1` | Engine LLM limits, applied with the ollama chat provider unless you set them (claude/codex: `2 x ONTOLOGY_PROVIDER_TIMEOUT_S + 30` / `2` / `2`). |
| `KORDOC_CLI` | unset | Use another kordoc install (path to `dist/cli.js`). |
| `KORDOC_NODE` | `node` on PATH | Node binary for kordoc. |
| `ONTOLOGY_KORDOC_TIMEOUT` | `300` | Seconds per document (kordoc always runs offline). |
| `ONTOLOGY_DOC_TABLE_MAX_ROWS` | `200` | Rows a CSV/TSV document keeps. |
| `ONTOLOGY_DATA_GRADES` | `0` | `1` grades every source at build time and shows the grade on the Sources page, in `onto source list` and in the API (see [Data grades](#data-grades)). Off: nothing changes anywhere. |
| `ONTOLOGY_EXTERNAL_MAX_GRADE` | unset (off) | Highest data grade the external chat model may receive: `O`, `S`, `C` or `R`. Higher grades go to the internal model, or are refused (403 `model_not_allowed`) when none is set. An invalid value counts as `O`. See [Model routing by data grade](#model-routing-by-data-grade). |
| `ONTOLOGY_INTERNAL_CHAT_MODEL` | empty | Name of the internal chat model for data above the limit. |
| `ONTOLOGY_INTERNAL_BASE_URL` | empty (Ollama address + `/v1`) | OpenAI-compatible base URL of the internal model (vLLM, LM Studio, Ollama), including `/v1`. |
| `ONTOLOGY_INTERNAL_API_KEY` | empty | Its API key, if it needs one. Type it into `.env` yourself. |
| `ONTOLOGY_DOC_MAX_BYTES` | `52428800` (50 MB) | Largest CSV/TSV, text, Markdown, HTML or `.doc` document the native readers accept; larger files fail with `FILE_TOO_LARGE`. |
| `ONTOLOGY_SQL_TRANSLATE` | `1` | Workbench SQL: an English answer to a Korean question is translated into Korean by the chat provider (one call, 30 s limit; the original is kept; answers over 1500 characters or a translation cut at its token budget stay in English). `0` turns it off. |
| `ONTOLOGY_SQL_MAX_TOOL_CALLS` | `12` | Tool calls the engine's ReAct SQL agent may make per question (each one a chat call that resends the whole transcript); exported as the engine's `TEXT_TO_SQL_REACT_MAX_TOOL_CALLS` (engine default 24) unless you set that yourself. |
| `ONTOLOGY_SQL_CONCURRENCY` | `2` | Workbench SQL questions running at once in the service; one more answers 429 `sql_busy`. |
| `ONTOLOGY_SAMPLES_DIR` | `<repo>/samples` | Folder holding the sample sets that `demo` and `/api/samples` use. |
| `ONTOLOGY_LANG` | `ko` for a Korean locale, else `en` | Language of the CLI messages (`en` or `ko`). The web UI has its own switch. |
| `ONTOLOGY_SERVER` | unset | Remote Ontology server URL for the `onto` CLI (overridden by `--server`; falls back to `~/.config/ontology/cli.json`). |
| `ONTOLOGY_TOKEN` | unset | Bearer token (`aok_...` or user bearer token) used by the remote `onto` CLI instead of storing it in `cli.json`. |
| `ONTOLOGY_CLI_CONFIG` | `~/.config/ontology/cli.json` | Override path for the remote `onto` CLI credentials file (mode `0600`). |
| `ONTOLOGY_VISION_MODEL` | unset | Ollama vision model (for example `gemma4:e4b`) that describes image documents before their OCR text; `setup` pulls it. Unset: OCR text only. |
| `ONTOLOGY_CHUNK_TOKENS` / `_CHUNK_OVERLAP_TOKENS` / `_CHUNK_PACK_TOKENS` | `1200` / `100` / `400` | Chunk size, overlap when a section is split, and how far small neighbouring sections are packed together (tiktoken `cl100k_base` tokens). |
| `ONTOLOGY_LLM_WORKERS` | `1` with ollama, else `3` | Parallel chunk extraction calls, and parallel alignment judge calls (verdicts are still applied in concept order). |
| `ONTOLOGY_EXTRACT_MODE` | `auto` | `auto`, `structured` or `json` extraction output. |
| `ONTOLOGY_MERGE_THRESHOLD` | `0.80` | Embedding cosine above which two concepts go to the merge judge. |
| `ONTOLOGY_MERGE_MAX_JUDGE` | `100` | Most merge-judge calls per consolidation. |
| `ONTOLOGY_ALIGN_MIN_SIM` | `0.55` | Candidate Term cosine floor. |
| `ONTOLOGY_ALIGN_MIN_CONF` | `0.7` | Judge confidence needed to apply a verdict (`same` also needs 0.90, see above). |
| `ONTOLOGY_ALIGN_ALLOW_METRIC_SAME` | `0` | `1` lets a metric concept be judged `same` as a Term. |
| `ONTOLOGY_INTEGRATION` | `0` | `1` runs the integration tests (real Postgres and Ollama; set it in the shell). |

The engine's own model variables (`DEFAULT_MODELS_*`, `REASONING_*`, `NON_REASONING_*`,
`EMBED_*`, `RERANK_*`) are derived from the provider settings. Values you set for them
are overridden.

## Limitations

- **Postgres is required.** The engine keeps its catalog and vectors in Postgres with
  pgvector; there is no SQLite-only mode.
- **Small local models merge conservatively.** With `qwen3:8b`, extraction is slow (one to
  two minutes per chunk), and the identity policy deliberately prefers `related` over a wrong
  `same`. Expect review proposals rather than many folded concepts.
- **OCR is tested on generated images only.** kordoc's built-in OCR (PP-OCRv5 korean) is
  covered by integration tests on a rendered HWP page and on the six hanbit images
  (tilted, noisy contract and invoice scans, an org chart, a flow chart, a bar/line chart
  and a whiteboard-style table), and was checked by hand on an image-only PDF. Real camera
  photos and handwriting have not been tested. Small misreadings happen (`ID` read as `D`),
  and charts yield their labels and numbers, not their meaning.
- **Legacy `.doc` support is text-only.** Images, text boxes, headers, footers and
  footnotes are not read, and an empty table cell can split a table row in two.
- **Ossie and OKF are pre-1.0 specifications** (Ossie 0.2.0.dev0, OKF v0.2) and may change;
  the vendored schemas are pinned in `third_party/ossie/`.
- **Mappings need keys.** Ossie object and link mappings are written only for datasets
  whose upstream semantic model declares a key. In the samples only `customers` does.
- **Snapshots are never pruned.** Each successful build adds a revision with the full model
  JSON.
- **`build --resume` cannot always see a database's schema.** It reads a Postgres source's
  live schema, but a MySQL or Snowflake source, or a database it cannot reach, is never
  reused: its steps run again on every resume.
- **Export folders from before the `files` list or `file_sha256` refuse re-export.** An
  `exports/rNNNN/` (or `--out`) folder written before `export.json` listed its files and
  their hashes cannot be replaced. Move or delete it once, then export again.
- **A stray file inside an export folder blocks re-export** (by design). Anything you put
  in `exports/rNNNN/` that the exporter did not write makes the next export of that
  revision refuse, instead of deleting your file. Keep notes outside the revision folder.
- **SPARQL needs a Unix host.** The worker memory cap uses Python's `resource` module; where it is missing (Windows), queries answer 501 `sparql_unsupported`.
- **SPARQL costs memory and a cold start.** The service and the worker each parse the
  graph, so memory is about twice the parsed graph. The first query after a timeout pays one
  process start plus one Turtle parse.
- **Finished runs list only the steps that ran.** Steps that were never reached do not
  appear as pending.
- **Upgrading a pre-release home:** store migration v2 drops older playground
  conversations, and the first `build --resume` after upgrading rebuilds every source once.
  Alias records written before store schema v3 carry no source, so `source rm` does not
  remove the synonyms they added; remove those by hand in the engine if needed.
- **Updating to engine 1.3 (`c96048c`):** after `git submodule update --init` and `uv sync`,
  run `uv run onto setup` once: it applies the engine's three new catalog
  migrations (term families, column distinct ratio and values; `doctor` shows `alembic`
  WARN until then). Compile only visits tables without a Term, so Terms an older engine
  wrote (for example an empty name for a table named only in Hangul) stay until that
  source is rebuilt from scratch (`source rm <name> --drop-db`, `source add`, `build`).
- Names stay in the source language: Korean concept names are kept in Ossie identifiers
  and OKF file names.

## Security notes

- The service and the engine backend bind to `127.0.0.1`. Requests with a non-local
  `Host` or a cross-site `Origin` are rejected. **Without `ONTOLOGY_AUTH=accounts`
  there is no authentication** (see [Accounts](#accounts)): do not expose either port, and
  do not put them behind a public proxy.
- Document text is treated as untrusted. It is quoted inside delimited prompt blocks,
  model output is validated against schemas (fail-closed), and the OKF bundle escapes
  Markdown and HTML in extracted text. If you render the `.md` files as HTML elsewhere,
  sanitize them.
- The SPARQL console is read-only and refuses `SERVICE`, `FROM` and `LOAD`.
- The outside-agent endpoints (`/mcp`, `/agent/v1`) are the only authenticated routes
  with accounts off (with accounts on, every other route needs a sign-in):
  they always need a bearer token, are read-only, and are rate-limited per token. Treat a
  token like a password; rotate or revoke it with `onto agent tokens rotate` / `revoke`.
- API keys are masked in logs, status responses and error bodies relayed from upstream.
- Database names are restricted to `ontology` and `ontology_src_*`, so
  Ontology never touches other databases on a shared Postgres server.
- `docker-compose.yml` publishes Postgres and Ollama on `127.0.0.1` only, and the default
  Postgres credentials (`ontology` / `ontology`) are for local use. To change them, set
  `POSTGRES_USER` and `POSTGRES_PASSWORD` in `.env` before the first `uv run onto init` (or
  `docker compose up -d`). When `init` moves the bundled Postgres beside another server it
  writes the defaults. The password is fixed when the data volume is first created: on an
  existing volume, run `ALTER USER ... PASSWORD ...` in `psql`. The bundled Ollama has no
  authentication, like a native one: any program on this computer can use it.
- The containers keep their data in two Docker volumes, `ontology_ontology-pgdata` (the
  catalog and every `ontology_src_*` database, so a copy of your loaded tables) and
  `ontology_ontology-ollama` (the pulled models). They live in Docker's storage, not in the
  checkout: `onto down --containers` and deleting the folder keep them. To erase the data,
  stop the containers and remove them with `docker volume rm ontology_ontology-pgdata
  ontology_ontology-ollama` (`docker compose down -v` also deletes the database volume).

### Remote access over Tailscale

To open the UI from another device on your own [Tailscale](https://tailscale.com) network
(tailnet), let `tailscale serve` forward HTTPS to the local service (default port 7800;
use your `ONTOLOGY_PORT`):

```bash
tailscale serve --bg --https=8444 http://127.0.0.1:7800
tailscale serve status          # shows https://<machine>.<tailnet>.ts.net:8444 -> 127.0.0.1:7800
```

Then add the hostname (and, optionally, the logins allowed) to `.env` and restart:

```bash
ONTOLOGY_TAILSCALE_HOSTS=box.example.ts.net
ONTOLOGY_TAILSCALE_LOGINS=you@example.com   # optional; empty = anyone on the tailnet
```

```bash
uv run onto down && uv run onto up
```

Open `https://box.example.ts.net:8444/ui/` on the other device. To stop sharing, run
`tailscale serve --https=8444 off`.

Why this is safe: the service still binds to `127.0.0.1`, so only processes on this
machine reach it; from the network, only tailscaled can deliver a request with the tailnet
`Host`. A request
on that hostname is accepted only with the `Tailscale-User-Login` identity header, which
`tailscale serve` adds for tailnet clients and leaves out for public Funnel traffic, so
anything exposed to the internet is refused (`tailscale_identity_required`, also whenever
tailscaled marks a request as Funnel traffic); a login outside
`ONTOLOGY_TAILSCALE_LOGINS` gets `access_denied`. Tagged devices (servers with an ACL
tag instead of a user) get no identity header and are refused the same way; open the UI
from a device logged in as a user. Cross-origin writes stay
refused on that hostname too. `/api/status` lists the hostnames under `remote` (never the
logins). **Never use `tailscale funnel`** for Ontology: it has no authentication of
its own.

The identity header is trusted because only tailscaled can send the tailnet `Host` from the
network -- but any process on this machine can connect to `127.0.0.1` and send that `Host`
and any `Tailscale-User-Login` it likes. With `ONTOLOGY_TAILSCALE_HOSTS` set, every
local process (and every local user account) can therefore claim a tailnet identity, and
with accounts on, sign in as the user with that email. On a machine shared with people or
software you do not trust, leave `ONTOLOGY_TAILSCALE_HOSTS` unset.

### Accounts

By default (`ONTOLOGY_AUTH=off`) there are no accounts: everyone who reaches the
service may do everything. With `ONTOLOGY_AUTH=accounts` people sign in with an email
and a password (at least 12 characters), or with a one-time link, and get a session cookie
(HttpOnly, SameSite=Strict, Path=/, no Domain, valid `ONTOLOGY_SESSION_HOURS`, default
12). It is Secure on a non-local host, behind `X-Forwarded-Proto: https` or with an https
`ONTOLOGY_PUBLIC_URL`, and then named `__Host-onto_session` (browsers refuse such a
cookie from a sibling subdomain or plain http, so no other site can plant a session);
for plain-http local use it is `onto_session`. A gateway in front of the service must pass
the `Cookie` header (`__Host-onto_session`) through unchanged. On a configured tailnet
hostname, a Tailscale login signs in the user with the same email.

Create the first admin on the server before switching accounts on. Without a password the
command prints a one-time invitation link (valid 7 days) where the admin chooses one:

```bash
uv run onto user create you@example.com --name "You" --admin
# or: printf '%s\n' "$PASSWORD" | uv run onto user create you@example.com --admin --password-stdin
```

Then set `ONTOLOGY_AUTH=accounts` and `ONTOLOGY_PUBLIC_URL` to the canonical
https URL people open (invitation and sign-in links point there, and the Secure cookie
depends on it; `onto doctor` warns when accounts are on and it is unset or not https), and
restart. Other commands:
`onto user list [--json]`, `onto user disable|enable <email>` (disabling signs the user out),
`onto user link <email> [--purpose magic|reset|invite]` (a sign-in or password-reset link to
pass on when mail is not configured). The CLI acts as an admin and its changes are recorded
in the audit log as `cli`.

Mail: set `ONTOLOGY_SMTP_HOST`, `_PORT` (587 STARTTLS, 465 TLS), `_USER`,
`_PASSWORD` and `_FROM` to let the login page email sign-in links (15 minutes, single use).
The answer never tells whether an address has an account. Without SMTP the button is hidden.

Sign-in API (`/api/auth/*`, reachable without a session; the host and cross-origin checks
still apply): `POST login {email, password}` (401 `invalid_credentials` for every failure,
429 after 20 failures a minute from one client IP or 5 for one email from one IP),
`POST logout`, `GET me`, `POST magic-link {email}` (always 202; at most 5 links a minute
per IP and per email and IP, 20 an hour per email), `POST magic {token}`,
`POST accept-invite {token, password}`, `POST password {current, new}` (ends the other
sessions; wrong current passwords count like failed logins). Failures for an email from
other addresses never lock its user out: they only slow failed answers down (up to 4
seconds), and the right password from another IP still signs in. Someone requesting links
for an address from many IPs can use up its hourly link quota; the user can still sign in
with a password. The client IP is the peer address, or, from a loopback peer (the local
gateway), the first `X-Forwarded-For` entry; no other header is trusted. A sign-in link works in two steps: opening `/auth/magic/<token>` only shows a
"Continue to sign in" button (a mail scanner that prefetches the link does not use it up);
the button posts the token to `POST /api/auth/magic`, which signs in.

In the web UI, a signed-out visitor lands on `/ui/login` (and returns to the page they asked
for); invitation and reset links open `/ui/invite#token=...` to choose a password. With SSO on, the login page also has the SSO button (see
[Single sign-on](#single-sign-on)). The sidebar's
account menu changes the password and signs out. Owners and admins use **Governance**
(`/ui/p/<project>/governance`, with **Members**, **Audit log**, **Settings**, **System status**
and **Setup guide** tabs; direct routes `/members`, `/audit`, `/settings`, `/status` and `/setup`
also work); admins have `/ui/users` (invite,
disable, admin flag, clearance, sign-in and reset links to copy; an SSO badge marks linked users) and the whole audit log at
`/ui/users/audit`. Buttons a role cannot use are disabled or hidden; the server still decides.
With accounts off the UI is unchanged.

#### Roles and permissions

With accounts on, every route but sign-in, `/health`, the UI shell and the outside-agent
surfaces (`/mcp`, `/agent/v1`, bearer tokens) needs a signed-in user (401
`login_required`). Each user has a role per project; a project you are not a member of
answers 404 `unknown_project`, as if it did not exist, and `GET /api/projects` lists only
your projects. A missing permission is 403 `forbidden` with the permission named in the
body. Admins are owners of every project.

| Role | May |
|---|---|
| viewer | read everything in the project, download exports, use Workbench (Ask, SQL, SPARQL, Verify; reading conversations), read evaluation sets and runs |
| reviewer | + decide and undo review items, apply decisions (a new revision) |
| editor | + add and remove sources, load samples, start builds and exports, try the sample data, manage evaluation sets and run evaluations, list and manage agent tokens and their usage, delete playground conversations |
| owner | + rename, archive and unarchive the project, manage its members, read its audit log, confirm data grades (`sources.grade`) |
| admin | + create projects and delete archived ones, settings and restart, provider test, users, the whole audit log |

`GET /api/auth/me` lists the caller's `permissions` per project slug and
`installation_permissions`. The table lives in `ontology/web/projects.py`
(`PROJECT_PERMISSIONS`). A project's creator becomes its owner. On an archived project the
playground still answers unless `ONTOLOGY_ARCHIVED_PLAYGROUND=deny`.

Agent tokens remember who created (or last rotated) them: a token stops working once its
creator is disabled or is no longer a member of the token's project. Tokens without a
creator -- made before accounts or by the CLI -- keep working after anyone is removed:
revoke them explicitly (`onto -p <p> agent tokens revoke <id>`) when the person who holds
one leaves.

Workbench conversations belong to the project, not to a user: every member who may use
the playground can read every conversation in the project (there is no per-user ownership
yet), so do not paste anything into it that other members must not see.

#### Members, users and the audit log

- Members (owners): `GET|POST /api/projects/<p>/members` (`{email, role}`; only admins
  create accounts: for an admin an unknown email becomes a new user and the answer carries
  an `invite_link`; an owner who is not an admin gets 403 `admin_required_for_new_user` for
  an unknown email and for a disabled account alike -- ask an administrator to invite the
  person. Adding an existing user does tell an owner that the address has an account),
  `PATCH|DELETE
  /api/projects/<p>/members/<user_id>` (a project keeps at least one owner: 409
  `last_owner`). CLI: `onto -p <p> member list|add <email> --role R|role <email> R|remove <email>`.
- Users (admins): `GET|POST /api/users` (`{email, name?, is_admin?}` -> `{user,
  invite_link, mail_sent}`), `PATCH /api/users/<id>` (`{name?, is_admin?, disabled?}`; the
  last active admin stays: 409 `last_admin`), `POST /api/users/<id>/link {purpose}` (a fresh
  magic, reset or invite link).
- Audit log: `GET /api/audit?project=&user=&action=&before_id=&limit=` (admins: all;
  `user` accepts an email, user id, `agent:tok_...`, `tok_...`, `agent:` prefix for all agent
  entries, or `local`/`system`/`cli`;
  `GET /api/audit/actions?project=` lists the filter's actions: the registry in
  `ontology/audit_actions.py` plus any other action in the log;
  owners: their projects, `project` required). It records sign-ins, users, members, agent
  tokens, build/export/apply starts, review decisions, settings changes and restarts and
  project changes, with the user, project and client address. CLI: `onto audit [--project P]
  [--user E] [--action A] [--json]`. The CLI acts as a trusted admin; `onto --as <email> ...`
  attributes its entries to that user.

#### The engine's routes (`/v1`, `/ingest`)

The chat router `/v1` spends the configured chat provider (your Claude or ChatGPT
subscription) and `/ingest/delete` drops data, so with accounts on they are not open to
anonymous callers. A request through a local reverse proxy arrives from 127.0.0.1 with
`Host: 127.0.0.1` exactly like the engine's own, so no address or Host is trusted. Instead
the service keeps a random secret in `<home>/run/internal.key` (0600) and derives keys
from it: the engine sends one as its OpenAI API key to `/v1`, it reaches `/ingest` through
`INGESTION_SERVICE_URL=http://127.0.0.1:<port>/internal/<key>`, and the CLI, the provider
probe and the playground send `X-Ontology-Internal`. Everyone else needs an admin
session for these routes. After switching `ONTOLOGY_AUTH`, restart everything
(`onto down && onto up`) so the engine gets the new keys. The same goes for rotating
`internal.key` (delete it; a new one is made on first use): the service, the engine and any
running CLI command each keep the keys they derived until they restart. The file is set
back to 0600 whenever it is read. A gateway in front of the service must
never forward `X-Ontology-Internal`, `X-Ontology-As` or, outside `/mcp` and
`/agent/v1`, `Authorization`.

See [SECURITY.md](SECURITY.md) for how to report a vulnerability.

### Single sign-on

Single sign-on (SSO) lets people sign in with the organization's identity provider (IdP)
through OpenID Connect (`ONTOLOGY_SSO=oidc`) or SAML 2.0 (`ONTOLOGY_SSO=saml`), one IdP
at a time. It needs `ONTOLOGY_AUTH=accounts` and `ONTOLOGY_PUBLIC_URL` (https; plain http only
on localhost): every redirect, ACS and audience URL is derived from that setting, never from
request headers. With `ONTOLOGY_SSO=off` (the default) nothing changes.

**What it does.** The IdP proves who the person is; accounts, roles and clearance stay in
Ontology. A sign-in finds the user linked to the IdP's (issuer, subject). If there is none,
the account with the same e-mail address gets that identity linked (OIDC only with a verified
e-mail) **if the address's domain is listed in `ONTOLOGY_SSO_DOMAINS` (an empty list links nobody)
and the account is not an administrator**; otherwise, when the address's domain is listed in `ONTOLOGY_SSO_DOMAINS`, a new
account is created: **no project membership, the lowest clearance (Public, `O`), not an
admin, no password**. Anyone else is refused, and so is a disabled user. An admin gives the
new account its projects, role and clearance afterwards (or creates the account first with
`onto user create`, and the first SSO sign-in links it by e-mail). An account already linked
to another subject is refused, never relinked.

**Why linking is restricted.** Linking trusts the e-mail the IdP releases. At an IdP where people
can edit their own e-mail address, someone could set an administrator's address and take that
account over, so an administrator account is never linked automatically, and no account is
linked outside the allowed domains. Run `onto user sso <admin email> --allow-link` on the server
to permit the next successful SSO sign-in with that e-mail to link once (the permission is
consumed by it; the domain must still be allowed); `onto user sso <email> --unlink` clears a
linked identity (audited as `user.sso_unlink`); `onto user list` shows `sso: linked|pending|-`
while SSO is on. The IdP must release a verified e-mail that its users cannot change themselves.

| Variable | Meaning |
| --- | --- |
| `ONTOLOGY_SSO` | `off` (default), `oidc` or `saml` |
| `ONTOLOGY_OIDC_ISSUER` | Issuer URL; `<issuer>/.well-known/openid-configuration` must name exactly this issuer (a trailing `/` counts) |
| `ONTOLOGY_OIDC_CLIENT_ID`, `ONTOLOGY_OIDC_CLIENT_SECRET` | The client registered at the IdP (the secret never appears in settings, logs or answers) |
| `ONTOLOGY_OIDC_SCOPES` | Default `openid email profile` (must include `openid`) |
| `ONTOLOGY_SAML_IDP_METADATA` | SAML: path of the IdP's metadata XML file (entityID, an https HTTP-Redirect `SingleSignOnService`, the signing certificate(s); several = key rollover). Read at startup |
| `ONTOLOGY_SAML_ENTITY_ID` | SAML: this service's entityID and audience, default `<ONTOLOGY_PUBLIC_URL>/api/auth/sso/metadata` |
| `ONTOLOGY_SSO_DOMAINS` | Comma list of e-mail domains (exact match) whose first sign-in creates an account; empty = no automatic accounts |
| `ONTOLOGY_SSO_LABEL` | Text of the login page's SSO button (up to 60 characters; default "Sign in with SSO") |
| `ONTOLOGY_PASSWORD_LOGIN` | `on` (default) or `off` (accepted only with SSO on, see below) |

Routes under `/api/auth/sso/`: `GET start?next=` (303 to the IdP; `next` only as a same-site path
under `/ui/`), `GET callback` (OIDC), `POST acs` and `GET metadata` (SAML). A failure at any
step goes back to `/ui/login?error=sso`, which says only "SSO login failed"; the reason is in
the audit log (`login_failed`, `method: oidc|saml`, `reason`). A success is answered with a
small page that moves on to `next` (the session cookie stays `SameSite=Strict`), and is audited
as `login_ok`. `GET /api/auth/me` carries `sso: {enabled, label}` and `password_login` only
when SSO is on, which is what shows the button on the login page. `onto doctor` has an `sso`
check (OIDC discovery reachable; SAML metadata readable and its certificate not expired).

#### OpenID Connect in 5 steps

1. At the IdP, register a **web application / confidential client** that uses the
   authorization code flow, with the redirect URI `<ONTOLOGY_PUBLIC_URL>/api/auth/sso/callback`.
2. Make sure its ID token carries `email` and `email_verified` set to the JSON boolean `true`
   (the service reads the ID token only and does not call the userinfo endpoint; a missing
   `email`, or `email_verified` that is false, a string or absent, refuses the sign-in).
3. In `.env` set `ONTOLOGY_AUTH=accounts`, `ONTOLOGY_PUBLIC_URL`, `ONTOLOGY_SSO=oidc`,
   `ONTOLOGY_OIDC_ISSUER`, `ONTOLOGY_OIDC_CLIENT_ID`, `ONTOLOGY_OIDC_CLIENT_SECRET` and
   `ONTOLOGY_SSO_DOMAINS` (the secret goes only in `.env`, never in a tracked file).
4. `uv run onto down && uv run onto up`, then `uv run onto doctor` (the `sso` check).
5. Open `/ui/login` and press **Sign in with SSO**.

The ID token is verified with the IdP's JWKS (RS256 or ES256 only), `iss` (exactly the
configured issuer), `aud` (the client id; `azp` when present), `exp`, `iat` (60 s leeway) and
`nonce`; the flow uses PKCE (S256) and a single-use `state`.

#### SAML 2.0 in 5 steps

1. Download the IdP's metadata XML to the server and set `ONTOLOGY_SAML_IDP_METADATA` to its
   path (one IdP, an https HTTP-Redirect sign-on URL, at least one signing certificate).
2. At the IdP, register this service as a SAML application. The metadata of the service is at
   `<ONTOLOGY_PUBLIC_URL>/api/auth/sso/metadata` once it runs with SAML on; the values are the
   entity id (`ONTOLOGY_SAML_ENTITY_ID`, default that same URL), the **ACS URL**
   `<ONTOLOGY_PUBLIC_URL>/api/auth/sso/acs` (HTTP-POST binding) and the NameID format
   `emailAddress`.
3. Configure the IdP to send the e-mail address as the NameID (or as the attribute `email` or
   `mail`) and to **sign the assertion or the whole response** (RSA or ECDSA with SHA-256 or
   stronger, exclusive canonicalisation) with the certificate in the metadata file. Assertions
   must **not be encrypted**: they are refused.
4. In `.env` set `ONTOLOGY_AUTH=accounts`, `ONTOLOGY_PUBLIC_URL`, `ONTOLOGY_SSO=saml`,
   `ONTOLOGY_SAML_IDP_METADATA` and `ONTOLOGY_SSO_DOMAINS`, then
   `uv run onto down && uv run onto up` and `uv run onto doctor`.
5. Open `/ui/login` and press **Sign in with SSO**.

Only the signed element is believed. `Destination`, `Recipient`, `Audience`, `Issuer`, the
validity window (60 s leeway) and `InResponseTo` (the request this browser started) must
all match, and the NameID is the stable subject (a transient NameID is refused). The short-lived
binding cookie of the SAML flow is `SameSite=None; Secure` because the IdP's answer is a
cross-site POST (use https; `http://localhost` works in Chrome and Firefox for a demo).

#### Examples

These name the fields to fill in; menus differ between versions, so check them against the
IdP's own documentation. Replace `<public url>` with `ONTOLOGY_PUBLIC_URL`.

- **Keycloak.** OIDC: in the realm create a client of type OpenID Connect with *Client
  authentication* on and the *Standard flow*; *Valid redirect URIs* =
  `<public url>/api/auth/sso/callback`; the client secret is on the *Credentials* tab; the issuer
  is `https://<keycloak host>/realms/<realm>`. The default `email` scope sends `email` and
  `email_verified`; a user whose e-mail is not marked verified is refused. SAML: create a client
  of type SAML whose *Client ID* is the entity id, set the ACS (POST) URL to
  `<public url>/api/auth/sso/acs`, *Name ID format* = email, sign assertions or documents, no
  encryption; the IdP metadata is `https://<keycloak host>/realms/<realm>/protocol/saml/descriptor`.
- **Microsoft Entra ID.** Prefer SAML. Microsoft's documented ID-token claims do not include
  `email_verified`, which this service requires, so OIDC sign-in is refused unless the tenant
  is set up to send it. SAML: an enterprise application with single sign-on set to SAML;
  *Identifier (Entity ID)* = the entity id; *Reply URL (Assertion Consumer Service URL)* =
  `<public url>/api/auth/sso/acs`; under *Attributes & Claims* make the *Unique User
  Identifier (Name ID)* the e-mail address (format *Email address*); sign the assertion; leave
  token encryption off; download the *Federation Metadata XML* for
  `ONTOLOGY_SAML_IDP_METADATA`.
- **Okta.** OIDC: an *OIDC - OpenID Connect* app integration of type *Web Application* with the
  authorization code grant and *Sign-in redirect URI* `<public url>/api/auth/sso/callback`; the
  issuer is the authorization server's issuer URL (for the default custom server
  `https://<org>.okta.com/oauth2/default`). SAML: a *SAML 2.0* app integration with *Single sign-on
  URL* = `<public url>/api/auth/sso/acs`, *Audience URI (SP Entity ID)* = the entity id, *Name ID
  format* = EmailAddress, *Application username* = Email, and assertion encryption off; save
  the identity provider metadata from the *Sign On* tab as a file.

#### Switching password sign-in off

With `ONTOLOGY_PASSWORD_LOGIN=off` (only accepted while SSO is on) the login page shows
only the SSO button, and password login, emailed sign-in links, invitation acceptance and
password change answer 409 `password_login_off`. The web UI also hides the actions that can no
longer work: no sign-in or reset links on the Users page, and an invitation creates the account
without a link to pass on (the person signs in with SSO and is linked by e-mail; an administrator account first needs
`onto user sso <email> --allow-link`). Do this only after an admin has signed in with SSO.

**Break-glass.** The CLI on the server does not go through the sign-in routes, so it works
whatever the IdP is doing: `onto user list`, `disable`, `enable`, `clearance`, `sso` and
`create --admin` keep working. If the IdP is down or misconfigured, set
`ONTOLOGY_PASSWORD_LOGIN=on` (or `ONTOLOGY_SSO=off`) in `.env`, restart with
`uv run onto down && uv run onto up`, and issue a link with
`uv run onto user link <admin email> --purpose reset` (a password reset link, 15 minutes).
Change the setting back when the IdP works.

#### Not supported

IdP-initiated sign-in (start from the Ontology login page), single logout (signing out of
Ontology does not sign out of the IdP), mapping IdP groups or claims to projects or clearance
(admins set them), several IdPs at once, encrypted SAML assertions, signed AuthnRequests, and
OIDC tokens without `email_verified: true` in the ID token. Clear an account's linked identity
with `onto user sso <email> --unlink`.

#### Behind a gateway

The service still binds to 127.0.0.1 and the Host/Origin guard stays on: the gateway forwards
requests with a local `Host`. Set `ONTOLOGY_PUBLIC_URL` to the https address people open and send
`X-Forwarded-For` and `X-Forwarded-Proto`. The gateway must pass `/api/auth/sso/*` through,
including the cross-site `POST /api/auth/sso/acs` with its form body and the `Cookie` header, and
must not rewrite redirects. In SAML mode that one route is exempt from the cross-origin check
(and only that route: the Host check still applies); in every other mode a cross-site POST to
it is refused. See `docs/ARCHITECTURE.md`, "Public deployment behind a gateway".

## Troubleshooting

The [guide's troubleshooting table](docs/GUIDE.md#11-troubleshooting) lists every
`doctor` and `init` remedy with its cause. The most common ones:

| Symptom | Fix |
|---|---|
| `up` says a port is in use | Set `ONTOLOGY_PORT` and/or `BACKEND_PORT` in `.env` (for example 7820 and 3121), then run `up` again. |
| `init`: "Docker is not installed" / "Docker is installed but not running" | `init` needs Docker to start the bundled Postgres or Ollama. Start it (open Docker Desktop or OrbStack, `colima start`, or `sudo systemctl start docker`) or install it (the `fix:` line names the installer for your OS), then run `init` again. Or set `POSTGRES_*` to your own Postgres and install [Ollama](https://ollama.com/download). |
| Another Postgres already uses port 5432 | Nothing to do: `init` leaves it alone and starts the bundled one on 55432 (or the next free port) when that server refuses the `ontology` login. To use that server instead, give `init` its `POSTGRES_*` in `.env`. Running `docker compose up -d` by hand: set `POSTGRES_PORT=5433` in `.env` first. |
| Builds or embeddings are slow with the bundled Ollama on macOS | Docker on macOS has no GPU, so Ollama in a container runs on the CPU. Install [native Ollama](https://ollama.com/download) and start it, run `uv run onto down --containers`, remove `ollama` from `ONTOLOGY_COMPOSE_SERVICES` in `.env`, then `uv run onto setup` (it pulls `bge-m3` into the native one) and `uv run onto up`. |
| The database is empty after updating (another checkout folder name) | `docker-compose.yml` now names its project `ontology`; before, the volume was named after the checkout folder. See [the database volume after an update](#the-database-volume-after-an-update) below. |
| `setup`: `extension "vector" is not available` | Install pgvector for your Postgres (`brew install pgvector`, or the `postgresql-17-pgvector` package), or let `init` start the bundled Postgres in Docker, which ships it. |
| `setup`: permission denied to create database | Give the user `CREATEDB`, or create the `ontology` database yourself. |
| Chat model `openai/qwen3:8b` not found | Run `uv run onto setup` (or `setup --force-alias`). The `openai/` prefix is part of the Ollama alias name; `ollama list` should show it. |
| `doctor` FAIL "vector tables": the embedder emits N dimensions | You switched embedding models after ingesting. Restore the old `*_EMBED_MODEL`, or remove every source (`source rm`) so that the vector tables are empty. An empty table is recreated automatically. |
| `build` warns "N document(s) need kordoc and were skipped" | The run succeeded without those documents. Install kordoc (`uv run onto tools install-kordoc`, Node 20 or newer), then `build` or `build --resume` to read them. |
| `build` warns "N image(s) need the OCR models and were skipped" | Run `uv run onto tools install-kordoc` (it downloads the models, about 18 MB), then `build` or `build --resume`. `doctor` shows the `ocr models` row. |
| `/ui/` returns 503 `ui_not_built` | The committed UI is missing (for example in a source archive). Run `uv run onto tools build-ui` (needs Node and pnpm). |
| `doctor` FAIL "chat provider": claude/codex not logged in | Log in as the user that runs Ontology (`claude auth login`, or `codex login`), then `down` / `up`. If the CLI on PATH is a shim, set `ONTOLOGY_CLAUDE_BIN` / `ONTOLOGY_CODEX_BIN`. |
| Build calls fail with 429 `usage_limit` | Your Claude or ChatGPT plan limit is reached. Wait for the reset and run `build --resume`, or switch `ONTOLOGY_CHAT_PROVIDER`. |
| Ingest fails with `PoolTimeout: couldn't get a connection after 30.00 sec` | An upstream connection points at a dropped `ontology_src_*` database. Run `uv run onto tools prune-connections` with the services up (`doctor` lists them under "upstream connections"). |
| A build seems stuck | Run `uv run onto runs` and read `data/logs/`. Each chunk takes one to two minutes with `qwen3:8b`. |

### The database volume after an update

`docker-compose.yml` now sets the Compose project name to `ontology`, so the bundled
containers are `ontology-db-1` / `ontology-ollama-1` and the database volume is
`ontology_ontology-pgdata`, wherever the checkout lives. Before, Compose named them after
the checkout folder (lower-cased): a checkout in `~/work/Ontology-dev` used the volume
`ontology-dev_ontology-pgdata`. If your folder was named `ontology`, nothing changes.
Otherwise the bundled Postgres now starts on a new, empty volume and your data is still in
the old one. Find it:

```bash
docker volume ls --filter name=ontology-pgdata   # e.g. ontology-dev_ontology-pgdata (old), ontology_ontology-pgdata (new)
docker ps -a --filter name=db-1                  # the old container, e.g. ontology-dev-db-1
```

- **Keep using the old volume as it is.** Stop the new container if `init` started it
  (`uv run onto down --containers`), remove `db` from `ONTOLOGY_COMPOSE_SERVICES` in `.env`
  so that `up` does not start it again, and start the old container yourself (`docker
  start ontology-dev-db-1`) before `uv run onto up`. `init` and `up` then find it on the
  configured port.
- **Move the data to the new name** (once; both containers stopped; keep `POSTGRES_USER` /
  `POSTGRES_PASSWORD` in `.env` at the values the old volume was created with):

  ```bash
  uv run onto down --containers                  # stops the new, empty one (if init started it)
  docker stop ontology-dev-db-1                  # the old container, if it still runs
  docker compose create db                       # makes sure the new volume exists
  docker run --rm -v ontology-dev_ontology-pgdata:/from:ro -v ontology_ontology-pgdata:/to \
    alpine sh -c 'rm -rf /to/* && cp -a /from/. /to/'
  uv run onto up                                 # or `docker compose up -d` if ONTOLOGY_COMPOSE_SERVICES has no db
  uv run onto source list                        # your sources are back
  ```

  Remove the old volume later with `docker volume rm ontology-dev_ontology-pgdata`.

## Development

```bash
uv run ruff check . && uv run ruff format --check . && uv run pytest -q   # unit tests
ONTOLOGY_INTEGRATION=1 uv run pytest -m integration                    # real PG + Ollama
cd ui && pnpm install && pnpm lint && pnpm test && pnpm build
```

See [CONTRIBUTING.md](CONTRIBUTING.md). After a change to a prompt, a schema or a quickstart
sample file, re-record the sample build's answers with
`uv run python scripts/record_sample_replay.py --set quickstart` (about as long as one normal
build; an outdated recording only makes "Try with sample data" slower, never wrong).

The repository has one branch, `main`. The earlier Knowledge OS line is archived on the
branches `archive/knowledge-os` and `codex/ontology-ops-local`.

### Brand assets

The mark (concept 7-O1 "Two-half O"): two halves close into one O and continue as one stem.
The left half, in the foreground colour (Geist gray-1000), is the structured data (tables); the
right half, in the accent (Geist blue-700), is the documents; the stem is the one merged,
continuously updated ontology they become. It lives in two places. The static files are in
`ui/public/brand/` and are served at `/ui/brand/`: `favicon.svg` (follows the browser's light or
dark scheme), `favicon-16/32/48.png` and `favicon.ico` (on a dark rounded tile, so they read on
light and dark tab strips), `apple-touch-icon.png` (180), `icon-192.png`/`icon-512.png` (named
in `ui/public/manifest.webmanifest`, maskable-safe), `icon.svg`, `mark.svg` (bare mark,
`currentColor` foreground) and `og.png` (1200x630 link preview, no host name). They are all
generated from the 24-unit geometry by `uv run python scripts/brand_assets.py` (Playwright and
Pillow from the dev dependencies; run `pnpm install` in `ui/` first for the fonts), which also
writes `ui/public/favicon.svg`. The in-app mark is the inline SVG in
`ui/src/components/brand-mark.tsx`, coloured by `--brand-fg`/`--brand-accent` in
`ui/src/index.css` (light and dark); on hover the accent half sweeps once around the O (off
with reduced motion). Geometry, colours and usage rules are in
[docs/DESIGN.md](docs/DESIGN.md#brand-mark). After changing the assets, rebuild the bundle with
`uv run onto tools build-ui`. With `ONTOLOGY_PUBLIC_URL` set, the service turns the
link-preview tags (`og:url`, `og:image`, `twitter:image`) into absolute URLs.

![Get started checklist](docs/screenshots/home.png)
![Graph page](docs/screenshots/graph.png)

## Credits and licences

Ontology's own code is released under the [MIT License](LICENSE), Copyright (c) 2026
kimtoma.

Ontology is built on **NVIDIA Auto Ontology** (Apache-2.0), included unmodified as a
git submodule. It vendors the **Apache Ossie** JSON Schemas (Apache-2.0) and follows the
**Open Knowledge Format** specification (Apache-2.0), which is referenced, not copied. It
uses **kordoc** (MIT; installed at runtime, not redistributed), **shadcn/ui** components
(MIT), and a sample HWP file from **rhwp** (MIT). Ontology is an independent project,
not affiliated with or endorsed by NVIDIA, the Apache Software Foundation or Google. See
[NOTICE.md](NOTICE.md) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
