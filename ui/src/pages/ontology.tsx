import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { BookOpen, Check, ChevronLeft, ChevronRight, Copy, GitPullRequestArrow, Hammer, History, Search, X } from "lucide-react"
import { useEffect, useLayoutEffect, useRef, useState } from "react"
import { useSearchParams } from "react-router"
import { toast } from "sonner"

import { ProjectLink as Link } from "@/components/project-link"

import { ConceptSheet, OriginBadge, RelationChip } from "@/components/concept-sheet"
import { EmptyState, ErrorState } from "@/components/empty-state"
import { OntologyExports } from "@/components/ontology-exports"
import { OntologyQuality } from "@/components/ontology-quality"
import { PageHeader } from "@/components/page-header"
import { PublishBanner, PublishWarnings, ViewingNote } from "@/components/publish-panel"
import { RevisionChanges } from "@/components/revision-changes"
import { TrustBadge } from "@/components/trust-badge"
import { VerifiedBadge, VerifiedLine } from "@/components/verified-badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { keys, retryServerErrors, useOntology, usePublishState } from "@/hooks/queries"
import { useDebounced } from "@/hooks/use-debounced"
import {
  api, isNoSnapshot, parseConceptName, TRUST_STATUSES,
  type OntologySummary, type RevisionEntry, type TrustStatus,
} from "@/lib/api"
import { fmtDate, fmtNumber, t, tn, useT, type MessageKey } from "@/i18n"
import { CKIND_LABEL, ORIGIN_LABEL, RUN_LABEL } from "@/lib/labels"
import { useApproval, useProject } from "@/lib/project"
import { cn } from "@/lib/utils"

const ALL = "__all"
const AUTO = "__auto"
const KINDS = ["term", "entity", "metric", "attribute", "process", "rule", "other"]
const ORIGINS = ["structured", "document", "aligned"]
const SIZE = 30
/** The page's views; Graph is a tab of the same strip but its own page (`/graph`). */
const VIEWS = ["catalog", "changes", "quality", "exports"] as const
type View = (typeof VIEWS)[number]
const isView = (v: string | null): v is View => (VIEWS as readonly string[]).includes(v ?? "")
const isTrust = (v: string): v is TrustStatus => (TRUST_STATUSES as readonly string[]).includes(v)
/** The namespace a project has before anyone set its own. */
const PLACEHOLDER_BASE_RE = /^https?:\/\/example\.(com|org)\//i

function num(v: unknown): number {
  return typeof v === "number" ? v : 0
}

/** The base URI in mono with a copy button; the default `example.com` namespace says so. */
function BaseUri({ iri }: { iri: string }) {
  const t = useT()
  const [copied, setCopied] = useState(false)
  if (!iri) return null
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(iri)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      toast.error(t("connect.copyFailed"))
    }
  }
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1" id="ontology-base-uri">
      <span className="text-label-12 text-gray-900">{t("ontology.uri.prefix")}</span>
      <code className="min-w-0 truncate text-label-12-mono text-gray-1000" title={iri}>{iri}</code>
      <Button type="button" variant="ghost" size="icon-sm" className="size-6 shrink-0 text-gray-900" onClick={copy}
              id="btn-copy-base-uri" aria-label={copied ? t("ontology.uri.copied") : t("ontology.uri.copy")}
              title={copied ? t("ontology.uri.copied") : t("ontology.uri.copy")}>
        {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
      </Button>
      {PLACEHOLDER_BASE_RE.test(iri) && (
        <span className="text-label-12 text-gray-900" data-default-namespace>{t("ontology.uri.defaultNote")}</span>
      )}
    </div>
  )
}

