import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Check, ChevronRight, ClipboardCheck, Loader2, Plus, Trash2, Upload, X } from "lucide-react"
import { Fragment, useMemo, useRef, useState, type FormEvent } from "react"
import { toast } from "sonner"

import { EmptyState, ErrorState } from "@/components/empty-state"
import { NativeSelect } from "@/components/native-select"
import { PageHeader } from "@/components/page-header"
import { ProjectLink } from "@/components/project-link"
import { RoleNotice } from "@/components/role-notice"
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { StatusChip } from "@/components/status-chip"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import {
  keys, useEvalItems, useEvalRun, useEvalRuns, useOntology, useSamples,
} from "@/hooks/queries"
import { fmtDate, fmtNumber, tn, useT, type MessageKey } from "@/i18n"
import {
  api, ApiError, errorMessage, EVAL_EXPECTED, type EvalExpected, type EvalImportResult, type EvalItem,
  type EvalResult, type EvalRun, type EvalRunDetail,
} from "@/lib/api"
import { useCan } from "@/lib/auth"
import {
  countDelta, hasMetrics, IMPORT_BATCH, ImportError, isVerdict, MAX_CLAIM_CHARS, parseImportFile, pct,
  pointDelta, VERDICT_TONE,
} from "@/lib/evaluation"
import { useArchived } from "@/lib/project"
import { cn } from "@/lib/utils"
import { toastError } from "@/lib/toast-error"

type Filter = "all" | "wrong" | "changed"
const FILTERS: Filter[] = ["all", "wrong", "changed"]

/** A verdict (or an expected answer) as a coloured chip; an unknown one shows its raw name. */
export function VerdictBadge({ verdict }: { verdict: string }) {
  const t = useT()
  const label = isVerdict(verdict) ? t(`eval.verdict.${verdict}` as MessageKey) : verdict
  return (
    <Badge variant="outline" data-verdict={verdict} className={cn("font-normal", VERDICT_TONE[verdict])}>{label}</Badge>
  )
}

const reasonText = (t: ReturnType<typeof useT>, reason: string) => {
  const key = `eval.reason.${reason}` as MessageKey
  const text = t(key)
  return text === key ? reason : text
}

function Delta({ value, points, goodWhen }: { value: number | null; points?: boolean; goodWhen: "up" | "down" }) {
  const t = useT()
  if (value == null) return null
  const good = goodWhen === "up" ? value > 0 : value < 0
  return (
    <span data-delta={value} title={t("eval.delta.vsPrevious")}
          className={cn("ml-1.5 text-label-12 font-medium tabular-nums", good ? "text-green-900" : "text-red-900")}>
      {points ? t("eval.delta.points", { n: `${value > 0 ? "+" : ""}${value}` }) : `${value > 0 ? "+" : ""}${value}`}
    </span>
  )
}

function Metric({ id, label, tip, value, delta }: {
  id: string; label: string; tip: string; value: string; delta?: React.ReactNode
}) {
  return (
    <div data-metric={id} className="min-w-0">
      <Tooltip>
        <TooltipTrigger asChild>
          <dt tabIndex={0} className="w-fit cursor-help text-label-12 text-gray-900 focus-visible:focus-ring">{label}</dt>
        </TooltipTrigger>
        <TooltipContent className="max-w-64 text-wrap">{tip}</TooltipContent>
      </Tooltip>
      <dd className="mt-0.5 text-heading-20 tabular-nums">{value}{delta}</dd>
    </div>
  )
}

/** The run card's body while the runs / the selected run load: the accuracy block, the four
    metric cells (2 columns on a phone, 4 from sm) and the started line, at the loaded heights
    (label text-label-12, value text-heading-40 / text-heading-20), so the card keeps its size and
    the results and items sections under it do not jump when the numbers arrive. */
function RunBodySkeleton() {
  return (
    <div className="space-y-4" aria-hidden data-loading>
      <div className="flex flex-wrap items-end gap-x-8 gap-y-4">
        <div className="grid gap-1"><Skeleton className="h-4 w-20" /><Skeleton className="h-12 w-28" /></div>
        <div className="grid grid-cols-2 gap-x-8 gap-y-3 sm:grid-cols-4">
          {[0, 1, 2, 3].map((i) => <div key={i} className="grid gap-0.5"><Skeleton className="h-4 w-16" /><Skeleton className="h-[26px] w-14" /></div>)}
        </div>
      </div>
      <Skeleton className="h-5 w-72 max-w-full" />
    </div>
  )
}

