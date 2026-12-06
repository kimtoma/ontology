# Roadmap

Ontology is growing from a tool one person runs on a laptop into a platform an organization
can run on its own servers: who may see which data, which model may read it, who approves what
goes live, and how people sign in. Five phases shipped on 2026-12-05 and 2026-12-06. Each was
folded into a page that already existed, and each is off by default: an installation that
changes no setting behaves as before.

## Principles

- **No new pages.** A feature goes into the pages people already use: sources, revisions,
  settings and users.
- **No new concepts.** The ontology itself is the glossary, so there is no separate catalog to
  maintain. An agent token follows its creator instead of getting a permission model of its own.
- **Off means unchanged.** Every setting below is off or unset by default. With it off, routes,
  commands and stored data behave exactly as before.
- **Closed by default.** A source whose grade nobody confirmed counts as Restricted. A request
  with no allowed model is refused with the reason, never silently sent to another model.

## The five phases

| Phase | What it adds | Where it lives | Setting | Status |
|---|---|---|---|---|
| 1. Data grades | Every source is labelled Public, Internal, Confidential or Restricted; detection proposes, an owner confirms | Sources page, `onto source grade` | `ONTOLOGY_DATA_GRADES=1` | shipped 2026-12-05 |
| 2. Model routing by grade | Data above a limit goes only to an in-house model | Settings, Status | `ONTOLOGY_EXTERNAL_MAX_GRADE`, `ONTOLOGY_INTERNAL_CHAT_MODEL` | shipped 2026-12-05 |
| 3. Publish approval and restore | A new revision stays a candidate until an owner publishes it; an earlier one can be restored | Ontology page, project dialog | per project, `onto project approval` | shipped 2026-12-05 |
| 4. Column summaries and lineage | Per-column summaries and the origin of each table in the source panel | Sources side panel, `onto source profile` | `ONTOLOGY_DATA_GRADES=1` | shipped 2026-12-06 |
| 5. Single sign-on, clearance and offline install | OpenID Connect or SAML 2.0 sign-in; each user may read up to a grade; an install bundle for servers with no internet | Login page, Users and Members pages, `install.sh` | `ONTOLOGY_SSO`, `ONTOLOGY_SSO_DOMAINS`, `ONTOLOGY_PASSWORD_LOGIN`; clearance is active when `ONTOLOGY_DATA_GRADES=1` with `ONTOLOGY_AUTH=accounts` | shipped 2026-12-06 |

### Phase 1: data grades

- Four grades: Public, Internal, Confidential, Restricted (`O`, `S`, `C`, `R`).
- Every build checks files (column names and a sample of values), databases (column names
  only, no rows) and documents (their text), and stores only names, grades and rule keys.
- Detection is a proposal. Until an owner confirms a grade the source counts as Restricted, and
  a source that could not be checked stays Restricted.
- Each revision records the grades its sources had; a later, higher detection raises a warning.

See [Data grades](../README.md#data-grades).

### Phase 2: model routing by data grade

- `ONTOLOGY_EXTERNAL_MAX_GRADE` sets the highest grade the external chat model may see; what is
  above it goes to an in-house model (Ollama or any OpenAI-compatible address).
- Builds, Playground questions, definition drafts, claim checks and evaluation runs are covered.
- With no in-house model the request is refused (403 `model_not_allowed`), and an external
  embedding address is refused for data above the limit. Refusals are audited as `model.refused`.
- Settings, Status and `onto doctor` show the limit and what to fix.

See [Model routing by data grade](../README.md#model-routing-by-data-grade).

### Phase 3: publish approval and restore

- Per project. With approval on, agents, exports and the Playground read the published
  revision while a new build waits as a candidate.
- An owner publishes exactly the candidate that was reviewed; the person who started a run
  cannot publish its revision, so a second owner is needed.
- Restore makes a previously published revision live again; it moves the pointer only.
- The Ontology page shows the evaluation scores of candidate and published revision side by side.

See [Publish approval and restore](../README.md#publish-approval-and-restore).

### Phase 4: column summaries and lineage

- The source side panel lists each column's type, empty share, distinct count and a value
  summary, where each table came from and which concepts use it.
- Values are masked for personal-data columns and shown only once the source's grade is
  confirmed Public or Internal; database sources show lineage only and no row is read.
- `onto source profile <name>` prints the same answer.

See [Column summaries and lineage](../README.md#column-summaries-and-lineage).

### Phase 5: single sign-on, clearance and offline install

- OpenID Connect or SAML 2.0, one identity provider at a time. The provider proves who the
  person is; accounts, roles and clearance stay in Ontology.
- A first sign-in creates an account only for listed e-mail domains (no project, clearance
  Public); administrators are never linked automatically.
- `ONTOLOGY_PASSWORD_LOGIN=off` leaves SSO as the only sign-in; the server's CLI remains the
  way back in if the provider is down.
- Each user has a clearance, the highest grade they may read, enforced per project. A project's
  grade also counts sources deleted but still held by a retained revision.
- Confirming a source's grade needs a clearance at least as high as both its current grade and
  the new one, so an unconfirmed source can be classified only by someone cleared for
  Restricted, or from the server's CLI.
- Agent and MCP tokens follow their creator's clearance. New users start at Public, and
  existing users become Restricted on upgrade so nobody loses access.
- An offline bundle for Linux x86_64 installs the application with no network; `onto doctor`
  checks the result.

See [Single sign-on](../README.md#single-sign-on), [Clearance](../README.md#clearance) and
[Offline (air-gapped) install](../README.md#offline-air-gapped-install).

## Known limits

- Clearance is per project, not per item: a user cleared for a project's grade reads all of it.
- Single sign-on has no IdP-initiated sign-in, no single logout, no mapping of IdP groups to
  projects or clearance, one identity provider at a time, and no encrypted SAML assertions.
- The Entra ID and Okta examples in the README are written from the standards and were
  exercised only against Keycloak.
- The offline bundle is Linux x86_64 only. It brings no PostgreSQL and no model server. It was
  verified in an emulated x86_64 container, not on a physical x86_64 server.
- Lineage for database sources is Postgres only; MySQL and Snowflake sources have none yet.

## Candidates for what comes next

Not committed, and the order is undecided.

- **Built-in schedule per project.** A build that rebuilds only what changed exists; today an
  external scheduler such as cron starts `onto build`.
- **Editing the ontology directly.** Adding, renaming and deleting classes and relations; today
  people only review what the machine proposed.
- **Computing metrics and running rules from their definitions.**
- **Row-level permissions that follow the source system.** Today the limit is a grade per
  project.
- **Scheduled publishing.** Publishing a candidate at an agreed time.
