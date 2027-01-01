/* The one client for the Ontology REST API (/api/*). Errors are
   `{error, detail}` with a matching HTTP status; they surface as ApiError. The payloads
   mirror ontology/web/api.py, web/concepts.py and web/playground_api.py. */

import { t, type MessageKey } from "@/i18n/core"
import type { Formats } from "@/lib/formats"

export const API = "/api"

/* --- the current project ------------------------------------------------------------------ */

/** The slug of the project the pages work on (set by the `/p/:project` route before its pages
    render); null = the default project through the `/api/...` alias. */
let currentProject: string | null = null

export function setCurrentProject(slug: string | null) { currentProject = slug }
export function getCurrentProject(): string | null { return currentProject }

/** The slug of the implicit default project when `GET /api/projects` was refused (a gateway
    that serves only the `/api/...` routes from before projects): its pages use those aliases. */
let implicitProject: string | null = null

export function setImplicitProject(slug: string | null) { implicitProject = slug }

/** The API base of *slug* (default: the current project): `/api/projects/<slug>`, or the
    `/api` alias of the default project (no slug, or the implicit project). */
export function projectApiBase(slug: string | null = currentProject): string {
  return slug && slug !== implicitProject ? `${API}/projects/${encodeURIComponent(slug)}` : API
}

/** Installation-wide routes: no project prefix. */
const GLOBAL_PATH = /^\/(status|providers|settings|projects|auth|users|audit)(\/|\?|$)/

/** The URL of an API *path*: project-scoped paths go under the current project's base. */
export function apiUrl(path: string): string {
  return (GLOBAL_PATH.test(path) ? API : projectApiBase()) + path
}

export class ApiError extends Error {
  status: number
  code?: string
  /** the whole JSON error body: extra fields such as `conflicts` (409 sample_conflict) */
  body?: Record<string, unknown>
  /** seconds from a `Retry-After` header (429 too_many_attempts) */
  retryAfter?: number
  constructor(message: string, status: number, code?: string, body?: Record<string, unknown>) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.code = code
    this.body = body
  }
}

/* --- sign-in state ------------------------------------------------------------------------ */

/** Called for every 401 `login_required` (the session ended: back to the login page) and
    403 `forbidden` (the role lacks a permission: a toast) answer; set by the auth gate. */
type AuthErrorHandler = (err: ApiError) => void
let authErrorHandler: AuthErrorHandler | null = null

export function setAuthErrorHandler(fn: AuthErrorHandler | null) { authErrorHandler = fn }

/** Whether *err* is 403 `forbidden` (the body names the missing `permission`). */
export function isForbidden(err: unknown): err is ApiError {
  return err instanceof ApiError && err.status === 403 && err.code === "forbidden"
}

/** Whether *err* is 403 `clearance` (the caller's clearance is below the project's grade). */
export function isClearanceRefusal(err: unknown): err is ApiError {
  return err instanceof ApiError && err.status === 403 && err.code === "clearance"
}

/** Whether *err* is 401 `login_required` (signed out in accounts mode). */
export function isLoginRequired(err: unknown): err is ApiError {
  return err instanceof ApiError && err.status === 401 && err.code === "login_required"
}

function reportAuthError(err: ApiError): ApiError {
  if (authErrorHandler && (isForbidden(err) || isLoginRequired(err))) authErrorHandler(err)
  return err
}

export const NETWORK_HINT = "Cannot reach the Ontology service (uv run onto up)"

/* --- sources ------------------------------------------------------------------------------ */

/** files / database = structured sources; documents = unstructured. */
export type SourceKind = "files" | "database" | "documents"
export type RunKind = "build" | "export" | "apply"
export type RunStatus = "pending" | "queued" | "running" | "succeeded" | "failed" | "cancelled" | "skipped"

export interface RunRef {
  id: string
  kind: string
  status?: RunStatus
  finished_at?: string | null
}

export interface Source {
  name: string
  kind: SourceKind
  locator: string
  database: string | null
  built: boolean
  uploaded: boolean
  created_at: string
  last_run: RunRef | null
  active_run: { id: string; kind: string } | null
  documents?: number
  concepts?: number
  /** Present only when the server's data-grade setting is on. */
  grade?: SourceGrade
}

export type GradeCode = "O" | "S" | "C" | "R"

export interface SourceGrade {
  effective: GradeCode
  detected: GradeCode | null
  detected_at: string | null
  confirmed: GradeCode | null
  confirmed_by: string | null
  confirmed_at: string | null
  findings: {
    columns?: { table: string; column: string; grade: string; rule: string }[]
    documents?: { document: string; grade: string; rules: string[] }[]
    /** Set when the last check could not finish: the source stays unchecked (and Restricted). */
    incomplete?: "failed" | "not_read" | "empty"
  }
}

/** One column of `GET /sources/{name}/profile`; optional keys are absent when they do not apply. */
export interface ProfileColumn {
  name: string
  original?: string
  type?: string
  nulls?: number
  distinct?: number
  min?: string | number
  max?: string | number
  top?: { value: string; count: number }[]
  /** Why no values are shown: grade not confirmed, source grade above Internal, or a personal-data rule. */
  masked?: "unconfirmed" | "grade" | "rule"
  grade?: GradeCode
  rule?: string
  references?: { table: string; column: string; inferred?: true }
  concepts: { id: string; label: string; kind: string }[]
}

export interface ProfileTable {
  name: string
  rows: number | null
  origin: { kind?: "file" | "sheet" | "sqlite" | "table" | "view"; file?: string; sheet?: string }
  derived_from: string[]
  columns: ProfileColumn[]
  skipped?: string
}

export interface SourceProfile {
  source: string
  kind: SourceKind
  grade?: SourceGrade
  tables: ProfileTable[]
  unavailable?: "not_built" | "stale" | "no_introspector" | "unreachable"
  /** Flagged columns of the grade findings that no row of `tables` carries. */
  flagged_elsewhere?: { table: string; column: string; grade: GradeCode; rule: string }[]
}

/* --- runs --------------------------------------------------------------------------------- */

export interface Step {
  name: string
  status: RunStatus
  started_at: string | null
  finished_at: string | null
  detail: Record<string, unknown>
}

export type Progress = Record<string, Partial<Record<RunStatus, number>>>

export interface Run {
  id: string
  kind: RunKind | string
  source: string | null
  status: RunStatus
  started_at: string | null
  finished_at: string | null
  error: string | null
  params: Record<string, unknown>
  managed: boolean
  steps: Step[]
  progress: Progress
}

export type ExportFormat = "all" | "rdf" | "ossie" | "okf"
/** `POST /api/runs` (RunIn in api.py). */
export type RunRequest =
  | { kind: "build"; sources?: string[] | null; resume?: boolean }
  | { kind: "export"; revision?: number | null; format?: ExportFormat }
  /** review decisions -> merge -> snapshot, no model call (engine/apply.py) */
  | { kind: "apply"; force?: boolean }

/* --- ontology snapshot -------------------------------------------------------------------- */

export type Origin = "structured" | "document" | "aligned"

export interface SnapshotSource {
  name: string
  kind: "structured" | "documents"
  source_kind: SourceKind
  included: boolean
  counts: Record<string, number>
  database?: string
  documents?: number
}

export interface OntologySummary {
  revision: number
  created_at: string
  run_id: string
  /** what made the revision: build | apply (null: the run is gone; absent on the agent API) */
  run_kind?: string | null
  workspace: string
  base_iri: string
  sources: SnapshotSource[]
  counts: Record<string, number | Record<string, unknown>>
  alignment: Record<string, number>
}

export interface AlignmentLink {
  relation: "same" | "broader" | "narrower" | "related" | string
  with: string
  label: string
  confidence: number | null
  accepted: boolean
  /** alignment axioms: proposed | accepted (by the judge) | decided (by a person) */
  status?: "proposed" | "accepted" | "decided" | string
}

export interface ConceptItem {
  id: string
  name: string
  /** term | entity | metric | attribute | process | rule | other */
  kind: string
  origin: Origin
  source: string
  definition: string
  synonyms: string[]
  /** instance-like names kept off the synonyms (record IDs, numbers/dates, company names) */
  rejected_aliases?: { alias: string; reason: string; concept?: string }[]
  merged_concepts: string[]
  folded_into: { id: string; name: string } | null
  enriched_by: string
  evidence_count: number
  alignment: { counts: Record<string, number>; best: AlignmentLink | null }
  /** how far the concept can be trusted (older services: absent) */
  status?: TrustStatus
  /** a person confirmed it (separate from `status`: a table Term can be confirmed) */
  human_verified?: HumanVerified | null
}

/** Who confirmed a concept, a Term or a relation. `by` is null with accounts off (a person
    did, nobody is named). `stale`: its content changed since, so it needs another look. */