/** The results section while they load: heading and filter chips, a table head and one row
    per claim of the set (about 3 rem each). */
function ResultsSkeleton({ rows }: { rows: number }) {
  const t = useT()
  return (
    <section id="eval-results-loading" data-loading aria-busy className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-heading-16">{t("eval.results")}</h2>
        <div className="flex flex-wrap gap-1.5">{FILTERS.map((f) => <Skeleton key={f} className="h-8 w-20" />)}</div>
      </div>
      <div className="overflow-hidden rounded-lg border" aria-hidden>
        <Skeleton className="h-10 rounded-none" />
        {Array.from({ length: rows }, (_, i) => <Skeleton key={i} className="h-12 rounded-none border-t bg-transparent" />)}
      </div>
    </section>
  )
}

/** The selected run: status, progress, the scores and how they moved since the previous run. */
function RunCard({ detail, loading, latest, canRun, runDisabled, running, onRun, onCancel, cancelling }: {
  detail: EvalRunDetail | undefined
  /** the runs (or the selected run) have not answered: the body is a placeholder of the same size */
  loading: boolean
  latest: boolean
  canRun: boolean
  runDisabled: string | null
  running: boolean
  onRun: () => void
  onCancel: (id: string) => void
  cancelling: boolean
}) {
  const t = useT()
  const run = detail?.run
  const m = run?.metrics
  const prev = detail?.previous_metrics ?? null
  const live = run?.status === "running"
  const runButton = canRun && (
    <Button id="btn-eval-run" onClick={onRun} disabled={!!runDisabled || running} title={runDisabled ?? undefined}
            className="min-w-36">
      {running ? <Loader2 className="animate-spin" aria-hidden /> : <ClipboardCheck aria-hidden />}
      {running ? t("eval.run.starting") : t("eval.run")}
    </Button>
  )
  return (
    <Card id="eval-latest" data-status={run?.status ?? "none"}>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <h2 className="text-heading-16">{latest || !run ? t("eval.latest") : t("eval.results.run", { time: fmtDate(run.started_at) })}</h2>
          {run && <StatusChip status={run.status} />}
          {run && <span className="text-copy-13 text-gray-900">{t("eval.revision", { n: run.revision })}</span>}
          <div className="ml-auto flex gap-2">
            {live && canRun && (
              <Button id="btn-eval-cancel" variant="outline" disabled={cancelling} onClick={() => onCancel(run!.id)}>
                {t("eval.cancel")}
              </Button>
            )}
            {runButton}
          </div>
        </div>
        {loading ? <RunBodySkeleton /> : !run ? (
          <div>
            <p className="text-copy-14 font-medium">{t("eval.noRuns.title")}</p>
            <p className="text-copy-14 text-gray-900">{t("eval.noRuns.hint")}</p>
          </div>
        ) : (
          <>
            {live && (
              <div data-progress={run.done}>
                <div role="progressbar" aria-valuemin={0} aria-valuemax={run.total} aria-valuenow={run.done}
                     aria-label={t("eval.progress", { done: run.done, total: run.total })}
                     className="h-2 overflow-hidden rounded-full bg-gray-200">
                  <div className="h-full rounded-full bg-blue-700 transition-[width]"
                       style={{ width: `${run.total ? Math.round((run.done / run.total) * 100) : 0}%` }} />
                </div>
                <p className="mt-1.5 text-copy-13 text-gray-900 tabular-nums">{t("eval.progress", { done: run.done, total: run.total })}</p>
              </div>
            )}
            {hasMetrics(m) && (
              <div className="flex flex-wrap items-end gap-x-8 gap-y-4">
                <div data-metric="accuracy">
                  <p className="text-label-12 text-gray-900">{t("eval.accuracy")}</p>
                  <p className="text-heading-40 tabular-nums" id="eval-accuracy">
                    {pct(m.accuracy)}
                    <Delta value={pointDelta(m.accuracy, prev?.accuracy)} points goodWhen="up" />
                  </p>
                  <p className="sr-only">{t("eval.accuracy.tip")}</p>
                </div>
                <dl className="grid grid-cols-2 gap-x-8 gap-y-3 sm:grid-cols-4">
                  <Metric id="precision" label={t("eval.precision")} tip={t("eval.precision.tip")} value={pct(m.supported_precision)}
                          delta={<Delta value={pointDelta(m.supported_precision, prev?.supported_precision)} points goodWhen="up" />} />
                  <Metric id="recall" label={t("eval.recall")} tip={t("eval.recall.tip")} value={pct(m.supported_recall)}
                          delta={<Delta value={pointDelta(m.supported_recall, prev?.supported_recall)} points goodWhen="up" />} />
                  <Metric id="fabricated" label={t("eval.fabricated")} tip={t("eval.fabricated.tip")}
                          value={String(m.fabricated_citations ?? 0)}
                          delta={<Delta value={countDelta(m.fabricated_citations, prev?.fabricated_citations)} goodWhen="down" />} />
                  <Metric id="calls" label={t("eval.modelCalls")} tip={t("eval.modelCalls.tip")} value={String(m.model_calls ?? 0)} />
                </dl>
              </div>
            )}
            <p className="flex flex-wrap gap-x-4 gap-y-1 text-copy-13 text-gray-900">
              <span>{t("eval.started", { time: fmtDate(run.started_at) })}</span>
              {run.finished_at && <span>{t("eval.finished", { time: fmtDate(run.finished_at) })}</span>}
              {detail && detail.previous_run_id && !live && (
                <span data-changed={detail.changed}>
                  {detail.changed ? t("eval.changed", { n: detail.changed }) : t("eval.unchanged")}
                </span>
              )}
            </p>
            {run.error && (
              <p role="alert" className="rounded-md border border-red-400 bg-red-100 px-3 py-2 text-copy-13">
                {run.error === "interrupted" ? t("eval.error.interrupted") : t("eval.error.generic", { error: run.error })}
              </p>
            )}
          </>
        )}
      </CardContent>
    </Card>
  )
}

