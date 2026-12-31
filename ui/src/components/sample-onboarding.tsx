/* One-click onboarding on an empty project: "Try with sample data" starts the sample, its
   evaluation set and a build from recorded model answers (POST /api/samples/try), shows the
   build's progress in friendly stages, and ends with three next steps. The run id is kept in
   the browser per project, so the "ready" card also shows on the Overview that replaces the
   setup page when the build finishes. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { CheckCircle2, Circle, FlaskConical, ListChecks, Loader2, Network, PackageOpen, Play, X, XCircle } from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { ProjectLink as Link } from "@/components/project-link"
import { RunSheet } from "@/components/run-sheet"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { keys } from "@/hooks/queries"
import { useNow } from "@/hooks/use-now"
import { useT } from "@/i18n"
import { api, errorMessage, type Run } from "@/lib/api"
import { isActiveRun } from "@/lib/checklist"
import { fmtSeconds, runSeconds, STATUS_LABEL } from "@/lib/labels"
import { useCan } from "@/lib/auth"
import { useArchived, useProject } from "@/lib/project"
import {
  currentStage, dismissTry, getTryPending, getTryRun, isTryDismissed, setTryPending, setTryRun,
  STAGE_LABEL, stageStates, TRY_SET,
} from "@/lib/sample-try"
import { cn } from "@/lib/utils"
import { toastError } from "@/lib/toast-error"

const POLL_MS = 3000

function Progress({ run, onOpen }: { run: Run | undefined; onOpen: () => void }) {
  const t = useT()
  const active = !run || isActiveRun(run)
  const now = useNow(active)
  const secs = run ? runSeconds(run, run.steps, active ? now : undefined) : null
  const stage = currentStage(run)
  return (
    <section id="try-progress" aria-live="polite" className="grid gap-3 rounded-xl border border-primary/40 bg-card p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 font-semibold">
          <Loader2 className="size-4 animate-spin" aria-hidden /> {t("try.progress.title")}
        </h2>
        {secs != null && <span className="text-sm tabular-nums text-muted-foreground" id="try-elapsed">{t("try.progress.elapsed", { time: fmtSeconds(secs) })}</span>}
      </div>
      <ol className="grid gap-1.5 sm:grid-cols-2" id="try-stages">
        {stageStates(run).map(({ id, state }) => (
          <li key={id} data-stage={id} data-state={state}
              className={cn("flex items-center gap-2 text-sm", state === "pending" && "text-muted-foreground")}>
            {state === "done" ? <CheckCircle2 className="size-4 text-green-900" aria-hidden />
              : state === "active" ? <Loader2 className="size-4 animate-spin" aria-hidden />
              : state === "failed" ? <XCircle className="size-4 text-destructive" aria-hidden />
              : <Circle className="size-4" aria-hidden />}
            <span className={cn(state === "active" && "font-medium")}>{t(STAGE_LABEL[id])}</span>
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap items-center gap-3">
        {stage && <p className="text-xs text-muted-foreground" id="try-now">{t("try.progress.now", { stage: t(STAGE_LABEL[stage]) })}</p>}
        <Button variant="ghost" size="sm" onClick={onOpen} id="btn-try-details">{t("try.progress.open")}</Button>
      </div>
    </section>
  )
}

function Ready({ onDismiss }: { onDismiss: () => void }) {
  const t = useT()
  const question = encodeURIComponent(t("try.exampleQuestion"))
  return (
    <section id="try-ready" className="grid gap-3 rounded-xl border border-success/60 bg-card p-4 sm:p-5">
      <div className="flex items-start justify-between gap-2">
        <h2 className="flex items-center gap-2 font-semibold">
          <CheckCircle2 className="size-4 text-green-900" aria-hidden /> {t("try.ready.title")}
        </h2>
        <Button variant="ghost" size="icon" className="size-7" onClick={onDismiss} aria-label={t("try.dismiss")} id="btn-try-dismiss">
          <X aria-hidden />
        </Button>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button asChild><Link to={`/playground?q=${question}`} id="try-ask"><FlaskConical aria-hidden /> {t("try.ready.ask")}</Link></Button>
        <Button variant="outline" asChild><Link to="/eval" id="try-eval"><ListChecks aria-hidden /> {t("try.ready.eval")}</Link></Button>
        <Button variant="outline" asChild><Link to="/ontology" id="try-explore"><Network aria-hidden /> {t("try.ready.explore")}</Link></Button>
      </div>
      <p className="text-xs text-muted-foreground" id="try-note">{t("try.ready.note")}</p>
    </section>
  )
}

/** The card's frame while it is unknown whether the project is empty: the same section box
    (padding, border, title row, two description lines, button row) so the checklist under it
    does not drop when the answer is "empty" and the real card replaces this. */
