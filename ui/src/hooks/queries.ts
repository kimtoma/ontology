import { useQuery, type QueryClient } from "@tanstack/react-query"

import { api, ApiError, getCurrentProject, isClearanceRefusal, type EvalRun } from "@/lib/api"
import { useLocked } from "@/lib/project"

/** The query-key prefix of the current project: caches of two projects never mix, and
    switching projects refetches. */
const scope = () => ["p", getCurrentProject() ?? ""] as const

export const keys = {
  // installation-wide
  status: ["status"] as const,
  settings: ["settings"] as const,
  projects: ["projects"] as const,
  me: ["auth", "me"] as const,
  users: ["users"] as const,
  members: (slug: string) => ["members", slug] as const,
  audit: (q: object) => ["audit", q] as const,
  auditActions: (project: string | null) => ["audit-actions", project] as const,
  // the current project's (getters: read at use, after the project route set the project)
  get scope() { return scope() },
  get sources() { return [...scope(), "sources"] as const },
  get sourceProfiles() { return [...scope(), "source-profile"] as const },
  sourceProfile: (name: string) => [...scope(), "source-profile", name] as const,
  get runs() { return [...scope(), "runs"] as const },
  run: (id: string) => [...scope(), "run", id] as const,
  get ontology() { return [...scope(), "ontology"] as const },
  get quality() { return [...scope(), "quality"] as const },
  qualityRev: (rev?: number | null) => [...scope(), "quality", rev ?? null] as const,
  get conceptsAll() { return [...scope(), "concepts"] as const },
  concepts: (p: object) => [...scope(), "concepts", p] as const,
  get conceptAll() { return [...scope(), "concept"] as const },
  concept: (id: string) => [...scope(), "concept", id] as const,
  get exports() { return [...scope(), "exports"] as const },
  get graph() { return [...scope(), "graph"] as const },
  graphNeighborhood: (id: string, depth: number, rels: string) => [...scope(), "graph", "neighborhood", id, depth, rels] as const,
  graphTree: (group: string) => [...scope(), "graph", "tree", group] as const,
  get samples() { return [...scope(), "samples"] as const },
  get review() { return [...scope(), "review"] as const },
  reviewPage: (p: object) => [...scope(), "review", p] as const,
  get pendingCount() { return [...scope(), "review-pending"] as const },
  get publish() { return [...scope(), "publish"] as const },
  get revisions() { return [...scope(), "revisions"] as const },
  get trust() { return [...scope(), "trust"] as const },
  get contributors() { return [...scope(), "contributors"] as const },
  confirmations: (kind: string, id: string) => [...scope(), "confirmations", kind, id] as const,
  get diffAll() { return [...scope(), "diff"] as const },
  diff: (from: number | null | undefined, to: number | null | undefined) =>
    [...scope(), "diff", from ?? null, to ?? null] as const,
  get freshness() { return [...scope(), "freshness"] as const },
  get agentTokens() { return [...scope(), "agent-tokens"] as const },
  get agentUsage() { return [...scope(), "agent-usage"] as const },
  get agentTools() { return [...scope(), "agent-tools"] as const },
  get playgroundConversations() { return [...scope(), "playground-conversations"] as const },
  playgroundConversation: (id: string) => [...scope(), "playground-conversation", id] as const,
  get evalItems() { return [...scope(), "eval-items"] as const },
  get evalRuns() { return [...scope(), "eval-runs"] as const },
  evalRun: (id: string) => [...scope(), "eval-run", id] as const,
  playgroundSuggestions: (lang: string) => [...scope(), "playground-suggestions", lang] as const,
  sparqlExamples: (lang: string) => [...scope(), "sparql-examples", lang] as const,
}

/** The review inbox and its badge poll this often (and refresh after decisions and runs). */
export const REVIEW_POLL_MS = 30_000

/** Everything a finished run (build, export, apply) may have changed. */
export function invalidateAfterRun(qc: QueryClient) {
  for (const key of [keys.runs, keys.sources, keys.sourceProfiles, keys.exports, keys.ontology, keys.quality, keys.graph,
                     keys.conceptsAll, keys.conceptAll, keys.review, keys.pendingCount, keys.revisions, keys.diffAll,
                     keys.freshness, keys.projects, keys.publish]) {
    qc.invalidateQueries({ queryKey: key })
  }
}

/** After publishing, restoring or switching approval: everything the project's pages read
    (consumers now see another revision), and the project rows. */
export function invalidateAfterPublish(qc: QueryClient) {
  qc.invalidateQueries({ queryKey: keys.scope })
  qc.invalidateQueries({ queryKey: keys.projects })
}

/** After a decision: the inbox, its badge, the concept details that show decisions and the
    contribution figures. */
export function invalidateAfterDecision(qc: QueryClient) {
  for (const key of [keys.pendingCount, keys.conceptAll, keys.contributors]) {
    qc.invalidateQueries({ queryKey: key })
  }
}

