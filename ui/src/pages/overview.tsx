import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  AlertTriangle, ArrowRight, BookOpen, CheckCircle2, Download, Hammer, Info, Loader2, ShieldCheck, XCircle,
} from "lucide-react"
import { useState, type ReactNode } from "react"
import { ProjectLink as Link } from "@/components/project-link"
import { toast } from "sonner"

import { ApplyBanner } from "@/components/apply-banner"
import { ErrorState } from "@/components/empty-state"
import { PageHeader } from "@/components/page-header"
import { ReviewCard } from "@/components/review-card"
import { RunSheet } from "@/components/run-sheet"
import { StatusChip } from "@/components/status-chip"
import { TrustBadge } from "@/components/trust-badge"
import { TRUST_TONE } from "@/lib/trust-tone"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { keys, REVIEW_POLL_MS, retryServerErrors, useOntology, usePendingCount } from "@/hooks/queries"
import { useRunEnd } from "@/hooks/use-run-events"
import { useBuildChanged, useReviewActions } from "@/hooks/use-review"
import { useNow } from "@/hooks/use-now"
import { fmtDate, fmtNumber, tn, useT, type MessageKey } from "@/i18n"
import { api, errorMessage, TRUST_STATUSES, WAITING_CATEGORIES, type OntologySummary, type RunRequest } from "@/lib/api"
import { isActiveRun } from "@/lib/checklist"
import { fmtSeconds, RUN_LABEL, runSeconds } from "@/lib/labels"
import { ago, deltaSummary, freshnessText, opsNotices, staleSources, type Notice } from "@/lib/ops"
import { cn } from "@/lib/utils"
import HomePage from "@/pages/home"
import { useCan } from "@/lib/auth"
import { useArchived } from "@/lib/project"

const POLL = REVIEW_POLL_MS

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

function num(v: unknown): number { return typeof v === "number" ? v : 0 }

/** ① Revision, when it was built, the counts and the change since the previous revision. */
function OntologyCard({ o, now, className }: { o: OntologySummary; now: number; className?: string }) {
  const t = useT()
  const diff = useQuery({ queryKey: keys.diff(null, null), queryFn: () => api.diff(), retry: retryServerErrors,
                          refetchInterval: POLL })
  const revisions = useQuery({ queryKey: keys.revisions, queryFn: () => api.revisions(10), refetchInterval: POLL })
  const kind = revisions.data?.find((r) => r.revision === o.revision)?.run_kind
  const stats: [MessageKey, number][] = [
    ["overview.count.classes", num(o.counts.classes)],
    ["overview.count.relations", num(o.counts.object_properties)],
    ["overview.count.evidence", num(o.counts.evidence)],
    ["overview.count.documents", num(o.counts.documents)],
  ]
  const d = diff.data ? deltaSummary(diff.data) : null
  return (
    <OpsCard id="ops-ontology" title={t("overview.ontology")} className={className}
             action={<Button size="sm" variant="ghost" asChild><Link to="/ontology"><BookOpen aria-hidden /> {t("nav.ontology")}</Link></Button>}>
      <div className="flex flex-wrap items-center gap-2 text-sm" id="ops-revision" data-revision={o.revision}>
        <Badge variant="secondary" className="font-normal tabular-nums">{t("overview.ontology.revision", { n: o.revision })}</Badge>
        <span title={fmtDate(o.created_at)}>{t("overview.ontology.built", { ago: ago(o.created_at, now), date: fmtDate(o.created_at) })}</span>
        {kind && <span className="text-xs text-muted-foreground">{kind === "apply" ? t("overview.ontology.byApply") : t("overview.ontology.byBuild")}</span>}
      </div>
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {stats.map(([k, v]) => (
          <div key={k} className="rounded-lg border px-3 py-2">
            <dt className="text-xs text-muted-foreground">{t(k)}</dt>
            <dd className="text-heading-20 tabular-nums">{fmtNumber(v)}</dd>
          </div>
        ))}
      </dl>
      <div id="ops-delta" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm"
           data-from={diff.data?.from ?? ""} data-to={diff.data?.to ?? ""}>
        {diff.error ? <span className="text-destructive">{errorMessage(diff.error)}</span>
          : !diff.data || !d ? <Skeleton className="h-5 w-48" />
          : diff.data.from == null ? <span className="text-muted-foreground">{t("overview.delta.first")}</span>
          : (
            <>
              {d.added + d.removed + d.changed === 0 ? <span>{t("overview.delta.none", { from: diff.data.from })}</span> : (
                <>
                  <span>{t("overview.delta", { from: diff.data.from })}</span>
                  {d.added > 0 && <span className="font-medium text-green-900 tabular-nums" data-delta="added">{tn("overview.delta.added", d.added)}</span>}
                  {d.removed > 0 && <span className="font-medium text-destructive tabular-nums" data-delta="removed">{tn("overview.delta.removed", d.removed)}</span>}
                  {d.changed > 0 && <span className="font-medium tabular-nums" data-delta="changed">{tn("overview.delta.changed", d.changed)}</span>}
                </>
              )}
              {d.axioms > 0 && <span className="text-xs text-muted-foreground">{tn("overview.delta.axioms", d.axioms)}</span>}
              {d.merges > 0 && <span className="text-xs text-muted-foreground">{tn("overview.delta.merges", d.merges)}</span>}
              <Button size="sm" variant="link" className="h-auto px-0" asChild>
                <Link to={`/ontology?changed=${o.revision}`} id="btn-view-changes">{t("overview.viewChanges")} <ArrowRight aria-hidden /></Link>
              </Button>
            </>
          )}
      </div>
    </OpsCard>
  )
}

