import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  AlertTriangle, ArrowRight, CheckCircle2, Download, Hammer, Info, Loader2, XCircle,
} from "lucide-react"
import { useState, type ReactNode } from "react"
import { ProjectLink as Link } from "@/components/project-link"

import { ApplyBanner } from "@/components/apply-banner"
import { ErrorState } from "@/components/empty-state"
import { PageHeader } from "@/components/page-header"
import { ReviewCard } from "@/components/review-card"
import { RoleNotice } from "@/components/role-notice"
import { RunSheet } from "@/components/run-sheet"
import { SampleOnboarding } from "@/components/sample-onboarding"
import { TrustBadge } from "@/components/trust-badge"
import { ContributionPanel } from "@/components/contribution-panel"
import { SealShape } from "@/components/verified-badge"
import { TRUST_TONE } from "@/lib/trust-tone"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { keys, REVIEW_POLL_MS, retryServerErrors, useOntology, usePendingCount } from "@/hooks/queries"
import { useRunEnd } from "@/hooks/use-run-events"
import { useBuildChanged, useReviewActions } from "@/hooks/use-review"
import { useNow } from "@/hooks/use-now"
import { fmtDate, fmtNumber, tn, useT, type MessageKey } from "@/i18n"
import { api, errorMessage, TRUST_STATUSES, WAITING_CATEGORIES, type OntologySummary, type Run, type RunRequest } from "@/lib/api"
import { isActiveRun } from "@/lib/checklist"
import { RUN_LABEL } from "@/lib/labels"
import { ago, freshnessText, opsNotices, staleSources, type Notice } from "@/lib/ops"
import { cn } from "@/lib/utils"
import HomePage from "@/pages/home"
import { useCan } from "@/lib/auth"
import { publishStatus, useArchived, useProject } from "@/lib/project"
import { toastError } from "@/lib/toast-error"

const POLL = REVIEW_POLL_MS

/* Loading placeholders. Each mirrors the structure and line heights of what replaces it (the
   same grid, the same row count, the same text-xs/text-sm line boxes), so a card keeps its
   height when its data arrives. */

/** The trust card's hint line, stacked bar and one legend row per status. */
function TrustSkeleton() {
  return (
    <>
      <Skeleton className="h-4 w-2/3" />
      <Skeleton className="h-3 rounded-full" />
      <ul className="grid grid-cols-1 gap-x-4 gap-y-1.5 sm:grid-cols-2" aria-hidden>
        {TRUST_STATUSES.map((s) => <li key={s}><Skeleton className="h-5 w-3/4" /></li>)}
      </ul>
    </>
  )
}

/** The category chips (text-xs line + py-0.5 + border = 22 px), wrapping like the real ones. */
function CountsSkeleton() {
  return (
    <ul className="flex flex-wrap gap-1.5" aria-hidden>
      {WAITING_CATEGORIES.map((c) => <li key={c}><Skeleton className="h-[22px] w-24 rounded-full" /></li>)}
    </ul>
  )
}

/** One compact review card is about 7.75 rem tall. */
function ReviewTopSkeleton({ rows }: { rows: number }) {
  return (
    <ul className="grid grid-cols-[minmax(0,1fr)] gap-2" aria-hidden>
      {Array.from({ length: rows }, (_, i) => <li key={i}><Skeleton className="h-[7.75rem] rounded-xl" /></li>)}
    </ul>
  )
}

/** The freshness list (three text-sm rows) and the build button row (h-8). */
function SourcesSkeleton() {
  return (
    <>
      <ul className="grid gap-1.5" aria-hidden>
        {[0, 1, 2].map((i) => <li key={i}><Skeleton className="h-5 w-3/4" /></li>)}
      </ul>
      <Skeleton className="h-8 w-32" />
    </>
  )
}

function OpsCard({ id, title, action, children, className }: {
  id: string; title: string; action?: ReactNode; children: ReactNode; className?: string
}) {
  return (
    <Card id={id} className={cn("min-w-0 gap-4", className)} role="region" aria-labelledby={`${id}-title`}>
      <CardHeader>
        <CardTitle id={`${id}-title`} className="text-base">{title}</CardTitle>
        {action && <CardAction>{action}</CardAction>}
      </CardHeader>
      <CardContent className="grid min-w-0 gap-3">{children}</CardContent>
    </Card>
  )
}

