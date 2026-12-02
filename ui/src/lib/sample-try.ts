/* "Try with sample data": the stages a sample build is shown in, and what the browser
   remembers about the run it started (per project). Pure helpers: the component feeds them
   the run, the tests feed them fixtures. */

import type { Run, Step } from "@/lib/api"
import type { MessageKey } from "@/i18n/core"

/** The sample set the one-click path builds. */
export const TRY_SET = "quickstart"

export const STAGES = ["tables", "understand", "read", "concepts", "merge", "link", "save"] as const
export type StageId = (typeof STAGES)[number]
export type StageState = "done" | "active" | "pending" | "failed"

export const STAGE_LABEL: Record<StageId, MessageKey> = {
  tables: "try.stage.tables", understand: "try.stage.understand", read: "try.stage.read",
  concepts: "try.stage.concepts", merge: "try.stage.merge", link: "try.stage.link", save: "try.stage.save",
}

/** The friendly stage of a build step name (`structured:<src>:load`, `documents:<src>:read`,
    `align:<src>`, `merge`, `snapshot`); null for anything else (per-chunk sub-steps). */
export function stageOfStep(name: string): StageId | null {
  const parts = name.split(":")
  const head = parts[0]
  if (head === "structured" && parts.length >= 3) return parts[2] === "compile" ? "understand" : "tables"
  if (head === "documents" && parts.length >= 3) {
    return parts[2] === "read" ? "read" : parts[2] === "extract" ? "concepts" : parts[2] === "consolidate" ? "merge" : null
  }
  if (head === "align" && parts.length >= 2) return "link"
  if (name === "merge" || name === "snapshot") return "save"
  return null
}

const FINISHED = new Set(["succeeded", "skipped"])

/** Where each stage stands: a stage before the furthest one that has started is done; the
    furthest is active until all its steps finished; a succeeded run is done everywhere; a
    failed one marks its stage failed. */
export function stageStates(run: Pick<Run, "status" | "steps"> | undefined): { id: StageId; state: StageState }[] {
  const steps: Step[] = run?.steps ?? []
  const byStage = new Map<StageId, Step[]>()
  for (const s of steps) {
    const stage = stageOfStep(s.name)
    if (stage) byStage.set(stage, [...(byStage.get(stage) ?? []), s])
  }
  let furthest = -1
  STAGES.forEach((id, i) => { if (byStage.has(id)) furthest = i })
  return STAGES.map((id, i) => {
    if (run?.status === "succeeded") return { id, state: "done" as const }
    if (i < furthest) return { id, state: "done" as const }
    if (i > furthest) return { id, state: "pending" as const }
    const own = byStage.get(id) ?? []
    if (own.some((s) => s.status === "failed") || (run && (run.status === "failed" || run.status === "cancelled"))) {
      return { id, state: "failed" as const }
    }
    return { id, state: own.length && own.every((s) => FINISHED.has(s.status)) ? "done" as const : "active" as const }
  })
}

/** The stage to name while the build runs: the first that is not done (null when all are). */
export function currentStage(run: Pick<Run, "status" | "steps"> | undefined): StageId | null {
  return stageStates(run).find((s) => s.state !== "done")?.id ?? null
}

/* --- what the browser remembers (per project; private mode just forgets) ------------------- */

const key = (slug: string, what: "run" | "dismissed" | "pending") => `ontology.try.${what}.${slug || "default"}`

function read(k: string): string | null {
  try { return localStorage.getItem(k) } catch { return null }
}
function write(k: string, v: string | null) {
  try { if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v) } catch { /* private mode */ }
}

/** The run the sample build of *slug* started. */
export const getTryRun = (slug: string) => read(key(slug, "run"))
export const setTryRun = (slug: string, runId: string | null) => {
  write(key(slug, "run"), runId)
  if (runId) write(key(slug, "dismissed"), null)
}
/** The "ready" card was dismissed. */
export const isTryDismissed = (slug: string) => read(key(slug, "dismissed")) === "1"
export const dismissTry = (slug: string) => write(key(slug, "dismissed"), "1")
/** The new-project dialog asked for sample data: the project's home starts it once. */
export const getTryPending = (slug: string) => read(key(slug, "pending")) === "1"
export const setTryPending = (slug: string, on: boolean) => write(key(slug, "pending"), on ? "1" : null)