function Summary({ o }: { o: OntologySummary }) {
  const c = o.counts
  const stats: [string, number][] = [
    [t("ontology.stat.terms"), num(c.classes_structured)],
    [t("ontology.stat.documentClasses"), num(c.classes_document)],
    [t("ontology.stat.individuals"), num(c.individuals)],
    [t("ontology.stat.relations"), num(c.object_properties)],
    [t("ontology.stat.merged"), num(c.merged_concepts)],
    [t("ontology.stat.evidence"), num(c.evidence)],
  ]
  const total = num(c.classes_structured) + num(c.classes_document) + num(c.individuals) + num(c.merged_concepts)
  return (
    <div className="mb-6 grid gap-4 rounded-lg bg-background-100 p-6 shadow-border" id="ontology-summary" data-revision={o.revision}>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="text-heading-16 text-gray-1000 tabular-nums">{t("ontology.revision", { n: o.revision })}</span>
        <span className="text-label-13 text-gray-900">{t("ontology.workspace", { name: o.workspace })}</span>
        <span className="text-label-13 text-gray-900 tabular-nums" id="ontology-created" data-run-kind={o.run_kind ?? undefined}>
          {t(o.run_kind === "build" ? "ontology.created.build" : o.run_kind === "apply" ? "ontology.created.apply" : "ontology.created",
             { date: fmtDate(o.created_at) })}
        </span>
      </div>
      <BaseUri iri={o.base_iri?.trim() ?? ""} />
      {/* the catalog lists all four kinds, so its total is their sum (the same number the
          overview and the trust bar show) */}
      <p className="border-t border-gray-400 pt-4 text-label-13 text-gray-900 tabular-nums" id="ontology-concept-total"
         data-total={total}>
        <span className="font-medium text-gray-1000">{tn("ontology.stat.total", total, { n: fmtNumber(total) })}</span>
        {" = "}
        {t("ontology.stat.total.parts", {
          terms: fmtNumber(num(c.classes_structured)), classes: fmtNumber(num(c.classes_document)),
          individuals: fmtNumber(num(c.individuals)), merged: fmtNumber(num(c.merged_concepts)),
        })}
      </p>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3 lg:grid-cols-6">
        {stats.map(([k, v]) => (
          <div key={k} className="grid gap-1">
            <dt className="text-label-12 text-gray-900">{k}</dt>
            <dd className="text-heading-20 text-gray-1000 tabular-nums">{fmtNumber(v)}</dd>
          </div>
        ))}
      </dl>
      <p className="text-label-12 text-gray-900">
        {t("ontology.sources", { list: o.sources.map((s) => `${s.name} (${s.kind})`).join(", ") || "-" })}
      </p>
    </div>
  )
}

/** The summary's frame while it loads: the heading row, the base URI line, the six stat tiles in
    the same responsive grid and the sources line, so the view strip and the search form below it
    keep their place. */
function SummarySkeleton() {
  return (
    <div className="mb-6 grid gap-4 rounded-lg bg-background-100 p-6 shadow-border" id="ontology-summary" data-loading aria-busy aria-hidden>
      <div className="flex flex-wrap items-center gap-3"><Skeleton className="h-6 w-24" /><Skeleton className="h-4 w-32" /><Skeleton className="h-4 w-40" /></div>
      <Skeleton className="h-6 w-72 max-w-full" />
      <div className="border-t border-gray-400 pt-4"><Skeleton className="h-[18px] w-96 max-w-full" /></div>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3 lg:grid-cols-6">
        {[0, 1, 2, 3, 4, 5].map((i) => <Skeleton key={i} className="h-[46px]" />)}
      </dl>
      <Skeleton className="h-4 w-2/3" />
    </div>
  )
}

const TAB = "relative inline-flex h-10 shrink-0 items-center text-label-14 whitespace-nowrap transition-colors outline-none focus-visible:focus-ring"