/** How far the concepts of this revision can be trusted: one stacked bar by status. */
function TrustCard({ revision, className }: { revision: number; className?: string }) {
  const t = useT()
  // keyed by revision: a new snapshot is a new answer
  const trust = useQuery({ queryKey: [...keys.trust, revision], queryFn: () => api.trust(), retry: retryServerErrors })
  const by = trust.data?.by_status
  const total = trust.data?.total ?? 0
  return (
    <OpsCard id="ops-trust" title={t("overview.trust")} className={className}>
      {trust.error ? <ErrorState error={trust.error} onRetry={() => trust.refetch()} />
        : !by ? <TrustSkeleton />
        : total === 0 ? <p className="text-sm text-muted-foreground">{t("overview.trust.none")}</p>
        : (
          <>
            <p className="text-xs text-muted-foreground">{t("overview.trust.hint", { n: fmtNumber(total) })}</p>
            <div className="flex h-3 gap-0.5 overflow-hidden rounded-full" role="img" id="ops-trust-bar"
                 aria-label={`${t("overview.trust.bar")}: ${TRUST_STATUSES.map((s) => `${t(`trust.${s}` as MessageKey)} ${by[s]}`).join(", ")}`}>
              {TRUST_STATUSES.filter((s) => by[s] > 0).map((s) => (
                <div key={s} data-segment={s} data-count={by[s]} className={cn("h-full min-w-1", TRUST_TONE[s].bar)}
                     style={{ flexGrow: by[s], flexBasis: 0 }} />
              ))}
            </div>
            <ul className="grid grid-cols-1 gap-x-6 gap-y-0.5 sm:grid-cols-2" id="ops-trust-legend">
              {TRUST_STATUSES.map((s) => (
                <li key={s} data-status={s} data-count={by[s]} className="min-w-0">
                  <Link to={`/ontology?status=${s}`}
                        aria-label={`${t("overview.trust.filter", { status: t(`trust.${s}` as MessageKey) })}: ${fmtNumber(by[s])}`}
                        className="-mx-2 flex min-w-0 items-center justify-between gap-2 rounded-md px-2 py-1 text-sm hover:bg-gray-100 focus-visible:focus-ring">
                    <TrustBadge status={s} variant="dot" />
                    <b className="tabular-nums">{fmtNumber(by[s])}</b>
                  </Link>
                </li>
              ))}
            </ul>
            {trust.data?.human_verified && (
              <p className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t pt-3 text-sm" id="ops-verified">
                <Link to="/ontology?verified=yes" data-verified-count={trust.data.human_verified.verified}
                      className="inline-flex items-center gap-1.5 rounded-sm hover:underline focus-visible:focus-ring">
                  <svg viewBox="0 0 24 24" className="size-4" aria-hidden><SealShape /></svg>
                  {t("overview.verified.count")} <b className="tabular-nums">{fmtNumber(trust.data.human_verified.verified)}</b>
                </Link>
                <Link to="/ontology?verified=stale" data-stale-count={trust.data.human_verified.stale}
                      className="inline-flex items-center gap-1.5 rounded-sm hover:underline focus-visible:focus-ring">
                  <svg viewBox="0 0 24 24" className="size-4" aria-hidden><SealShape stale /></svg>
                  {t("verified.stale")} <b className="tabular-nums">{fmtNumber(trust.data.human_verified.stale)}</b>
                </Link>
                {trust.data.human_verified.relations > 0 && (
                  <span className="text-xs text-muted-foreground tabular-nums">
                    {t("overview.verified.relations", { n: fmtNumber(trust.data.human_verified.relations) })}
                  </span>
                )}
              </p>
            )}
            {trust.data?.human_verified && (
              <p className="text-xs text-pretty text-muted-foreground" id="ops-verified-how">
                {t("overview.verified.how", { tier: t("trust.confirmed") })}
              </p>
            )}
          </>
        )}
    </OpsCard>
  )
}

