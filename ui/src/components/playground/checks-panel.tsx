/* The check questions of the project, in the playground's side panel: answers a person marked
   as right, asked again on the latest revision. A run calls no model. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { CheckCircle2, CircleDashed, Loader2, Play, Trash2, TriangleAlert, XCircle } from "lucide-react"
import { toast } from "sonner"

import { ErrorState } from "@/components/empty-state"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { keys } from "@/hooks/queries"
import { tn, useT } from "@/i18n"
import { api, errorMessage, type PlaygroundCheck } from "@/lib/api"
import { useCan } from "@/lib/auth"
import { cn } from "@/lib/utils"

/** Why a check does not pass, in one line. */
function Reason({ check }: { check: PlaygroundCheck }) {
  const t = useT()
  const d = check.last?.detail
  if (!check.last || check.last.status === "pass" || !d) return null
  if (check.last.status === "error") return <span>{d.message}</span>
  if (d.reason === "columns") return <span>{t("playground.check.why.columns")}</span>
  if (d.reason === "rows") return <span>{t("playground.check.why.rows", { missing: d.missing_count ?? 0, added: d.added_count ?? 0 })}</span>
  const names = [...(d.gone ?? []), ...(d.not_found ?? [])].map((c) => c.label).join(", ")
  return <span>{t((d.gone ?? []).length ? "playground.check.why.gone" : "playground.check.why.notFound", { names })}</span>
}

export function ChecksPanel() {
  const t = useT()
  const qc = useQueryClient()
  const canManage = useCan("playground.manage")
  const q = useQuery({ queryKey: keys.playgroundChecks, queryFn: api.playground.checks })
  const run = useMutation({
    mutationFn: api.playground.runChecks,
    onSuccess: (data) => qc.setQueryData(keys.playgroundChecks, data),
    onError: (e) => toast.error(t("playground.check.runFailed"), { description: errorMessage(e) }),
  })
  const remove = useMutation({
    mutationFn: (id: string) => api.playground.deleteCheck(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.playgroundChecks }),
    onError: (e) => toast.error(errorMessage(e)),
  })
  if (q.error) return <div className="p-4"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
  if (!q.data) return <div className="grid gap-3 p-4"><Skeleton className="h-8" /><Skeleton className="h-24" /></div>
  const { checks, counts, revision } = q.data
  return (
    <div className="grid gap-3 p-4" id="inspector-checks">
      <p className="text-xs leading-relaxed text-muted-foreground">{t("playground.check.hint")}</p>
      {checks.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" id="btn-run-checks" disabled={!canManage || run.isPending || revision == null} onClick={() => run.mutate()}>
            {run.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />}
            {run.isPending ? t("playground.check.running") : t("playground.check.run")}
          </Button>
          <span className="text-xs text-muted-foreground tabular-nums" id="checks-summary">
            {t("playground.check.summary", { pass: counts.pass, fail: counts.fail + counts.error, stale: counts.stale })}
          </span>
        </div>
      )}
      {!checks.length ? (
        <p className="text-sm leading-relaxed text-muted-foreground" id="checks-empty">{t("playground.check.empty")}</p>
      ) : (
        <ul className="grid gap-2" id="checks-list">
          {checks.map((c) => {
            const state = c.stale || !c.last ? "stale" : c.last.status
            const Icon = state === "pass" ? CheckCircle2 : state === "fail" ? XCircle : state === "error" ? TriangleAlert : CircleDashed
            return (
              <li key={c.id} data-check={c.id} data-state={state} className="grid min-w-0 gap-1 rounded-lg border px-3 py-2">
                <div className="flex min-w-0 items-start gap-2">
                  <Icon aria-hidden className={cn("mt-0.5 size-4 shrink-0", state === "pass" ? "text-green-900"
                    : state === "fail" ? "text-destructive" : state === "error" ? "text-amber-900" : "text-muted-foreground")} />
                  <p className={cn("min-w-0 flex-1 text-sm [overflow-wrap:anywhere]", c.mode === "sparql" && "line-clamp-3 text-label-12-mono")}>{c.question}</p>
                  {canManage && (
                    <Button size="icon" variant="ghost" className="size-6 shrink-0" disabled={remove.isPending}
                            aria-label={t("playground.check.delete")} data-action="delete-check" onClick={() => remove.mutate(c.id)}>
                      <Trash2 aria-hidden />
                    </Button>
                  )}
                </div>
                <p className="pl-6 text-xs text-muted-foreground">
                  {t(`playground.check.state.${state}`)}
                  {c.last && <> · {t("playground.check.at", { n: c.last.revision })}</>}
                  {state !== "stale" && state !== "pass" && <> · <Reason check={c} /></>}
                </p>
              </li>
            )
          })}
        </ul>
      )}
      {checks.length > 0 && <p className="text-xs text-muted-foreground">{tn("playground.check.count", checks.length)}</p>}
    </div>
  )
}