/** How complete the ontology is: one bar per check, and under each the first concepts that
    do not pass, linked to their page. */
function QualityCard({ revision, className }: { revision: number; className?: string }) {
  const t = useT()
  // keyed by revision: a new snapshot is a new answer
  const q = useQuery({ queryKey: [...keys.quality, revision], queryFn: () => api.quality(), retry: retryServerErrors })
  return (
    <OpsCard id="ops-quality" title={t("overview.quality")} className={className}>
      <p className="text-xs text-muted-foreground">{t("overview.quality.hint")}</p>
      {q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} />
        : !q.data ? <Skeleton className="h-28" />
        : (
          <ul className="grid gap-3" id="ops-quality-list">
            {q.data.checks.map((c) => {
              const pct = c.share == null ? null : Math.floor(c.share * 100)
              return (
                <li key={c.id} data-check={c.id} data-passed={c.passed} data-total={c.total} className="grid min-w-0 gap-1">
                  <div className="flex items-baseline justify-between gap-3 text-sm">
                    <span className="font-medium">{t(`overview.quality.${c.id}` as MessageKey)}</span>
                    <span className="shrink-0 tabular-nums text-muted-foreground">
                      {pct == null ? "—" : <><b className="text-foreground">{pct}%</b> · {fmtNumber(c.passed)}/{fmtNumber(c.total)}</>}
                    </span>
                  </div>
                  <div className="h-1.5 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuemin={0} aria-valuemax={100}
                       aria-valuenow={pct ?? 0} aria-label={t(`overview.quality.${c.id}` as MessageKey)}>
                    <div className="h-full rounded-full bg-foreground/70" style={{ width: `${pct ?? 0}%` }} />
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {t(`overview.quality.${c.id}.hint` as MessageKey)}
                    {c.id === "defined" && c.missing > 0 && (
                      <> <Link to="/review?category=definitions" id="btn-write-definitions"
                               className="font-medium text-foreground underline-offset-4 hover:underline">{t("overview.quality.write")}</Link></>
                    )}
                  </p>
                  {c.missing > 0 && (
                    <details className="text-xs">
                      <summary className="w-fit cursor-pointer rounded-sm text-muted-foreground hover:text-foreground">
                        {tn("overview.quality.missing", c.missing)}
                      </summary>
                      <ul className="mt-1.5 flex flex-wrap gap-1">
                        {c.items.slice(0, 12).map((i) => (
                          <li key={i.id}>
                            <Link to={`/ontology?concept=${encodeURIComponent(i.id)}`}
                                  className="inline-flex max-w-56 truncate rounded-full border px-2 py-0.5 hover:bg-accent">{i.label}</Link>
                          </li>
                        ))}
                        {c.missing > 12 && <li className="px-1 py-0.5 text-muted-foreground">{t("overview.quality.more", { n: c.missing - 12 })}</li>}
                      </ul>
                    </details>
                  )}
                </li>
              )
            })}
          </ul>
        )}
    </OpsCard>
  )
}