/** ② Counts per review category and the first five items, decided in place. */
function ConfirmCard({ onBuild, className }: { onBuild: (sources: string[]) => void; className?: string }) {
  const t = useT()
  const pending = usePendingCount()
  const top = useQuery({ queryKey: keys.reviewPage({ overview: true }), queryFn: () => api.review({ size: 20 }),
                         retry: retryServerErrors, refetchInterval: POLL })
  const { decide, undo, busyId, announcement } = useReviewActions()
  const counts = pending.data?.counts
  const total = counts?.total ?? 0
  const items = (top.data?.items ?? []).slice(0, 5)
  // empty categories only add noise next to the ones that wait; all of them show when none does
  const waiting = counts ? WAITING_CATEGORIES.filter((c) => counts[c]) : []
  const pills = waiting.length ? waiting : WAITING_CATEGORIES
  return (
    <OpsCard id="ops-review" title={t("overview.confirm")} className={className}
             action={<Button size="sm" variant="ghost" asChild><Link to="/review" id="btn-open-review">{t("overview.confirm.open")} <ArrowRight aria-hidden /></Link></Button>}>
      {!counts && !pending.error && <CountsSkeleton />}
      {counts && (
        <ul className="flex flex-wrap gap-1.5" id="ops-review-counts">
          {pills.map((c) => (
            <li key={c}>
              <Link to={`/review?category=${c}`} data-category={c} data-count={counts[c] ?? 0}
                    className={cn("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs hover:bg-accent",
                                  !counts[c] && "text-muted-foreground")}>
                {t(`review.tab.${c}`)} <b className="tabular-nums">{fmtNumber(counts[c] ?? 0)}</b>
              </Link>
            </li>
          ))}
        </ul>
      )}
      <p className="sr-only" aria-live="polite">{announcement}</p>
      {top.error ? <ErrorState error={top.error} onRetry={() => top.refetch()} />
        : !top.data ? <ReviewTopSkeleton rows={counts ? Math.min(5, total || 1) : 3} />
        : !items.length ? <p className="text-sm text-muted-foreground" id="ops-review-none">{t("overview.confirm.none")}</p>
        : (
          <ul className="grid grid-cols-[minmax(0,1fr)] gap-2" id="ops-review-top">
            {items.map((item) => (
              <ReviewCard key={item.id} item={item} compact busy={busyId === item.id}
                          onDecide={decide} onUndo={undo} onBuild={onBuild} />
            ))}
          </ul>
        )}
      {top.data && total > items.length && (
        <p className="text-xs text-muted-foreground">{t("overview.confirm.more", { n: total - items.length })}</p>
      )}
    </OpsCard>
  )
}

/** ③ Each source's freshness. Building the changed ones is the release strip's action. */
function SourcesCard({ now, className }: { now: number; className?: string }) {
  const t = useT()
  const fresh = useQuery({ queryKey: keys.freshness, queryFn: () => api.freshness(), refetchInterval: POLL })
  const stale = staleSources(fresh.data?.sources)
  return (
    <OpsCard id="ops-sources" title={t("overview.sources")} className={className}
             action={<Button size="sm" variant="ghost" asChild><Link to="/sources">{t("overview.sources.manage")}</Link></Button>}>
      {fresh.error ? <ErrorState error={fresh.error} onRetry={() => fresh.refetch()} />
        : !fresh.data ? <SourcesSkeleton />
        : !fresh.data.sources.length ? <p className="text-sm text-muted-foreground">{t("overview.sources.none")}</p>
        : (
          <>
            <ul className="grid gap-1.5" id="ops-freshness">
              {fresh.data.sources.map((s) => (
                <li key={s.name} data-source={s.name} data-state={s.state}
                    className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-sm">
                  {s.state === "fresh" ? <CheckCircle2 className="size-4 text-green-900" aria-hidden />
                    : s.state === "unknown" ? <Info className="size-4 text-muted-foreground" aria-hidden />
                    : <AlertTriangle className="size-4 text-amber-900" aria-hidden />}
                  <span className="font-medium break-all">{s.name}</span>
                  <span className="text-muted-foreground">{t(`fresh.state.${s.state}` as MessageKey)}</span>
                  {s.state !== "fresh" && freshnessText(s) && <span className="text-xs" data-reasons>{freshnessText(s)}</span>}
                  {s.last_built_at && <span className="text-xs text-muted-foreground" title={t("fresh.lastBuilt.title", { date: fmtDate(s.last_built_at) })}>· {t("fresh.lastBuilt", { ago: ago(s.last_built_at, now) })}</span>}
                </li>
              ))}
            </ul>
            {/* the build itself is the release strip's one action (#btn-release) */}
            {!stale.length && <p className="text-xs text-muted-foreground">{t("overview.sources.fresh")}</p>}
          </>
        )}
    </OpsCard>
  )
}