const shortHash = (h: unknown) => (typeof h === "string" ? h.slice(0, 8) : "")

function ResultDetail({ r }: { r: EvalResult }) {
  const t = useT()
  return (
    <div className="space-y-2 text-copy-13">
      {r.reason && <p><span className="font-medium">{t("eval.row.reason")}:</span> {reasonText(t, r.reason)}</p>}
      <p className="font-medium">{t("eval.row.citations")}</p>
      {r.citations.length ? (
        <ul className="space-y-1.5">
          {r.citations.map((c, i) => (
            <li key={`${c.id ?? i}`} className="rounded-md border bg-background-100 px-3 py-2">
              <q className="break-words">{c.quote}</q>
              <span className="mt-1 flex flex-wrap gap-x-3 text-label-12 text-gray-900">
                {c.document && <span>{c.document}</span>}
                {c.sha256 && <code title={String(c.sha256)}>{shortHash(c.sha256)}</code>}
              </span>
            </li>
          ))}
        </ul>
      ) : <p className="text-gray-900">{t("eval.row.noCitations")}</p>}
      <p className="text-label-12 text-gray-900">{t("eval.row.ms", { ms: r.ms })}</p>
    </div>
  )
}

function Results({ detail }: { detail: EvalRunDetail }) {
  const t = useT()
  const [filter, setFilter] = useState<Filter>("all")
  const [open, setOpen] = useState<Set<string>>(new Set())
  const all = detail.results
  const counts: Record<Filter, number> = {
    all: all.length, wrong: all.filter((r) => !r.correct).length, changed: all.filter((r) => r.changed).length,
  }
  const rows = filter === "all" ? all : filter === "wrong" ? all.filter((r) => !r.correct) : all.filter((r) => r.changed)
  const toggle = (id: string) => setOpen((cur) => {
    const next = new Set(cur)
    if (!next.delete(id)) next.add(id)
    return next
  })
  return (
    <section id="eval-results" aria-labelledby="eval-results-h" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="eval-results-h" className="text-heading-16">{t("eval.results")}</h2>
        <div role="group" aria-label={t("eval.filter")} className="flex flex-wrap gap-1.5">
          {FILTERS.map((f) => (
            <Button key={f} size="sm" variant={filter === f ? "default" : "outline"} aria-pressed={filter === f}
                    data-filter={f} onClick={() => setFilter(f)} className="tabular-nums">
              {t(`eval.filter.${f}` as MessageKey, { n: counts[f] })}
            </Button>
          ))}
        </div>
      </div>
      {!all.length ? (
        <p className="rounded-lg border border-dashed px-4 py-6 text-center text-copy-14 text-gray-900">
          {t("eval.results.pending")}
        </p>
      ) : !rows.length ? (
        <p className="rounded-lg border border-dashed px-4 py-6 text-center text-copy-14 text-gray-900">{t("eval.results.empty")}</p>
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("eval.col.claim")}</TableHead>
                <TableHead>{t("eval.col.expected")}</TableHead>
                <TableHead>{t("eval.col.verdict")}</TableHead>
                <TableHead className="w-16 text-center">{t("eval.col.ok")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r) => {
                const expanded = open.has(r.item_id)
                return (
                  <Fragment key={r.item_id}>
                    <TableRow data-result={r.item_id} data-correct={r.correct} data-changed={r.changed}>
                      <TableCell className="max-w-0 min-w-64 whitespace-normal">
                        <button type="button" aria-expanded={expanded} aria-label={`${t("eval.row.expand")}: ${r.claim}`}
                                onClick={() => toggle(r.item_id)}
                                className="flex w-full items-start gap-1.5 rounded-sm text-left focus-visible:focus-ring">
                          <ChevronRight className={cn("mt-0.5 size-4 shrink-0 transition-transform", expanded && "rotate-90")} aria-hidden />
                          <span className="break-words">{r.claim}</span>
                        </button>
                        {!r.correct && (
                          <ProjectLink to={`/playground?mode=verify&q=${encodeURIComponent(r.claim)}`} data-verify-link={r.item_id}
                                       aria-label={t("eval.row.verify.aria", { claim: r.claim })}
                                       className="mt-1 ml-5.5 inline-flex rounded-sm text-label-12 text-gray-900 underline-offset-4 hover:text-gray-1000 hover:underline focus-visible:focus-ring">
                            {t("eval.row.verify")}
                          </ProjectLink>
                        )}
                      </TableCell>
                      <TableCell><VerdictBadge verdict={r.expected} /></TableCell>
                      <TableCell>
                        <span className="flex flex-wrap items-center gap-1.5">
                          <VerdictBadge verdict={r.verdict} />
                          {r.changed && r.previous_verdict && (
                            <span data-changed-mark className="text-label-12 text-amber-900">
                              {t("eval.changedMark")}: {t("eval.changedFrom", {
                                verdict: isVerdict(r.previous_verdict) ? t(`eval.verdict.${r.previous_verdict}` as MessageKey) : r.previous_verdict,
                              })}
                            </span>
                          )}
                        </span>
                      </TableCell>
                      <TableCell className="text-center">
                        {r.correct
                          ? <Check className="mx-auto size-4 text-green-900" aria-label={t("eval.ok")} role="img" />
                          : <X className="mx-auto size-4 text-red-900" aria-label={t("eval.wrong")} role="img" />}
                      </TableCell>
                    </TableRow>
                    {expanded && (
                      <TableRow data-detail={r.item_id}>
                        <TableCell colSpan={4} className="whitespace-normal bg-gray-100/50"><ResultDetail r={r} /></TableCell>
                      </TableRow>
                    )}
                  </Fragment>
                )
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  )
}

function History({ runs, selected, onSelect }: { runs: EvalRun[]; selected: string | null; onSelect: (id: string) => void }) {
  const t = useT()
  return (
    <section id="eval-history" aria-labelledby="eval-history-h" className="space-y-2">
      <h2 id="eval-history-h" className="text-heading-16">{t("eval.history")}</h2>
      <ul aria-label={t("eval.history.aria")} className="divide-y rounded-lg border">
        {runs.map((r) => (
          <li key={r.id}>
            <button type="button" data-run={r.id} aria-current={r.id === selected ? "true" : undefined}
                    onClick={() => onSelect(r.id)}
                    className={cn("flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-left text-copy-13 hover:bg-gray-100 focus-visible:focus-ring",
                                  r.id === selected && "bg-gray-100")}>
              <span className="min-w-36">{fmtDate(r.started_at)}</span>
              <span className="text-gray-900">{t("eval.revision", { n: r.revision })}</span>
              <span className="tabular-nums">
                {r.status === "running" ? `${r.done}/${r.total}` : hasMetrics(r.metrics) ? pct(r.metrics.accuracy) : "-"}
              </span>
              <StatusChip status={r.status} className="ml-auto" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** Claims of the set, the add form, the file import and the sample button. */
function Items({ items, writable }: { items: EvalItem[]; writable: boolean }) {
  const t = useT()
  const qc = useQueryClient()
  const refresh = () => qc.invalidateQueries({ queryKey: keys.evalItems })
  const [claim, setClaim] = useState("")
  const [expected, setExpected] = useState<EvalExpected>("supported")
  const [note, setNote] = useState("")
  const [report, setReport] = useState<{ result: EvalImportResult; rows: string[] } | null>(null)
  const file = useRef<HTMLInputElement>(null)

  const add = useMutation({
    mutationFn: () => api.eval.addItem({ claim: claim.trim(), expected, note: note.trim() }),
    onSuccess: () => { toast.success(t("eval.item.added")); setClaim(""); setNote(""); refresh() },
    onError: (e) => e instanceof ApiError && e.code === "duplicate_claim"
      ? toast.error(t("eval.item.duplicate"))
      : toastError(e, t("eval.item.addFailed"), { description: errorMessage(e) }),
  })
  // the claim waiting for its delete confirmation
  const [confirm, setConfirm] = useState<EvalItem | null>(null)
  const remove = useMutation({
    mutationFn: (id: string) => api.eval.deleteItem(id),
    onSuccess: () => { setConfirm(null); toast.success(t("eval.item.deleted")); refresh() },
    onError: (e) => { setConfirm(null); toastError(e, t("eval.item.deleteFailed"), { description: errorMessage(e) }) },
  })
  // a sample is offered only for a set this project has loaded: its claims are about that data
  const samples = useSamples()
  const offered = (samples.data ?? []).filter((s) => s.registered && (s.eval_claims ?? 0) > 0)
  const sample = useMutation({
    mutationFn: (set: string) => api.eval.sample(set),
    onSuccess: (r) => { toast.success(t("eval.sample.added", { added: r.added, skipped: r.skipped })); refresh() },
    onError: (e) => toastError(e, t("eval.import.failed"), { description: errorMessage(e) }),
  })
  const upload = useMutation({
    mutationFn: async (f: File) => {
      const parsed = parseImportFile(await f.text(), f.name)
      const total: EvalImportResult = { added: 0, skipped: 0, invalid: [], count: 0 }
      for (let at = 0; at < parsed.length; at += IMPORT_BATCH) {
        const part = await api.eval.importItems(parsed.slice(at, at + IMPORT_BATCH))
        total.added += part.added
        total.skipped += part.skipped
        total.invalid.push(...part.invalid.map((x) => ({ ...x, index: x.index + at })))
        total.count = part.count
      }
      return total
    },
    onSuccess: (result) => {
      setReport({ result, rows: result.invalid.slice(0, 5).map((x) => t("eval.import.invalidRow", { n: x.index + 1, detail: x.detail })) })
      refresh()
    },
    onError: (e) => toastError(e, t("eval.import.failed"), {
      description: e instanceof ImportError ? t(`eval.import.err.${e.code}` as MessageKey) : errorMessage(e),
    }),
  })

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (claim.trim()) add.mutate()
  }

  return (
    <section id="eval-items" aria-labelledby="eval-items-h" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="eval-items-h" className="text-heading-16">
          {t("eval.items")} <span className="font-normal text-gray-900" data-count={items.length}>· {tn("eval.items.count", items.length)}</span>
        </h2>
        {writable && (
          <div className="flex flex-wrap gap-2">
            <input ref={file} type="file" accept=".json,.csv,application/json,text/csv" className="sr-only" tabIndex={-1}
                   id="eval-import-file" aria-label={t("eval.import")}
                   onChange={(e) => {
                     const f = e.target.files?.[0]
                     e.target.value = ""
                     if (f) upload.mutate(f)
                   }} />
            <Button id="btn-eval-import" variant="outline" size="sm" disabled={upload.isPending}
                    onClick={() => file.current?.click()}>
              {upload.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Upload aria-hidden />}
              {t("eval.import")}
            </Button>
          </div>
        )}
      </div>
      {writable && <p className="text-copy-13 text-gray-900">{t("eval.import.hint")}</p>}
      <div aria-live="polite" id="eval-import-report">
        {report && (
          <div className="rounded-md border bg-gray-100/50 px-3 py-2 text-copy-13">
            <p>{t("eval.import.result", { added: report.result.added, skipped: report.result.skipped, invalid: report.result.invalid.length })}</p>
            {report.rows.length > 0 && <ul className="mt-1 list-disc pl-5 text-gray-900">{report.rows.map((r) => <li key={r}>{r}</li>)}</ul>}
          </div>
        )}
      </div>

      {writable && (
        <form id="eval-add-form" onSubmit={submit} aria-label={t("eval.add")}
              className="grid gap-3 rounded-lg border p-3 sm:grid-cols-[minmax(0,1fr)_12rem]">
          <div className="space-y-1.5 sm:row-span-2">
            <Label htmlFor="eval-claim">{t("eval.field.claim")}</Label>
            <Textarea id="eval-claim" value={claim} maxLength={MAX_CLAIM_CHARS} rows={3}
                      onChange={(e) => setClaim(e.target.value)} />
            <p className="text-right text-label-12 text-gray-900">{t("eval.claim.count", { n: claim.length, max: MAX_CLAIM_CHARS })}</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="eval-expected">{t("eval.field.expected")}</Label>
            <NativeSelect id="eval-expected" value={expected} onChange={(e) => setExpected(e.target.value as EvalExpected)}>
              {EVAL_EXPECTED.map((x) => <option key={x} value={x}>{t(`eval.verdict.${x}` as MessageKey)}</option>)}
            </NativeSelect>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="eval-note">{t("eval.field.note")}</Label>
            <Input id="eval-note" value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
          </div>
          <div className="sm:col-span-2">
            <Button type="submit" id="btn-eval-add" disabled={!claim.trim() || add.isPending}>
              {add.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Plus aria-hidden />}
              {t("eval.add.button")}
            </Button>
          </div>
        </form>
      )}

      {!items.length ? (
        <EmptyState icon={ClipboardCheck} title={t("eval.items.empty.title")}
                    hint={t(writable ? "eval.items.empty.hint" : "eval.items.empty.hint.read")}
                    action={writable && offered.length > 0 && (
                      <div className="flex flex-col items-center gap-1.5">
                        {offered.map((s, i) => (
                          <Button key={s.set} id={i === 0 ? "btn-eval-sample" : undefined} data-eval-sample={s.set}
                                  onClick={() => sample.mutate(s.set)} disabled={sample.isPending}>
                            {sample.isPending && sample.variables === s.set && <Loader2 className="animate-spin" aria-hidden />}
                            {t("eval.sample", { set: s.set, n: fmtNumber(s.eval_claims ?? 0) })}
                          </Button>
                        ))}
                        <span className="text-label-12 text-gray-900">{t("eval.sample.hint")}</span>
                      </div>
                    )} />
      ) : (
        <div className="max-h-[28rem] overflow-y-auto rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("eval.col.claim")}</TableHead>
                <TableHead>{t("eval.col.expected")}</TableHead>
                <TableHead>{t("eval.col.note")}</TableHead>
                {writable && <TableHead className="w-12"><span className="sr-only">{t("eval.col.actions")}</span></TableHead>}
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((i) => (
                <TableRow key={i.id} data-item={i.id}>
                  <TableCell className="max-w-0 min-w-64 whitespace-normal break-words">{i.claim}</TableCell>
                  <TableCell><VerdictBadge verdict={i.expected} /></TableCell>
                  <TableCell className="max-w-48 whitespace-normal break-words text-gray-900">{i.note}</TableCell>
                  {writable && (
                    <TableCell>
                      <Button variant="ghost" size="icon" aria-label={t("eval.item.delete", { claim: i.claim })}
                              disabled={remove.isPending} onClick={() => setConfirm(i)}>
                        <Trash2 aria-hidden />
                      </Button>
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <AlertDialog open={!!confirm} onOpenChange={(o) => { if (!o && !remove.isPending) setConfirm(null) }}>
        <AlertDialogContent id="eval-delete-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>{t("eval.item.delete.title")}</AlertDialogTitle>
            <AlertDialogDescription>{t("eval.item.delete.body")}</AlertDialogDescription>
          </AlertDialogHeader>
          {confirm && <p className="rounded-md bg-background-200 px-3 py-2 text-copy-14 break-words shadow-border">{confirm.claim}</p>}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>{t("common.cancel")}</AlertDialogCancel>
            <Button variant="destructive" disabled={remove.isPending} id="btn-eval-delete"
                    onClick={() => confirm && remove.mutate(confirm.id)}>
              {remove.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("eval.item.delete.confirm")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  )
}

export default function EvaluationPage() {
  const t = useT()
  const qc = useQueryClient()
  const archived = useArchived()
  const canManage = useCan("playground.manage")
  const writable = canManage && !archived

  const ontology = useOntology()
  const notBuilt = ontology.error instanceof ApiError && ontology.error.status === 404
  const items = useEvalItems()
  const runs = useEvalRuns()
  const [picked, setPicked] = useState<string | null>(null)
  const list = useMemo(() => runs.data ?? [], [runs.data])
  const selected = picked && list.some((r) => r.id === picked) ? picked : list[0]?.id ?? null
  const detail = useEvalRun(selected)

  const refreshRuns = () => qc.invalidateQueries({ queryKey: keys.evalRuns })
  const start = useMutation({
    mutationFn: api.eval.startRun,
    onSuccess: ({ run }) => {
      toast.success(t("eval.run.started"))
      setPicked(run.id)
      refreshRuns()
      qc.invalidateQueries({ queryKey: keys.evalRun(run.id) })
    },
    onError: (e) => { toastError(e, t("eval.run.failed"), { description: errorMessage(e) }); refreshRuns() },
  })
  const cancel = useMutation({
    mutationFn: (id: string) => api.eval.cancel(id),
    onSuccess: ({ run }) => { refreshRuns(); qc.invalidateQueries({ queryKey: keys.evalRun(run.id) }) },
    onError: (e) => toastError(e, t("eval.cancel.failed"), { description: errorMessage(e) }),
  })

  const runsLoading = !runs.data
  const detailLoading = !!selected && !detail.data && !detail.error
  const anyRunning = list.some((r) => r.status === "running")
  const itemCount = items.data?.count ?? 0
  const runDisabled = notBuilt ? t("eval.run.disabled.notBuilt")
    : items.data && itemCount === 0 ? t("eval.run.disabled.noItems")
    : anyRunning ? t("eval.run.disabled.running") : null

  return (
    <>
      <PageHeader title={t("eval.title")} description={t("eval.description")} />
      <RoleNotice permission="playground.manage" message="auth.notice.eval" />
      <div className="space-y-8">
        {notBuilt && (
          <EmptyState icon={ClipboardCheck} title={t("eval.notBuilt.title")} hint={t("eval.notBuilt.hint")}
                      action={<Button asChild variant="outline"><ProjectLink to="/sources">{t("eval.notBuilt.link")}</ProjectLink></Button>} />
        )}
        {runs.error ? <ErrorState error={runs.error} onRetry={() => runs.refetch()} />
          : (
            <>
              {/* the same card and results frame while the runs load, then while the selected
                  run's detail loads: only their contents are placeholders */}
              <RunCard detail={detail.data} loading={runsLoading || detailLoading} latest={selected === list[0]?.id}
                       canRun={writable} runDisabled={runDisabled}
                       running={start.isPending} onRun={() => start.mutate()} onCancel={(id) => cancel.mutate(id)}
                       cancelling={cancel.isPending} />
              {runsLoading || detailLoading ? <ResultsSkeleton rows={Math.min(itemCount || 5, 12)} />
                : detail.data && <Results key={detail.data.run.id} detail={detail.data} />}
              {list.length > 1 && <History runs={list} selected={selected} onSelect={setPicked} />}
            </>
          )}
        {items.error ? <ErrorState error={items.error} onRetry={() => items.refetch()} />
          : !items.data ? <Skeleton className="h-40" />
          : <Items items={items.data.items} writable={writable} />}
      </div>
    </>
  )
}