/** How far the concepts of this revision can be trusted: one stacked bar by status, what
    agents and approvals are waiting on a person, and the way into the claim check. */
function TrustCard({ revision, className }: { revision: number; className?: string }) {
  const t = useT()
  const canUsage = useCan("agent.tokens")
  // keyed by revision: a new snapshot is a new answer
  const trust = useQuery({ queryKey: [...keys.trust, revision], queryFn: () => api.trust(), retry: retryServerErrors })
  const pending = usePendingCount()
  const usage = useQuery({ queryKey: [...keys.agentUsage, 7], queryFn: () => api.agent.usage(7), enabled: canUsage,
                           retry: retryServerErrors })
  const by = trust.data?.by_status
  const total = trust.data?.total ?? 0
  const stats: { id: string; label: MessageKey; value: number | undefined; to?: string }[] = [
    { id: "proposals", label: "overview.trust.proposals", value: pending.data?.counts.agent, to: "/review?category=agent" },
    { id: "approvals", label: "overview.trust.approvals", value: pending.data ? pending.data.approvals ?? 0 : undefined,
      to: "/review?category=approvals" },
    ...(canUsage && usage.data ? [{ id: "calls", label: "overview.trust.calls" as MessageKey, value: usage.data.total }] : []),
  ]
  return (
    <OpsCard id="ops-trust" title={t("overview.trust")} className={className}
             action={<Button size="sm" asChild><Link to="/verify" id="btn-check-claim"><ShieldCheck aria-hidden /> {t("overview.trust.check")}</Link></Button>}>
      {trust.error ? <ErrorState error={trust.error} onRetry={() => trust.refetch()} />
        : !by ? <Skeleton className="h-24" />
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
            <ul className="grid grid-cols-1 gap-x-4 gap-y-1.5 sm:grid-cols-2" id="ops-trust-legend">
              {TRUST_STATUSES.map((s) => (
                <li key={s} data-status={s} data-count={by[s]} className="flex min-w-0 items-center justify-between gap-2 text-sm">
                  <TrustBadge status={s} variant="dot" />
                  <b className="tabular-nums">{fmtNumber(by[s])}</b>
                </li>
              ))}
            </ul>
          </>
        )}
      <dl className="grid grid-cols-1 gap-2 sm:grid-cols-3" id="ops-trust-stats">
        {stats.map((s) => {
          const body = (
            <>
              <dt className="text-xs text-muted-foreground">{t(s.label)}</dt>
              <dd className="text-heading-20 tabular-nums" data-stat={s.id}>{s.value == null ? "-" : fmtNumber(s.value)}</dd>
            </>
          )
          return s.to ? (
            <Link key={s.id} to={s.to} className="rounded-lg border px-3 py-2 hover:bg-accent focus-visible:focus-ring">{body}</Link>
          ) : <div key={s.id} className="rounded-lg border px-3 py-2">{body}</div>
        })}
      </dl>
    </OpsCard>
  )
}

