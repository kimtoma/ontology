# Invariants

Thirteen properties Ontology relies on, where the code enforces them, and how they are
checked. The checks live in `tests/property/` (Hypothesis; `HYPOTHESIS_PROFILE=default`
runs about 100 examples per property, `thorough` about 2000):

```bash
uv run pytest tests/property -q                                # default profile
HYPOTHESIS_PROFILE=thorough uv run pytest tests/property -q    # a much harder search
ONTOLOGY_CROSSHAIR=1 uv run pytest tests/property/test_crosshair.py -q   # CrossHair (~40 s)
```

No property test connects to Postgres or starts a service: they use temporary SQLite
stores, FastAPI `TestClient`, fakes and pure functions.

| # | Invariant | Result |
|---|-----------|--------|
| 1 | Database names | holds; ambiguous names fixed at creation (existing names unchanged) |
| 2 | Revisions 1..n | holds |
| 3 | Review decide/undo | holds, with documented metadata drift after undo |
| 4 | Viewer cannot write | holds |
| 5 | export.json ownership | holds |
| 6 | Sessions | holds; `create_session` now refuses a disabled user |
| 7 | Path traversal | holds; counterexample (500 on Unicode/oversized revision) fixed |
| 8 | .env writes | holds; two counterexamples fixed |
| 9 | `free_port` range | counterexample fixed |
| 10 | Expression evaluator | holds |
| 11 | Alignment normalization | counterexample (`norm_alias`) fixed |
| 12 | Approval | holds; no payload SHA-256 freeze exists |
| 13 | Agent proposals | holds; never change the ontology without a person's decision, never evidence |

Commits are on branch `quality`; fixes reference the property that found them.

## 1. Ontology only names `ontology` or `ontology_src_<a-z0-9_>` databases (<= 63 bytes)

- **Statement**: every database Ontology creates, loads or drops matches
  `ontology(_src_[a-z0-9_]+)?` and is at most 63 bytes (Postgres truncates longer
  identifiers, which could address another database). The catalog database is never an
  `ontology_src_*` name, and a source database is never the catalog.
- **Enforced**: `ontology/config.py:185` `validate_pg_database_name`,
  `:204` `validate_catalog_database_name`, `:217` `assert_source_database`,
  `:174` `source_database_name`; called before every DDL at
  `ontology/engine/pg.py:56` (`setup_database`, CREATE),
  `ontology/structured/loaders.py:534` (`ensure_database`, CREATE),
  `ontology/structured/remove.py:204` and `:336` (DROP).
- **Checked**: `tests/property/test_inv_db_names.py`: Hypothesis against the oracle
  `re.fullmatch(r"ontology(_src_[a-z0-9_]+)?", s) and len(s.encode()) <= 63`; an
  exhaustive check of every tail of up to 4 characters over `_sa0Aé\n-` after `ontology`
  and `ontology_src` (>9000 names); every valid (slug, source name) maps to a valid name, and distinct pairs allowed at creation map to distinct names;
  a static AST scan of `ontology/` that every function holding `CREATE DATABASE` /
  `DROP DATABASE` SQL calls `validate_pg_database_name` or `assert_source_database`
  (finds the four sites above). CrossHair:
  `uv run crosshair check --analysis_kind=asserts --per_condition_timeout=20 --per_path_timeout=2 tests/property/crosshair_targets.py`
  (target `db_name_rule`).
- **Result**: holds. CrossHair found no counterexample (exit 0, 41 s for all targets), but
  it is weak here: a deliberately wrong oracle without the 63-byte bound was *not*
  falsified within 90 s (it needs a 64+ character string through a regex), so the
  Hypothesis and exhaustive checks carry this invariant.