const NOTICE_ICON = { info: Info, warn: AlertTriangle, error: XCircle }

/** ⑤ What needs doing: a failed run, unapplied decisions, changed sources, an old build, an
    export behind the latest revision. */
function NoticesCard({ notices, onAction, busy, loading, className }: {
  notices: Notice[]
  onAction: (n: Notice) => void
  busy: boolean
  /** Some input of the notices has not answered: the quiet line's box, not a guess at rows. */
  loading?: boolean
  className?: string
}) {
  const t = useT()
  const canRunsStart = useCan("runs.start")
  // read-only: archived, or a role without the permission (the server decides too)
  const archived = useArchived() || !canRunsStart
  const actionLabel: Record<string, string> = { export: t("overview.export"), "open-run": t("overview.openRun") }
  // unapplied decisions get the apply banner (with its progress) instead of a plain row
  const rows = notices.filter((n) => n.id !== "unapplied")
  if (loading) {
    // Notices computed from partial data came and went (a line appeared, then vanished as the
    // other queries answered). Hold the quiet line's 20 px box until every input is in.
    return (
      <div id="ops-notices" data-loading aria-busy className={className}>
        <Skeleton className="h-5 w-64 max-w-full" />
      </div>
    )
  }
  if (!notices.length) {
    // nothing to do: one quiet line, not a card
    return (
      <div id="ops-notices" data-empty className={className}>
        <ApplyBanner />
        <p className="flex items-center gap-2 text-sm text-muted-foreground" id="ops-notices-none">
          <CheckCircle2 className="size-4 text-green-900" aria-hidden /> {t("overview.notices.none")}
        </p>
      </div>
    )
  }
  return (
    <OpsCard id="ops-notices" title={t("overview.notices")} className={cn("gap-3", className)}>
      <ApplyBanner />
      {rows.length > 0 && (
        <ul className="grid gap-2" id="ops-notices-list">
          {rows.map((n) => {
            const Icon = NOTICE_ICON[n.tone]
            return (
              <li key={n.id} data-notice={n.id} data-tone={n.tone}
                  className="flex min-w-0 flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-sm">
                <Icon className={cn("size-4 shrink-0", n.tone === "error" ? "text-destructive" : n.tone === "warn" ? "text-amber-900" : "text-muted-foreground")} aria-hidden />
                <span className="min-w-0 flex-1">{n.text}</span>
                {/* a build notice says why; the build button is the release strip's (#btn-release) */}
                {n.action && n.action !== "apply" && n.action !== "build" && (
                  <Button size="sm" variant="outline" disabled={(busy || archived) && n.action !== "open-run"} data-notice-action={n.action}
                          onClick={() => onAction(n)}>
                    {n.action === "export" ? <Download aria-hidden /> : null}
                    {actionLabel[n.action]}
                  </Button>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </OpsCard>
  )
}

/** The top strip: which revision is live, how fresh it is, and the one next action. */
function ReleaseStrip({ ontology, conceptTotal, active, stale, freshKnown, busy, onRebuild, onBuildAll, onOpenRun }: {
  ontology: OntologySummary
  conceptTotal?: number
  active: Run | undefined
  stale: string[]
  /** false while the freshness check failed: no claim about "up to date" then */
  freshKnown: boolean
  busy: boolean
  onRebuild: (sources: string[]) => void
  onBuildAll: () => void
  onOpenRun: (id: string) => void
}) {
  const t = useT()
  const canRunsStart = useCan("runs.start")
  const readOnly = useArchived() || !canRunsStart
  const project = useProject()?.project
  const published = project ? publishStatus(project) : null
  const candidate = project?.publish_approval ? project.candidate_revision : null
  const concepts = typeof conceptTotal === "number" ? conceptTotal
    : typeof ontology.counts.classes === "number" ? ontology.counts.classes : null
  const state = active ? "running" : stale.length ? "stale" : "ready"
  const dot = { running: "bg-blue-700", stale: "bg-amber-700", ready: "bg-green-700" }[state]
  const stateText = active ? t("overview.release.running", { kind: RUN_LABEL[active.kind] ?? active.kind })
    : stale.length ? tn("overview.release.stale", stale.length)
    : t("overview.release.ready")
  return (
    <section id="ops-release" role="region" aria-label={t("overview.release.region")} data-state={state}
             className="mb-6 flex flex-col gap-4 rounded-lg bg-background-100 p-6 shadow-border sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0 space-y-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-heading-24 tabular-nums" id="ops-release-revision">r{ontology.revision}</span>
          {(active || freshKnown) && (
            <span className="inline-flex items-center gap-1.5 text-label-13 text-gray-900" id="ops-release-state">
              <span className={cn("size-1.5 shrink-0 rounded-full", dot)} aria-hidden />
              {stateText}
            </span>
          )}
          {published && <span className="text-label-13 text-gray-900 tabular-nums" id="ops-release-published">{published}</span>}
        </div>
        <p className="flex flex-wrap gap-x-2 text-label-13 text-gray-900 tabular-nums">
          {concepts != null && <span>{tn("overview.release.concepts", concepts, { n: fmtNumber(concepts) })}</span>}
          {concepts != null && <span aria-hidden>·</span>}
          <span>{tn("overview.release.sources", ontology.sources.length, { n: fmtNumber(ontology.sources.length) })}</span>
          {ontology.created_at && <span aria-hidden>·</span>}
          {ontology.created_at && <time dateTime={ontology.created_at}>{fmtDate(ontology.created_at)}</time>}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="ghost" asChild><Link to="/ontology">{t("overview.release.ontology")}</Link></Button>
        {candidate != null && (
          <Button size="sm" variant="ghost" asChild>
            <Link to={`/ontology?revision=${candidate}`}>{t("overview.release.publish")}</Link>
          </Button>
        )}
        {active ? (
          <Button size="sm" id="btn-release" data-action="open-run" onClick={() => onOpenRun(active.id)}>
            <Loader2 className="animate-spin" aria-hidden /> {t("overview.release.openRun")}
          </Button>
        ) : stale.length ? (
          <Button size="sm" id="btn-release" data-action="rebuild" disabled={busy || readOnly} onClick={() => onRebuild(stale)}>
            <Hammer aria-hidden /> {t("overview.release.rebuildChanged")}
          </Button>
        ) : (
          // nothing changed: a full build is offered, quietly
          <Button size="sm" variant="outline" id="btn-release" data-action="build" disabled={busy || readOnly} onClick={onBuildAll}>
            <Hammer aria-hidden /> {t("overview.release.buildAll")}
          </Button>
        )}
      </div>
    </section>
  )
}

/** The overview's frame while the snapshot answers: the same header, the same #overview grid and
    cards (ids included), so the dashboard replacing it moves nothing. */
export function OverviewSkeleton() {
  const t = useT()
  return (
    <div id="index-loading" aria-busy>
      <PageHeader title={t("overview.title")} description={t("overview.description")} />
      <div id="ops-release" data-loading className="mb-6 flex flex-col gap-2 rounded-lg bg-background-100 p-6 shadow-border">
        <Skeleton className="h-8 w-24" />
        <Skeleton className="h-4 w-64 max-w-full" />
      </div>
      <div id="overview" className="grid grid-cols-[minmax(0,1fr)] items-start gap-4 lg:grid-cols-2">
        <div id="ops-notices" data-loading className="lg:col-span-2"><Skeleton className="h-5 w-64 max-w-full" /></div>
        <OpsCard id="ops-trust" title={t("overview.trust")} className="lg:col-span-2"><TrustSkeleton /></OpsCard>
        <OpsCard id="ops-review" title={t("overview.confirm")}><CountsSkeleton /><ReviewTopSkeleton rows={3} /></OpsCard>
        <OpsCard id="ops-sources" title={t("overview.sources")}><SourcesSkeleton /></OpsCard>
      </div>
    </div>
  )
}

/** The dashboard of a built ontology (`/` once a snapshot exists). */
export function OverviewDashboard({ ontology }: { ontology: OntologySummary }) {
  const t = useT()
  const qc = useQueryClient()
  const now = useNow(true, 30_000)
  const [runId, setRunId] = useState<string | null>(null)
  const runs = useQuery({ queryKey: keys.runs, queryFn: () => api.runs(40), refetchInterval: POLL })
  const exports = useQuery({ queryKey: keys.exports, queryFn: api.exports, refetchInterval: POLL })
  const fresh = useQuery({ queryKey: keys.freshness, queryFn: () => api.freshness(), refetchInterval: POLL })
  const pending = usePendingCount()
  const trust = useQuery({ queryKey: [...keys.trust, ontology.revision], queryFn: () => api.trust(), retry: retryServerErrors })
  // the snapshot header itself (a build or an apply from the CLI moves it too)
  useQuery({ queryKey: keys.ontology, queryFn: () => api.ontology(), retry: retryServerErrors, refetchInterval: POLL })
  const active = (runs.data ?? []).find(isActiveRun)
  useRunEnd(active?.id)
  const build = useBuildChanged(setRunId)
  const start = useMutation({
    mutationFn: (body: RunRequest) => api.startRun(body),
    onSuccess: ({ run_id }) => { setRunId(run_id); qc.invalidateQueries({ queryKey: keys.runs }) },
    onError: (e, body) => toastError(e, t("home.runFailed", { kind: RUN_LABEL[body.kind] }), { description: errorMessage(e) }),
  })
  const notices = opsNotices({ ontology, runs: runs.data, exports: exports.data, pending: pending.data,
                               freshness: fresh.data?.sources, now })
  const busy = !!active || build.isPending || start.isPending
  const stale = staleSources(fresh.data?.sources)
  const noticesLoading = [runs, exports, fresh, pending].some((q) => q.isPending)
  const onAction = (n: Notice) => {
    if (n.action === "export") start.mutate({ kind: "export" })
    else if (n.action === "open-run" && n.runId) setRunId(n.runId)
  }
  // The notices card is a quiet line or a card of unknown height, so it cannot be reserved: until
  // every input of the notices has answered, the whole page stays the loading frame (same
  // structure), and the dashboard then replaces it in one step instead of pushing its cards down.
  if (noticesLoading) return <OverviewSkeleton />
  return (
    <>
      <PageHeader title={t("overview.title")} description={t("overview.description")} />
      <RoleNotice permission="runs.start" message="overview.roleNotice" />
      <ReleaseStrip ontology={ontology} conceptTotal={trust.data?.total} active={active} stale={stale} freshKnown={!fresh.error} busy={busy}
                    onRebuild={(s) => build.mutate(s)} onBuildAll={() => start.mutate({ kind: "build" })}
                    onOpenRun={setRunId} />
      <div className="mb-4 grid gap-4 empty:hidden"><SampleOnboarding empty={false} /></div>
      {/* DOM order = phone order: what to do, trust, what needs a person, sources. */}
      <div id="overview" className="grid grid-cols-[minmax(0,1fr)] items-start gap-4 lg:grid-cols-2">
        <NoticesCard notices={notices} onAction={onAction} busy={busy} className="lg:col-span-2" />
        <TrustCard revision={ontology.revision} className="lg:col-span-2" />
        <ContributionPanel className="lg:col-span-2" />
        <ConfirmCard onBuild={(s) => build.mutate(s)} />
        <SourcesCard now={now} />
      </div>
      <RunSheet runId={runId} onClose={() => setRunId(null)} />
    </>
  )
}

/** `/`: the first-run checklist while nothing is built, the operations dashboard after.
    A refetch without data goes back to "pending" (the checklist's own queries refetch the
    snapshot on mount): the last settled answer decides meanwhile, so the page never flips
    to a skeleton and back. */
export default function IndexPage() {
  const ontology = useOntology()
  const settled = ontology.data ? "overview" : ontology.isError ? "setup" : null
  const [mode, setMode] = useState<"overview" | "setup" | null>(settled)
  if (settled && settled !== mode) setMode(settled)
  const shown = settled ?? mode
  if (shown === "overview" && ontology.data) return <OverviewDashboard ontology={ontology.data} />
  // no snapshot yet, or the service is unreachable: the checklist explains what to do
  if (shown === "setup") return <HomePage />
  return <OverviewSkeleton />
}
