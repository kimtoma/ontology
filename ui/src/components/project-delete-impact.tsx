/* What deleting a project affects, inside the delete dialog: the agent tokens and external
   databases that lose their connection (a warning), then one line of what else goes. Fetched
   only while the dialog is open (the component mounts with it). */

import { useQuery } from "@tanstack/react-query"
import { TriangleAlert } from "lucide-react"

import { Skeleton } from "@/components/ui/skeleton"
import { fmtDate, tn, useT } from "@/i18n"
import { api, type DeleteImpact } from "@/lib/api"
import { ago } from "@/lib/ops"

const deleteImpactKey = (slug: string) => ["p", slug, "delete-impact"] as const

/** "4 sources (1 file source with its database, 2 document sources)" items, zeros left out. */
function alsoDeleted(t: ReturnType<typeof useT>, { tokens, sources, counts }: DeleteImpact): string[] {
  const out: string[] = []
  const withDetail = (main: string, detail: string[]) =>
    detail.length ? t("projects.impact.detail", { main, detail: detail.join(", ") }) : main
  const nSources = sources.files.length + sources.database.length + sources.documents
  if (nSources) {
    const detail = []
    if (sources.files.length) detail.push(tn("projects.impact.files", sources.files.length))
    if (sources.documents) detail.push(tn("projects.impact.documents", sources.documents))
    out.push(withDetail(tn("projects.impact.sources", nSources), detail))
  }
  const exported = counts.exported_revisions ? [tn("projects.impact.exported", counts.exported_revisions)] : []
  if (counts.revisions) out.push(withDetail(tn("projects.impact.revisions", counts.revisions), exported))
  else out.push(...exported)
  const rest: [string, number][] = [
    ["projects.impact.decisions", counts.review_decisions],
    ["projects.impact.conversations", counts.playground_conversations],
    ["projects.impact.evalItems", counts.eval_items],
    ["projects.impact.proposals", counts.agent_proposals],
    ["projects.impact.members", counts.members],
    ["projects.impact.inactiveTokens", tokens.inactive],
  ]
  for (const [key, n] of rest) if (n) out.push(tn(key, n))
  return out
}

export function DeleteImpactPanel({ slug }: { slug: string }) {
  const t = useT()
  const impact = useQuery({ queryKey: deleteImpactKey(slug), queryFn: () => api.projects.deleteImpact(slug) })
  if (impact.isPending) return <Skeleton className="h-28" data-impact="loading" />
  if (impact.error) {
    return <p className="text-sm text-muted-foreground" data-impact="error">{t("projects.impact.loadFailed")}</p>
  }
  const { tokens, sources } = impact.data
  const active = tokens.active
  const databases = sources.database
  const also = alsoDeleted(t, impact.data)
  return (
    <div className="grid min-w-0 gap-3 text-sm" id="delete-impact">
      {active.length || databases.length ? (
        <section className="grid min-w-0 gap-2 rounded-lg border border-amber-400 bg-amber-100 px-3 py-2.5"
                 data-impact="external" aria-labelledby="delete-impact-external">
          <h3 id="delete-impact-external" className="flex items-center gap-1.5 font-medium text-amber-900">
            <TriangleAlert className="size-4 shrink-0" aria-hidden /> {t("projects.impact.external")}
          </h3>
          {active.length > 0 && (
            <div className="grid min-w-0 gap-1">
              <p>{tn("projects.impact.tokens", active.length)}</p>
              <ul className="grid max-h-24 min-w-0 gap-0.5 overflow-auto text-xs" data-impact-list="tokens">
                {active.map((token) => (
                  <li key={token.id} className="flex min-w-0 flex-wrap gap-x-1.5" data-token={token.id}>
                    <span className="truncate font-medium" title={token.name}>{token.name}</span>
                    <span className="text-muted-foreground" title={token.last_used_at ? fmtDate(token.last_used_at) : undefined}>
                      · {token.last_used_at
                        ? t("projects.impact.lastUsed", { when: ago(token.last_used_at) })
                        : t("projects.impact.neverUsed")}
                    </span>
                    <span className="text-muted-foreground tabular-nums">· {tn("projects.impact.calls", token.calls_30d)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {databases.length > 0 && (
            <div className="grid min-w-0 gap-1">
              <p>{tn("projects.impact.databases", databases.length)}</p>
              <ul className="grid max-h-24 min-w-0 gap-0.5 overflow-auto text-xs" data-impact-list="databases">
                {databases.map((db) => (
                  <li key={db.name} className="flex min-w-0 gap-1.5" data-database={db.name}>
                    <span className="shrink-0 font-medium">{db.name}</span>
                    <span className="text-muted-foreground" aria-hidden>·</span>
                    <span className="min-w-0 truncate text-label-12-mono text-muted-foreground" title={db.locator}>
                      {db.locator}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      ) : (
        <p className="text-muted-foreground" data-impact="none">{t("projects.impact.none")}</p>
      )}
      {also.length > 0 && (
        <section className="grid min-w-0 gap-0.5" data-impact="deleted" aria-labelledby="delete-impact-deleted">
          <h3 id="delete-impact-deleted" className="text-xs font-medium text-muted-foreground">
            {t("projects.impact.alsoDeleted")}
          </h3>
          <p className="text-pretty">{also.join(" · ")}</p>
        </section>
      )}
    </div>
  )
}