export interface HumanVerified {
  by: string | null
  by_name: string | null
  at: string
  expert: boolean
  stale: boolean
  agent_assisted?: boolean
  origin?: "explicit" | "decision" | string
  area?: string
}
export type SubjectKind = "concept" | "term" | "relation"
export interface ConfirmationRow {
  id: number
  subject_kind: SubjectKind
  subject_key: string
  action: "confirm" | "revoke"
  origin: string
  /** an opaque id of the person (null: accounts off, or a take-back read by a non-owner) */
  by: string | null
  by_name: string | null
  /** owners only */
  email?: string
  at: string
  revision: number | null
  agent_assisted: boolean
  note: string
}
export interface ConfirmationHistory {
  kind: SubjectKind
  id: string
  human_verified: HumanVerified | null
  history: ConfirmationRow[]
}

/** `GET /contributors`: who confirmed how much, per area (source). One answer feeds the
    contributor card, the Members table and the Overview panel. */
export interface ContributorArea { area: string; count: number; eligible: boolean; expert: boolean }
export interface Contributor {
  /** an opaque id of the person (the same as `HumanVerified.by`), never an address */
  actor: string
  /** the sign-in address: owners only */
  email?: string
  name: string | null
  total: number
  last_at: string | null
  kinds: Record<string, number>
  areas: ContributorArea[]
  expert: boolean
  /** owners only */
  overturned?: number
}
export interface AreaCoverage {
  area: string
  /** standing confirmations (relations included) */
  confirmed: number
  experts: string[]
  people: { actor: string; name: string | null; count: number }[]
  /** concepts and Terms of the area, how many a person confirmed, how many need another look */
  subjects: number
  verified: number
  stale: number
}
export interface Contributors {
  threshold: number
  total: number
  week: number
  people: Contributor[]
  areas: AreaCoverage[]
  accounts: boolean
  can_manage: boolean
}

/** A reader's verdict on a Workbench answer. */
export interface FeedbackRequest {
  verdict: "right" | "wrong"
  /** the stored answer: the service reads the question, the answer and what it cited */
  conversation_id: string
  message_id: string
  /** the cited elements the reader picked, by id */
  evidence?: { id: string }[]
  note?: string
}

/** Where a concept's content comes from and whether a person or a quote check backs it. */
export type TrustStatus = "confirmed" | "table" | "model_verified" | "model_unverified"
export const TRUST_STATUSES: readonly TrustStatus[] = ["confirmed", "table", "model_verified", "model_unverified"]

/** `GET /api/ontology/trust`: concepts per trust status. */
export interface TrustSummary {
  revision: number
  total: number
  by_status: Record<TrustStatus, number>
  /** confirmed by a person, needing another look, and confirmed relations */
  human_verified?: { verified: number; stale: number; relations: number }
}

export interface ConceptPage {
  revision: number
  items: ConceptItem[]
  total: number
  page: number
  size: number
  pages: number
}

export interface Evidence {
  quote: string
  verified: boolean
  page: number | null
  document: string
  path: string
  /** SHA-256 of the document the quote was read from (older services: absent) */
  sha256?: string
}

export interface ConceptAttribute {
  id: string
  label: string
  range: string
  source: string
  column: string
  datatype: string
  description: string
}

export interface ConceptRelation {
  id: string
  direction: "out" | "in"
  predicate: string
  label: string
  other: string
  other_label: string
  source: string
  human_verified?: HumanVerified | null
}

export interface ConceptDetail extends ConceptItem {
  revision: number
  description: string
  definitions: string[]
  tables: string[]
  individual_type: string | null
  attributes: ConceptAttribute[]
  relations: ConceptRelation[]
  alignments: AlignmentLink[]
  evidence: Evidence[]
  /** what a confirmation of it is recorded as (term | concept) */
  subject_kind?: SubjectKind
  /** review decisions about this concept (web/concept_decisions.py; older services: absent) */
  decisions?: ConceptDecision[]
  /** agent proposals waiting for a person, and conflicts a person accepted (counts only) */
  pending_proposals?: number
  open_conflicts?: number
}

export interface ConceptDecision {
  kind: DecisionKind
  decision: DecisionValue
  relation: string | null
  alias: string | null
  term: { id: string; name: string } | null
  note: string
  decided_by: string
  decided_at: string
  applied_revision: number | null
  item_id: string
}

/* --- outside agents (web/agent_api.py, store/agent_tokens.py) ------------------------------ */

export type AgentTokenStatus = "active" | "revoked" | "expired"

export interface AgentToken {
  id: string
  name: string
  status: AgentTokenStatus
  /** serve only this revision; null = follow the latest snapshot */
  revision_pin: number | null
  expires_at: string | null
  created_at: string
  last_used_at: string | null
  revoked_at: string | null
  /** the user who created or last rotated it; null when created before accounts / via CLI */
  created_by?: string | null
  /** read (always) | propose; older services: absent */
  scopes?: string[]
}

/** `POST /api/agent/tokens` and `.../rotate`: the raw token, shown only once. */
export interface AgentTokenIssued { token: string; record: AgentToken; note: string }

export type TokenScope = "read" | "propose"
export interface AgentTokenIn {
  name: string
  revision_pin?: number | null
  expires_days?: 30 | 90 | null
  /** read (default) | propose */
  scopes?: TokenScope[]
}

export interface AgentUsage {
  days: number | null
  total: number
  ok: number
  by_tool: { tool: string; calls: number; ok: number; avg_ms: number | null }[]
  by_day: { day: string; calls: number }[]
  by_token: {
    token_id: string; name: string | null; calls: number; ok: number
    by_surface: { mcp: number; rest: number }; last_call_at: string | null
  }[]
}

export interface AgentToolAnnotations {
  title?: string
  readOnlyHint?: boolean
  destructiveHint?: boolean
  idempotentHint?: boolean
  openWorldHint?: boolean
}

export interface AgentToolInputProperty {
  type?: string
  description?: string
  enum?: string[]
  default?: unknown
  minimum?: number
  maximum?: number
  minLength?: number
  maxLength?: number
  minItems?: number
  maxItems?: number
  items?: Record<string, unknown>
}

export interface AgentToolInputSchema {
  type: "object"
  properties: Record<string, AgentToolInputProperty>
  required?: string[]
  additionalProperties?: boolean
}

export interface AgentToolSpec {
  name: string
  description: string
  inputSchema: AgentToolInputSchema
  annotations?: AgentToolAnnotations
}

export interface AgentToolsInfo {
  tools?: AgentToolSpec[]
  write_tools?: string[]
  scopes?: TokenScope[]
  protocol: string
  mcp_path: string
  rest_base: string
  rate_per_min: number
  max_body_bytes: number
}

export type AgentTools = AgentToolsInfo

/* --- quality & claim verification (ontology/ontology/quality.py, web/verify_api.py) ------- */

export type QualityCheckId = "connected" | "defined" | "evidenced" | "grounded"

export interface QualityConceptRef {
  id: string
  label: string
  kind: string
  source: string
}

export interface QualityCheck {
  id: QualityCheckId | string
  passed: number
  total: number
  share: number | null
  missing: number
  items: QualityConceptRef[]
}

export interface OntologyQuality {
  revision: number
  concepts: number
  checks: QualityCheck[]
}

export interface VerifyCitation {
  id: string
  concept: string
  quote: string
  document: string
  sha256: string
  page: number | null
  verified: boolean
  status: TrustStatus | string
  human_verified?: HumanVerified | null
}

export interface VerifyBasis {
  revision: number | null
  revision_created_at: string | null
  stale_sources: string[] | null
  stale: boolean | null
  basis_error?: string
}

export interface VerifyResult {
  revision: number | null
  verdict: "supported" | "contradicted" | "not_found" | "stale"
  explanation: string
  citations: VerifyCitation[]
  concepts: { id: string; label: string; status: TrustStatus | string; human_verified?: HumanVerified | null }[]
  /** how many cited quotes ground a concept a person confirmed */
  evidence_basis?: { total: number; confirmed: number; basis: "confirmed" | "mixed" | "model" }
  retrieved: { concepts: number; relations: number; evidence: number }
  basis: VerifyBasis
  model_called: boolean
  prompt_version: string
  reason?: string
  judged?: "supported" | "contradicted"
}

/* --- review inbox, revisions, freshness (web/review.py, revisions.py, freshness.py) -------- */

export type ReviewCategory =
  | "proposals" | "axioms" | "unaligned" | "aliases" | "stale_sources"
  | "definitions" | "folds" | "agent" | "feedback"
/** The review tabs. `definitions` (concepts whose definition is still to write) and `folds`
    (automatic merges a person may reject) are listed only when asked for and never counted
    in the badge total. */