export default function OntologyPage() {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const urlQ = params.get("q") ?? ""
  const [q, setQ] = useState(urlQ)
  // the URL can change under us (⌘K search, back/forward): follow it
  const [seenUrlQ, setSeenUrlQ] = useState(urlQ)
  if (urlQ !== seenUrlQ) {
    setSeenUrlQ(urlQ)
    if (urlQ !== q.trim()) setQ(urlQ)
  }
  const kind = params.get("kind") ?? ""
  const origin = params.get("origin") ?? ""
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1)
  const conceptId = params.get("concept")
  const revisionParam = Number(params.get("revision")) || null
  const source = params.get("source") ?? ""
  const statusParam = params.get("status") ?? ""
  const status = isTrust(statusParam) ? statusParam : ""
  const verifiedParam = params.get("verified") ?? ""
  const verified = verifiedParam === "yes" || verifiedParam === "stale" ? verifiedParam : ""
  // `?changed=1` is the Changes view's older address (the publish banner links it)
  const viewParam = params.get("view")
  const view: View = isView(viewParam) ? viewParam : params.get("changed") ? "changes" : "catalog"
  const changedFrom = Number(params.get("from")) || null
  const debounced = useDebounced(q.trim(), 300)

  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params)
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v)
      else next.delete(k)
    }
    setParams(next, { replace: true })
  }
  // the search box writes the URL after the debounce (and resets the page)
  useEffect(() => {
    if ((params.get("q") ?? "") !== debounced) update({ q: debounced || null, page: null })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced])

  const latestSummary = useOntology()
  const revisions = useQuery({ queryKey: keys.revisions, queryFn: () => api.revisions(50), retry: retryServerErrors })
  // with publish approval on, the page opens the published revision (what consumers read),
  // not the newest one; the newest may be a candidate
  const approval = useApproval()
  const scope = useProject()
  const publish = usePublishState(approval)
  const published = approval ? (publish.data?.published_revision ?? scope?.project?.published_revision ?? null) : null
  const latest = approval ? published
    : revisions.data?.[0]?.revision ?? latestSummary.data?.revision ?? null
  // the default revision is never pinned in the URL: a new build (or a publish) moves the page along
  const revision = revisionParam && revisionParam !== latest ? revisionParam : null
  const rows = revisions.data ?? []
  const rowOf = (n: number | null) => rows.find((r) => r.revision === n)
  const older = useQuery({ queryKey: [...keys.ontology, revision], queryFn: () => api.ontology(revision),
                           enabled: !!revision, retry: retryServerErrors })
  const ontology = revision ? older : latestSummary
  const shown = revision ?? latest
  const query = { q: params.get("q") ?? "", kind, origin, source, status, verified, page, size: SIZE, revision }
  const filtered = !!(query.q || kind || origin || source || status || verified)
  const setView = (v: View) => update({ view: v === "catalog" ? null : v, changed: null, page: null,
                                        ...(v === "changes" ? {} : { from: null }) })
  const concepts = useQuery({
    queryKey: keys.concepts(query),
    queryFn: () => api.concepts(query),
    placeholderData: keepPreviousData,
    retry: retryServerErrors,
    enabled: view === "catalog",
  })
  // While a new search answers, the old list stays (keepPreviousData) in a box that holds the
  // height it had, so nothing below it moves until the answer replaces it.
  const listBox = useRef<HTMLDivElement>(null)
  const [held, setHeld] = useState<number | null>(null)
  const searching = concepts.isPlaceholderData
  // measured before paint: the box never renders a frame without its held height
  useLayoutEffect(() => {
    if (!searching) setHeld(null)
    else if (listBox.current) setHeld((h) => h ?? listBox.current!.offsetHeight)
  }, [searching])
  const noSnapshot = isNoSnapshot(ontology.error) || isNoSnapshot(concepts.error)
  // approval on, nothing published yet, a candidate waits: not "no build yet"
  const pendingCandidate = approval && published == null ? (publish.data?.candidate?.revision ?? null) : null
  // a stale ?page past the end (the list shrank after a rebuild): go to the last page
  const lastPage = concepts.data && !concepts.isPlaceholderData ? Math.max(1, concepts.data.pages) : null
  useEffect(() => {
    if (lastPage !== null && page > lastPage) update({ page: lastPage > 1 ? String(lastPage) : null })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lastPage, page])

  const revisionRows: Pick<RevisionEntry, "revision" | "run_kind" | "created_at" | "candidate" | "was_published">[] =
    revisions.data ?? (latest ? [{ revision: latest, run_kind: null, created_at: "" }] : [])
  const revisionLabel = (r: (typeof revisionRows)[number]) => {
    const detail = { n: r.revision, kind: RUN_LABEL[r.run_kind ?? ""] ?? r.run_kind ?? "-", date: fmtDate(r.created_at) }
    return approval
      ? r.revision === published ? t("publish.revision.published", { n: r.revision })
        : r.candidate ? t("publish.revision.candidate", detail)
        : r.was_published ? t("publish.revision.wasPublished", detail)
        : t("ontology.revision.item", detail)
      : r.revision === latest ? t("ontology.revision.latest", { n: r.revision })
        : t("ontology.revision.item", detail)
  }
  // the sources of the shown revision, and the one the URL names even when it left since
  const sourceNames = [...new Set([...(ontology.data?.sources.map((x) => x.name) ?? []), ...(source ? [source] : [])])]

  return (
    <>
      <PageHeader title={t("ontology.title")} description={t("ontology.description")} />
      {approval && publish.data && <PublishBanner state={publish.data} />}
      {noSnapshot && pendingCandidate != null ? (
        <EmptyState icon={GitPullRequestArrow} title={t("publish.empty.title")}
                    hint={t("publish.empty.hint", { n: pendingCandidate })}
                    action={<Button asChild variant="outline" id="btn-preview-candidate"><Link to={`/ontology?revision=${pendingCandidate}`}>{t("publish.empty.view", { n: pendingCandidate })}</Link></Button>} />
      ) : noSnapshot ? (
        <EmptyState icon={Hammer} title={t("ontology.empty.title")}
                    hint={t("ontology.empty.hint")}
                    action={<Button asChild id="btn-go-build"><Link to="/sources"><Hammer aria-hidden /> {t("ontology.goBuild")}</Link></Button>} />
      ) : (
        <>
          {ontology.error ? <ErrorState error={ontology.error} onRetry={() => ontology.refetch()} />
            : ontology.data ? <Summary o={ontology.data} />
            : <SummarySkeleton />}
          <div className="mb-6 flex flex-col-reverse gap-x-6 gap-y-3 border-b border-gray-400 sm:flex-row sm:items-end sm:justify-between" id="revision-bar">
            <nav aria-label={t("ontology.view.label")} id="ontology-views"
                 className="no-scrollbar -mb-px flex min-w-0 items-center gap-5 overflow-x-auto">
              {(["catalog", "graph", "changes", "quality", "exports"] as const).map((v) => {
                const active = v === view
                const cls = cn(TAB, active ? "font-medium text-gray-1000" : "text-gray-900 hover:text-gray-1000")
                const inner = (
                  <>
                    <span>{t(`ontology.view.${v}` as MessageKey)}</span>
                    {active && <span aria-hidden className="absolute right-0 bottom-0 left-0 h-0.5 bg-gray-1000" />}
                  </>
                )
                return v === "graph"
                  ? <Link key={v} to="/graph" data-view={v} className={cls}>{inner}</Link>
                  : (
                    <button key={v} type="button" data-view={v} aria-current={active ? "page" : undefined}
                            className={cls} onClick={() => setView(v)}>
                      {inner}
                    </button>
                  )
              })}
            </nav>
            <div className="sm:pb-2">
            <Select value={String(shown ?? "")} onValueChange={(v) => update({ revision: Number(v) === latest ? null : v, page: null, concept: null, from: null })}>
              <SelectTrigger aria-label={t("ontology.revision.select")} id="revision-select" className="w-full sm:w-72">
                <History aria-hidden /><SelectValue />
              </SelectTrigger>
              <SelectContent>
                {revisionRows.map((r) => (
                  <SelectItem key={r.revision} value={String(r.revision)} data-revision={r.revision}
                              data-published={approval && r.revision === published ? "" : undefined}
                              data-candidate={approval && r.revision !== published && r.candidate ? "" : undefined}>
                    {revisionLabel(r)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            </div>
          </div>
          {approval && publish.data && !publish.data.candidate && <div className="mb-4 grid gap-1"><PublishWarnings state={publish.data} /></div>}
          {approval && revision && (
            <ViewingNote revision={revision} candidate={!!rowOf(revision)?.candidate}
                         wasPublished={!!rowOf(revision)?.was_published}
                         onBack={() => update({ revision: null, concept: null, changed: null, view: null, from: null })}
                         onRestored={() => update({ revision: null, concept: null, from: null })} />
          )}
          {!approval && revision && (
            <p className="mb-4 flex flex-wrap items-center gap-2 rounded-lg bg-background-100 px-4 py-2.5 text-copy-14 text-gray-1000 shadow-border" id="old-revision">
              <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-amber-700" />
              {t("ontology.oldRevision", { n: revision })}
              <Button size="sm" variant="link" className="h-auto px-0" onClick={() => update({ revision: null, concept: null, from: null })}>{t("ontology.toLatest")}</Button>
            </p>
          )}
          {view === "changes" ? (
            !shown ? null : (
              <div className="space-y-6">
                <div className="flex flex-wrap items-end gap-3" id="changes-range">
                  <div className="grid gap-1.5">
                    <span className="text-label-12 text-gray-900" id="changes-from-label">{t("ontology.changes.fromLabel")}</span>
                    <Select value={changedFrom ? String(changedFrom) : AUTO}
                            onValueChange={(v) => update({ from: v === AUTO ? null : v })}>
                      <SelectTrigger aria-labelledby="changes-from-label" id="changes-from" className="w-full sm:w-64"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value={AUTO}>{t("ontology.changes.autoPrev")}</SelectItem>
                        {revisionRows.filter((r) => r.revision < shown || r.revision === changedFrom).map((r) => (
                          <SelectItem key={r.revision} value={String(r.revision)} data-from={r.revision}>{revisionLabel(r)}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="grid gap-1.5">
                    <span className="text-label-12 text-gray-900" id="changes-to-label">{t("ontology.changes.toLabel")}</span>
                    <Select value={String(shown)}
                            onValueChange={(v) => update({ revision: Number(v) === latest ? null : v, concept: null,
                                                           ...(changedFrom && changedFrom >= Number(v) ? { from: null } : {}) })}>
                      <SelectTrigger aria-labelledby="changes-to-label" id="changes-to" className="w-full sm:w-64"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {revisionRows.map((r) => (
                          <SelectItem key={r.revision} value={String(r.revision)} data-to={r.revision}>{revisionLabel(r)}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>
                {changedFrom === shown
                  ? <p className="text-copy-14 text-gray-900" id="changes-same">{t("ontology.changes.sameRevision")}</p>
                  : <RevisionChanges from={changedFrom} to={shown} onOpen={(id) => update({ concept: id })} />}
              </div>
            )
          ) : view === "quality" ? (
            <OntologyQuality revision={revision} onOpen={(id) => update({ concept: id })} />
          ) : view === "exports" ? (
            <OntologyExports revision={shown} />
          ) : (
          <>
          <form role="search" id="concept-search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || null, page: null }) }}
                className="mb-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-[minmax(0,1fr)_auto_auto_auto_auto]">
            <div className="relative sm:col-span-2 xl:col-span-1">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-gray-900" aria-hidden />
              <Input id="concept-q" type="search" value={q} onChange={(e) => setQ(e.target.value)}
                     placeholder={t("ontology.search.placeholder")} aria-label={t("ontology.search.label")} className="pl-8" />
            </div>
            <Select value={source || ALL} onValueChange={(v) => update({ source: v === ALL ? null : v, page: null })}>
              <SelectTrigger aria-label={t("ontology.filter.source")} id="filter-source" className="w-full xl:w-40"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL}>{t("ontology.filter.allSources")}</SelectItem>
                {sourceNames.map((n) => <SelectItem key={n} value={n} data-source={n}>{n}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={verified ? `v:${verified}` : status || ALL}
                    onValueChange={(v) => update(v.startsWith("v:")
                      ? { verified: v.slice(2), status: null, page: null }
                      : { status: v === ALL ? null : v, verified: null, page: null })}>
              <SelectTrigger aria-label={t("ontology.filter.status")} id="filter-status" className="w-full xl:w-48"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL}>{t("ontology.filter.allStatuses")}</SelectItem>
                {TRUST_STATUSES.map((s) => <SelectItem key={s} value={s} data-status={s}>{t(`trust.${s}` as MessageKey)}</SelectItem>)}
                <SelectItem value="v:yes" data-verified-filter="yes">{t("verified.filter.yes")}</SelectItem>
                <SelectItem value="v:stale" data-verified-filter="stale">{t("verified.filter.stale")}</SelectItem>
              </SelectContent>
            </Select>
            <Select value={origin || ALL} onValueChange={(v) => update({ origin: v === ALL ? null : v, page: null })}>
              <SelectTrigger aria-label={t("ontology.filter.origin")} id="filter-origin" className="w-full xl:w-40"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL}>{t("ontology.filter.allOrigins")}</SelectItem>
                {ORIGINS.map((o) => <SelectItem key={o} value={o} data-origin={o}>{ORIGIN_LABEL[o]}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={kind || ALL} onValueChange={(v) => update({ kind: v === ALL ? null : v, page: null })}>
              <SelectTrigger aria-label={t("ontology.filter.kind")} id="filter-kind" className="w-full xl:w-36"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL}>{t("ontology.filter.allKinds")}</SelectItem>
                {KINDS.map((k) => <SelectItem key={k} value={k}>{CKIND_LABEL[k]}</SelectItem>)}
              </SelectContent>
            </Select>
          </form>

          {concepts.error ? <ErrorState error={concepts.error} onRetry={() => concepts.refetch()} />
            : !concepts.data ? (
              <div aria-hidden aria-busy>
                <Skeleton className="mb-3 h-5 w-40" />
                <div className="grid gap-px overflow-hidden rounded-lg shadow-border">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[4.5rem] rounded-none" />)}</div>
              </div>
            ) : (
              <div ref={listBox} id="concept-results" aria-busy={searching} inert={searching}
                   data-searching={searching || undefined}
                   className={searching ? "opacity-60" : undefined}
                   style={held ? { minHeight: held } : undefined}>
                <div className="mb-3 flex min-h-7 flex-wrap items-center justify-between gap-2">
                  <p id="concept-summary" className="text-copy-14 text-gray-900 tabular-nums" aria-live="polite">
                    {tn("ontology.count", concepts.data.total)}
                    {query.q ? ` ${t("ontology.matching", { q: query.q })}` : ""}
                    {source ? ` · ${source}` : ""}
                    {status ? ` · ${t(`trust.${status}` as MessageKey)}` : ""}
                    {verified ? ` · ${t(`verified.filter.${verified}` as MessageKey)}` : ""}
                    {origin ? ` · ${ORIGIN_LABEL[origin] ?? origin}` : ""}
                  </p>
                  {filtered && (
                    <Button type="button" size="sm" variant="ghost" id="btn-clear-filters" className="h-7 text-gray-900"
                            onClick={() => { setQ(""); update({ q: null, kind: null, origin: null, source: null, status: null, verified: null, page: null }) }}>
                      <X aria-hidden /> {t("ontology.filter.clear")}
                    </Button>
                  )}
                </div>
                {!concepts.data.items.length ? (
                  <EmptyState icon={BookOpen} title={t("ontology.noMatch.title")}
                              hint={t("ontology.noMatch.hint")} />
                ) : (
                  // a new answer is a new list, not the old items moved around: React keeps a
                  // concept's <li> by id, so a reused node would jump from its old position to its
                  // new one (a layout shift) when a search reorders the results
                  <ul id="concept-list" key={concepts.dataUpdatedAt}
                      className="divide-y divide-gray-400 overflow-hidden rounded-lg bg-background-100 shadow-border">
                    {concepts.data.items.map((c) => {
                      const name = parseConceptName(c.name)
                      return (
                      <li key={c.id} className="min-w-0">
                        <button type="button" data-concept={c.id} data-origin={c.origin}
                                onClick={() => update({ concept: c.id })}
                                className="grid w-full min-w-0 gap-1 px-4 py-3 text-left transition-colors outline-none
                                           hover:bg-gray-alpha-100 focus-visible:focus-ring">
                          <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">
                            <span className="min-w-0 text-label-14 font-medium text-gray-1000 [overflow-wrap:anywhere]" data-concept-title>{name.title}</span>
                            <VerifiedBadge mark={c.human_verified} />
                            {name.tableTag && <span className="text-label-12-mono text-gray-900" data-table-tag>{name.tableTag}</span>}
                            <OriginBadge origin={c.origin} />
                            <TrustBadge status={c.status} variant="dot" mark={c.human_verified} />
                            {c.folded_into && <RelationChip relation="same" term={c.folded_into.name} />}
                            {!c.folded_into && c.alignment.best && c.alignment.best.accepted && (
                              <RelationChip relation={c.alignment.best.relation} term={c.alignment.best.label} />
                            )}
                            <span className="ml-auto text-label-12 text-gray-900 tabular-nums">
                              {[CKIND_LABEL[c.kind] ?? c.kind, c.source, t("ontology.evidence", { n: c.evidence_count })].filter(Boolean).join(" · ")}
                            </span>
                          </div>
                          <VerifiedLine mark={c.human_verified} plain />
                          {c.definition && <p className="line-clamp-2 text-copy-14 text-gray-900">{c.definition}</p>}
                          {c.merged_concepts.length > 0 && (
                            <p className="truncate text-label-12 text-gray-900">{t("ontology.mergedList", { list: c.merged_concepts.join(", ") })}</p>
                          )}
                          {c.synonyms.length > 0 && (
                            <p className="truncate text-label-12 text-gray-900">{t("ontology.synonymsList", { list: c.synonyms.join(", ") })}</p>
                          )}
                        </button>
                      </li>
                      )
                    })}
                  </ul>
                )}
                {concepts.data.pages > 1 && (
                  <nav aria-label={t("ontology.pages")} className="mt-4 flex items-center justify-center gap-3">
                    <Button variant="outline" size="sm" disabled={page <= 1}
                            onClick={() => update({ page: String(page - 1) })}>
                      <ChevronLeft aria-hidden /> {t("ontology.previous")}
                    </Button>
                    <span className="text-label-13 text-gray-900 tabular-nums">{page} / {concepts.data.pages}</span>
                    <Button variant="outline" size="sm" disabled={page >= concepts.data.pages}
                            onClick={() => update({ page: String(page + 1) })}>
                      {t("ontology.next")} <ChevronRight aria-hidden />
                    </Button>
                  </nav>
                )}
              </div>
            )}
          </>
          )}
        </>
      )}
      <ConceptSheet conceptId={conceptId} onClose={() => update({ concept: null })} revision={revision}
                    onOpen={(id) => update({ concept: id })} />
    </>
  )
}
