/* The living-ontology operations helpers of the Overview and Review pages: relative time,
   freshness reasons in plain words and the operations notices. Pure: the
   pages feed them the query results, the tests feed them fixtures. */

import { t, tn, type MessageKey } from "@/i18n/core"
import type {
  ExportEntry, FreshnessReason, OntologySummary, PendingCount, Run,
  SourceFreshness,
} from "@/lib/api"
import { isActiveRun, latestExport } from "@/lib/checklist"
import { RUN_LABEL } from "@/lib/labels"

const DAY_MS = 86_400_000
/** A source read longer ago than this, whose changes the check cannot see, is worth a notice. */
export const OLD_READ_DAYS = 7

/** "just now", "5 min ago", "3 h ago", "9 days ago" ("" for a missing or bad date). */
export function ago(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return ""
  const then = new Date(iso).getTime()
  if (!Number.isFinite(then)) return ""
  const s = Math.max(0, (now - then) / 1000)
  if (s < 60) return t("ago.now")
  if (s < 3600) return t("ago.m", { n: Math.floor(s / 60) })
  if (s < 86400) return t("ago.h", { n: Math.floor(s / 3600) })
  return tn("ago.d", Math.floor(s / 86400))
}

/** One freshness reason in plain words: "3 files added", "the database schema changed". */
export function reasonText(r: FreshnessReason, first = false): string {
  if (r.kind === "files_added") return tn("fresh.files_added", r.count)
  if (r.kind === "files_changed" || r.kind === "files_removed") {
    // the noun goes on the first reason only: "3 files added, 1 changed" / "2 files changed"
    return tn(first ? `fresh.${r.kind}.first` : `fresh.${r.kind}`, r.count)
  }
  const key = `fresh.${r.kind}` as MessageKey
  const text = t(key)
  return text === key ? r.kind : text
}

/** Every reason of a source: "3 files added, 1 changed"; an unknown state names the error. */
export function freshnessText(row: SourceFreshness): string {
  if (row.state === "unknown") return t("fresh.unknown", { error: row.error ?? "?" })
  return row.reasons.map((r, i) => reasonText(r, i === 0)).join(", ")
}

/** Sources a resume build should cover (stale or never built; unknown ones are left out). */
export const staleSources = (rows: SourceFreshness[] | undefined) =>
  (rows ?? []).filter((r) => r.stale === true).map((r) => r.name)

/** build = a resume build of the changed sources */
export type NoticeAction = "apply" | "export" | "build" | "open-run"
export interface Notice {
  id: "old-read" | "unapplied" | "export" | "stale" | "failed"
  tone: "info" | "warn" | "error"
  text: string
  action?: NoticeAction
  runId?: string
}

export interface NoticeInput {
  ontology?: OntologySummary | null
  runs?: Run[]
  exports?: ExportEntry[]
  pending?: PendingCount
  freshness?: SourceFreshness[]
  now?: number
}

/** The source the freshness check cannot vouch for and that was read longest ago: a database
    (compared by its schema only, so changed rows go unseen) or one that could not be checked.
    Files and documents sources are compared by content, so "fresh" there means unchanged. */
export function oldestUnverified(rows: SourceFreshness[] | undefined): SourceFreshness | undefined {
  return (rows ?? [])
    .filter((r) => r.last_built_at && (r.state === "unknown" || (r.kind === "database" && r.state === "fresh")))
    .sort((a, b) => new Date(a.last_built_at!).getTime() - new Date(b.last_built_at!).getTime())[0]
}

/** What an operator should look at: a failed last run, unapplied decisions, changed sources,
    a source read long ago that cannot be checked, an export behind the latest revision.
    Data still loading adds nothing. */
export function opsNotices(input: NoticeInput): Notice[] {
  const now = input.now ?? Date.now()
  const out: Notice[] = []
  const runs = input.runs ?? []
  const last = runs.find((r) => !isActiveRun(r))
  if (last?.status === "failed") {
    out.push({ id: "failed", tone: "error", runId: last.id, action: "open-run",
               text: t("overview.notice.failed", { kind: RUN_LABEL[last.kind] ?? last.kind }) })
  }
  const unapplied = input.pending?.unapplied ?? 0
  if (unapplied > 0) {
    out.push({ id: "unapplied", tone: "warn", action: "apply", text: tn("overview.notice.unapplied", unapplied) })
  }
  const stale = staleSources(input.freshness).length
  if (stale > 0) out.push({ id: "stale", tone: "warn", action: "build", text: tn("overview.notice.stale", stale) })
  // age alone is no news: sources confirmed unchanged stay quiet. The notice names a source by
  // the same read time its row shows (last_built_at), so the two can be reconciled.
  const unsure = oldestUnverified(input.freshness)
  if (unsure) {
    const days = Math.floor((now - new Date(unsure.last_built_at!).getTime()) / DAY_MS)
    if (days >= OLD_READ_DAYS) {
      const why = unsure.state === "unknown" ? "unknown" : "database"
      out.push({ id: "old-read", tone: "info", text: tn(`overview.notice.oldRead.${why}`, days, { name: unsure.name }) })
    }
  }
  if (input.ontology && input.exports) {
    const latest = latestExport(input.exports)
    if (!latest) {
      out.push({ id: "export", tone: "info", action: "export",
                 text: t("overview.notice.noExport", { revision: input.ontology.revision }) })
    } else if (latest.revision < input.ontology.revision) {
      out.push({ id: "export", tone: "info", action: "export",
                 text: t("overview.notice.export", { export: latest.revision, revision: input.ontology.revision }) })
    }
  }
  return out
}