- **Counterexample (fixed at creation; existing names unchanged)**: `source_database_name`
  was not injective, because the `__` separator could also occur inside a slug (`-`
  becomes `_`) and a source name: `("cd__ef", "ab")` and `("ef", "ab--cd")` both gave
  `ontology_src_ab__cd__ef`; `("_x", "ab")` equalled `("x", "ab-")`; the default
  project's `ab__x` equalled project `ab`'s `x`. The mapping is unchanged (changing it
  would rename existing databases). Instead new names follow stricter rules:
  `ontology/structured/pipeline.py` `validate_source_name` (create paths only:
  `add_source`, `web/api.py` `validate_name`) refuses a name with `__` or a leading or
  trailing `_`, and `ontology/store/db.py` `validate_new_slug` (`create_project`, a
  rename to a different slug, `web/projects.py` `_slug`) refuses `--` and a trailing `-`.
  Rows are never re-validated on load and resending a project's unchanged slug passes, so
  existing sources and projects keep working. Under these rules the mapping is injective
  over (slug, name) (`test_source_database_names_are_injective_under_the_creation_rules`,
  with the three former counterexamples as explicit examples). The registration guard
  stays for rows created before the rule and for renames:
  `ontology/structured/pipeline.py` `add_source` refuses a database that any source of
  any project already uses (`test_registration_refuses_a_colliding_database`).

## 2. A project's revisions are 1..n with no gap

- **Statement**: in every project, the snapshot revisions are exactly `1..n` after `n`
  saves, independently of other projects and of concurrent saves.
- **Enforced**: `ontology/store/db.py:1985` `save_snapshot` (`max + 1` inside a
  `BEGIN IMMEDIATE` transaction, `:2004`).
- **Checked**: `tests/property/test_inv_revisions.py`: a `RuleBasedStateMachine` over a
  temporary SQLite store with the default project and two others; rules save in one
  project or race 2-6 saves in threads behind a barrier; the invariant compares
  `list_snapshots` and `latest_revision` with the model after every step.
- **Result**: holds.

## 3. Review decide/undo

- **Statement**: undo restores the review listing as it was before the decision; undo of
  an item without a decision returns False and writes no audit row; every successful decide
  or undo writes exactly one audit row; a refused decide writes nothing and changes nothing.
- **Enforced**: `ontology/web/review.py:466` (`Inbox.decide`), `:581` (`Inbox.undo`),
  `:597` (`decide_item`, audit at `:655`), `:662` (`undo_item`: False without an audit
  row at `:666`, audit at `:672`); `ontology/store/decisions.py:121` (`put`, one decision
  per subject), `:174` (`delete`, True only when a row went); `ontology/logic/candidates.py:113`
  / `:177`; `ontology/objects/service.py:369` / `:382`; routes
  `ontology/web/api.py:1032` / `:1063`.
- **Checked**: `tests/property/test_inv_review.py`: a state machine over a freshly seeded
  temporary SQLite store per example with one item in every category (`al:`, `ax:`,
  `fold:`, `un:`, `alias:`, `ob:`, `lg:`), real audit rows; plus deterministic
  decide-then-undo per category.
- **Result**: holds, except for these fields, which undo does not restore
  (pinned in `test_decide_then_undo_each_category`; current design, not treated as bugs):
  an object type accepted and undone keeps a new `updated_at`, `key_checked` and the
  columns re-read in table order (reject + undo: only `updated_at`); a logic candidate
  accepted and undone leaves its draft *retired* (`candidates.undo` retires rather than
  deletes), so the listing shows `existing: {status: retired, version: 1}`.

## 4. A viewer cannot write

- **Statement**: a project viewer gets no 2xx (and no 5xx) from any route that writes
  (POST/PUT/PATCH/DELETE), other than the sign-in routes and the read-only computations a
  viewer is allowed; a role has a permission exactly when it ranks at least as high as the
  permission's weakest role.
- **Enforced**: `ontology/web/projects.py:78` (`ROLE_ORDER`), `:83`
  (`PROJECT_PERMISSIONS`), `:125` (`role_permissions`), `:133` (`role_allows`), `:185`
  (`ProjectContext.require`), `:254` (`require_installation`), `:353`/`:362` (project
  dependencies).
- **Checked**: `tests/property/test_inv_permissions.py`: an independently written
  rank/weakest-role table against every role x permission; Hypothesis over arbitrary
  role/permission strings for `ProjectContext.can`; a sweep of all 87 write routes
  (107 requests, path parameters filled with existing ids, `{}` and escalation bodies such
  as `role: owner`, `is_admin: true`) as a signed-in viewer with accounts on, and a check
  that nothing changed afterwards. Network connects and subprocesses are blocked during
  the sweep. Exclusions, with reasons in the file: `/api/auth/*` sign-in routes, and the
  viewer-allowed `playground` / `logic validate|test|call` / `actions preview` routes
  (cross-checked against `tests/test_permissions.py`). With `role_allows` patched to
  always allow, the sweep fails, so it detects a regression.