/** ② Counts per review category and the first five items, decided in place. */
function ConfirmCard({ onBuild, className }: { onBuild: (sources: string[]) => void; className?: string }) {
  const t = useT()
  const pending = usePendingCount()
  const top = useQuery({ queryKey: keys.reviewPage({ overview: true }), queryFn: () => api.review({ size: 5 }),
                         retry: retryServerErrors, refetchInterval: POLL })
  const { decide, undo, busyId, announcement } = useReviewActions()
  const counts = pending.data?.counts
  const total = counts?.total ?? 0
  return (
    <OpsCard id="ops-review" title={t("overview.confirm")} className={className}
             action={<Button size="sm" variant="ghost" asChild><Link to="/review" id="btn-open-review">{t("overview.confirm.open")} <ArrowRight aria-hidden /></Link></Button>}>
      {counts && (
        <ul className="flex flex-wrap gap-1.5" id="ops-review-counts">
          {WAITING_CATEGORIES.map((c) => (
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
        : !top.data ? <Skeleton className="h-24" />
        : !top.data.items.length ? <p className="text-sm text-muted-foreground" id="ops-review-none">{t("overview.confirm.none")}</p>
        : (
          <ul className="grid grid-cols-[minmax(0,1fr)] gap-2" id="ops-review-top">
            {top.data.items.map((item) => (
              <ReviewCard key={item.id} item={item} compact busy={busyId === item.id}
                          onDecide={decide} onUndo={undo} onBuild={onBuild} />
            ))}
          </ul>
        )}
      {top.data && total > top.data.items.length && (
        <p className="text-xs text-muted-foreground">{t("overview.confirm.more", { n: total - top.data.items.length })}</p>
      )}
    </OpsCard>
  )
}

/** ③ Each source's freshness, and a resume build of the changed ones. */
function SourcesCard({ onBuild, building, now, className }: {
  onBuild: (s: string[]) => void; building: boolean; now: number; className?: string
}) {
  const t = useT()
  const canRunsStart = useCan("runs.start")
  // read-only: archived, or a role without the permission (the server decides too)
  const archived = useArchived() || !canRunsStart
  const fresh = useQuery({ queryKey: keys.freshness, queryFn: () => api.freshness(), refetchInterval: POLL })
  const stale = staleSources(fresh.data?.sources)
  return (
    <OpsCard id="ops-sources" title={t("overview.sources")} className={className}
             action={<Button size="sm" variant="ghost" asChild><Link to="/sources">{t("overview.sources.manage")}</Link></Button>}>
      {fresh.error ? <ErrorState error={fresh.error} onRetry={() => fresh.refetch()} />
        : !fresh.data ? <Skeleton className="h-20" />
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
                  {s.last_built_at && <span className="text-xs text-muted-foreground" title={fmtDate(s.last_built_at)}>· {t("fresh.lastBuilt", { ago: ago(s.last_built_at, now) })}</span>}
                </li>
              ))}
            </ul>
            {stale.length ? (
              <div>
                <Button size="sm" id="btn-build-changed" disabled={building || archived} onClick={() => onBuild(stale)}>
                  {building ? <Loader2 className="animate-spin" aria-hidden /> : <Hammer aria-hidden />}
                  {building ? t("overview.sources.building") : t("overview.sources.build")}
                </Button>
              </div>
            ) : <p className="text-xs text-muted-foreground">{t("overview.sources.fresh")}</p>}
          </>
        )}
    </OpsCard>
  )
}