export const REVIEW_CATEGORIES: ReviewCategory[] = [
  "proposals", "axioms", "unaligned", "aliases", "stale_sources", "definitions", "folds", "agent", "feedback",
]
/** The categories that wait for a person (the badge and the Overview counts). */
export const WAITING_CATEGORIES: ReviewCategory[] = [
  "proposals", "axioms", "unaligned", "aliases", "stale_sources", "agent", "feedback",
]

export type DecisionKind = "alignment" | "alias" | "concept" | "definition" | "agent"
export type DecisionValue = "accept" | "reject" | "acknowledge"
/** The UI word of a decision value: the API's `acknowledge` reads "Keep separate". */
export const DECISION_WORD: Record<DecisionValue, "accept" | "reject" | "keepSeparate"> = {
  accept: "accept", reject: "reject", acknowledge: "keepSeparate",
}
export type AcceptRelation = "same" | "related" | "narrower" | "broader"

export interface Decision {
  id: number
  kind: DecisionKind
  subject_key: string
  decision: DecisionValue
  relation: string | null
  payload: Record<string, unknown>
  note: string
  decided_by: string
  decided_at: string
  applied_revision: number | null
}

export type FreshnessReasonKind =
  | "files_added" | "files_changed" | "files_removed" | "schema_changed" | "reader_changed"
  | "inputs_changed" | "never_built"
export interface FreshnessReason { kind: FreshnessReasonKind | string; count: number; examples: string[] }
export interface SourceFreshness {
  name: string
  kind: SourceKind | string
  /** fresh | stale | never_built | unknown */
  state: string
  stale: boolean | null
  reasons: FreshnessReason[]
  last_built_at?: string | null
  last_inputs_sha?: string | null
  error?: string
}
export interface FreshnessList { sources: SourceFreshness[]; stale: number; age_s: number | null; cache_s: number; computing?: boolean }

export interface ReviewItem {
  /** al:<concept> | ax:<concept> | un:<concept> | alias:<term>|<alias> | src:<source> */
  id: string
  category: ReviewCategory
  concept: { id: string; node: string; name: string; kind: string; source: string; definition: string
             human_verified?: HumanVerified | null } | null
  term: { id: string; node: string; name: string; human_verified?: HumanVerified | null } | null
  relation: string | null
  confidence: number | null
  rationale?: string
  evidence?: { quote: string; document: string; path?: string; page: number | null; verified?: boolean }[]
  suggested_action: "accept" | "reject" | "acknowledge" | "build"
  candidates?: { id: string; name: string; similarity: number }[]
  decision: Decision | null
  /** proposals: the policy refusal; aliases: why it was kept off (column_name, ...) */
  reason?: string
  /** unaligned: new since the previous revision */
  new?: boolean
  /** aliases */
  alias?: string
  /** stale_sources */
  source?: SourceFreshness
  /** agent (`ag:<proposal>`): what an outside agent suggested; a person decides */
  proposal?: AgentProposal
  /** feedback (`fb:<id>`): a reader marked a Workbench answer wrong */
  feedback?: AnswerFeedback
}

export interface AnswerFeedback {
  id: string
  question: string
  answer: string
  /** the sender's display name; "" with accounts off or when redacted */
  created_by: string
  /** the caller sent it */
  mine?: boolean
  /** the question and the answer were removed: only reviewers and the sender read them */
  redacted?: boolean
  created_at: string
  revision: number | null
  /** what the reader picked as wrong (none: the evidence is right, the answer is not) */
  picks: { id: string; label: string; quote: string; confirmed: boolean }[]
  /** a picked element was confirmed by a person: the item asks for another look */
  reconfirm: boolean
}

/** An agent's suggestion (web/review.py `agent` items). Every string is the agent's:
    render it as text only. */
export interface AgentProposal {
  id: string
  kind: "synonym" | "definition" | "conflict"
  /** the synonym, the definition or the conflict statement */
  value: string
  token: { id: string; name: string }
  /** the revision the agent was served */
  revision: number | null
  created_at: string
  requested_for: string
  /** the concept it is about left the ontology: it can only be rejected */
  stale: boolean
}

export type ReviewCounts = Record<ReviewCategory, number> & { total: number }
export type ReviewStatus = "pending" | "decided" | "all"

export interface ReviewListing {
  revision: number | null
  counts: ReviewCounts
  unapplied: number
  status: ReviewStatus
  category: ReviewCategory | null
  page: number
  size: number
  total: number
  pages: number
  items: ReviewItem[]
}

export interface PendingCount {
  pending: number
  counts: ReviewCounts
  unapplied: number
}

export interface DecisionRequest {
  decision: DecisionValue
  relation?: AcceptRelation
  term_id?: string
  note?: string
  /** definitions accept: the definition to save, and whether the model drafted it */
  text?: string
  drafted?: boolean
}

/** `POST /review/df:<id>/draft`: the chat model's first version of a definition. */
export interface DefinitionDraft {
  item: string
  text: string
  /** false: the ontology does not say what the concept means; the draft only restates it */
  grounded: boolean
  provider: string
  model: string
}

export interface RevisionEntry {
  revision: number
  created_at: string
  run_id: string
  /** build | apply */
  run_kind: string | null
  counts: Record<string, number>
  sources: { name: string; kind: string; included: boolean }[]
  /** only while publish approval is on */
  published?: boolean
  candidate?: boolean
  was_published?: boolean
  created_by?: string | null
}

/* --- publish approval (ontology/web/publish_api.py) --------------------------------------- */

export type PublishRefusal = "forbidden" | "approval_off" | "no_candidate" | "own_candidate" | "base_changed" | "accounts_off"
export type DisableRefusal = "forbidden" | "approval_off" | "own_candidate" | "accounts_off"
export type EnableRefusal = "already_on" | "accounts_off" | "needs_two_owners"

export interface PublishScoreRun {
  succeeded: null | {
    run_id: string; finished_at: string | null; total: number | null; correct: number | null
    accuracy: number | null; supported_precision: number | null; fabricated_citations: number | null
    passed: boolean | null
  }
  running: null | { run_id: string; done: number | null; total: number | null }
}

export interface PublishState {
  approval: boolean
  published_revision: number | null
  latest_revision: number | null
  candidate: null | { revision: number; created_by: string | null; created_at: string | null; base_revision: number | null }
  creators: { revision: number; name: string | null }[]
  can_publish: boolean
  publish_refusal: PublishRefusal | null
  can_enable: boolean
  enable_refusal: EnableRefusal | null
  can_disable: boolean
  disable_refusal: DisableRefusal | null
  restorable: { revision: number; created_at: string; published_at: string; published_by: string | null }[]
  evaluation: { no_items: boolean; candidate: PublishScoreRun | null; published: PublishScoreRun | null }
  warnings: { code: string; message: string }[]
}

export interface DiffNode { id: string; name: string; type?: string; kind?: string; fields?: string[] }
export interface DiffAxiom {
  subject: string; kind: string; object: string; source: string; accepted?: boolean; fields?: string[]
  subject_name?: string; object_name?: string
}
export interface DiffMerge { concept: string; concept_name: string; term: string; term_name?: string }
export interface DiffTotals { added: number; removed: number; changed?: number }
export interface OntologyDiff {
  from: number | null
  to: number
  classes: { added: DiffNode[]; removed: DiffNode[]; changed: DiffNode[]; totals: DiffTotals }
  axioms: { added: DiffAxiom[]; removed: DiffAxiom[]; changed: DiffAxiom[]; totals: DiffTotals }
  merges: { added: DiffMerge[]; removed: DiffMerge[]; totals: DiffTotals }
  sources: { added: unknown[]; removed: unknown[] }
  counts_delta: Record<string, number>
}

/* --- graph -------------------------------------------------------------------------------- */

export type GraphLayer = "structured" | "documents" | "aligned" | "evidence"
export interface GraphNodeJson {
  id: string
  label: string
  /** class (Term or document class), concept (folded into a Term), individual, document */
  type: "class" | "concept" | "individual" | "document"
  source: string
  /** term | entity | metric | attribute | process | rule | other | document */
  kind: string
  origin: Origin
  layer: GraphLayer
  synonyms?: string[]
  definition?: string
  attributes?: string[]
  tables?: string[]
  concept_ids?: string[]
  folded_into?: string
  enriched_by?: string
  individual_type?: string
  evidence_count?: number
  human_verified?: HumanVerified | null
  metric?: boolean
  path?: string
  /** neighbourhood responses: concept links in the whole graph */
  degree?: number
  /** client side: the table a qualified name carried (`Contract (….public.contracts)`),
      taken out of `label` when the response is read */
  table_tag?: string
}
export interface GraphEdgeJson {
  id: string
  source: string
  target: string
  /** semantic_fk | document | subclass_of | related | aligned_same | evidence */
  type: string
  label: string
  title?: string
  layer: GraphLayer
  confidence?: number | null
  /** alignment links: same | broader | narrower | related */
  relation?: string
  /** evidence links: evidence rows behind the link */
  count?: number
}
export interface GraphJson {
  name?: string
  layer: string
  revision?: number
  nodes: GraphNodeJson[]
  edges: GraphEdgeJson[]
  counts: { nodes: number; edges: number; total_nodes?: number; origins?: Record<string, number> }
  truncated?: boolean
  max_nodes?: number
  warnings: string[]
  structured_sources: string[]
  documents_sources: string[]
}