- **Result**: holds (403 x88, 401 x5, 404 x11, 405 x3, 400 x3). Policy note: a viewer may
  `POST /playground/index`, which builds the derived embedding index.

## 5. An export folder is replaced only when it holds the exporter's own files

- **Statement**: `check_replaceable` accepts a folder only when every entry under it is a
  file its `export.json` lists with the recorded sha256 (listed files that were deleted are
  fine); a foreign or edited file, an extra directory, a symlink, or a marker without a
  clean file list or hashes refuses; the check never changes the folder.
- **Enforced**: `ontology/engine/export_job.py:213` `check_replaceable`, `:161`
  `_listed_files`, `:176` `_unlisted`, `:197` `_changed`.
- **Checked**: `tests/property/test_inv_export_ownership.py` (random trees and changes,
  with a tree snapshot before/after); `tests/property/test_props_misc.py`
  (`_listed_files` returns only clean relative paths).
- **Result**: holds.

## 6. Sessions

- **Statement**: `lookup_session` returns a user only for the raw id of a session that
  was created, is not revoked, has not reached `expires_at`, and whose user is enabled;
  never for the stored hash, an altered or unknown id. Only hashes are stored.
- **Enforced**: `ontology/store/accounts.py:312` (`create_session`), `:351`
  (`lookup_session`: hash `:357`, expiry `:369`, disabled check `:372`), `:392`
  (`revoke_session`), `:404` (`revoke_all_for_user`), `:262`-`:272` (`disable` deletes
  the user's sessions).
- **Checked**: `tests/property/test_inv_sessions.py`: a state machine with a fake clock
  (create user, login, logout, revoke all, advance time and to `expires_at` -1/0/+1 ms,
  disable, enable, purge), checking every known and forged id after each step and that
  the `sessions` table never holds a raw id; plus an exact-boundary test.
- **Result**: holds. The former defence-in-depth gap (`create_session` wrote a row for a
  disabled user, which would have worked once the user was enabled again) is closed:
  `create_session` inserts with `INSERT ... SELECT ... FROM users WHERE id = ? AND
  disabled_at IS NULL` and raises `AccountError("user_disabled")` when no row went in
  (also for an unknown id), so a `disable` racing a sign-in cannot slip between a check
  and the insert. `ontology/web/auth.py` `start_session` turns that into None and the
  sign-in routes answer exactly as for a failure (password: 401 `invalid_credentials`;
  magic link / invite: `invalid_token`), so no user is enumerated. Pinned by the state
  machine (a disabled user's login is refused), `test_create_session_loses_a_race_with_disable`
  and `test_a_user_disabled_during_sign_in_gets_the_invalid_credentials_answer`.

## 7. No request path reaches a file outside its root

- **Statement**: `/ui/{path}` serves only files of the UI bundle (or the SPA index) and
  `/api/exports/{rev}/{path}` only files inside that revision folder, for any `..`,
  `%2e`, NUL, backslash, absolute or symlinked path; errors are 400/404, never 500.
- **Enforced**: `ontology/web/api.py:1662` `_export_path_ok`, `:1189`
  `download_export` (resolve + `is_relative_to`), `:1635` `_export_dir`, `:1978` `_ui`.
- **Checked**: `tests/property/test_inv_paths.py`: `_export_path_ok` implies a normalized
  path under the root; TestClient fuzzing of both routes with a planted secret outside the
  root and symlinks inside it.
- **Result**: holds for traversal. Counterexample found and fixed: `_export_dir` (and the
  agent API's pinned-revision check and `onto exports`) passed `str.isdigit()` values
  to `int()`, so `/api/exports/%C2%B2/x` (`"²"`) and a 5000-digit revision raised
  `ValueError` (500); fixed in commit 0f56301. Literal `..` segments are resolved by the
  client (httpx, browsers) before sending, so the fuzzing reaches the server through the
  encoded forms.

## 8. `.env` writes are private, scrubbed and atomic

- **Statement**: `EnvFile.write` leaves the file at most `0600` (the file's own mode
  masked with `0600`), writes a backup that is exactly `0600` with secret values scrubbed,
  and when the final rename fails leaves the old file untouched and no temp file behind.
  `set`/`get`/`unset` round-trip every single-line value through python-dotenv and keep
  every other line byte-identical.
- **Enforced**: `ontology/onboarding.py:270` `write`, `:336` `_private_copy`, `:323`
  `scrub_secrets`, `:156` `_format_value`, `:175` `env_lines`.
- **Checked**: `tests/property/test_props_secrets.py` (`os.replace` is replaced by a
  failing function for the atomicity case).
- **Result**: holds after two fixes (commit 8ac389b): `str.splitlines` also split at
  U+2028, `\x1e`, `\x0c`, `\x85`..., so a quoted value holding one was rewritten in part
  and `scrub_secrets` left the rest of a secret in the backup
  (`scrub_secrets('KEY="ab cd"\n')` kept `cd"`); and a value containing `${` was
  stored but read back expanded by python-dotenv (`set("K", "${HOME}")`, then
  `get("K")` was the home directory), now refused like a newline.

## 9. `free_port` stays in the TCP range

- **Statement**: `free_port(start, limit=...)` returns a port in
  `[start, min(start + limit, 65536))` or raises `ContainerError`.
- **Enforced**: `ontology/containers.py:96`.
- **Checked**: `tests/property/test_found_bugs.py` (the probe raises `OverflowError`
  above 65535, as the real `port_listening` does).
- **Result**: counterexample fixed (commit 3dd4337): `free_port(65535)` with 65535 taken
  probed 65536, where the real probe raises `OverflowError` instead of returning.

## 10. The expression evaluator

- **Statement**: arithmetic, comparisons and `and`/`or`/`not` follow the semantics in
  `ontology/logic/expr.py`'s docstring (null propagates through arithmetic and ordering,
  `==`/`!=` are two-valued with `null == null`, Kleene logic with left-to-right
  short-circuit, division by zero is an error); evaluation raises only `EvalError` and
  stops at `STEP_BUDGET`; `compile_expr` raises only `ExprError`, and a cached compile
  behaves like a fresh one.
- **Enforced**: `ontology/logic/expr.py:625` `_arith`, `:665` `_compare`, `:678` `_bool`,
  `:914`/`:926` `run_and`/`run_or`, `:496` `EvalContext.step`, `:1421` `compile_expr`.
- **Checked**: `tests/property/test_inv_expr.py`: grammar-based generation
  (`st.recursive`, numbers, null, parameters, `+ - * / %`, comparisons, `and`/`or`/`not`)
  against a 40-line reference interpreter; a step-budget test; fuzzing `compile_expr`
  with token soup and arbitrary text, comparing cached, re-cached and fresh compiles by
  type, functions, links and evaluation result. CrossHair targets `arith_total`,
  `compare_three_valued`, `bool_accepts_only_bool_or_null` in
  `tests/property/crosshair_targets.py` (same command as invariant 1).
- **Result**: holds; CrossHair found no counterexample (a deliberately wrong `_bool`
  postcondition was falsified in under 20 s, so these targets are within its reach).

## 11. Alignment normalization

- **Statement**: `alias_key`, `norm_alias` and `singular` are idempotent (`singular`
  never lengthens and keeps `NO_SINGULAR`); `identity_keys_of` and `instance_like` ignore
  case, width (NFKC) and whitespace; `merge_synonyms` keeps the existing list as a prefix
  and adds only clean, new, non-term-name aliases (idempotent); `split_aliases`
  partitions its input; `apply_identity_policy`/`guard_verdict` never upgrade a verdict,
  a remaining `same` has confidence >= max(min_conf, 0.90) and recorded identity
  evidence, and guarding twice changes nothing; `judge_key` changes with every judged
  input but not with the synonyms Ontology itself added.
- **Enforced**: `ontology/unstructured/align.py:387` `norm_alias`, `:410` `singular`,
  `:447` `identity_keys_of`, `:520` `instance_like`, `:606` `apply_identity_policy`,
  `:658` `guard_verdict`, `:755` `merge_synonyms`.
- **Checked**: `tests/property/test_props_align.py`.
- **Result**: counterexample fixed (commit 3315eff): `norm_alias("E¯")` was `"ē"`
  but `norm_alias("ē")` is `"ē"` (NFKC turns `¯` into a space plus a combining
  macron; removing the space let a second NFKC compose it). `norm_alias` now normalizes
  to a fixed point.

## 12. Approval never applies a changed action or payload

- **Statement**: a run waiting for approval is applied only when the action version and
  the function pins it was submitted with are still current; otherwise approval fails the
  run, writes no edit and leaves the data unchanged.
- **Enforced**: `ontology/logic/actions.py:873` (submit records `action_version`),
  `:580` (preview pins), `:933` (`approve`), `:955` (version compare, `action_changed`),
  `:963`-`:968` (`registry.pin_changes`, `function_changed`), `:396` (`_plan` ->
  `registry.check_pins`, failure handled at `:952` -> `_fail` `:913`), `:242`
  (`_active_action`), `:986`-`:992` (status and `_marker` re-checked under
  `BEGIN IMMEDIATE`), `:1002` (`_require_decide`); `ontology/logic/registry.py:165`,
  `:172`, `:189`, `:290`; `ontology/store/logic.py:159`-`:219` (a spec only changes with a
  version bump).
- **Checked**: `tests/property/test_inv_approval.py`: each change alone with its exact
  failure code (new active version -> `action_changed`, new draft -> `action_not_active`,
  retired -> `unknown_action`, used function edited and reactivated / pins tampered /
  old text re-saved -> `function_changed`, used function edited only ->
  `action_not_active`; unused function edited, other data changed and nothing -> applied);
  Hypothesis over sequences of 2-4 changes; failed runs have no `object_edits` rows and
  the audit is `[action.submit, action.fail]`; a second approve is 409 `not_pending`.
- **Result**: holds.
- **Payload freeze**: `payload_sha256(plan)` in `actions.py` is SHA-256 over canonical
  JSON (sorted keys, no whitespace, UTF-8) of {action name, version, function pins, object
  type, object key, params, effects (including the old values shown), rendered
  notifications (subject, body, sorted recipients)}. It does not include the caller.
  `preview` returns it, `submit` stores it in `preview_json.payload_sha256` (no schema
  change). `approve` still re-plans from the current data, but after the version, pin,
  precondition and evaluation checks it compares the fresh fingerprint with the stored one;
  a difference fails the run with `payload_changed` (no edits, no mail; audited
  `action.fail`). `submit(expected_sha256=...)` (API, `onto action run --expect`, agent
  tool) refuses with 409 `payload_changed` before a run exists. Four-eyes and role checks
  run before any of this, so an approver who may not decide cannot fail a run by trying.
  `as_of`: submit stores the date `today()` meant (`preview_json.as_of`, ISO date) and
  `approve` re-plans with it, so a run approved after midnight is compared on the day the
  approver saw (runs without `as_of` use today's date). Recipients are part of the
  fingerprint on purpose (the approver saw them): a change of role membership while a run
  waits fails it with `payload_changed`; submit again. Limits: runs created before the
  freeze have no stored fingerprint and keep the old re-plan behaviour; the fingerprint covers what the plan computes, so a change that does
  not alter effects or notifications (another object's data, a function the action does not
  use) still approves; an unrelated edit to the same object that changes a shown old value
  does fail the run. Checked by `test_approval_refuses_when_notification_changed`,
  `test_applied_equals_shown_iff_fingerprints_match` (applied iff fingerprints match) and
  `tests/test_actions.py` (`test_submit_expected_sha256`,
  `test_legacy_run_without_fingerprint_still_approves`).

## 13. Agent proposals never change the ontology without a person's decision, and are never evidence

- **Statement**: what an agent proposes (`propose_claim`, `report_conflict`) is stored as a
  pending row of `agent_proposals` and nothing else: no review decision, snapshot, alias,
  definition or confirmation is written until a person with `review.decide` accepts it; and
  no tool reads a proposal as evidence (`get_concept` / the concept API return only the
  `pending_proposals` and `open_conflicts` counts, `verify_claim` retrieval reads only the
  snapshot). A quote that is not verbatim in a stored chunk of a stored document of the
  project is refused (`unverifiable_evidence`); a quote under 12 characters after whitespace
  normalisation is refused (`quote_too_short`), a synonym must appear in a cited quote
  (`value_not_in_evidence`), a suggestion that was rejected is refused (409
  `already_rejected`), and the pending quota is counted and inserted in one immediate
  transaction. Undoing an accepted proposal restores the decision it overwrote
  (`payload.replaced`). Text planted in a stored quote or value is
  data, shown escaped and never interpreted.
- **Enforced**: `ontology/ontology/proposals.py` (`verify_evidence`, `clean_text`,
  `create`), `ontology/store/agent_proposals.py` (the only writer; the unique pending
  fingerprint index), `ontology/web/agent_api.py::_propose` (scope check: `read` is
  refused), `ontology/web/review.py::Inbox._decide_agent` (the only code that turns a
  proposal into a decision, through `DecisionStore.put` of an `alias` or `definition`
  decision), `ontology/web/api.py::concept_body` (counts only).
- **Checked**: `tests/test_agent_proposals.py` (refusals, dedupe, quota, accept/reject/undo,
  apply, never evidence) and `tests/test_agent_injection.py` over
  `tests/fixtures/injection_cases.json` (Korean and English planted instructions, hidden
  zero-width text: forged quotes refused, planted text in a valid quote stored as data with
  no decision created, `verify_claim` still fails closed), `ui/src/test/agent-proposals.test.tsx`
  (an `<img onerror>` in every field renders as text).
- **Result**: holds.

## Decisions: kept as they are

- **A viewer may `POST /playground/index`** (invariant 4): kept. The viewer's first chat
  question builds the same derived embedding index lazily, so refusing the explicit route
  would save no work and only make the first answer slower.
- **Review undo leaves the metadata drift of invariant 3**: kept. Restoring `updated_at`,
  `key_checked` and the column order faithfully would mean replaying object-type edits,
  which risks re-attaching them to other keys that changed since the decision.
- **The `AUTOONTOLOGY_*` environment fallback stays until 0.5.0**: kept, as the changelog
  announces (Deprecated); the old names print a warning, and removing them before that
  release would break existing `.env` files without the promised notice period.

## Other counterexamples found by the property tests

- `okf.slug("_-a")` was `-a` and `okf.slug("__.x")` was `.x` (names `EXPORT_FILE_RE`
  rejects); `okf._escape` let a leading code fence (```` ``` ````, `~~~`) and `_ _ _`
  through as Markdown blocks. Fixed in 3dd4337. The thorough profile then found `--`,
  which after a `- ` list marker (`- --`) is a thematic break; fixed in the follow-up
  commit "Escape dash-only OKF text that a list item reads as a rule".
- `mask('"password": "abc')` (closing quote missing, e.g. a cut line) kept the secret.
  Fixed in dee04f9.
- `cli_ops.api_path("/runs", "..")` built `/api/projects/../runs`, which httpx resolves to
  `/api/runs`: `onto -p ..` addressed the default project. Fixed in 1e486bb.
- `readers.gfm_table` put its closing `… N more rows` note (and the `… table truncated`
  note) right after the last row, so Markdown read it as one more table row. Fixed: a
  blank line now precedes both notes (`test_gfm_table_parses_back_to_its_shape`). Cached
  reads pick it up without a `READER_VERSION` bump: `ontology/engine/extract.py`
  `TABLE_FORMAT` is part of `reader_fingerprint` for `.csv`/`.tsv` only, and
  `ontology/engine/build.py` `input_fingerprint` adds it only for documents sources that
  hold CSV/TSV, so only those sources show as stale (`reader_changed`) and re-read their
  table documents; every other cached read is kept
  (`test_table_format_marks_only_csv_and_tsv_reads`).
- Documented, intended: `config.host_name` is idempotent only on valid Host headers; an
  unbracketed multi-colon value (`a:b:c`) loses one `:part` per call.