/** ④ The last five runs (builds, exports, applies) in plain words. */
function ActivityCard({ onOpen, now, className }: { onOpen: (id: string) => void; now: number; className?: string }) {
  const t = useT()
  const runs = useQuery({ queryKey: keys.runs, queryFn: () => api.runs(40), refetchInterval: POLL })
  const last = (runs.data ?? []).slice(0, 5)
  return (
    <OpsCard id="ops-activity" title={t("overview.activity")} className={className}
             action={<Button size="sm" variant="ghost" asChild><Link to="/build">{t("overview.activity.all")}</Link></Button>}>
      {runs.error ? <ErrorState error={runs.error} onRetry={() => runs.refetch()} />
        : !runs.data ? <Skeleton className="h-24" />
        : !last.length ? <p className="text-sm text-muted-foreground">{t("overview.activity.none")}</p>
        : (
          <ul className="grid gap-1" id="ops-activity-list">
            {last.map((r) => (
              <li key={r.id} data-run-kind={r.kind}>
                <button type="button" onClick={() => onOpen(r.id)}
                        className="flex w-full min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent">
                  <span className="font-medium">{RUN_LABEL[r.kind] ?? r.kind}</span>
                  <StatusChip status={r.status} />
                  <span className="text-xs text-muted-foreground" title={fmtDate(r.started_at)}>{ago(r.started_at, now)}</span>
                  {runSeconds(r, r.steps) != null && <span className="text-xs text-muted-foreground">· {fmtSeconds(runSeconds(r, r.steps))}</span>}
                  {r.kind === "apply" && typeof r.params.applied_revision === "number" && (
                    <span className="text-xs text-muted-foreground">· r{r.params.applied_revision}</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
    </OpsCard>
  )
}

const NOTICE_ICON = { info: Info, warn: AlertTriangle, error: XCircle }

/** ⑤ What needs doing: a failed run, unapplied decisions, changed sources, an old build, an
    export behind the latest revision. */
function NoticesCard({ notices, onAction, busy, className }: {
  notices: Notice[]
  onAction: (n: Notice) => void
  busy: boolean
  className?: string
}) {
  const t = useT()
  const canRunsStart = useCan("runs.start")
  // read-only: archived, or a role without the permission (the server decides too)
  const archived = useArchived() || !canRunsStart
  const actionLabel: Record<string, string> = {
    build: t("overview.sources.build"), export: t("overview.export"), "open-run": t("overview.openRun"),
  }
  // unapplied decisions get the apply banner (with its progress) instead of a plain row
  const rows = notices.filter((n) => n.id !== "unapplied")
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
                {n.action === "open-build" ? (
                  <Button size="sm" variant="outline" asChild data-notice-action={n.action}>
                    <Link to="/build"><Hammer aria-hidden /> {t("overview.openBuild")}</Link>
                  </Button>
                ) : n.action && n.action !== "apply" && (
                  <Button size="sm" variant="outline" disabled={(busy || archived) && n.action !== "open-run"} data-notice-action={n.action}
                          onClick={() => onAction(n)}>
                    {n.action === "export" ? <Download aria-hidden /> : n.action === "build" ? <Hammer aria-hidden /> : null}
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
  // the snapshot header itself (a build or an apply from the CLI moves it too)
  useQuery({ queryKey: keys.ontology, queryFn: () => api.ontology(), retry: retryServerErrors, refetchInterval: POLL })
  const active = (runs.data ?? []).find(isActiveRun)
  useRunEnd(active?.id)
  const build = useBuildChanged(setRunId)
  const start = useMutation({
    mutationFn: (body: RunRequest) => api.startRun(body),
    onSuccess: ({ run_id }) => { setRunId(run_id); qc.invalidateQueries({ queryKey: keys.runs }) },
    onError: (e, body) => toast.error(t("home.runFailed", { kind: RUN_LABEL[body.kind] }), { description: errorMessage(e) }),
  })
  const notices = opsNotices({ ontology, runs: runs.data, exports: exports.data, pending: pending.data,
                               freshness: fresh.data?.sources, now })
  const busy = !!active || build.isPending || start.isPending
  const onAction = (n: Notice) => {
    if (n.action === "export") start.mutate({ kind: "export" })
    else if (n.action === "build") build.mutate(staleSources(fresh.data?.sources))
    else if (n.action === "open-run" && n.runId) setRunId(n.runId)
  }
  return (
    <>
      <PageHeader title={t("overview.title")} description={t("overview.description")} />
      {/* DOM order = phone order: what to do, trust, the ontology, what needs a person, sources,
          activity. On wide screens the left column stacks Ontology, Quality, Sources and Activity and
          the confirmation card spans those rows on the right (no stretched cards). */}
      <div id="overview"
           className="grid grid-cols-[minmax(0,1fr)] gap-4 lg:grid-cols-2 lg:grid-rows-[auto_auto_auto_auto_auto_1fr] lg:items-start">
        <NoticesCard notices={notices} onAction={onAction} busy={busy} className="lg:col-span-2 lg:row-start-1" />
        <TrustCard revision={ontology.revision} className="lg:col-span-2 lg:row-start-2" />
        <OntologyCard o={ontology} now={now} className="lg:col-start-1 lg:row-start-3" />
        <ConfirmCard onBuild={(s) => build.mutate(s)} className="lg:col-start-2 lg:row-span-4 lg:row-start-3" />
        <QualityCard revision={ontology.revision} className="lg:col-start-1 lg:row-start-4" />
        <SourcesCard onBuild={(s) => build.mutate(s)} building={build.isPending || active?.kind === "build"} now={now}
                     className="lg:col-start-1 lg:row-start-5" />
        <ActivityCard onOpen={setRunId} now={now} className="lg:col-start-1 lg:row-start-6" />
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
  return <Skeleton className="h-[60svh]" id="index-loading" />
}
