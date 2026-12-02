# Ontology guide for domain experts

**English** | [한국어](GUIDE.ko.md)

This guide is for people who know their business data (contracts, invoices, customers,
policies, manuals) but are not data engineers. It walks you from an empty computer to your
own ontology, alone, using the commands and screens exactly as they are. Every time in this
guide was measured on an Apple M4 Mac mini with 16 GB of memory unless it says
"estimate".

Contents:

- [Start with one prompt](#start-with-one-prompt) (shortcut with Claude Code)

1. [What you get in 10 minutes](#1-what-you-get-in-10-minutes)
2. [Words we use](#2-words-we-use)
3. [Before you start](#3-before-you-start)
4. [Choose a model provider](#4-choose-a-model-provider)
5. [The 10-minute path](#5-the-10-minute-path)
6. [Bring your own data](#6-bring-your-own-data)
7. [Reading the results](#7-reading-the-results)
8. [Operating a living ontology](#8-operating-a-living-ontology)
9. [Sign-in and accounts](#9-sign-in-and-accounts) (shared installations)
10. [An ontology that acts](#10-an-ontology-that-acts) (objects, functions, actions, workflows, skills)
11. [When results look wrong](#11-when-results-look-wrong)
12. [Troubleshooting](#12-troubleshooting)
13. [FAQ](#13-faq)

## Start with one prompt

With [Claude Code](https://docs.claude.com/en/docs/claude-code/overview) you can skip
the commands in section 5: paste one prompt and Claude clones the repository, checks the
prerequisites, installs everything, configures the Claude provider (your own Claude login,
no API key), builds the quickstart sample set and gives you the UI URL. Behind the prompt
is [`scripts/bootstrap.sh`](../scripts/bootstrap.sh); the repository's
[`CLAUDE.md`](../CLAUDE.md) / [`AGENTS.md`](../AGENTS.md) and the project skill
[`setup-ontology`](../.claude/skills/setup-ontology/SKILL.md) tell the agent how to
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
`scripts/bootstrap.sh --yes --provider claude` yourself. `--dry-run` prints the plan
without changing anything; `--provider codex|ollama|openai`, `--set hanbit`, `--no-demo`
and `--lang ko` change the defaults. The script is safe to run again in the same folder (a second checkout on the same
Postgres replaces the first one's sample databases, `ontology_src_quick*`). Ports
given as `ONTOLOGY_PORT`/`BACKEND_PORT` in the shell are saved into `.env`. Its exit code
says what to do next: 3 means the provider CLI is not logged in, 4 names a missing
prerequisite (Docker or your own Postgres via `POSTGRES_*`; Ollama or Docker for the
embeddings; uv, git) with its install hint. With Docker running, `onto init` starts
the bundled Postgres and Ollama containers itself; a first run that downloads their images
and `bge-m3` takes longer (about 16 minutes in our measured run, see
[section 5](#5-the-10-minute-path)).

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
([`scripts/bootstrap.sh`](../scripts/bootstrap.sh)); piping a script from the internet into
`bash` runs whatever it contains:

```bash
curl -fsSL https://raw.githubusercontent.com/kimtoma/ontology/main/scripts/bootstrap.sh | bash -s -- --yes --provider claude
```

It clones into `./ontology` (change it with `--dir`).

## 1. What you get in 10 minutes

You type four short commands. Ontology checks your computer, starts the database it
needs, writes its settings file, loads a small sample company ("한빛상사", a fictional Korean trading company: three tables of
customers, contracts and invoices plus five policy documents), asks a language model to
read all of it, and shows you one combined map of the business: which concepts exist
(customer, contract, invoice, payment status, approver ...), how they relate, which table
columns hold them, and the exact sentences in the documents that define them. With a Claude
subscription the whole sample took 8 to 11 minutes in our runs (a ChatGPT subscription about
15 minutes, estimate); with a local model on a laptop it took 46 minutes (section 4 has the
numbers). The
**Get started** page of the web UI shows the five steps and ticks them off as they finish
(after the first build the start page becomes the **Overview**, see
[chapter 8](#8-operating-a-living-ontology)):

![Get started page after the demo](screenshots/home.png)

**Prefer one click?** On an empty project the start page has a **Try with sample data**
card (about 2 minutes). It loads the same sample company, a ready-made set of 20 labelled
claims for the Evaluation page, and builds the ontology from recorded model answers instead
of waiting for the model. When it finishes you can **Ask a question**, **Run evaluation** or
**Explore the ontology**. The result is a normal build you can rebuild: the next build asks
your own provider. In a terminal: `uv run onto samples try` or `uv run onto demo --fast`.
The New project dialog has the same option as **Start with sample data**.

## 2. Words we use

| Word | In plain language |
|---|---|
| **Ontology** | A shared dictionary of your business with the connections drawn in: every concept, what it means, and how it relates to the others. Here it is one file set built from your tables and your documents together. |
| **Business concept (Term)** | A concept found in your **tables**, such as "Customer" for a customers table, with its columns as attributes. The NVIDIA Auto Ontology engine names and describes it; we call it a Term. |
| **Document concept** | A concept found in your **documents** (policies, manuals, minutes, scans), such as "연체" (overdue) or "승인권자" (approver). Each one keeps the quotes it came from. |
| **Alignment** | Matching a document concept to a Term: "the 계약 in the contract policy is the same thing as the Contracts table". The match can be *same*, *broader*, *narrower* or *related*. |
| **Snapshot / revision** | The saved result of one build, numbered 1, 2, 3 ... Nothing is overwritten: each build adds a new revision, and the screens show the latest. |
| **Source** | One folder, set of uploaded files or database you registered, with a short name such as `hanbit` or `hanbit-docs`. A source holds either tables (structured) or documents. |
| **Build** | The run that reads every source, asks the model to find concepts, aligns them and saves a new revision. The first build takes the longest; later builds reuse what did not change. |
| **Export** | Writing a revision to files other tools can open (`exports/<project>/r0001/` and so on): RDF/OWL, GraphML, Ossie and OKF. |
| **Project** | One ontology with its own sources, builds, revisions, review decisions, exports, playground chats and agent tokens. One installation can hold several (for example one per department); a build of one project never mixes in another's sources. What you built before projects existed is the **default project**. |
| **Ossie** | Apache Ossie, an open file format for semantic models (datasets, entities, relationships). Analytics and BI tools that read Ossie can reuse your ontology. |
| **OKF** | Open Knowledge Format, a folder of Markdown pages (one per concept, table and document) with links between them. People can read it, and AI agents or wikis can load it as a knowledge base. |

Other abbreviations you will meet: **LLM** (large language model, the AI that reads text),
**OCR** (optical character recognition, reading text from images and scans), **CLI**
(command-line interface, the commands you type in a terminal), **RDF/OWL** (the W3C
standards for knowledge graphs), **SPARQL** (the query language for RDF), **SQL** (the
query language for tables), **NL→SQL** (natural language to SQL: ask a question in words and
get a table back).

## 3. Before you start

You need a terminal (Terminal on macOS, a shell on Linux; Windows works through WSL).
Type each "how to check" command; if it prints a version, you have it.

| You need | What it is for | How to check | How to get it |
|---|---|---|---|
| Python 3.12 and uv | Runs Ontology. uv installs the right Python by itself. | `uv --version` | https://docs.astral.sh/uv/ (one command) |
| git | Downloads the project. | `git --version` | Xcode command line tools (macOS) or your package manager |
| Docker **or** Postgres 17 with pgvector | The database that holds your tables and the engine's catalog. With Docker running, `init` starts the right one by itself. Docker Desktop, OrbStack and colima all work. | `docker info` (it must show a `Server:` section, which means Docker is running) or `psql --version` | https://docs.docker.com/get-docker/, https://orbstack.dev, or `brew install colima docker docker-compose && colima start` (macOS); or `brew install postgresql@17 pgvector` |
| **One** model provider: Ollama, a Claude subscription, a ChatGPT subscription, or an OpenAI-compatible API key | The language model that reads your data. Section 4 helps you choose. | `ollama list` / `claude auth status` / `codex login status` | https://ollama.com, https://claude.com/claude-code, https://developers.openai.com/codex |
| Ollama (optional) | Embeddings (turning text into numbers so similar concepts are found), even with a subscription. Only the small `bge-m3` model (1.2 GB) is needed unless Ollama is also your chat model. Without Ollama, `init` runs it in Docker. On macOS install the native app anyway: Docker there has no GPU, which is fine for embeddings but very slow for a chat model. An OpenAI-compatible embedding endpoint works instead. | `ollama list` | https://ollama.com/download |
| Node.js 20 or newer (optional) | Reading HWP/HWPX, PDF, DOCX, PPTX, XLS/XLSX documents and images (OCR). Without it, Markdown, text, HTML, CSV and `.doc` documents still work. | `node --version` | https://nodejs.org |

Disk space (estimate): about 2 GB for the project and its tools, about 2 GB more for the Docker
images when `init` starts the database and Ollama in Docker, 1.2 GB for `bge-m3`, plus 5 GB
for the `qwen3:8b` model if you use Ollama for chat.

## 4. Choose a model provider

The provider is the language model that reads your tables and documents. You can switch
later with one command, so pick the one you can start with today.

| | Ollama (local) | Claude subscription | ChatGPT subscription (Codex) | OpenAI-compatible API |
|---|---|---|---|---|
| Cost | Free | Included in your Claude Pro/Max plan; counts against its usage limits | Included in your ChatGPT plan; counts against its usage limits | Pay per use on your API account |
| Quickstart sample (first build) | 46 min | 8 min | ~15 min (estimate) | depends on the endpoint |
| Full hanbit sample (first build) | 4-5 h (estimate) | 37 min | ~75 min (estimate) | depends on the endpoint |
| Does your data leave the machine? | **No** | Yes: prompts go to Anthropic under your account's terms | Yes: prompts go to OpenAI under your account's terms | Yes, unless the endpoint runs on your own machine |
| Setup effort | Install Ollama; `init` pulls `qwen3:8b` (5 GB) | `claude auth login` once | `codex login` once | Base URL, model name, and a key you type into `.env` yourself |
| Quality notes | Small model: slower, finds fewer concepts and merges conservatively | Best results in our tests; fast | Good results; each call is slower than Claude | Depends on the model |

The times come from the rehearsals described in the README ("Sample sets"). A build makes
one model call per document chunk plus a few hundred short judging calls, so the time
grows with the amount of document text, not with the number of table rows.

Log in once, as the same user that runs Ontology:

```
claude auth login        # Claude: or start `claude` and type /login; check with `claude auth status`
codex login              # ChatGPT: choose the ChatGPT account; check with `codex login status`
ollama serve             # Ollama: start it if `ollama list` says it cannot connect
```

For an OpenAI-compatible API, open `.env` in a text editor after `init` and add the line
`ONTOLOGY_OPENAI_API_KEY=...` yourself. Never paste a key into a chat window or a
command that is saved in your shell history.

You can also do all of this later from the web UI: the **Settings** page (the gear in the
sidebar) lets you pick the provider and model, type the API key into a password field
(stored only in `.env`, never shown again; backups show it as `***`), **Test** the choice and **Save and restart**.
The login itself (`claude auth login`, `codex login`) still has to be typed once in a
terminal on the computer that runs Ontology.

## 5. The 10-minute path

Start Docker first (Docker Desktop, OrbStack or `colima start`), or have your own Postgres
ready. Then open a terminal and type these commands one at a time. The text below says
what each one prints.

```
git clone --recurse-submodules https://github.com/kimtoma/ontology.git
cd ontology
uv sync
uv run onto init
```

**`git clone ...` and `cd ontology`** download the project and the NVIDIA engine it
builds on into a folder named `ontology`, then move into it. Every later command runs
in this folder.

If you use your own Postgres 17 with pgvector instead of Docker, put its `POSTGRES_HOST`,
`POSTGRES_PORT`, `POSTGRES_USER` and `POSTGRES_PASSWORD` into a file named `.env` in this
folder before `init`.

**`uv sync`** installs Python and every library into `.venv`. The first time it downloads
a few hundred megabytes; it ends with `Installed N packages`.

**`uv run onto init`** asks a few questions, starts what is missing and builds a sample.
It prints nine numbered steps. This is a first run on a Mac where another Postgres already
used port 5432 and Ollama was not installed (shortened):

```
[1/9] Postgres
  FAIL  cannot prepare database ontology on localhost:5432 as ontology: ... role "ontology" does not exist
  note  another Postgres answers on port 5432 and refuses this login: it is left alone; the bundled one goes on port 55432
  Start the bundled Postgres 17 + pgvector in Docker on port 55432? [Y/n]:
  ...   starting the bundled Postgres (docker compose, port 55432; the first run downloads the image)
  set   POSTGRES_PORT: (unset) -> 55432
  set   ONTOLOGY_COMPOSE_SERVICES: (unset) -> db
  ok    database ontology (exists) on localhost:55432 as ontology; extensions: pg_trgm 1.6, vector 0.8.7

[2/9] Chat provider
  PROVIDER  FOUND  LOGGED IN  NOTE
  ollama    no     no         start Ollama (`ollama serve`)
  openai    no     no         set ONTOLOGY_OPENAI_BASE_URL in .env
  claude    yes    yes        logged in (claude.ai, max)
  codex     yes    yes        logged in (ChatGPT)
  Chat provider [claude]:

[3/9] Embeddings
  No Ollama is running. Start the bundled Ollama in Docker on port 11434? [Y/n]:
  ...   starting the bundled Ollama (docker compose, port 11434; the first run downloads the image)
  warn  Ollama in Docker runs on the CPU on macOS (no Metal GPU): fine for embeddings; native Ollama (https://ollama.com/download) is faster
  ok    embeddings: ollama bge-m3 (pulled by setup, bundled Ollama in Docker)
...
[7/9] Services (containers, backend, web service)
  CHECK          STATUS  DETAIL
  postgres       OK      ontology@localhost:55432 (server 17.12)
  ollama         OK      http://localhost:11434 has bge-m3
  chat provider  OK      claude claude-sonnet-5-5 via http://127.0.0.1:7800/v1 (from .env): logged in (claude.ai, max)

[8/9] Quickstart sample
  Build the quickstart sample now (a few minutes) to try the UI? [Y/n]:
  ...
[9/9] Summary
  ITEM        VALUE
  postgres    localhost:55432/ontology
  chat        claude claude-sonnet-5-5
  embeddings  ollama bge-m3
  documents   kordoc + OCR
  vision      off (images: OCR text only)
  containers  db, ollama
  ui          http://127.0.0.1:7800/ui/
  .env        /Users/you/ontology/.env
```

The `FAIL` in step 1 is expected there: the Postgres on port 5432 belongs to something
else, so `init` leaves it alone and starts its own. When nothing uses port 5432, `init`
starts the bundled Postgres there; when your own Postgres accepts the login, it simply
uses it. Without Docker, `init` prints how to install or start it on your computer and
stops; start Docker and run `init` again.

In step 2 it suggests the first ready provider (claude, then codex, then ollama). Press
Enter to accept, or type another name. If a native Ollama answers, step 3 uses it and
starts no container. Step 4 asks whether to install the document reader (kordoc, with its
OCR models of about 18 MB) when Node.js is present: answer `y` unless you only have
Markdown, text, HTML, CSV and `.doc` files. Steps 5 and 6 write `.env` (an existing file is
first copied to `.env.bak-<time>`), prepare the database and pull `bge-m3`. Step 7 starts
the two background services and checks them. Step 8 builds the sample (below); `init`
then ends with the summary, the "Bring your own data" commands (chapter 6) and `next: uv
run onto ui`.

How long it takes: on our first run (macOS with colima, Claude) the whole `init --yes` took
about 16 minutes, mostly downloading the two images and `bge-m3` and building the sample
(about 9 minutes of it). Run again, it takes seconds: running containers are reused and a
built sample is not rebuilt. `init --yes` answers every question with the suggested value,
`--provider claude` (or `ollama`, `codex`, `openai`) picks the provider without asking, and
`--no-demo` stops before the sample.

**Step 8, the quickstart sample**, is `uv run onto demo` without the browser: it
registers the sample set as sources (`quick` for the tables, `quick-docs` for the
documents), shows how long the first build should take with each provider, builds and
exports. While it builds it prints one line per step:

```
[1/10] structured:quick:load: ok (0.3s)
[4/10] structured:quick:compile ...
[6/10] documents:quick-docs:extract ...
  [1/28] 한빛상사 계약관리규정 #0: 3 concept(s), 4 relation(s) via structured in 53.7s
```

At the end it prints a table of every step with its time, `build total`, the export folder
(`exports/default/r0001`) and the address of the web UI (http://127.0.0.1:7800/ui/). Open
it with `uv run onto ui`. Later, `uv run onto demo --set hanbit` builds the full sample
company (11 tables, 15 documents in 12 formats and 6 images). `uv run onto demo --fast`
builds the quickstart sample from recorded model answers in about 100 seconds instead of
about 9 minutes (the same as the **Try with sample data** card; a call without a recording
goes to your provider).

**Stopping and starting again.** `uv run onto down` stops the two services;
`uv run onto down --containers` (or `uv run onto stop --containers`) also stops the
Postgres and Ollama containers that `init` started. Your data stays in their Docker
volumes. `uv run onto up` starts everything again, for example after a restart.

The **Get started** page follows along. Right after the services start, step 1 (models)
is done and step 2 waits for data. The **Try with sample data** card at the top is the
one-click way in:

![Get started before any data](screenshots/home-start.png)

While a build runs, step 3 shows how long it has been running and its progress. A build
started with **Try with sample data** shows a card with seven stages (loading tables,
understanding tables, reading documents, picking out concepts, merging, linking to tables,
saving the version) and the time so far, as here 30 seconds in. On the first normal build of
a sample set the checklist shows the expected time for your provider instead:

![Get started during the build](screenshots/home-building.png)

When everything is done, all five steps are ticked (the screenshot at the top of this
guide), and from then on the start page is the **Overview** (chapter 8). The checklist
stays under **Settings → Setup guide**. If the demo stops halfway (a closed laptop, a usage limit), run
`uv run onto demo --resume`: finished steps are kept.

**Switch the model later.** Open **Settings** in the sidebar, choose another provider (for
example Claude instead of Ollama), press **Test** to see it answer, then **Save and
restart**. The page restarts Ontology (about 5 seconds) and reconnects by itself; the
status badge in the header then shows the new provider. From a terminal, `uv run onto provider use
claude` followed by `uv run onto restart` does the same.

## 6. Bring your own data

`init` ends with the short version of this chapter:

```
Bring your own data (then build):
  uv run onto source add ~/company/docs --name docs --kind documents   # a folder of documents
  uv run onto source add sales.xlsx --name sales                       # CSV/Excel/Parquet
  uv run onto source add postgresql://user@host:5432/erp --name erp    # a Postgres database
  uv run onto build
  or in the web UI: http://127.0.0.1:7800/ui/sources
```

Each line adds one source; `uv run onto build` then builds them together with the sample
into the next snapshot. The sections below say how to prepare the files and name the
sources.

### Prepare the files

**Tables** (CSV, TSV, XLSX, XLSM, XLS, JSON, JSON Lines, Parquet, SQLite):

- The **first row is the header** with the column names. No title rows, merged cells or
  totals above or below the data.
- **One table per sheet** in Excel: each sheet becomes its own table named
  `<file>_<sheet>` (a file with one sheet is just `<file>`). Remove sheets that only hold
  notes or charts.
- Keep **ID columns consistent** across files: the same name and the same format for the
  same thing (`고객ID` = `C001` in both customers and contracts). This is how links between
  tables are found, even though the files declare no keys.
- Dates as `2026-09-30`, amounts as plain numbers (no currency signs or thousands
  separators inside numeric columns). Korean or English column names both work.
- Save table CSV files as **UTF-8** (in Excel: "CSV UTF-8"). CP949, the older Korean Excel
  encoding, is read only for CSV files in a documents source.

**Documents**: HWP, HWPX (and HML/HWPML), PDF, DOCX, PPTX, XLS, XLSX, DOC (Word 97-2003),
CSV/TSV, Markdown, TXT and HTML. Clear headings help: the reader splits documents along
their headings, and concepts are found per section. Documents that define your codes and
statuses in words ("수납상태는 완납, 부분수납, 미수납, 연체 중 하나다") give the best
alignment with the tables.

- HWP (the binary format) and HWPX are both read. If an old HWP fails, save it as HWPX or
  PDF in Hangul.
- **An ontology you already have** goes into a documents source too: an Apache Ossie
  semantic model or ontology file (`.yaml`, `.yml`, `.json`), for example one exported from
  another tool or Ontology's own `ossie/ontology.yaml`. Its datasets, fields, metrics and
  relationships are imported as they are, as concepts and relations with the file's own
  wording as evidence. No model reads the file, so the import takes seconds and adds
  nothing that is not written in it. Keep such files in a source of their own: concepts
  are then matched only by name and synonym. Fields with the same name in several
  datasets (a shared key) become one concept linked to each dataset. Two more shapes are
  imported the same way: an OKF glossary (Markdown files whose header says `type: Business
  Term` or `Metric`; put the unzipped bundle in the folder) and a context graph export
  (`.json`, `schema_version: structured-context-source/...`) with tables, columns, joins,
  grains and node and edge types. Imported terms that name each other in their definitions
  ("bid rate = bid amount / estimated price") are linked, with the definition as evidence:
  a glossary does not arrive as a list of unconnected terms.
- `.doc` is read without extra tools, text and tables only (no images, text boxes or
  footnotes). Encrypted files fail with "save as .docx".
- A CSV in a documents source is read as one table section of at most 200 rows
  (`ONTOLOGY_DOC_TABLE_MAX_ROWS`). A CSV with real data belongs in a table source.

**Images and scans** (PNG, JPG/JPEG, WEBP, and scanned PDFs):

- Scan at **300 dpi**, upright, in colour or grey. Photos of screens or whiteboards work
  when they are sharp and taken straight on.
- OCR reads printed Korean and English text, numbers and simple tables. It does not read
  handwriting, very small or blurred print, or the meaning of a chart (it reads the axis
  labels and numbers, not the trend). Letters can be misread (`ID` sometimes becomes `D`).
- Optional: set `ONTOLOGY_VISION_MODEL=gemma4:e4b` in `.env` (and run
  `uv run onto setup`) to have a local vision model describe each image before its
  OCR text. This helps with charts and diagrams; it adds about 45 seconds per image.

### Add a source

Give each source a short name: lower-case letters, digits and `_` (documents may also use
`-`), for example `sales`, `sales-docs`. Three ways:

- **A folder on this computer** (best for many files; nothing is copied):
  `uv run onto source add ~/data/sales --name sales` for tables, and
  `uv run onto source add ~/data/policies --name sales-docs --kind documents` for
  documents. Add `--recursive` to include subfolders. In the web UI: **Sources → Add
  source → Folder**.
- **Upload** (best for a handful of files): **Sources → Add source → Upload**. The dialog
  lists each file with how it will be read and refuses the upload while an unsupported
  file is selected ("Remove N unsupported" removes them). Uploads are limited to 200 MB per
  request.
- **A database URL** (tables only; PostgreSQL, also MySQL and Snowflake when the engine
  has their driver): `uv run onto source add postgresql://user@host/dbname --name
  erp`, or **Sources → Add source → DB URL**. The database is read where it is; nothing is
  copied into Ontology.

Then build: `uv run onto build`, or **Build the ontology** on the Sources page. Export with
`uv run onto export` (the **Connect** page downloads the latest export).

### When to split sources

- Put tables and documents in **separate** sources: a source is either tables or documents.
- Split documents by **topic or department** when they use the same words differently
  (sales "계약" vs. purchasing "계약"): each documents source is aligned on its own, and
  you can rebuild or remove one without touching the others.
- Split very large document folders (hundreds of files) so that one failed file does not
  hold up the rest, and so that `build --source <name>` rebuilds only what changed.
- Keep tables that reference each other (customers, contracts, invoices) in **one**
  source: links between tables are found inside a source.

## 7. Reading the results

### Finding your way

The sidebar starts with the **project switcher**: the project you are looking at. Click it
to switch to another project, start a **New project** or open **All projects** (with
accounts on, only admins create projects, and owners also find the project's **Members**
and **Audit log** here). Below it are nine pages, flat, each for
the current project: **Overview**, **Sources**, **Ontology**, **Graph**, **Review** (with the number of
items waiting), **Playground**, **Evaluation**, **Connect** (outside agents) and **Settings**. The coloured **status badge** at the top right opens the **Status** page (service, backend, Postgres, models and kordoc; read-only), which is not in the sidebar; owners also find it as **Service status** on Settings. With accounts on (chapter 9), Settings and
**Users** are shown to admins only. The globe menu at the foot of the sidebar (with accounts on: the account menu, under your name) switches between English
and Korean.

### Ontology page

One searchable list of every concept. Each row has an **origin** badge:

- **structured**: a Term from your tables that no document matched.
- **document**: a concept found only in documents.
- **aligned**: a Term that a document concept was matched to. Open it to see what the
  documents add.

Click a concept to see its definition, its **synonyms** (names from the documents that
were folded into it, such as 고객 for Customers), its table columns, its **alignments**
(which document concepts point at it, with the verdict and the model's confidence), its
relations, and its **evidence**: the exact sentences, with the document and page. Record
IDs, numbers/dates and company names with a legal-form marker (only those: 주식회사, ㈜,
Inc., Ltd and similar; 한빛상사 is kept) never become synonyms; they are listed under the
synonyms as rejected. Search looks at names, synonyms and definitions; filters narrow by
origin and kind.

![Ontology page](screenshots/ontology.png)

### Graph

Three views, switched at the top left. **Explore** (the default) puts one concept in the middle
and shows only its neighbours: the most connected Term, or the concept a "Show in graph" link
points to. **Depth** 1-3 reaches neighbours of neighbours; a concept with more than 25
neighbours shows the 25 best connected and a **+N more** node that opens the rest. The
**Relations** chips choose which links to follow (document relations, related, broader /
narrower, foreign keys, *same* matches, evidence to the source documents); with only
broader / narrower on, the hierarchy is drawn top-down. Click a node for its card
(definition, synonyms, tables, the linked concepts per relation and the evidence documents);
double-click it, or press **Explore from here**, to move the center. **Back**, **Forward**
and **Start over** walk the visited concepts. Clicking a legend entry dims that kind (it
stays in place, faint) and lists it as a filter you can remove. **Find node** searches names
and synonyms. The address bar keeps the view, so a link opens the same picture
(`?focus=`, `?depth=`, `?rel=`, `?f=`). On a very large ontology, where the server sends only
the 1,500 best-connected nodes, Explore asks for each neighbourhood separately, so nothing
near the center is missing.

![Graph page, Explore view](screenshots/graph.png)

**Mind map** lays the whole ontology out as a tree from left to right. **Group by** picks
the tree: *source → kind → concept* (the default), *Term → linked concepts → documents*
(each Term with the concepts linked to it, alignment links first, and the documents that
ground each one), or *broader → narrower* (the is-a hierarchy, then the concepts in none).
Every branch shows how many concepts it holds; click it to open or close it, or use
**Expand all** and **Collapse all**. Two levels are open at first, and a branch with more
than 25 children shows 25 and a **+N more** item. The indented tree at the left is the same
tree: opening a branch there opens it on the map, and its filter box finds a concept and
opens its branch. Clicking a concept opens its card; **Explore from here** switches to
Explore around it. **Find node** opens the branch of the concept you pick. The legend dims
kinds here too. On a phone the tree opens from the tree button at the top (`?view=mindmap`,
`?group=source|term|isa`).

**3D map** shows the whole ontology at once as a 3D network (a 2D view is used when the
browser has no 3D support). Under **View**, the **Layer** switch shows everything, only the
tables' Terms (Structured), only the document concepts (Documents) or only what was matched
(Aligned); **Evidence** adds the source documents as nodes. Clicking a node opens its card
with **Neighbours only** and **Explore from here**. Moving dots on a link mean an accepted
*same* match.

### Playground

One conversation with one input box at the foot of the page. Type a question and press
Enter: the answer is written from the ontology (concepts, relations, rules, evidence) and
cites what it used. Before the first question the page lists example questions written from
this project's own ontology (its most connected classes, its metrics, its tables), and the
input hint names one of them. Chat answers about the latest revision only. Use it for
meanings, rules and how things connect ("연체는 언제 되나요?").

The page has three parts, like a developer console. The two buttons at the ends of the bar
above them hide and show the conversation list and the side panel; on a wide screen drag
the edge of either one to resize it (double-click the edge for the default width; the width
is remembered in this browser):

- **Conversations** (left). Everything you ask is kept. With accounts on a conversation is
  yours alone until you share it: **Share → Project members** lets every member of the
  project open it by its link and read it, while only you continue, rename or unshare it.
  Conversations other members shared are listed under yours. The **⋯** button of a
  conversation renames it, shares it with the project or stops sharing, copies its link and
  deletes it (deleting asks first: it cannot be undone).
- **The conversation** (middle). Your question is a tinted block on the right, the answer
  below it fills the column and is what you read first; its sources, and everything the
  search retrieved, are folded under it.
- **The side panel** (right). Click a citation number or a source and the concept opens
  here, beside the answer: its definition, synonyms, evidence and relations.

Questions about the rows of your tables (SQL) and queries over the ontology graph (SPARQL)
are not on this page. From a terminal, `uv run onto playground sql "질문" --source S` and
`uv run onto playground sparql --file q.rq` run them (chapter 8, "The same from a
terminal").

### Evaluation

The **Evaluation** page answers one question: how well does the ontology back the claims you
care about? You keep a list of *labelled claims* and run all of them in one go against the
latest revision.

**A claim** is one sentence a person has checked, with the answer the ontology *should* give:

- **Supported**: the evidence says so ("계약기간은 3년을 초과할 수 없다").
- **Contradicted**: the evidence says the opposite.
- **Not found**: the evidence does not settle it (the ontology says nothing about it).

**Build the list** at the foot of the page: type a claim (at most 500 characters), pick the
expected answer, add a note if you like, then **Add**. **Import JSON or CSV** takes a JSON
list of `{"claim": "...", "expected": "supported", "note": "..."}` or a CSV file whose first
row is `claim,expected,note`; duplicates are skipped and invalid rows are named. For the hanbit
sample project, **Load the hanbit sample (40 claims)** fills the list in one click (in a project
that registered the quickstart sample it loads that set's 20 claims instead).

![Evaluation page](screenshots/eval.png)

**Run it** with **Run evaluation** (needs a built ontology and at least one claim; one run at
a time). The card at the top shows progress, then the scores; the table below lists every
claim with the expected answer, what the check said and whether that was right. **Wrong**
and **Changed** filters narrow the table, and a click on a row shows the citations (the
quote and a short hash of its document) and the reason when nothing could be cited. Earlier
runs are listed under **Runs**; click one to look at it. Each score shows how it moved
since the previous run, and **Changed** marks claims whose answer differs from that run:
the quickest way to see what a new build or a model change did.

**What the numbers mean**

| Number | Meaning |
|---|---|
| Accuracy | Share of claims where the check gave the expected answer. |
| Precision of "supported" | Of the claims the check called supported, how many really are. Low means the ontology backs things it should not. |
| Recall of "supported" | Of the claims that should be supported, how many the check found. Low means evidence exists but is missed. |
| Made-up citations | Citations whose quote or document is not in the revision. It must be 0. |
| Model calls | Claims that reached the model; claims with no matching evidence do not, and a repeated run is served from the cache. |

Reading and running are open to everyone who may use the Playground for reading; adding,
importing, deleting and running need the **Editor** role. From a terminal:
`uv run onto eval add "..." --expect supported`, `eval import set.csv`, `eval sample [--set S]`,
`eval run --wait`, `eval runs`, `eval show <run-id>`.

### Exports

Each export is a folder `exports/r<revision>/`. Who uses which file:

| File | What it is | Who opens it |
|---|---|---|
| `ontology.ttl` (Turtle), `ontology.jsonld` (JSON-LD) | The full ontology in the W3C RDF/OWL standard | Ontology editors (Protégé), knowledge-graph databases, data catalogs |
| `ontology.graphml` | Nodes and links | Graph tools (Gephi, yEd), data scientists (networkx) |
| `ossie/` | Apache Ossie semantic model, ontology and mappings, with `validation.json` | Semantic-layer and BI tools that read Ossie |
| `okf/` | Open Knowledge Format: one Markdown page per concept, table and document, with `validation.json` | People (read it like a wiki), AI agents and knowledge bases |
| `report.md` | A one-page summary with counts and file hashes | You, and whoever reviews the result |
| `upstream/` | The engine's own exports per table source | NVIDIA Auto Ontology users |

`validation.json` says `"ok": true` when the bundle passed its checks. On the **Connect**
page, **Download latest revision** saves the files of the latest export as one zip (it
exports first when the latest revision has no export yet). From a terminal,
`uv run onto exports list`, `exports show <rev> [file]` and `exports zip <rev> --out F` do
the same for any revision.

The **Overview** has a **Trust** card: how far the concepts of the latest revision can be
trusted, as one bar with four levels: *Confirmed by a person*, *From a table*, *Model, quotes
verified* and *Model, unverified*. Agents can check one sentence against the evidence
themselves (`verify_claim`, below).

### Connect other agents

Your own AI assistants can read the ontology too: Claude Code, Claude Desktop, Cursor or a
script asks it questions ("what does 계약 mean, and where is that written?") through MCP or
a small REST API. By default they can only read; a token with the *propose* or *execute*
scope may also submit actions, under the rules of chapter 10. Each agent gets its own
token:

```bash
uv run onto agent tokens create claude-code      # copy the aok_... token it prints
claude mcp add --transport http ontology http://127.0.0.1:7800/mcp \
  --header "Authorization: Bearer <token>"
```

The token is shown only once. `agent tokens rotate <id>` gives a new one (the old one stops
working at once), `agent tokens revoke <id>` switches it off, and `agent usage` shows what
each agent asked. `--revision R` keeps an agent on one reviewed revision while you keep
building.

The web UI's **Connect** page does all of this without a terminal. It shows the MCP and
REST addresses with copy buttons, lists every token with its revision, expiry, last use and
call count, and creates, rotates or revokes one after a confirmation. Right after you create
or rotate a token it shows the token once, with ready-to-copy settings for Claude Code,
Claude Desktop / Cursor and curl already filled in. Below that are the last 30 days of
usage and the **Download latest revision** button. With accounts on (chapter 9), managing tokens needs the
editor role or higher, and a token stops working when the person who created it is disabled
or leaves the project. Every answer an agent gets says which revision it came from and
whether any source changed since (`basis`), and each concept says how far to trust it:
`confirmed` (a person decided it), `table` (from your data), `model_verified` (a model read
it and every quote was found in the document) or `model_unverified`, with the document's
title, fingerprint (`sha256`), page and quote. An agent can also check a statement before it
repeats it: `verify_claim` retrieves the matching concepts and their quotes and answers
`supported`, `contradicted`, `not_found` or `stale`, always with the stored quotes it rests
on; if the model's answer cannot be tied to a retrieved quote, the result is `not_found` with
a `reason`. It never writes, and `not_found` does not mean false. The project's route
(`POST /api/projects/<slug>/verify`, viewers and up, 10 a minute per person) offers the same
check. Agents with a `propose` token may also suggest a synonym, a definition or a conflict
(`propose_claim`, `report_conflict`): each needs quotes that really occur in your documents
(at least 12 characters each; a synonym must itself appear in one of its quotes), lands on
**Review → Agent proposals**, and changes nothing until a reviewer accepts it. A suggestion a
person rejected cannot be sent again. The README's
[Connect outside agents](../README.md#connect-outside-agents) has the details.

## 8. Operating a living ontology

The first build is the beginning. Your organisation keeps writing documents and changing
tables, and the models keep proposing; a person decides what becomes part of the shared
ontology. Ontology is built for that cycle:

```
add or change sources -> build changed sources -> review -> apply -> export
```

### The Overview

Once something is built, the start page (**Overview**, first in the sidebar) answers
"what is new, and what needs me?":

- **Operations notices** (at the top): decisions not applied yet (with **Apply**), changed
  sources, a build older than 7 days, an export older than the latest revision, a failed
  run. When there is no warning it is one line: "No warnings. Builds, sources and exports are
  fine." (Items waiting in the review inbox are listed separately, below.)
- **Needs your confirmation**: how many items wait in each review category, and the first
  five, which you can accept or reject right there.
- **Trust**: how far the concepts of the latest revision can be trusted, as one bar with
  four levels (*Confirmed by a person*, *From a table*, *Model, quotes verified*, *Model,
  unverified*).
- **Sources**: each source and whether it changed since its last build, in plain words
  ("3 files added, 1 changed", "the database schema changed"). **Build changed sources**
  rebuilds only those sources and keeps every other step (a resume build).

![Overview](screenshots/overview.png)

### Who confirms what

The models do the reading; they are good at it but not always right. Everything they are
not sure about waits on the **Review** page (the number next to **Review** in the
sidebar). The categories, in plain words:

| Tab | What waits | What your answer does |
|---|---|---|
| **Proposals** | The model thinks a document concept means the same as a table concept (for example 계약 = Contract), but the identity policy did not merge them on its own. | **Accept** merges them (or choose *related*, *narrower* or *broader* instead); **Reject** keeps them apart. |
| **Relations** | A document concept is related to, broader or narrower than a table concept (for example 계약ID is related to Contract). | **Accept** makes the relation confirmed (the table concept counts as aligned); **Reject** removes it. |
| **Unaligned** | Document concepts that match nothing in your tables (new ones first). | **Keep separate** keeps it as a concept of its own and stops listing it. |
| **Synonyms** | Names kept off a table concept's synonyms because they look like a column name, an ID or a number. | **Accept** makes the name a synonym; **Reject** keeps it off. |
| **Sources** | A source whose files or schema changed since its last build. | **Build changed sources**. |
| **Definitions** | Concepts whose definition says nothing yet. Nothing waits here, and the tab is not counted in the sidebar number. | Write one or two sentences and **Save definition**. **Draft with the model** fills the box with a first version made only from what the ontology already holds about the concept; edit it before saving. It warns when the ontology does not say what the concept means. The next apply puts your text in front of the concept's definitions. |
| **Agent proposals** | A synonym, a definition or a conflict an outside agent suggested (agents with a `propose` token), with the quotes it cites, the agent's name and the revision it saw. Counted in the sidebar number. | **Accept** a synonym or definition and the next apply uses it; **Accept** a conflict and the concept shows an open conflict, nothing else changes; **Reject** drops it. Nothing an agent suggests changes the ontology before you decide, and it is never used as evidence. |
| **Merged** | Document concepts the model merged into a table concept by itself. Nothing waits here, and the tab is not counted in the sidebar number. | **Reject** a wrong merge: the next apply takes it apart and removes the synonym it added. |

Each card shows the concept and its definition, the candidate, the model's confidence and
reasoning, and up to three sentences from the documents with the document and page. Use
the keyboard for long lists: `j`/`k` move, `a` accepts, `r` rejects. **Undo** removes a
decision. Your decision is recorded with your name (your email when you are signed in with
an account, the tailnet login when you come in over Tailscale, else `local`) and the time, and a later build never overrides it: the model is
not asked again about a concept a person decided.

![Review page](screenshots/review.png)

### Apply

Decisions do not change the ontology until you **apply** them. The banner on the Review
page (and the notice on the Overview) says how many wait; **Apply** writes a new revision
from them: no model call, under a second on the quickstart sample (about a minute on a
large ontology, estimate). With nothing pending (a decision undone meanwhile) it writes no
revision and says "Nothing to apply". The Overview's notice disappears once the new revision is written.
`uv run onto apply` does the same from a terminal.

On the **Ontology** page, the revision menu opens any earlier revision, and **Changed in
r{n}** lists what that revision added, changed, removed and merged. A concept's sheet says
whether a person accepted or rejected it, who and when, or that it is still a proposal.

### Run it on a schedule

Nobody has to press the buttons. A nightly cron entry (`crontab -e`) that builds what
changed and applies the decisions made during the day:

```bash
0 2 * * * cd /path/to/ontology && uv run onto build --resume && uv run onto apply
```

`build --resume` keeps every step whose inputs did not change, and `apply` writes no
revision when no decision waits, so a quiet night costs almost nothing. `build` exits 1 on
a partial run, so `apply` is skipped then. People keep reviewing during the day, in the
browser or with `uv run onto review list` and `review accept <id>`.

### The same from a terminal

Everything the web UI does has a command, for scripts and for people who prefer a terminal,
and some areas have a command only. Add `--json` to any of them for the same data the page
shows. Commands marked *service* need `uv run onto up`; the others read the local data and
work with it down.

| Area | Commands |
|---|---|
| Overview | `uv run onto ontology`, `ontology diff`, `ontology quality`, `review list`, `source freshness`, `runs` |
| Review | `uv run onto review list [--category C] [--page P]`, `review accept <id>` / `reject` / `acknowledge` / `undo`, `apply` |
| Sources | `uv run onto source add` / `list` / `rm`, `source freshness`, `samples list`, `samples load <set>`, `samples try [<set>]` *(service; the Try with sample data card)*, `demo --fast` |
| Build (Sources page) | `uv run onto build [--source S] [--resume]`, `runs`, `runs show <id>` *(service)*, `runs logs <id>`, `runs logs <id> --follow` *(service)*, `runs cancel <id>` *(service)* |
| Ontology | `uv run onto ontology revisions`, `ontology concepts [-q TEXT]`, `ontology concept <id>`, `ontology diff --from R --to R` |
| Graph | `uv run onto ontology graph [--layer L] [--out graph.json]` |
| Playground, SQL and SPARQL *(service; the page is chat only)* | `uv run onto playground chat "질문"`, `playground sql "질문" --source S`, `playground sparql --file q.rq` (`--examples` lists example queries), `playground index --rebuild` |
| Evaluation *(run needs the service)* | `uv run onto eval items`, `eval add "..." --expect supported`, `eval import set.json\|set.csv`, `eval remove <id>`, `eval sample [--set S]`, `eval run --wait`, `eval runs`, `eval show <run-id>` |
| Exports (Connect has a download button) | `uv run onto export`, `exports list`, `exports show <rev> [file]`, `exports get <rev> <file> --out F`, `exports zip <rev> --out F` |
| Status (header badge, Settings → Service status) | `uv run onto status`, `doctor`, `provider status` |
| Settings | `uv run onto settings show`, `settings test --chat-provider claude`, `settings set ... [--api-key-stdin]`, `settings restart --wait` *(service)* |
| Connect | `uv run onto agent tokens create <name> [--revision R] [--expires-days 30\|90] [--scope propose\|execute] [--action NAME]`, `agent tokens list`, `agent tokens rotate <id>`, `agent tokens revoke <id>`, `agent usage`, `skill export [-o F]` |
| Objects (terminal only) | `uv run onto object types [--status S]`, `object bind <type> [--key K] [--title T]`, `object list <type> [-q TEXT] [--filter col=value]`, `object get <type> <key>` (a type by table, label, `term-…` or `ot_…`) |
| Logic (terminal only) | `uv run onto logic list [--kind K] [--status S]`, `logic show <kind> <name>`, `logic validate -f F`, `logic apply -f F`, `logic test <name> --key K [--param p=v]` (or `-f F`), `logic activate <kind> <name>`, `logic retire <kind> <name>`, `logic extract [--wait]`, `logic candidates [--ready] [--status S]`, `logic accept <id> [-f F] [--note N]`, `logic reject <id> [--note N]` |
| Actions and approvals (terminal only) | `uv run onto action list [--type T]`, `action preview <name> <key> [--param p=v]`, `action run <name> <key> [--param p=v] [--yes] [--idempotency-key K] [--expect SHA]`, `action runs [--status S] [--action A] [--key K]`, `action approve <run>`, `action reject <run> [--note N]`, `action revert <run> [--force]` |
| Workflows (terminal only) | `uv run onto workflow list`, `workflow run <name> [--wait]`, `workflow runs [--status S] [--workflow W]`, `workflow show <run>`, `workflow cancel <run>` |
| Accounts | `uv run onto user create <email> [--admin]`, `user list`, `user disable\|enable <email>`, `user link <email> --purpose magic\|reset\|invite`, `member list`, `member add <email> --role R`, `member role <email> R`, `member remove <email>`, `audit` (chapter 9) |
| Projects | `uv run onto project list`, `project show [slug]`, `project create <slug> --name N`, `project rename <slug> [--name N] [--slug S]`, `project archive <slug>`, `project unarchive <slug>` |

Every command works on the default project unless you name another one before it:
`uv run onto -p contracts build` (or set `ONTOLOGY_PROJECT=contracts` once).

The API key is never a command-line argument: `settings set --api-key-stdin` reads it from
the terminal without showing it (or from a pipe, e.g. a password manager's output).

## 9. Sign-in and accounts

A local installation has no sign-in. With the default `ONTOLOGY_AUTH=off`, everyone who
can reach the service (this computer, and your tailnet if you set that up) may do
everything, and decisions are recorded as `local` or the tailnet login. When a team shares
one installation, its administrator sets `ONTOLOGY_AUTH=accounts` (the README's
[Accounts](../README.md#accounts) section has the setup). From then on everybody signs in
with their own account and gets a role in each project. This chapter is what each person
sees then; with accounts off none of it appears.

### Signing in

- **The first time**: open the invitation link your administrator sent you (by email, or
  passed on by hand). Type the password you want twice (at least 12 characters) and press
  **Set password and sign in**. An invitation link works once, for 7 days.
- **After that**: open the address of the installation. When you are signed out it shows
  **Sign in to Ontology**; enter your email and password and press **Sign in**. You
  land on the page you asked for.
- A sign-in lasts 12 hours (the administrator can change this with
  `ONTOLOGY_SESSION_HOURS`); then you sign in again.
- **Email me a sign-in link** appears on the sign-in page only when the installation can
  send mail (SMTP is configured). Type your email and press it: if the address has an
  account, a link arrives that works once, for 15 minutes. Opening it shows a **Continue to
  sign in** button; press it to sign in. The page never says whether an address has an
  account.
- Over Tailscale, on a hostname the administrator configured, your tailnet login signs you
  in as the user with the same email.

**Your password.** The account menu (your name, at the foot of the sidebar) has **Change password**:
type the current password and the new one twice. Your other sessions (other browsers and
devices) are signed out. Forgot it? Ask an administrator for a **password reset link**; it
works once, for 15 minutes, and setting a new password there signs you in and signs out
everywhere else. (An emailed sign-in link gets you in too, but changing the password
afterwards still asks for the current one.)

Too many wrong passwords in a short time (20 a minute from one address, or 5 for one email
from one address) and the page says "Too many attempts. Try again in N seconds." Wait a
minute and try again.

### Roles

Each person has a role per project. A project you are not a member of does not appear at
all: not in the project switcher, not on the Projects page.

| Role | Can |
|---|---|
| **Viewer** | Read everything in the project (Overview, Review list, Sources, Ontology, Graph, Objects and logic through the CLI), download exports and the agent skill, ask questions (chat; SQL and SPARQL through the CLI) and read the conversations, read the evaluation results, see computed values |
| **Reviewer** | Everything a viewer can, plus accept and reject review items (and undo) and **Apply** them, approve action runs that need a reviewer |
| **Editor** | Everything a reviewer can, plus add and remove sources, load samples, start and cancel builds and exports, manage agent tokens on **Connect**, delete conversations on **Playground**, edit the evaluation set and run evaluations on **Evaluation**, run actions (unless an action asks for a higher role), write drafts and activate functions, run workflows, extract logic from documents |
| **Owner** | Everything an editor can, plus rename and archive the project, manage its members, read its audit log, accept object types, activate actions and workflows, approve runs that need an owner, create *execute* agent tokens |
| **Admin** | Owner of every project, plus create projects, change **Settings** and restart, invite and manage users, read the whole audit log |

Buttons your role cannot use are disabled (with the reason on hover) or hidden, and pages
say so, for example "Your role (Viewer) can read the review items but not decide or apply
them." **Settings** and **Users** are in the sidebar for admins only. The server checks
every action again, so a hidden button is a convenience, not the protection.

The **account menu** shows your name and email, your role in the current project, **Change
password** and **Sign out**; admins also see an **Admin** badge and a link to **Users**.

### Members (owners)

An owner opens **Members** from the project switcher or from the Projects page
(`/ui/p/<project>/members`). It lists who can open the project, with their role.

- **Add a member**: type the email, pick the role, press **Add**. An owner can add only
  people who already have an account; for someone new, ask an administrator to invite them.
  When an administrator adds an unknown email, the account is created at once with an
  invitation link (emailed when mail is set up, otherwise shown to pass on yourself).
- **Change a role** in the member's role box; it applies at once.
- **Remove** a member after a confirmation: they can no longer open the project, and the
  agent tokens they created for it stop working.
- A project always keeps at least one owner: the last owner cannot be removed or demoted.

### Users and invitations (admins)

**Users** in the sidebar (`/ui/users`) lists every account of the installation: email,
name, state (Active, Invited, Disabled), last sign-in and projects.

1. Press **Invite user**, type the email (the name is optional) and tick **Administrator**
   if this person should manage settings, users and every project.
2. Press **Create invitation**. With mail set up the invitation is emailed; the link is
   also shown, to pass on yourself when no email arrives. It works once, for 7 days.
3. Add the person to projects as a member (above). Without a membership they see no
   project.

Per user you can **Make admin** / **Remove admin**, **Disable** / **Enable**, and **Create
sign-in link**: a sign-in link (15 minutes), a password reset link (15 minutes) or a new
invitation link (7 days). A new link of a kind replaces the earlier unused one. Disabling
an account signs the person out at once, cancels their unused links and stops the agent
tokens they created. The installation always keeps one active admin.

Treat these links like passwords: whoever has one can enter that account. Send them to the
person only, never to a shared channel or document.

The same from a terminal on the server (the CLI acts as an admin and is recorded as `cli`;
`onto --as <email> ...` records your email instead):

```bash
uv run onto user create colleague@example.com --name "Colleague"   # prints the invitation link
uv run onto user list
uv run onto user link colleague@example.com --purpose reset         # or magic, invite
uv run onto user disable colleague@example.com                      # enable undoes it
uv run onto -p contracts member add colleague@example.com --role reviewer
uv run onto -p contracts member list                                # role <email> R, remove <email>
```

### Audit log

Who did what, and when: sign-ins (and failed attempts), changes to users and members,
agent tokens, started and cancelled builds, exports and applies, review decisions and
undos, sources and samples, settings changes and restarts, and project changes, each with
the person, the project and the client address. Owners read their project's log from the
Members page (**Audit log**, `/ui/p/<project>/audit`); admins read everything under
**Users → Audit log** (`/ui/users/audit`). Filter by action and by email; **Load more**
fetches older entries. From a terminal: `uv run onto audit [--project P] [--user EMAIL]
[--action A]`.

## 10. An ontology that acts

The ontology so far describes your business. This chapter makes it do work: the rows of
your tables become **objects** you can open, your rules become **functions** that compute
values and yes/no checks, the changes people make become **actions** with preconditions and
approval, and recurring work becomes **workflows**. The principle is the same as for the
ontology itself: the system proposes, a person confirms, and only what is confirmed runs.

The web UI has no page for this chapter: you work with objects, functions, actions and
workflows from a terminal (`onto object`, `onto logic`, `onto action`, `onto workflow`,
`onto skill export`; the table in chapter 8 lists them) or through an outside agent over
MCP and REST (chapter 7, "Connect other agents").

Two promises hold throughout:

- **Your source data is never changed.** An action writes its values to Ontology's own
  edit layer, beside the source row. Reading an object shows the edited value on top, with
  the source value next to it, and every applied action can be reverted.
- **No code runs.** Functions and conditions are written in a small expression language
  that Ontology checks against your ontology before it saves anything. A definition
  that names a column the data does not have is refused (or marked broken later), never
  run on a guess.

The running example is the quickstart's billing policy (청구수납규정): article 6 says when
an invoice is overdue, article 7 what to do after 30, 60 and 90 days. The sample
definitions are in `samples/quickstart/logic/`: functions `미수금`, `연체일수`, `연체여부`
(and two on contracts), the action `독촉단계기록` (record a reminder stage; stage 4, a
termination review, needs an owner's approval) and the workflow `연체독촉` (every day at
02:00, go through the overdue invoices and record the stage their overdue days call for).

| Word | In plain language |
|---|---|
| **Object type** | A table read as a kind of thing, such as `invoices` as 청구 (invoice): which column identifies a row (the **key**) and which one names it (the **title**). |
| **Object** | One row of that table, read live from the source, with any edits made by actions on top. |
| **Function** | A formula on one object: a value (`미수금` = billed minus paid) or a yes/no check (`연체여부`). |
| **Action** | A change to one object with parameters, **preconditions** (must hold, or the action is refused), **effects** (the values it sets) and optional **approval**. |
| **Workflow** | Steps that go through objects on a schedule, after an action, or when someone runs it by hand (`onto workflow run`). |
| **Draft / Active / Retired / Broken** | A definition does nothing until it is activated. Broken means the ontology changed under it (a column disappeared); it stops running until it fits again. |

### Confirm object types

Each table of a built structured source becomes a **proposed object type**.
`uv run onto object types` lists them: the table, the proposed key (the primary key, or a
column named like `…ID` that is unique and never empty) with "unique on the source" once
Ontology checked it, the title column, and the columns. A title is proposed only from a
name-like column (`계약명`, `name`, `title` ...); when there is none the key is the title, so
an invoice is shown as `INV-20200003`.

`uv run onto object bind invoices` binds the type and makes it active: Ontology checks on
the source that the key really is unique and never empty, and refuses otherwise. To choose
another key or title, pass them: `onto object bind invoices --key 청구번호 --title 청구명`.
Binding needs the owner role (with accounts on, chapter 9).

An object type can be named in a definition, a command or an agent call by its **table**
(`invoices`, or `public.invoices`), its **label** (청구, any case), its name (`term-…`) or
its id (`ot_…`). The table name does not depend on the language the build labelled your
classes in, so the samples use it. A name that fits two types (two tables labelled the same)
is refused with the list of candidates; use the table then.

An active type becomes **broken** when its table or one of the columns it needs disappears
(from the latest build or from the source). It cannot be read while broken and recovers by
itself once the table and columns are back.

### Read an object

`uv run onto object types --status active` lists the active types; `onto object list
invoices -q INV --filter 수납상태=미납` shows a type's objects (search by key or title, and
column filters). `onto object get invoices INV-20200003` shows one object:

- **Values**: the source row. A value an action changed is marked as edited (who and when),
  with the source value beside it. A **conflict** means the source changed after the edit:
  both are shown, and the edit still wins until someone reverts it.
- **Operational properties**: values that exist only in the edit layer because an action
  declared them, such as `독촉단계` (reminder stage). They are not columns of the source.
- **Computed values**: every active function of this type, evaluated now (an error shows
  as such instead of a wrong number).
- **Links**: the objects this one points to and the ones that point to it (an invoice's
  contract, a contract's invoices).
- **Recent changes** and **actions**: the action runs on this object, and the active
  actions you may run on it.

### Write and test a function

A function is a YAML spec. `uv run onto logic validate -f file.yaml` checks it against your
ontology (**valid**, or the errors with their position). The quickstart's overdue days:

```yaml
kind: function
name: 연체일수
label: 연체일수
object_type: invoices
returns: number
expr: |
  if(수납상태 == "완납", 0, max(today() - (청구일 + 30), 0))
```

Expressions use column names or property labels (`청구일`, any case), links by the target
table or label (`contracts.계약명`, `count(invoices where 수납상태 != "완납")` on a
contract), `param.x` for parameters, arithmetic, comparisons, `and`/`or`/`not`, `x in [a, b]`,
`if(c, a, b)` and functions such as `today()`, `days_between`, `add_days`, `coalesce`,
`len`, `lower`, `min`/`max`, `count`/`sum` over a link, and other functions with `()`
(`연체일수() > 0`). A date minus a date is a number of days; a date plus a number is a date.
Empty values stay empty (a sum with an empty value is empty), so wrap them in `coalesce`.

`onto logic test 연체일수 --key INV-20200003` (or `-f file.yaml` for an unsaved spec)
evaluates the definition on objects you name: check a paid invoice, an unpaid one and one
without a payment amount. `onto logic apply -f samples/quickstart/logic/functions.yaml`
saves all five as drafts (a version each); `onto logic activate function 연체일수` makes one
count (functions: editor role); `onto logic show function 연체일수` lists its versions;
`onto logic retire function 연체일수` switches it off.

### Run an action with a preview

An action is defined the same way (`onto logic apply -f`, owners activate it). Then
`uv run onto action preview 독촉단계기록 INV-20200003 --param 단계=2` shows, before anything
is stored:

- **Preconditions**: each one with "holds" or "does not hold" and its message
  (`이미 완납된 청구서입니다.` for a paid invoice);
- **Changes**: every value it sets, the current value and what it **becomes**;
- whether it **Needs approval by a** reviewer or owner, or **Applies at once, no approval
  needed**, and how many mails it sends.

`onto action run 독촉단계기록 INV-20200003 --param 단계=2` applies it at once or asks for
approval, as the preview said. With `독촉단계기록`, stage 1 to 3 apply at once; stage 4
(`param.단계 >= 4`) waits for an owner. Running needs the role the action names (editor by
default). Retrying the same submit is safe: the terminal and agents can pass an idempotency
key that returns the first run.

### Approvals

Runs that wait for approval are listed by `uv run onto action runs --status
pending_approval`; `onto action approve <run>` or `onto action reject <run> --note N`
decides one.

- **Who may approve**: someone with the run's approval role or higher. With accounts on, the
  person who asked may not approve their own run (four-eyes rule); they may reject it to
  withdraw it. With accounts off there is one local user, so you approve your own runs.
- **Agents' proposals**: an agent with a *propose* token submits runs that always wait for a
  person. With accounts on, the person who created the token counts as the requester: they
  may withdraw the proposal but not approve it, so someone else looks at it. Agents
  themselves can never approve. A workflow's requests may be approved by the owner who
  activated the workflow.
- **Changed functions**: an action or workflow keeps the function versions it was activated
  with. When an editor changes such a function, the action goes back to draft ("Needs an
  owner") until an owner activates it again, and a waiting run fails with the reason;
  activating or retiring a function an active action uses is the owner's call.
- **When approved**, the preconditions are checked again on today's data and the action's
  current version. If one no longer holds, or the action was changed or retired meanwhile,
  the run becomes **Failed** with the reason instead of applying. The plan uses the date the
  run was submitted for, so approving after midnight does not fail on a "today" value. A change
  to who gets a notification (role membership) after the request fails the approval, because
  it changes what the approver saw.
- **Sealed preview**: a waiting run carries a short fingerprint. It covers exactly what you
  were shown: the effects and the notifications. If the data changed so that approving
  would do something else, the run fails with "The data changed after this was requested, so
  it was not applied" and nothing is written or sent; ask for it again to see the new
  preview. Runs requested before this seal existed are approved as before.
  `onto action run ... --expect <fingerprint>` refuses if the plan differs from the preview
  you saw.
- **Revert**: `onto action revert <run>` puts the values back (editor role, or the action's
  role if higher). If a later edit changed the same value, reverting is refused; an owner
  can force it with `--force`.

### Workflows

A workflow names a trigger, the objects to go through and the steps per object. The
quickstart's `연체독촉`:

```yaml
kind: workflow
name: 연체독촉
trigger:
  schedule: daily 02:00          # or hourly, weekly MON 09:00, on_action: <name>, manual: true
for_each:
  object_type: invoices
  where: 연체여부()
steps:
  - if: 연체일수() >= 90
    then:
      - if: coalesce(독촉단계, 0) < 4
        then:
          - action: 독촉단계기록
            params: {단계: "4"}
    # ... 60 and 30 days the same way (see samples/quickstart/logic/workflows.yaml)
```

- **Schedule**: the service checks every minute and fires each slot once, in the time zone
  `ONTOLOGY_TZ` (for example `Asia/Seoul`; default: the computer's). After downtime the
  latest missed slot runs once (if it is at most 6 hours old); older ones are not caught up.
  `ONTOLOGY_WORKFLOWS=off` in `.env` switches scheduled and after-action triggers off;
  `onto workflow list` then says so and workflows run only by hand.
- **Run now**: `onto workflow run 연체독촉 --wait` starts one by hand: an editor may run a
  workflow with `manual: true`, other workflows only an owner; one run at a time. A run
  notifies at most 500 recipients in all. `onto workflow show <run>` counts the objects that
  matched, completed, were skipped or failed, and the actions applied.
- **Pause and resume**: when an action step waits for approval, that object's steps pause
  (the run shows **Paused**) and continue after the decision: approved continues with the
  next step, rejected skips the object. Other objects are not held up.
- **Already waiting**: if the same action with the same parameters already waits for
  approval on an object (from yesterday's run, say), the workflow does not ask again; the
  object counts as **Already waiting** and today's run moves on.
- **Whose role**: a workflow acts with the role of the owner who activated it. With accounts
  on, if that person is disabled or no longer an owner, the workflow's runs fail with
  "an owner must activate it again" (troubleshooting below).

`onto workflow cancel <run>` stops a running workflow before its next object; actions already
waiting for approval stay in the approvals list.

### Extract logic from your documents

Writing definitions by hand is optional. `uv run onto logic extract --wait` (editor role) starts a
run, listed as **Extract logic** among `onto runs`, that gives the model the rules and procedures found in
your documents, with their quotes, and your object types, and asks it for functions, actions
and workflows. Every proposal is checked like a hand-written one.

The run costs model calls: one per batch of up to 12 rule or process concepts of a document
(at most 80 concepts per run). With a subscription that is part of your plan's usage; with
an API endpoint it is billed. Start it when the documents have changed, not every night.

The proposals wait in `uv run onto logic candidates`, each with the quotes it came from
(marked as found in the document or not):

- **Ready to use**: it validated. `onto logic accept <id>` saves it as a **draft**.
- **Needs an edit**: the errors say why, typically a column the data does not have (the
  policy speaks of a 지급기한, due date, the invoices table has none). Fix the definition
  in a file (for example derive the due date as `청구일 + 30`) and `onto logic accept <id>
  -f fixed.yaml`.
- `onto logic reject <id>` drops one.

Accepting never activates. Try the draft with `onto logic test`, then activate it. Run the
extraction again later and proposals already defined are skipped.

### Export a skill for agents

When your definitions are active, `uv run onto skill export -o ontology-skill.zip` writes a zip
an AI agent can load as an Agent Skill:

- `SKILL.md`: in English, what the skill is for, your object types (label, table, key,
  fields), functions, actions (parameters, preconditions, approval, agent policy),
  workflows, and the procedure an agent must follow (find the object, read it, compute with
  functions, preview, submit only when asked, never assume approval, report the run id);
- `mcp.json`: the connection to this server with `{{ONTOLOGY_URL}}` and `<token>` as
  placeholders. No token is ever in the zip: create one (on **Connect** or with `onto agent tokens create`) and fill it in;
- `definitions/`: the active definitions as YAML, ready for `onto logic apply -f`.

Exporting the same definitions again gives an identical file. What an agent may do still
depends on its token: **Read** changes nothing, **Propose** submits runs that wait for a
person, **Execute** (owners create it) runs actions whose agent policy allows it, under the
same approval rules.

## 11. When results look wrong

**Rebuild or resume?** `uv run onto build --resume` continues the last build and
keeps every step whose inputs did not change (files, kordoc and OCR availability, the
model). Use it after an interruption, a usage limit or after installing kordoc. A plain
`uv run onto build` runs every step again but reuses the stored results of
everything that did not change (documents, extracted chunks, judgments), so it makes model
calls only for what is new; it always saves a new revision. `build --source sales-docs`
rebuilds only that source (matching and the snapshot still cover all sources).

**A concept is missing.** Check the run sheet (or `uv run onto runs show <id>`) for skipped files (a warning names files
that need kordoc or the OCR models). Make sure the document defines the concept in words,
not only in a table or an image. A larger model finds more: switch provider (below).

**Two things were merged that should not be, or the opposite.** Alignment works in three
steps:

1. For each document concept that is an entity, a metric or an attribute (rules and
   processes are not matched), the five most similar Terms are picked by meaning
   (embeddings).
2. The model judges each pair: `same`, `broader` (the Term is wider: the concept is a part
   or kind of the Term), `narrower` (the Term is a part or kind of the concept), `related`,
   or `none`, with a confidence.
3. A strict rule decides: `same` is accepted only when the confidence is at least 0.90
   **and** one of the concept's names exactly equals a name of the Term (after ignoring
   case and spaces; English plurals count as singular). Record IDs (S037), numbers/dates
   and company names with a legal-form marker (주식회사 …) never count as a matching name
   and never become synonyms, and a concept named like one is never `same`. Otherwise it
   is kept as `related`, a suggestion you can review. So "계약" folds into the Contracts Term only if a name
   matches, and similar-sounding words never merge by accident.

If too little is matched, give the Term the business name: describe it in a document
("계약(Contracts)은 ...") or name the column the way people say it. If unrelated
documents pull concepts together, put them in separate documents sources.

**Switch provider.** `uv run onto provider use claude` (or `codex`, `ollama`,
`openai`), then restart with `uv run onto down && uv run onto up`, then
`uv run onto build`. `uv run onto provider test` checks the model first.

**Limits of small local models.** `qwen3:8b` on a laptop takes one to two minutes per
document chunk, finds fewer concepts, and its judgments are more often `related` than
`same`. That is safe (nothing is merged wrongly) but leaves more suggestions. Use it to
keep data local; use a subscription or a larger endpoint for the best ontology.

## 12. Troubleshooting

`uv run onto doctor` checks everything and prints a REMEDY column; `init` prints
`fix:` lines. The commands below are the ones doctor and init suggest, with a few extra
steps added (with `ONTOLOGY_LANG=ko` their messages are in Korean; the commands stay the
same).

| Symptom | Cause | What to type |
|---|---|---|
| `.env` WARN "missing: using the built-in defaults" | No settings file yet | `uv run onto init` |
| `init stopped: Postgres is not reachable`, or doctor `postgres` FAIL | The database is not running, Docker is not there to start it, or `.env` points elsewhere | Start Docker and run `uv run onto init` again (it starts the bundled Postgres); after a restart `uv run onto up` starts it again. With your own Postgres set `POSTGRES_HOST` / `POSTGRES_PORT` / `POSTGRES_USER` / `POSTGRES_PASSWORD` in `.env` |
| `note  Docker is not installed` / `Docker is installed but not running` | `init` needs Docker to start the bundled Postgres or Ollama | Follow the `fix:` line: open Docker Desktop or OrbStack, or `colima start` (Linux: `sudo systemctl start docker`); install Docker if it is missing. Then `uv run onto init` again |
| `note  another Postgres answers on port 5432 and refuses this login` | Another program's Postgres uses the port | Nothing: `init` starts its own on 55432 (or the next free port) and writes it into `.env`. To use that server instead, put its `POSTGRES_*` into `.env` |
| `init stopped: embeddings need Ollama` | No Ollama answers and Docker cannot start one | Start Docker and run `init` again, or install Ollama (https://ollama.com/download) and start it |
| Builds or embeddings are slow with the bundled Ollama (macOS) | Docker on macOS has no GPU, so Ollama in a container runs on the CPU | Install native Ollama and start it, `uv run onto down --containers`, remove `ollama` from `ONTOLOGY_COMPOSE_SERVICES` in `.env`, then `uv run onto setup` and `uv run onto up` |
| `up`: "containers ... need Docker, which is not running" | `init` started containers, and Docker is stopped (for example after a restart) | Start Docker, then `uv run onto up` |
| Your sources are gone after updating Ontology | Your checkout folder is not named `ontology`: the bundled database now uses a new Docker volume name, and the old data is in the old volume | `docker volume ls --filter name=ontology-pgdata` lists both; keep the old one or move its data as the [README](../README.md#the-database-volume-after-an-update) shows |
| doctor `database ontology` FAIL "missing", or `alembic` WARN | The catalog is not prepared | `uv run onto setup` |
| doctor `extension vector` FAIL | The Postgres server has no pgvector | `brew install pgvector` (or the `postgresql-17-pgvector` package), or let `init` start the bundled Postgres in Docker; then `uv run onto setup` |
| `setup`: permission denied to create database | The Postgres user cannot create databases | `ALTER USER <name> CREATEDB;` in `psql`, or create the `ontology` database yourself |
| `init stopped: the claude CLI is not logged in`, doctor `chat provider` FAIL | Not logged in as this user | `claude auth login` (or `codex login`), then `uv run onto init` again |
| doctor `chat provider` FAIL "install the claude CLI and log in" | The CLI is not installed, or `claude` on PATH is a wrapper | Install it; or set `ONTOLOGY_CLAUDE_BIN=/path/to/claude` (`ONTOLOGY_CODEX_BIN` for codex) in `.env` |
| `init stopped: the openai provider needs a base URL` | `--yes` with openai and no URL | Set `ONTOLOGY_OPENAI_BASE_URL` in `.env`, or run `init` without `--yes` |
| `init stopped: ... needs a chat model name` / `openai embeddings need a model name` | `--yes` with openai and no model | Pass `--chat-model`, or set `ONTOLOGY_OPENAI_CHAT_MODEL` / `ONTOLOGY_OPENAI_EMBED_MODEL` in `.env` |
| `warn  your shell sets KEY=..., which wins over .env` | A variable in your shell profile overrides `.env` | `unset KEY` and remove it from your shell profile |
| `init stopped during setup` | The line above it names the failing part | Fix that, then `uv run onto init` again (safe to repeat) |
| doctor `ollama` FAIL, or `note  Ollama is not answering` | Ollama is not running | `ollama serve` (install from https://ollama.com); with the bundled Ollama start Docker and run `uv run onto up` |
| doctor `ollama` FAIL "models missing", or chat model `openai/qwen3:8b` not found | The models or the alias are not pulled | `uv run onto setup` (or `setup --force-alias`) |
| doctor `model profile` FAIL/WARN | A provider value in `.env` is missing or not a known model | Set the `ONTOLOGY_OPENAI_*` / `_CLAUDE_*` / `_CODEX_*` values (see `.env.example`); for Ollama use an `openai/<name>` alias |
| doctor `chat endpoint` FAIL "not bare JSON: schema not enforced" | Ollama ignores the answer format | Keep `ONTOLOGY_OLLAMA_NO_THINK` on (the default) and upgrade Ollama |
| doctor `chat no-think` FAIL | The Ollama chat alias still "thinks" before answering | `uv run onto setup --force-alias` |
| doctor `chat endpoint` FAIL | The model did not answer the test call | `uv run onto provider test`, then the remedy it prints; for openai check `ONTOLOGY_OPENAI_BASE_URL` / `API_KEY` / `CHAT_MODEL` |
| doctor `embedding endpoint` FAIL | The embedding model is not reachable | Check `EMBED_*` / `ONTOLOGY_EMBED_PROVIDER` in `.env` and that Ollama is up |
| doctor `vector tables` FAIL "the embedder emits N dimensions" | You changed the embedding model after building | Restore the old embedding model, or remove every source (`uv run onto source rm <name>`) and empty the `vdb` vector tables, then build again |
| doctor `node` WARN | Node.js 20+ is missing | Install Node.js 20+ (only needed for HWP/PDF/DOCX/PPTX/XLSX documents) |
| doctor `kordoc` WARN, or build warns "N document(s) need kordoc and were skipped" | The document reader is not installed | `uv run onto tools install-kordoc`, then `uv run onto build --resume` |
| doctor `kordoc` WARN "installed with --omit-optional" | PDF and OCR support was left out | `uv run onto tools install-kordoc --force` |
| doctor `ocr models` WARN, or build warns "N image(s) or scanned PDF(s) need the OCR models" | The OCR models are not downloaded | `uv run onto tools install-kordoc`, then `uv run onto build --resume` |
| doctor `vision model` FAIL | `ONTOLOGY_VISION_MODEL` is set but Ollama is down or the model is not pulled | `ollama serve`, then `uv run onto setup` |
| doctor `port ...` FAIL "in use", or `up` says a port is in use | Another program uses 7800 or 3101 | Stop it, or set `ONTOLOGY_PORT` / `BACKEND_PORT` in `.env` (for example 7820 and 3121) |
| doctor `upstream connections` WARN "database gone", or ingest fails with `PoolTimeout` | A leftover connection points at a deleted database | `uv run onto tools prune-connections` (with the services up) |
| doctor `upstream connections` WARN "no source in this checkout" | Another copy of Ontology shares the database server | Nothing, if that copy is in use; otherwise `uv run onto tools prune-connections --include-unowned` |
| Results did not change after you changed a prompt, the model behind the same name (for example `ollama pull` of a newer `qwen3:8b`) or the provider's own settings | The service replays an answer when exactly the same request comes again (the cache is keyed by the full request, not by what the model would say now) | `uv run onto build --no-cache` for one fresh build, or `uv run onto tools clear-llm-cache` and build again. `ONTOLOGY_LLM_CACHE=off` in `.env` turns the cache off |
| `demo stopped: source ... was kept` | A source with a sample name holds other data | `uv run onto demo --replace` (deletes that source's database), or remove it with `uv run onto source rm <name>` |
| Build calls fail with 429 `usage_limit` | Your Claude or ChatGPT plan limit is reached | Wait for the reset, then `uv run onto demo --resume` (or `build --resume`); or switch provider |
| A document fails with `DOC_PARSE_FAILED` or `DOC_ENCRYPTED` | An unreadable or protected `.doc` | Save it as `.docx` and add it again |
| A document fails with `FILE_TOO_LARGE` | Over 50 MB of text (`ONTOLOGY_DOC_MAX_BYTES`) | Split the file, or raise the limit in `.env` |
| `/ui/` answers 503 `ui_not_built` | The web UI files are missing (a source archive) | `uv run onto tools build-ui` (needs Node and pnpm) |
| A build seems stuck | Local models are slow | `uv run onto runs` shows the step and chunk counts; logs are in `data/logs/` |
| "Wrong email or password." or "Too many attempts. Try again in N seconds." (accounts on) | A typo, or too many failed attempts within a minute (HTTP 429) | Wait a minute and try again; if you forgot the password, ask an administrator for a reset link |
| The sign-in page keeps coming back | The sign-in expired (after 12 hours by default), or the browser blocks cookies (some private windows) | Sign in again; allow cookies for the site |
| "That sign-in link is invalid, used or expired." | Links work once: sign-in and reset links for 15 minutes, invitations for 7 days; a newer link replaces an older one | Ask for a new link (an administrator: **Users → Create sign-in link**, or `uv run onto user link <email> --purpose reset`) |
| No **Email me a sign-in link** on the sign-in page | The installation has no outgoing mail (`ONTOLOGY_SMTP_*`) | Sign in with the password, or get a link from an administrator |
| A project is missing, or "You are not in any project yet" | You are not a member of it | Ask its owner or an administrator to add you (**Members**) |
| A button is greyed out, or "Your role (...) cannot do this" / "You do not have permission (...)" | Your role in this project does not include that action (chapter 9, Roles) | Ask a project owner for a higher role |
| "A precondition does not hold: ..." (`precondition_failed`) when running or approving an action | The object does not meet the action's precondition now (for example the invoice was paid meanwhile) | Usually right: read the object's values with `onto object get <type> <key>`. An approval that hits it turns the run **Failed**; submit again once the object qualifies |
| "The object changed while the action ran. Try again." (`object_busy`) | Someone or a workflow changed the same object at the same moment | Run it again |
| `ambiguous_object_type` with a list of candidates | The name fits two object types (two tables with the same label) | Name the type by its table (`invoices`, `public.invoices`) or by `term-…` |
| A definition shows **Broken** with a reason | A build or source change removed a column, link or object type it uses, or a function or action it uses is no longer active | When the column comes back it recovers by itself; otherwise fix the definition, `onto logic apply -f` it and `onto logic activate` it again |
| An object type shows **Broken** | Its table or key/title column is gone from the latest build or the source | Bring the table back and rebuild, or choose another key with `onto object bind <type> --key K --title T` |
| Workflow runs fail with "..., who activated workflow ..., is no longer an owner of the project: an owner must activate it again" (or "is not an active user") | Accounts on: the owner who activated the workflow was disabled or lost the owner role, and a workflow acts with its activator's role | An owner runs `onto logic retire workflow <name>` and then `onto logic activate workflow <name>`, or just activates it again (on an already active workflow it records the owner as the new activator) |
| Scheduled workflows never run | `ONTOLOGY_WORKFLOWS=off` (`onto workflow list` says so), the service was down for more than 6 hours, the workflow is not active, or the time zone is not the one you expect | Set `ONTOLOGY_WORKFLOWS=on` (or remove it) and `ONTOLOGY_TZ=Asia/Seoul` in `.env`, then `uv run onto down && uv run onto up`; meanwhile `onto workflow run <name>` |

## 13. FAQ

**Is my data private?** With Ollama for chat and embeddings, nothing leaves your computer:
the services listen only on 127.0.0.1 and reject other machines. With a Claude or ChatGPT
subscription or an API, the prompts (table and column names, a few sample values, document
text) go to that provider under your account's terms. Ontology never sends or logs your
login tokens (for codex it only links your `auth.json` into a private folder and copies a
refreshed token back).

**Can I open it from my laptop?** Yes, from devices on your own Tailscale network: run
`tailscale serve --bg --https=8444 http://127.0.0.1:7800` on the computer that runs
Ontology, set `ONTOLOGY_TAILSCALE_HOSTS` (and optionally
`ONTOLOGY_TAILSCALE_LOGINS`) in `.env`, and restart with `down && up`. The README's
"Remote access over Tailscale" section has the details. With accounts on, your tailnet login
signs you in as the user with the same email. Never use `tailscale funnel`, which
would put it on the public internet.

**Can several people work in one installation?** Yes. Run it on one computer that everyone
reaches (over Tailscale, or behind a gateway the administrator sets up), switch accounts on
(`ONTOLOGY_AUTH=accounts`) and invite people with a role per project (chapter 9). Members
of a project see the same sources and ontology; one person's accept, reject or apply changes
it for everyone, and one build, export or apply runs at a time across the installation.

**Can I change the model or enter an API key from my laptop?** Yes: open **Settings** in
the web UI (also over Tailscale; with accounts on, admins only). The key is sent once to the computer that runs
Ontology, written only to its `.env` (readable by its owner alone) and never shown,
logged or sent back. The service and the engine must restart to use another model; the
page does that for you (**Save and restart**) or tells you to run
`uv run onto restart`. If you switch to an embedding model with another dimension,
the page asks first: a build cannot re-embed while the old vectors exist, so you then remove
every source (`uv run onto source rm <name> --drop-db`) and add it again, or keep
the previous model (see the troubleshooting table, "vector tables").

**What does it cost?** The software is free (MIT licence). Ollama is free. A subscription
build counts against your plan's usage limits; the full hanbit sample makes
about 520 model calls. An API is billed by your provider.

**How long does it take?** See the table in section 4. Rule of thumb: count the document
chunks (`demo` and the run sheet show them); a local `qwen3:8b` takes one to two minutes
per chunk, a subscription about 6 seconds (at most two calls run at once). Tables add little: compiling the 11 hanbit tables
took 97 seconds with Claude.

**Can I work offline?** Yes, with Ollama for chat and embeddings, after `init` has
downloaded the models and kordoc once. kordoc always runs offline; only
`tools install-kordoc` uses the network.

**Korean and English mixed?** Yes. Column names, documents and questions can be in either
language or both. Concept names stay in the language of the source (Korean names stay
Korean in the exports). The web UI and the onboarding commands speak English and Korean:
the globe menu at the foot of the sidebar (with accounts on: the account menu) switches the UI, and `ONTOLOGY_LANG=ko` (or a Korean
system locale) switches the commands.

**Large files?** Tables of hundreds of thousands of rows are fine: rows are loaded into
Postgres and only the structure and a few samples go to the model. Documents cost time per
chunk (about 1,200 tokens, roughly a page); a 300-page manual is about 300 chunks. Split
very large folders into several sources. Native text documents are capped at 50 MB.

**HWP binary or HWPX?** Both are read through kordoc. HWPX (the newer XML format, the
default in recent Hangul versions) is the safer choice; if an old binary HWP fails, open
it in Hangul and save it as HWPX or PDF.

**Where are my files kept?** The registered folders are read in place. Ontology keeps
its own data in `data/` (sources, runs, extracted concepts, snapshots) and the exports in
`exports/`, both inside the project folder. Tables are loaded into Postgres databases named
`ontology_src_<source>`. `uv run onto source rm <name> --drop-db` removes a
source and its database.