/** No retry for answers that will not change by retrying (404 no_snapshot, 400 ...). */
const retryServerErrors = (count: number, err: unknown) =>
  count < 1 && !(err instanceof ApiError && err.status >= 400 && err.status < 500)

/** The app-wide default: one retry, but never for a 403 `clearance` (it does not change by retrying). */
export const retryUnlessCleared = (count: number, err: unknown) => count < 1 && !isClearanceRefusal(err)

export const useStatus = () =>
  useQuery({ queryKey: keys.status, queryFn: api.status, refetchInterval: 60_000 })

export const useSources = () => useQuery({ queryKey: keys.sources, queryFn: api.sources })

/** The column summaries and lineage of one source; asked only while its panel is open. */
export const useSourceProfile = (name: string) =>
  useQuery({ queryKey: keys.sourceProfile(name), queryFn: () => api.sourceProfile(name), retry: retryServerErrors })

/** `/api/ontology`: revision, workspace and counts of the latest snapshot. */
export const useOntology = () =>
  useQuery({ queryKey: keys.ontology, queryFn: () => api.ontology(), retry: retryServerErrors })

/** `/api/ontology/quality`: completeness checks of one snapshot revision (default: latest). */
export const useQuality = (revision?: number | null) =>
  useQuery({ queryKey: keys.qualityRev(revision), queryFn: () => api.quality(revision), retry: retryServerErrors })

/** `/api/runs`: recent build, apply and export runs. */
export const useRuns = (limit = 40) =>
  useQuery({
    queryKey: limit === 40 ? keys.runs : [...keys.runs, limit],
    queryFn: () => api.runs(limit),
  })

/** `/api/exports`: exported revision bundles. */
export const useExports = () => useQuery({ queryKey: keys.exports, queryFn: api.exports })

/** `/api/playground/sparql/examples`: built-in read-only SPARQL templates, titled in *lang*. */
export const useSparqlExamples = (lang: string) =>
  useQuery({ queryKey: keys.sparqlExamples(lang), queryFn: () => api.sparqlExamples(lang), staleTime: 5 * 60_000 })

/** `/api/review/pending-count`: the nav badge and the apply banner. */
export const usePendingCount = () => {
  const locked = useLocked()  // a project above the caller's clearance refuses it: not asked
  return useQuery({ queryKey: keys.pendingCount, queryFn: api.pendingCount, retry: retryServerErrors,
                    refetchInterval: REVIEW_POLL_MS, enabled: !locked })
}

/** `GET .../ontology/publish`; only asked while approval is on (`enabled`). Polled while an
    evaluation of the candidate or the published revision runs. */
export const usePublishState = (enabled: boolean) =>
  useQuery({
    queryKey: keys.publish, queryFn: api.publishState, enabled, retry: retryServerErrors,
    refetchInterval: (q) => {
      const e = q.state.data?.evaluation
      return e?.candidate?.running || e?.published?.running ? EVAL_POLL_MS : false
    },
  })

export const useSamples = () => {
  const locked = useLocked()
  return useQuery({ queryKey: keys.samples, queryFn: api.samples, enabled: !locked })
}

/** `GET /contributors`: the one source of the contributor card, the Members table and the
    Overview panel. */
export const useContributors = (enabled = true) => {
  const locked = useLocked()
  return useQuery({ queryKey: keys.contributors, queryFn: api.contributors, retry: retryServerErrors,
                    staleTime: 15_000, enabled: enabled && !locked })
}

/** After confirming or taking a confirmation back: every view that shows the mark. */
export function invalidateAfterConfirmation(qc: QueryClient) {
  for (const key of [keys.conceptsAll, keys.conceptAll, keys.graph, keys.trust, keys.contributors, keys.review,
                     [...keys.scope, "confirmations"]]) {
    qc.invalidateQueries({ queryKey: key })
  }
}

export { retryServerErrors }

/** `GET /api/projects` (all of them, archived too) and the default project's slug. */
export const useProjects = () =>
  useQuery({ queryKey: keys.projects, queryFn: api.projects.list, staleTime: 10_000 })

/** The evaluation page polls a running run this often. */
export const EVAL_POLL_MS = 2_000

export const useEvalItems = () => useQuery({ queryKey: keys.evalItems, queryFn: api.eval.items })

/** The project's recent evaluation runs (polled while one is running). */
export const useEvalRuns = () =>
  useQuery({
    queryKey: keys.evalRuns, queryFn: api.eval.runs,
    refetchInterval: (q) => (q.state.data?.some((r: EvalRun) => r.status === "running") ? EVAL_POLL_MS : false),
  })

/** One run with its results (polled while it runs); no id = disabled. */
export const useEvalRun = (id: string | null) =>
  useQuery({
    queryKey: keys.evalRun(id ?? ""), queryFn: () => api.eval.run(id as string), enabled: !!id,
    refetchInterval: (q) => (q.state.data?.run.status === "running" ? EVAL_POLL_MS : false),
  })