/** `/ontology/graph/neighborhood`: the exact neighbourhood of one node. */
export interface GraphNeighborhoodJson extends GraphJson {
  center: string
  depth: number
  rels: string[]
  limit: number
}

export type MindGroup = "source" | "term" | "isa"
/** One node of the mind map hierarchy (`/ontology/graph/tree`). */
export interface MindTreeNode {
  /** unique in the tree */
  id: string
  label: string
  /** distinct concepts below it */
  count: number
  children?: MindTreeNode[]
  /** children left out by the server's per-branch cap */
  hidden?: number
  /** a concept: its graph node and the fields the colours and the legend need */
  ref?: string
  human_verified?: HumanVerified | null
  type?: GraphNodeJson["type"]
  kind?: string
  origin?: Origin
  source?: string
  /** term grouping: the relation chip that links it to its Term */
  rel?: string
  /** a grouping branch */
  group?: "root" | "source" | "kind" | "unlinked" | "flat"
  key?: string
}
export interface MindTreeJson { group: MindGroup; revision: number; tree: MindTreeNode }

/* --- exports ------------------------------------------------------------------------------ */

export interface ExportFile { name: string; bytes: number }
export interface ExportDir { name: string; files: string[]; bytes: number }
export interface ExportEntry {
  revision: number
  /** r0002 */
  dir: string
  created_at: string
  files: ExportFile[]
  /** the sub-folders (upstream/, ossie/, okf/) with their files, relative to the folder */
  dirs: ExportDir[]
}

/* --- status ------------------------------------------------------------------------------- */

export type CheckStatus = "ok" | "warn" | "error"
export interface StatusCheck { status: CheckStatus; detail?: string; remedy?: string }

/** `POST /api/providers/test` (web/providers/probe.py): one structured "pong" call. */
export interface ProviderTest {
  at?: string
  provider?: string
  model?: string
  via?: string
  ok: boolean
  seconds?: number
  status?: number
  answer?: string
  error?: string
  remedy?: string
}

/** `/api/status.providers.chat`: the active chat provider (CLI login, endpoint). */
export interface ChatProviderStatus {
  name: string
  model: string
  available: boolean
  logged_in: boolean
  detail: string
  remedy: string
  last_test: ProviderTest | null
}

export interface ServiceStatus {
  status: CheckStatus
  version: string
  providers: {
    chat_provider: string
    chat_model: string
    embed_provider: string
    embed_model: string
    openai_base_url: string
    chat?: ChatProviderStatus
    embed?: { name: string; model: string }
  }
  kordoc_available: boolean
  /** kordoc's OCR models are downloaded (images and scanned PDFs can be read) */
  ocr_ready?: boolean
  /** ONTOLOGY_VISION_MODEL (image captions), null when unset */
  vision_model?: string | null
  /** every readable extension, by source family (ontology/formats.py::describe) */
  formats?: Formats
  service_url: string
  checks: Record<string, StatusCheck>
  doctor: string
  /** ONTOLOGY_UPLOAD_MAX_MB: cap per upload request (all files together). */
  upload_max_mb?: number
  /** Remote access metadata when Tailscale / remote hosts are configured. */
  remote?: { tailscale_hosts: string[]; logins_restricted: boolean }
  /** only with model routing on or an internal model configured */
  routing?: RoutingStatus
}

export type RoutingWarning = "grades_off" | "no_internal_model" | "internal_is_external" | "external_embeddings" | "invalid_ceiling"
export interface RoutingStatus {
  enabled: boolean
  /** the highest grade the external model may see ("" when routing is off) */
  ceiling: GradeCode | ""
  internal: { model: string; base_url: string; configured: boolean; detail: string }
  warnings: RoutingWarning[]
}

/* --- settings (GET/PUT /api/settings, web/settings_api.py) --------------------------------- */

export type ChatProviderName = "ollama" | "openai" | "claude" | "codex"
export type EmbedProviderName = "ollama" | "openai"
export type SettingOrigin = "shell" | ".env" | "default"

export interface CliProviderInfo {
  found: boolean
  logged_in: boolean
  detail: string
  remedy: string
  model: string
  default_model: string
  known_models: string[]
  login_command: string
}

/** `GET /api/settings`: what `.env` (and the shell) select now. Never a key: `api_key_set`. */
export interface SettingsState {
  chat: { provider: ChatProviderName; model: string; origin: SettingOrigin }
  embed: { provider: EmbedProviderName; model: string; origin: SettingOrigin }
  running: { chat_provider: string; chat_model: string; embed_provider: string; embed_model: string }
  openai: { base_url: string; api_key_set: boolean; chat_model: string; embed_model: string }
  /** grade-based model routing (empty ceiling = off); the key is never returned */
  routing: { external_max_grade: string; internal_chat_model: string; internal_base_url: string; internal_api_key_set: boolean }
  cli: { claude: CliProviderInfo; codex: CliProviderInfo }
  ollama: { endpoint: string; reachable: boolean; models: string[]; chat_model: string; embed_model: string }
  origins: Record<string, SettingOrigin>
  /** `.env` keys the service's shell environment sets (they win over `.env`: not editable here) */
  locked_keys: string[]
  vectors: { rows: number | null; dimension: number | null; error?: string }
  restart_required: boolean
  restart_in_progress: boolean
  service_pid: number
  /** started by `onto up` (only then can it restart itself) */
  supervised: boolean
  restart_command: string
  /** shared deployment (`ONTOLOGY_STORE=postgres`): shown read-only, changed in the deployment's configuration */
  managed?: boolean
}

/** The body of `POST /api/settings/test` and `PUT /api/settings`: only what changes. */
export interface SettingsChange {
  chat_provider?: ChatProviderName
  chat_model?: string
  embed_provider?: EmbedProviderName
  embed_model?: string
  openai_base_url?: string
  /** a new key; never sent back by the server */
  api_key?: string
  use_saved_key?: boolean
  clear_api_key?: boolean
  /** "" (routing off) or one of O S C R */
  external_max_grade?: string
  internal_chat_model?: string
  internal_base_url?: string
  /** a new key; never sent back by the server */
  internal_api_key?: string
  clear_internal_api_key?: boolean
  confirm_reingest?: boolean
}

export interface SettingsTest {
  chat: { ok: boolean; provider: string; model: string; seconds?: number; answer?: string | null;
          error?: string | null; remedy?: string | null }
  embed: { ok: boolean; provider: string; model: string; seconds?: number; dimension?: number;
           error?: string; mismatch_with_store: boolean; stored_dimension: number | null }
  /** only when an internal model is configured: the fixed ping sent to it directly */
  internal?: { ok: boolean; model: string; seconds?: number; answer?: string | null;
               error?: string | null; remedy?: string | null }
}

export interface SettingsSaved { written: string[]; backup: string | null; restart_required: boolean }

export interface RestartState {
  id: string
  state: "running" | "done" | "failed"
  started_at?: string
  finished_at?: string | null
  error?: string | null
  previous_pid?: number | null
  new_pid?: number | null
  log_tail?: string
  service_pid?: number
}

/* --- sample sets (GET /api/samples, POST /api/samples/load) -------------------------------- */

export interface SampleSource {
  name: string
  /** structured | documents */
  kind: string
  path: string
  files: number
  bytes: number
  formats?: string[]
}
export interface SampleSet {
  set: string
  path: string
  sources: SampleSource[]
  registered: boolean
  /** labelled evaluation claims the set ships (0 or absent: none) */
  eval_claims?: number
  /** expected build time per chat provider (`demo` prints the same table) */
  durations?: Record<string, { text: string; measured: boolean }>
}
/** One entry of a 409 `sample_conflict`: a source with a sample source's name and other data. */
export interface SampleConflict { name: string; kind?: string; registered?: string; sample?: string }

export interface SampleLoad {
  set: string
  sources: (Source & { action: "created" | "kept" | "replaced" | string })[]
  messages: string[]
}

/** `POST /api/samples/try`: the sample, its evaluation set and a replayed build in one call. */
export interface SampleTry {
  run_id: string
  set: string
  sources: SampleLoad["sources"]
  eval: { added: number; skipped: number }
}

/* --- playground --------------------------------------------------------------------------- */