function CardSkeleton() {
  return (
    <section id="try-card" data-loading aria-busy aria-hidden
             className="grid gap-3 rounded-xl border bg-card p-4 sm:p-5">
      <Skeleton className="h-7 w-64 max-w-full" />
      <div className="grid gap-1">
        <Skeleton className="h-5 w-full max-w-prose" />
        <Skeleton className="h-5 w-2/3 max-w-prose" />
      </div>
      <div className="flex gap-2"><Skeleton className="h-9 w-40" /><Skeleton className="h-9 w-32" /></div>
    </section>
  )
}

/** *empty*: the project has no sources and no ontology (the card may offer the one click);
    `undefined` while that is still unknown (a same-size skeleton holds the card's place).
    Without it only the progress, failure and ready states of an earlier click show. */
export function SampleOnboarding({ empty }: { empty: boolean | undefined }) {
  const t = useT()
  const qc = useQueryClient()
  const slug = useProject()?.slug ?? "default"
  const canSources = useCan("sources.write")
  const canRuns = useCan("runs.start")
  const canEval = useCan("playground.manage")
  const canStart = canSources && canRuns && canEval
  const archived = useArchived()
  const [runId, setRunId] = useState<string | null>(() => getTryRun(slug))
  const [dismissed, setDismissed] = useState(() => isTryDismissed(slug))
  const [sheet, setSheet] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const runs = useQuery({
    queryKey: keys.runs, queryFn: () => api.runs(40), enabled: !!runId,
    refetchInterval: (q) => ((q.state.data ?? []).some(isActiveRun) ? POLL_MS : false),
  })
  const run = runId ? (runs.data ?? []).find((r) => r.id === runId) : undefined

  const start = useMutation({
    mutationFn: () => api.trySamples(TRY_SET),
    onSuccess: ({ run_id }) => {
      setError(null)
      setTryRun(slug, run_id)
      setDismissed(false)
      setRunId(run_id)
      for (const k of [keys.runs, keys.sources]) qc.invalidateQueries({ queryKey: k })
    },
    onError: (e) => {
      setError(errorMessage(e))
      toastError(e, t("try.error"), { description: errorMessage(e) })
    },
  })

  // the new-project dialog asked for sample data: start it once, here, in the new project
  const asked = useRef(false)
  useEffect(() => {
    if (!empty || !canStart || archived || asked.current || !getTryPending(slug)) return
    asked.current = true
    setTryPending(slug, false)
    start.mutate()
  }, [empty, canStart, archived, slug, start])

  const dismiss = () => { dismissTry(slug); setDismissed(true) }
  // The overview (empty === false) only shows the progress of a click made here: while the run
  // list loads a stored run id is not progress yet, so nothing flashes in and out.
  const runsPending = !!runId && runs.isPending && !start.isSuccess
  if (empty === false && runsPending) return null

  if (runId && run?.status === "succeeded") return dismissed ? null : <Ready onDismiss={dismiss} />
  if (runId && (!run || isActiveRun(run))) {
    // a run id the list does not hold yet (just started) shows as progress
    return (
      <>
        <Progress run={run} onOpen={() => setSheet(runId)} />
        <RunSheet runId={sheet} onClose={() => setSheet(null)} />
      </>
    )
  }
  if (runId && run && (run.status === "failed" || run.status === "cancelled")) {
    return (
      <>
        <section id="try-failed" role="alert" className="grid gap-2 rounded-xl border border-destructive/50 bg-card p-4 sm:p-5">
          <h2 className="font-semibold">{t("try.failed.title")}</h2>
          <p className="text-sm text-muted-foreground">{t("try.failed.hint", { status: STATUS_LABEL[run.status] ?? run.status })}</p>
          {run.error && <p className="text-xs break-words text-destructive">{run.error.slice(0, 300)}</p>}
          <div><Button variant="outline" onClick={() => setSheet(run.id)} id="btn-try-open-run">{t("try.failed.open")}</Button></div>
        </section>
        <RunSheet runId={sheet} onClose={() => setSheet(null)} />
      </>
    )
  }
  if (empty === undefined && canStart && !archived) return <CardSkeleton />
  if (!empty || !canStart || archived) return null
  return (
    <section id="try-card" className="grid gap-3 rounded-xl border border-primary/50 bg-card p-4 shadow-sm ring-1 ring-primary/20 sm:p-5">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="text-lg font-semibold">{t("try.title")}</h2>
        <span className="text-sm text-muted-foreground" id="try-time">{t("try.time")}</span>
      </div>
      <p className="max-w-prose text-sm text-muted-foreground text-pretty">{t("try.description")}</p>
      {error && <p className="text-sm text-destructive" role="alert" id="try-error">{error}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Button id="btn-try-sample" disabled={start.isPending} onClick={() => start.mutate()}>
          {start.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />}
          {start.isPending ? t("try.starting") : t("try.button")}
        </Button>
        <Button variant="ghost" asChild><Link to="/sources" id="try-own"><PackageOpen aria-hidden /> {t("try.own")}</Link></Button>
      </div>
    </section>
  )
}