export interface ElementChip {
  type: string
  id: string
  label: string
  /** client route of the UI, e.g. /concepts?concept=<store id> (legacy) or /graph?focus=… */
  link: string
  graph_link: string
  /** a person confirmed the element (as of the answer) */
  human_verified?: HumanVerified | null
}
export interface RetrievedElement extends ElementChip {
  ref: string
  score: number | null
  via: "retrieval" | "neighbour"
}
export interface ChatTurn { role: "user" | "assistant"; content: string }
export interface SparqlExample {
  id: string
  title: string
  description: string
  query: string
}
export interface SparqlResult {
  type: "SELECT" | "ASK" | "CONSTRUCT" | "DESCRIBE" | string
  columns: string[]
  rows: (string | number | boolean | null)[][]
  boolean?: boolean
  turtle?: string
  total: number
  truncated: boolean
  triples?: number
  revision: number
  ttl: string
}
export interface PlaygroundSqlRequest {
  question: string
  source?: string | null
  conversation_id?: string | null
}
export interface PlaygroundSparqlRequest {
  query: string
  limit?: number
}
/** Examples and hints written from the project's own snapshot (`GET /playground/suggestions`). */
export interface PlaygroundSuggestions {
  revision: number
  lang: string
  chat: { examples: string[]; placeholder: string }
}

/** A playground conversation: the caller's own, or one shared with the project. */
export interface PlaygroundConversation {
  id: string
  title: string
  created_at: string
  updated_at: string
  /** `private`: the owner only; `project`: every member of the project may read it */
  visibility: "private" | "project"
  /** who started it ("" without accounts) */
  owner: string
  mine: boolean
  can_write: boolean
  messages?: number
}
export interface StoredMessage {
  id: number
  role: "user" | "assistant"
  content: string
  citations: Record<string, ElementChip>
  incomplete: boolean
  /** the answer says the ontology does not cover the question */
  no_basis?: boolean
  /** it answers from evidence, then says another part is not covered */
  partial_basis?: boolean
  created_at: string
}
export interface SseEvent { event: string; data: unknown }

/** Parse a text/event-stream body chunk by chunk; returns the unconsumed tail. */
export function parseSse(buffer: string, emit: (ev: SseEvent) => void): string {
  const blocks = buffer.replace(/\r\n/g, "\n").split("\n\n")
  const tail = blocks.pop() ?? ""
  for (const block of blocks) {
    let event = "message"
    const data: string[] = []
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim()
      else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""))
    }
    if (!data.length) continue
    const raw = data.join("\n")
    let parsed: unknown = raw
    try { parsed = JSON.parse(raw) } catch { /* keep the text */ }
    emit({ event, data: parsed })
  }
  return tail
}

/** Events that end every playground SSE stream; EOF before one of them = truncated. */
export const TERMINAL_EVENTS = new Set(["done", "error"])

/** POST a JSON body to an SSE endpoint and call *onEvent* for every event. Errors before
    the stream starts (4xx/5xx JSON) throw ApiError like `request`. A stream that ends
    without a terminal event (`done`/`error`) emits a synthetic `stream_truncated` event and
    throws ApiError(code "stream_truncated"): it is never a successful answer. */
export async function streamSse(path: string, body: unknown, onEvent: (ev: SseEvent) => void,
                                signal?: AbortSignal): Promise<void> {
  let resp: Response
  try {
    resp = await fetch(apiUrl(path), { ...json("POST", body), signal })
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err
    throw new ApiError(NETWORK_HINT, 0, "network")
  }
  if (!resp.ok || !resp.body) {
    let detail = `HTTP ${resp.status}`
    let code: string | undefined
    let body: Record<string, unknown> | undefined
    try {
      const obj = await resp.json() as { detail?: string; error?: string }
      if (typeof obj.detail === "string") detail = obj.detail
      code = obj.error
      body = obj as Record<string, unknown>
    } catch { /* not JSON */ }
    throw reportAuthError(new ApiError(detail, resp.status, code, body))
  }
  const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ""
  let terminal = false
  const emit = (ev: SseEvent) => {
    if (TERMINAL_EVENTS.has(ev.event)) terminal = true
    onEvent(ev)
  }
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer = parseSse(buffer + value, emit)
  }
  parseSse(buffer + "\n\n", emit)
  if (!terminal) {
    const detail = "The answer stream ended without a completion marker (partial answer, incomplete)"
    onEvent({ event: "stream_truncated", data: { detail } })
    throw new ApiError(detail, 502, "stream_truncated")
  }
}

async function send(path: string, init: RequestInit, asText: boolean): Promise<unknown> {
  let resp: Response
  try {
    resp = await fetch(apiUrl(path), init)
  } catch {
    throw new ApiError(NETWORK_HINT, 0, "network")
  }
  const type = resp.headers.get("content-type") || ""
  const body: unknown = type.includes("json") && !(asText && resp.ok) ? await resp.json() : await resp.text()
  if (!resp.ok) {
    const obj = (body && typeof body === "object" ? body : {}) as { detail?: unknown; error?: string }
    const detail = typeof obj.detail === "string" ? obj.detail : `HTTP ${resp.status}`
    const err = new ApiError(detail, resp.status, obj.error, obj as Record<string, unknown>)
    const retry = Number(resp.headers.get("retry-after"))
    if (Number.isFinite(retry) && retry > 0) err.retryAfter = retry
    throw reportAuthError(err)
  }
  return body
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  return (await send(path, init, false)) as T
}

/** Like `request`, but a successful body is always the raw text, whatever its content type
    (an export file is text even if the server ever labels a .json file as JSON). */
export async function requestText(path: string, init: RequestInit = {}): Promise<string> {
  return (await send(path, init, true)) as string
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "content-type": "application/json" },
  body: JSON.stringify(body),
})

/** A JSON request (`init` for `request`). */
export const jsonInit = json

const enc = encodeURIComponent
/** A review item id in a URL path: `alias:<term>|<alias>` keeps its prefix readable. */
const encItem = (id: string) => {
  const i = id.indexOf(":")
  return i < 0 ? enc(id) : `${id.slice(0, i)}:${enc(id.slice(i + 1))}`
}

/* --- projects ---------------------------------------------------------------------------- */

export interface RunBrief {
  id: string
  kind: string
  status: RunStatus
  started_at: string | null
  finished_at: string | null
}

/** One row of `GET /api/projects` (ontology/web/projects.py::project_dict). */
export interface Project {
  id: string
  slug: string
  name: string
  description: string
  created_at: string
  archived_at: string | null
  archived: boolean
  default: boolean
  latest_revision: number | null
  latest_revision_at: string | null
  sources: number
  last_build: RunBrief | null
  last_run: RunBrief | null
  active: boolean
  api_base: string
  /** the caller's role in it (accounts mode; admins are owners; off mode: owner) */
  role?: "viewer" | "reviewer" | "editor" | "owner" | string
  /** the caller's project permissions (`PROJECT_PERMISSIONS` in web/projects.py) */
  permissions?: string[]
  /** publish approval (only present while it is on) */
  publish_approval?: boolean
  published_revision?: number | null
  candidate_revision?: number | null
  /** the project's grade and whether the caller's clearance is below it (only while accounts
      and data grades are both on) */
  grade?: GradeCode
  locked?: boolean
}

/** An active agent token in `GET /api/projects/{project}/delete-impact`. */
export interface DeleteImpactToken {
  id: string
  name: string
  scopes: string[]
  last_used_at: string | null
  expires_at: string | null
  calls_30d: number
}

/** What deleting a project affects (`GET /api/projects/{project}/delete-impact`). */
export interface DeleteImpact {
  tokens: { active: DeleteImpactToken[]; inactive: number }
  sources: {
    files: { name: string; database: string }[]
    /** locators masked */
    database: { name: string; locator: string }[]
    documents: number
  }
  counts: {
    revisions: number
    exported_revisions: number
    review_decisions: number
    playground_conversations: number
    eval_items: number
    agent_proposals: number
    members: number
  }
}

export interface ProjectList {
  projects: Project[]
  default: string
  /** true when the list is the implicit default project only (`GET /api/projects` refused) */
  implicit?: boolean
}

/** The slug of the implicit default project (its URL segment, `/ui/p/default/...`). */
export const IMPLICIT_PROJECT = "default"

/** The project list when the service (or a gateway in front of it) refuses
    `GET /api/projects` with 403/404: one default project, served by the `/api/...` aliases. */
export function implicitProjectList(): ProjectList {
  const project: Project = {
    id: IMPLICIT_PROJECT, slug: IMPLICIT_PROJECT, name: "", description: "", created_at: "",
    archived_at: null, archived: false, default: true, latest_revision: null,
    latest_revision_at: null, sources: 0, last_build: null, last_run: null, active: false,
    api_base: API,
  }
  return { projects: [project], default: IMPLICIT_PROJECT, implicit: true }
}

/** `GET /api/projects`; a 403/404 without a project error code (a gateway that allows only
    the routes from before projects, an older service) falls back to the implicit default
    project and points its API calls at the `/api/...` aliases. */
async function listProjects(): Promise<ProjectList> {
  try {
    const list = await request<ProjectList>("/projects")
    setImplicitProject(null)
    return list
  } catch (err) {
    if (err instanceof ApiError && (err.status === 403 || err.status === 404) && err.code !== "unknown_project") {
      setImplicitProject(IMPLICIT_PROJECT)
      return implicitProjectList()
    }
    throw err
  }
}

export interface ProjectChange { name?: string; description?: string; slug?: string; publish_approval?: boolean }

/** A slug a project may take (create, or a rename to a different slug): 2-24 characters, a
    lowercase letter, then a-z, 0-9 and "-", with no "--" and no trailing "-" (the slug goes into
    the project's database names, `ontology_src_<slug_>__<name>`; the server refuses them). */
export const SLUG_RE = /^(?=.{2,24}$)[a-z](?:-?[a-z0-9])+$/
/** Any slug a project may already have (rows are never re-validated). */
export const EXISTING_SLUG_RE = /^[a-z][a-z0-9-]{1,23}$/
/** A new structured source name: a-z, 0-9 and "_", with no "__" and no "_" at the start or
    end ("__" separates the project from the source in database names). */
export const SOURCE_NAME_RE = /^[a-z0-9]+(?:_[a-z0-9]+)*$/
/** Slugs a project may not take: "r" + 4 or more digits names a legacy export folder. */
export const RESERVED_SLUG_RE = /^r\d{4,}$/

export interface ConceptQuery {
  q?: string
  kind?: string
  origin?: string
  source?: string
  /** one trust status (`TRUST_STATUSES`) */
  status?: string
  /** yes: confirmed by a person; stale: needing another look */
  verified?: string
  page?: number
  size?: number
  revision?: number | null
}

/* --- evaluation (ontology/web/eval_api.py) ------------------------------------------------- */

export type EvalExpected = "supported" | "contradicted" | "not_found"
export const EVAL_EXPECTED: readonly EvalExpected[] = ["supported", "contradicted", "not_found"]
/** What the claim check said; `error` = the check itself could not run for that claim. */
export type EvalVerdict = EvalExpected | "stale" | "error"
export type EvalRunStatus = "running" | "succeeded" | "failed" | "cancelled"

export interface EvalItem {
  id: string
  claim: string
  expected: EvalExpected
  note: string
  created_by: string
  created_at: string
}

export interface EvalMetrics {
  total: number
  correct: number
  accuracy: number
  supported_said: number
  supported_precision: number
  supported_recall: number
  fabricated_citations: number
  errors: number
  model_calls: number
  by_expected: Record<string, number>
  by_verdict: Record<string, number>
  passed?: boolean
}

export interface EvalRun {
  id: string
  revision: number
  status: EvalRunStatus
  started_by: string
  started_at: string
  finished_at: string | null
  error: string | null
  /** `{}` while the run is still going */
  metrics: Partial<EvalMetrics>
  done: number
  total: number
}

export interface EvalCitation {
  id?: string
  quote?: string
  document?: string
  sha256?: string
  [key: string]: unknown
}

export interface EvalResult {
  item_id: string
  claim: string
  expected: EvalExpected
  verdict: EvalVerdict
  reason: string
  citations: EvalCitation[]
  fabricated: number
  ms: number
  correct: boolean
  previous_verdict: EvalVerdict | null
  changed: boolean
}

export interface EvalRunDetail {
  run: EvalRun
  results: EvalResult[]
  previous_run_id: string | null
  previous_metrics: Partial<EvalMetrics> | null
  /** results whose verdict differs from the previous succeeded run */
  changed: number
}

export interface EvalImportResult {
  added: number
  skipped: number
  invalid: { index: number; detail: string }[]
  count: number
}

export interface EvalItemIn {
  claim: string
  expected: EvalExpected
  note?: string
}

export const api = {
  status: () => request<ServiceStatus>("/status"),
  testProvider: () => request<ProviderTest>("/providers/test", { method: "POST" }),
  settings: () => request<SettingsState>("/settings"),
  testSettings: (body: SettingsChange) => request<SettingsTest>("/settings/test", json("POST", body)),
  saveSettings: (body: SettingsChange) => request<SettingsSaved>("/settings", json("PUT", body)),
  restart: () => request<{ restart_id: string; previous_pid: number }>("/settings/restart", { method: "POST" }),
  restartState: (id: string) => request<RestartState>(`/settings/restart/${enc(id)}`),
  samples: () => request<SampleSet[]>("/samples"),
  /** *replace*: consent to replacing same-named sources that point elsewhere (409 sample_conflict). */
  loadSamples: (set: string, replace = false) =>
    request<SampleLoad>("/samples/load", json("POST", replace ? { set, replace: true } : { set })),
  /** One click from an empty project to a built sample ontology (409 project_not_empty,
      provider_not_ready, run_active). */
  trySamples: (set: string) => request<SampleTry>("/samples/try", json("POST", { set })),
  sources: () => request<{ sources: Source[] }>("/sources").then((r) => r.sources),
  addSourceUpload: (name: string, kind: "files" | "documents", files: File[]) => {
    const fd = new FormData()
    fd.append("name", name)
    fd.append("kind", kind)
    for (const f of files) fd.append("files", f, f.name)
    return request<Source>("/sources", { method: "POST", body: fd })
  },
  addSourceLocator: (body: { name: string; kind: SourceKind; locator: string; recursive: boolean }) =>
    request<Source>("/sources", json("POST", body)),
  deleteSource: (name: string, dropDb: boolean) =>
    request<{ removed: string; messages: string[] }>(
      `/sources/${enc(name)}${dropDb ? "?drop_db=true" : ""}`, { method: "DELETE" }),
  sourceProfile: (name: string) => request<SourceProfile>(`/sources/${enc(name)}/profile`),
  confirmGrades: (grades: Record<string, GradeCode>) =>
    request<{ sources: Source[] }>("/sources/grades", json("PUT", { grades })),
  runs: (limit = 40) => request<{ runs: Run[] }>(`/runs?limit=${limit}`).then((r) => r.runs),
  run: (id: string) => request<Run>(`/runs/${enc(id)}`),
  startRun: (body: RunRequest) => request<{ run_id: string }>("/runs", json("POST", body)),
  cancelRun: (id: string) =>
    request<{ run_id: string; cancel_requested: boolean }>(`/runs/${enc(id)}/cancel`, { method: "POST" }),
  runEventsUrl: (id: string) => `${projectApiBase()}/runs/${enc(id)}/events`,
  ontology: (revision?: number | null) =>
    request<OntologySummary>(`/ontology${revision ? `?revision=${revision}` : ""}`),
  quality: (revision?: number | null) =>
    request<OntologyQuality>(`/ontology/quality${revision ? `?revision=${revision}` : ""}`),
  revisions: (limit = 50) =>
    request<{ revisions: RevisionEntry[] }>(`/ontology/revisions?limit=${limit}`).then((r) => r.revisions),
  /** Defaults: *to* = the latest revision, *from* = the one before it. */
  diff: (from?: number | null, to?: number | null) => {
    const sp = new URLSearchParams()
    if (from) sp.set("from", String(from))
    if (to) sp.set("to", String(to))
    const qs = sp.toString()
    return request<OntologyDiff>(`/ontology/diff${qs ? `?${qs}` : ""}`)
  },
  publishState: () => request<PublishState>("/ontology/publish"),
  publish: (body: { expected_published: number | null; expected_candidate: number }) =>
    request<{ published_revision: number }>("/ontology/publish", json("POST", body)),
  restore: (revision: number) =>
    request<{ published_revision: number }>("/ontology/restore", json("POST", { revision })),
  freshness: (refresh = false) => request<FreshnessList>(`/sources/freshness${refresh ? "?refresh=1" : ""}`),
  review: (params: { category?: ReviewCategory | null; status?: ReviewStatus; page?: number; size?: number } = {}) => {
    const sp = new URLSearchParams({ status: params.status ?? "pending", page: String(params.page ?? 1),
                                     size: String(params.size ?? 20) })
    if (params.category) sp.set("category", params.category)
    return request<ReviewListing>(`/review?${sp}`).then((r) => ({ ...r, items: r.items.map(tidyReviewItem) }))
  },
  pendingCount: () => request<PendingCount>("/review/pending-count"),
  /** Item ids keep their ":" and "|" (the route takes a path); each part is encoded. */
  decide: (itemId: string, body: DecisionRequest) =>
    request<{ item: ReviewItem; decision: Decision }>(`/review/${encItem(itemId)}/decision`, json("POST", body))
      .then((r) => ({ ...r, item: r.item && tidyReviewItem(r.item) })),
  draftDefinition: (itemId: string) =>
    request<DefinitionDraft>(`/review/${encItem(itemId)}/draft`, { method: "POST" }),
  undoDecision: (itemId: string) =>
    request<{ removed: string }>(`/review/${encItem(itemId)}/decision`, { method: "DELETE" }),
  concepts: (params: ConceptQuery) => {
    const sp = new URLSearchParams({ page: String(params.page ?? 1), size: String(params.size ?? 30) })
    for (const k of ["q", "kind", "origin", "source", "status", "verified"] as const) {
      if (params[k]) sp.set(k, params[k]!)
    }
    if (params.revision) sp.set("revision", String(params.revision))
    return request<ConceptPage>(`/ontology/concepts?${sp}`).then((r) => ({ ...r, items: r.items.map(tidyConceptItem) }))
  },
  trust: () => request<TrustSummary>("/ontology/trust"),
  confirmations: (kind: SubjectKind, id: string) =>
    request<ConfirmationHistory>(`/ontology/confirmations?${new URLSearchParams({ kind, id })}`),
  confirm: (kind: SubjectKind, id: string, revision?: number | null) =>
    request<{ human_verified: HumanVerified | null }>(
      "/ontology/confirmations", json("POST", revision ? { kind, id, revision } : { kind, id })),
  unconfirm: (kind: SubjectKind, id: string) =>
    request<{ human_verified: HumanVerified | null }>(`/ontology/confirmations?${new URLSearchParams({ kind, id })}`, { method: "DELETE" }),
  contributors: () => request<Contributors>("/contributors"),
  setExpert: (area: string, actor: string, expert: boolean) =>
    request<Contributors>("/contributors/experts", json("PUT", { area, actor, expert })),
  setExpertThreshold: (value: number) =>
    request<Contributors>("/contributors/threshold", json("PUT", { value })),
  answerFeedback: (body: FeedbackRequest) =>
    request<{ id: string; verdict: string; status: string; review_item: string | null; duplicate?: boolean }>(
      "/playground/feedback", json("POST", body)),
  concept: (id: string, revision?: number | null) =>
    request<ConceptDetail>(`/ontology/concepts/${enc(id)}${revision ? `?revision=${revision}` : ""}`).then(tidyConcept),
  /** The whole unified graph with the evidence layer; the page filters layers client-side. */
  graph: () => request<GraphJson>("/ontology/graph?layer=all&evidence=true").then(tidyGraph),
  /** Explore when the whole graph was truncated: every node near *id*, uncapped. */
  graphNeighborhood: (id: string, depth: number, rels: readonly string[]) =>
    request<GraphNeighborhoodJson>(`/ontology/graph/neighborhood?${new URLSearchParams({
      id, depth: String(depth), rel: rels.join(","),
    })}`).then(tidyGraph),
  graphTree: (group: MindGroup) => request<MindTreeJson>(`/ontology/graph/tree?group=${group}`)
    .then((r) => ({ ...r, tree: tidyTreeNode(r.tree) })),
  exports: () => request<{ exports: ExportEntry[] }>("/exports").then((r) => r.exports),
  /** The whole revision folder as one zip (exactly the listed files). */
  exportZipUrl: (dir: string) => `${projectApiBase()}/exports/${enc(dir)}.zip`,
  /** Download URL for a single exported file inside *rev* (e.g. `r0002`, `ontology.ttl`). */
  exportFileUrl: (rev: string, path: string) =>
    `${projectApiBase()}/exports/${enc(rev)}/${path.split("/").map(enc).join("/")}`,
  /** Read an exported file as UTF-8 text (`?inline=true`, up to 5 MB). */
  exportFile: (rev: string, path: string) =>
    requestText(`/exports/${enc(rev)}/${path.split("/").map(enc).join("/")}?inline=true`),
  /** Verify a single claim against the project's evidence (read-only). */
  verifyClaim: (body: { statement: string; concept_ids?: string[] }) =>
    request<VerifyResult>("/verify", json("POST", body)),
  /** Stream a natural-language data query (SSE) against a structured source. */
  playgroundSql: (body: PlaygroundSqlRequest, onEvent: (ev: SseEvent) => void, signal?: AbortSignal) =>
    streamSse("/playground/sql", body, onEvent, signal),
  /** Run a read-only SPARQL query against the latest snapshot. */
  playgroundSparql: (body: PlaygroundSparqlRequest) =>
    request<SparqlResult>("/playground/sparql", json("POST", body)),
  /** Predefined SPARQL examples for the playground workbench. */
  sparqlExamples: (lang: string) =>
    request<{ examples: SparqlExample[] }>(`/playground/sparql/examples?lang=${encodeURIComponent(lang)}`)
      .then((r) => r.examples),
  agent: {
    tokens: () => request<{ tokens: AgentToken[] }>("/agent/tokens").then((r) => r.tokens),
    create: (body: AgentTokenIn) => request<AgentTokenIssued>("/agent/tokens", json("POST", body)),
    rotate: (id: string) => request<AgentTokenIssued>(`/agent/tokens/${enc(id)}/rotate`, { method: "POST" }),
    revoke: (id: string) => request<AgentToken>(`/agent/tokens/${enc(id)}`, { method: "DELETE" }),
    usage: (days = 30) => request<AgentUsage>(`/agent/usage?days=${days}`),
    tools: () => request<AgentToolsInfo>("/agent/tools"),
  },
  projects: {
    list: listProjects,
    create: (body: { slug: string; name?: string; description?: string }) =>
      request<Project>("/projects", json("POST", body)),
    update: (slug: string, body: ProjectChange) => request<Project>(`/projects/${enc(slug)}`, json("PATCH", body)),
    archive: (slug: string) => request<Project>(`/projects/${enc(slug)}/archive`, { method: "POST" }),
    unarchive: (slug: string) => request<Project>(`/projects/${enc(slug)}/unarchive`, { method: "POST" }),
    /** Permanently delete an archived project (installation admins). */
    delete: (slug: string) =>
      request<{ slug: string; sources: number; revisions: number }>(`/projects/${enc(slug)}`, { method: "DELETE" }),
    /** What deleting the project affects (installation admins). */
    deleteImpact: (slug: string) => request<DeleteImpact>(`/projects/${enc(slug)}/delete-impact`),
    /** The publish state of any project (the edit dialog reads `can_enable`). */
    publishState: (slug: string) => request<PublishState>(`/projects/${enc(slug)}/ontology/publish`),
  },
  eval: {
    items: () => request<{ items: EvalItem[]; count: number }>("/eval/items"),
    addItem: (body: EvalItemIn) => request<EvalItem>("/eval/items", json("POST", body)),
    importItems: (items: EvalItemIn[]) =>
      request<EvalImportResult>("/eval/items/import", json("POST", { items })),
    deleteItem: (id: string) => request<{ deleted: string }>(`/eval/items/${enc(id)}`, { method: "DELETE" }),
    /** The 40 labelled claims of the hanbit sample. */
    /** the labelled claims of sample set *set* (the server's own choice when omitted) */
    sample: (set?: string) => request<EvalImportResult>("/eval/sample", set ? json("POST", { set }) : { method: "POST" }),
    /** No revision: the one consumers read. With publish approval on: the published or the candidate. */
    startRun: (revision?: number) =>
      request<{ run: EvalRun }>("/eval/runs", revision ? json("POST", { revision }) : { method: "POST" }),
    runs: () => request<{ runs: EvalRun[] }>("/eval/runs").then((r) => r.runs),
    run: (id: string) => request<EvalRunDetail>(`/eval/runs/${enc(id)}`),
    cancel: (id: string) => request<{ run: EvalRun }>(`/eval/runs/${enc(id)}/cancel`, { method: "POST" }),
  },
  playground: {
    chat: (body: { question: string; history?: ChatTurn[]; top_k?: number; conversation_id?: string | null },
           onEvent: (ev: SseEvent) => void, signal?: AbortSignal) =>
      streamSse("/playground/chat", body, onEvent, signal),
    conversations: () =>
      request<{ conversations: PlaygroundConversation[] }>("/playground/conversations").then((r) => r.conversations),
    conversation: (id: string) =>
      request<Omit<PlaygroundConversation, "messages"> & { messages: StoredMessage[] }>(`/playground/conversations/${enc(id)}`),
    updateConversation: (id: string, body: { title?: string; visibility?: "private" | "project" }) =>
      request<PlaygroundConversation>(`/playground/conversations/${enc(id)}`, json("PATCH", body)),
    deleteConversation: (id: string) =>
      request<{ deleted: string }>(`/playground/conversations/${enc(id)}`, { method: "DELETE" }),
    suggestions: (lang: string) =>
      request<PlaygroundSuggestions>(`/playground/suggestions?lang=${encodeURIComponent(lang)}`),
    sql: (body: PlaygroundSqlRequest, onEvent: (ev: SseEvent) => void, signal?: AbortSignal) =>
      streamSse("/playground/sql", body, onEvent, signal),
    sparql: (body: PlaygroundSparqlRequest) =>
      request<SparqlResult>("/playground/sparql", json("POST", body)),
    sparqlExamples: (lang: string) =>
      request<{ examples: SparqlExample[] }>(`/playground/sparql/examples?lang=${encodeURIComponent(lang)}`)
        .then((r) => r.examples),
  },
}

export function errorMessage(err: unknown): string {
  // a role without the permission: name it (the server stays the judge)
  if (isForbidden(err)) return t("auth.forbidden", { permission: String(err.body?.permission ?? "") })
  // grade routing refused the request: a sentence in the UI language with the two grades
  const refusal = routingRefusal(err)
  if (refusal) return refusal
  // a write to an archived project: say so in the UI language
  if (err instanceof ApiError && err.code === "project_archived") return t("projects.error.project_archived")
  // confirmations and answer verdicts: the refusals a person can act on
  if (err instanceof ApiError && err.code && VERIFIED_ERRORS.has(err.code)) return t(`verified.error.${err.code}` as MessageKey)
  return err instanceof Error ? err.message : String(err)
}

const VERIFIED_ERRORS = new Set([
  "changed_since_viewed", "decided_in_review", "already_confirmed", "not_confirmed", "unknown_answer", "not_cited",
  "rate_limited",
])

const isGradeCode = (v: string): v is GradeCode => v === "O" || v === "S" || v === "C" || v === "R"

/** The sentence for a request grade routing refused (403 `model_not_allowed` /
    `embedding_not_allowed`), or null for any other error. */
export function routingRefusal(err: unknown): string | null {
  if (!(err instanceof ApiError) || err.status !== 403) return null
  if (err.code !== "model_not_allowed" && err.code !== "embedding_not_allowed") return null
  const grade = String(err.body?.grade ?? "")
  const limit = String(err.body?.limit ?? "")
  if (!isGradeCode(grade) || !isGradeCode(limit)) return null // an older server: keep its message
  const key: MessageKey =
    err.code !== "model_not_allowed"
      ? "routing.refused.embedding"
      : err.body?.reason === "internal_is_external"
        ? "routing.refused.internal_is_external"
        : "routing.refused.model"
  return t(key,
           { grade: t(`grade.${grade}` as MessageKey), limit: t(`grade.${limit}` as MessageKey) })
}

/** The text of a stream `error` event (`{status, error, detail, ...}`): the refusal sentence
    for a grade-routing refusal, else the server's detail. */
export function streamErrorMessage(d: Record<string, unknown>): string {
  const detail = String(d.detail ?? d.error)
  const refusal = routingRefusal(new ApiError(detail, Number(d.status) || 0, String(d.error ?? ""), d))
  return refusal ?? detail
}

/** Whether *err* says the project of the request is gone (renamed) or became read-only:
    the project list is out of date. */
export function isProjectStale(err: unknown): boolean {
  return err instanceof ApiError && (err.code === "unknown_project" || err.code === "project_archived")
}

/** 404 `no_snapshot`: nothing built yet (the pages show "Build first" instead of an error). */
export function isNoSnapshot(err: unknown): boolean {
  return err instanceof ApiError && err.status === 404 && err.code === "no_snapshot"
}

const CONCEPT_ID = /^(term|concept)-[a-z0-9_-]{1,100}$/

/** The `/api/ontology/concepts/{id}` id behind a playground citation chip, or null when the
    element is not a concept (a relation without an owner, a literal). Chip ids of Terms,
    document classes and individuals are the model locals already; relations and evidence
    point at their concept through `link` (`/concepts?concept=<store id>`) or `graph_link`. */
export function conceptIdOfChip(chip: ElementChip): string | null {
  if (CONCEPT_ID.test(chip.id)) return chip.id
  const query = (link: string) => new URLSearchParams(link.split("?")[1] ?? "")
  const legacy = query(chip.link).get("concept")
  if (legacy) {
    const id = CONCEPT_ID.test(legacy) ? legacy : `concept-${legacy}`
    if (CONCEPT_ID.test(id)) return id
  }
  const focus = query(chip.graph_link).get("focus")
  return focus && CONCEPT_ID.test(focus) ? focus : null
}

/** The node of a playground citation chip in the graph (`graph_link`'s `focus`), when it
    has one: a concept folded into a Term is drawn as that Term. */
export function graphNodeOfChip(chip: ElementChip): string | null {
  return new URLSearchParams(chip.graph_link.split("?")[1] ?? "").get("focus")
}

/** A local source database: `ontology_src_<source>` in the default project,
    `ontology_src_<project>__<source>` in another. Never shown. */
const SRC_DB = "ontology_src_[a-z0-9_]+"

/** Strip the internal `ontology_src_….` database prefix from a table identifier. */
export function cleanTableRef(raw: string): string {
  const m = raw.trim().match(new RegExp(`^${SRC_DB}\\.(.+)$`, "i"))
  return m ? m[1] : raw.trim()
}

/** A sentence without internal database names: `Contract (ontology_src_….public.contracts)`
    reads `Contract`, a bare `ontology_src_….public.contracts` reads `public.contracts`.
    For prose only (link sentences, rationales); query text keeps the stored names. */
export function cleanDbRefs(text: string): string {
  return text
    .replace(new RegExp(`\\s*\\(${SRC_DB}\\.[^()\\s]+\\)`, "gi"), "")
    .replace(new RegExp(`\\b${SRC_DB}\\.`, "gi"), "")
}

/** The name a concept is shown by. The engine keeps Term names unique across the whole
    installation by appending the table (`Contract (ontology_src_….public.contracts)`) to a
    name another project or source already uses; the stored name stays in ids and queries. */
export function conceptLabel(raw: string): string {
  return parseConceptName(raw).title
}

/** Parse a concept display name such as `Contract (ontology_src_guide__quick.public.contracts)`
    into its crisp human heading (`Contract`) and optional monospace schema/table tag (`public.contracts`).
    Ordinary parenthetical acronyms like `Annual Recurring Revenue (ARR)` stay untouched. */
export function parseConceptName(raw: string): { title: string; tableTag: string | null } {
  const m = raw.match(/^(.*?)\s*\(([^()]+)\)\s*$/)
  if (!m) return { title: raw, tableTag: null }
  const base = m[1].trim()
  const inner = m[2].trim()
  if (!base) return { title: raw, tableTag: null }
  const table = cleanTableRef(inner)
  if (table !== inner) return { title: base, tableTag: table }
  if (/^[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_.]*$/i.test(inner)) {
    return { title: base, tableTag: inner }
  }
  return { title: raw, tableTag: null }
}

/* --- responses without internal database names ------------------------------------------ */

function tidyNode<T extends GraphNodeJson>(n: T): T {
  if (n.type === "document") return n
  const name = parseConceptName(n.label)
  return name.tableTag ? { ...n, label: name.title, table_tag: name.tableTag } : n
}

function tidyGraph<T extends GraphJson>(g: T): T {
  return {
    ...g,
    nodes: g.nodes.map(tidyNode),
    edges: g.edges.map((e) => ({
      ...e, label: cleanDbRefs(e.label), ...(e.title === undefined ? {} : { title: cleanDbRefs(e.title) }),
    })),
  }
}

function tidyTreeNode(n: MindTreeNode): MindTreeNode {
  return {
    ...n,
    label: n.type === "document" ? n.label : conceptLabel(n.label),
    ...(n.children ? { children: n.children.map(tidyTreeNode) } : {}),
  }
}

const tidyLink = <T extends { label: string }>(a: T): T => ({ ...a, label: conceptLabel(a.label) })

function tidyConceptItem<T extends ConceptItem>(c: T): T {
  return {
    ...c,
    folded_into: c.folded_into && { ...c.folded_into, name: conceptLabel(c.folded_into.name) },
    alignment: c.alignment && { ...c.alignment, best: c.alignment.best && tidyLink(c.alignment.best) },
  }
}

function tidyConcept(c: ConceptDetail): ConceptDetail {
  return {
    ...tidyConceptItem(c),
    alignments: (c.alignments ?? []).map(tidyLink),
    relations: (c.relations ?? []).map((r) => ({
      ...r, other_label: conceptLabel(r.other_label ?? ""), label: cleanDbRefs(r.label ?? ""),
    })),
  }
}

function tidyReviewItem(item: ReviewItem): ReviewItem {
  return {
    ...item,
    concept: item.concept && { ...item.concept, name: conceptLabel(item.concept.name) },
    term: item.term && { ...item.term, name: conceptLabel(item.term.name) },
    ...(item.candidates ? { candidates: item.candidates.map((c) => ({ ...c, name: conceptLabel(c.name) })) } : {}),
    ...(item.rationale === undefined ? {} : { rationale: cleanDbRefs(item.rationale) }),
  }
}
