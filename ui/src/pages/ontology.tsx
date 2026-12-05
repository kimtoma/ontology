import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { BookOpen, ChevronLeft, ChevronRight, GitCompare, GitPullRequestArrow, Hammer, History, Search } from "lucide-react"
import { useEffect, useLayoutEffect, useRef, useState } from "react"
import { useSearchParams } from "react-router"

import { ProjectLink as Link } from "@/components/project-link"

import { ConceptSheet, OriginBadge, RelationChip } from "@/components/concept-sheet"
import { EmptyState, ErrorState } from "@/components/empty-state"
import { PageHeader } from "@/components/page-header"
import { PublishBanner, PublishWarnings, ViewingNote } from "@/components/publish-panel"
import { RevisionChanges } from "@/components/revision-changes"
import { TrustBadge } from "@/components/trust-badge"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { keys, retryServerErrors, useOntology, usePublishState } from "@/hooks/queries"
import { useDebounced } from "@/hooks/use-debounced"
import { api, isNoSnapshot, type OntologySummary } from "@/lib/api"
import { fmtDate, fmtNumber, t, tn, useT } from "@/i18n"
import { CKIND_LABEL, ORIGIN_LABEL, RUN_LABEL } from "@/lib/labels"
import { useApproval, useProject } from "@/lib/project"

const ALL = "__all"
const KINDS = ["term", "entity", "metric", "attribute", "process", "rule", "other"]
const ORIGINS = ["structured", "document", "aligned"]
const SIZE = 30

function num(v: unknown): number {
  return typeof v === "number" ? v : 0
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
  return (
    <div className="mb-6 grid gap-3" id="ontology-summary" data-revision={o.revision}>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Badge variant="secondary" className="font-normal tabular-nums">{t("ontology.revision", { n: o.revision })}</Badge>
        <Badge variant="outline" className="font-normal">{t("ontology.workspace", { name: o.workspace })}</Badge>
        <span className="text-xs text-muted-foreground">{t("ontology.built", { date: fmtDate(o.created_at) })}</span>
        <span className="min-w-0 truncate text-label-12-mono text-muted-foreground" title={o.base_iri}>{o.base_iri}</span>
      </div>
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        {stats.map(([k, v]) => (
          <div key={k} className="rounded-lg border px-3 py-2">
            <dt className="text-xs text-muted-foreground">{k}</dt>
            <dd className="text-heading-20 tabular-nums">{fmtNumber(v)}</dd>
          </div>
        ))}
      </dl>
      <p className="text-xs text-muted-foreground">
        {t("ontology.sources", { list: o.sources.map((s) => `${s.name} (${s.kind})`).join(", ") || "-" })}
      </p>
    </div>
  )
}

/** The summary's frame while it loads: the badge row (22 px badges), the six stat tiles in the
    same responsive grid (each py-2 + text-xs label + text-heading-20 value + border = 60 px) and
    the sources line, so the revision bar and the search form below it keep their place. */
function SummarySkeleton() {
  return (
    <div className="mb-6 grid gap-3" id="ontology-summary" data-loading aria-busy aria-hidden>
      <div className="flex flex-wrap items-center gap-2"><Skeleton className="h-[22px] w-24 rounded-full" /><Skeleton className="h-[22px] w-32 rounded-full" /><Skeleton className="h-4 w-40" /></div>
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        {[0, 1, 2, 3, 4, 5].map((i) => <Skeleton key={i} className="h-[60px] rounded-lg" />)}
      </dl>
      <Skeleton className="h-4 w-2/3" />
    </div>
  )
}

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
  const changed = !!params.get("changed")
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
  const query = { q: params.get("q") ?? "", kind, origin, page, size: SIZE, revision }
  const concepts = useQuery({
    queryKey: keys.concepts(query),
    queryFn: () => api.concepts(query),
    placeholderData: keepPreviousData,
    retry: retryServerErrors,
    enabled: !changed,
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
          <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center" id="revision-bar">
            <Select value={String(shown ?? "")} onValueChange={(v) => update({ revision: Number(v) === latest ? null : v, page: null, concept: null, from: null })}>
              <SelectTrigger aria-label={t("ontology.revision.select")} id="revision-select" className="w-full sm:w-72">
                <History aria-hidden /><SelectValue />
              </SelectTrigger>
              <SelectContent>
                {(revisions.data ?? (latest ? [{ revision: latest, run_kind: null, created_at: "" }] : [])).map((r) => {
                  const detail = { n: r.revision, kind: RUN_LABEL[r.run_kind ?? ""] ?? r.run_kind ?? "-", date: fmtDate(r.created_at) }
                  return (
                    <SelectItem key={r.revision} value={String(r.revision)} data-revision={r.revision}
                                data-published={approval && r.revision === published ? "" : undefined}
                                data-candidate={approval && r.revision !== published && "candidate" in r && r.candidate ? "" : undefined}>
                      {approval
                        ? r.revision === published ? t("publish.revision.published", { n: r.revision })
                          : "candidate" in r && r.candidate ? t("publish.revision.candidate", detail)
                          : "was_published" in r && r.was_published ? t("publish.revision.wasPublished", detail)
                          : t("ontology.revision.item", detail)
                        : r.revision === latest ? t("ontology.revision.latest", { n: r.revision })
                          : t("ontology.revision.item", detail)}
                    </SelectItem>
                  )
                })}
              </SelectContent>
            </Select>
            <div className="flex flex-wrap gap-2" role="group">
              <Button size="sm" variant={changed ? "outline" : "secondary"} aria-pressed={!changed} id="btn-all-concepts"
                      onClick={() => update({ changed: null })}>
                <BookOpen aria-hidden /> {t("ontology.changed.all")}
              </Button>
              {shown && (
                <Button size="sm" variant={changed ? "secondary" : "outline"} aria-pressed={changed} id="btn-changed"
                        onClick={() => update({ changed: "1", page: null })}>
                  <GitCompare aria-hidden /> {t("ontology.changed", { n: shown })}
                </Button>
              )}
            </div>
          </div>
          {approval && publish.data && !publish.data.candidate && <div className="mb-4 grid gap-1"><PublishWarnings state={publish.data} /></div>}
          {approval && revision && (
            <ViewingNote revision={revision} candidate={!!rowOf(revision)?.candidate}
                         wasPublished={!!rowOf(revision)?.was_published}
                         onBack={() => update({ revision: null, concept: null, changed: null, from: null })}
                         onRestored={() => update({ revision: null, concept: null, from: null })} />
          )}
          {!approval && revision && (
            <p className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-amber-400 bg-amber-100 px-3 py-2 text-sm" id="old-revision">
              {t("ontology.oldRevision", { n: revision })}
              <Button size="sm" variant="link" className="h-auto px-0" onClick={() => update({ revision: null, concept: null })}>{t("ontology.toLatest")}</Button>
            </p>
          )}
          {changed && shown ? (
            <RevisionChanges from={approval ? changedFrom : null} to={shown} onOpen={(id) => update({ concept: id })} />
          ) : (
          <>
          <form role="search" id="concept-search" onSubmit={(e) => { e.preventDefault(); update({ q: q.trim() || null, page: null }) }}
                className="mb-4 grid gap-2 sm:grid-cols-[1fr_auto_auto]">
            <div className="relative">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
              <Input id="concept-q" type="search" value={q} onChange={(e) => setQ(e.target.value)}
                     placeholder={t("ontology.search.placeholder")} aria-label={t("ontology.search.label")} className="pl-8" />
            </div>
            <Select value={origin || ALL} onValueChange={(v) => update({ origin: v === ALL ? null : v, page: null })}>
              <SelectTrigger aria-label={t("ontology.filter.origin")} id="filter-origin" className="w-full sm:w-40"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL}>{t("ontology.filter.allOrigins")}</SelectItem>
                {ORIGINS.map((o) => <SelectItem key={o} value={o} data-origin={o}>{ORIGIN_LABEL[o]}</SelectItem>)}
              </SelectContent>
            </Select>
            <Select value={kind || ALL} onValueChange={(v) => update({ kind: v === ALL ? null : v, page: null })}>
              <SelectTrigger aria-label={t("ontology.filter.kind")} id="filter-kind" className="w-full sm:w-36"><SelectValue /></SelectTrigger>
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
                <div className="grid gap-2">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[5.75rem] rounded-xl" />)}</div>
              </div>
            ) : (
              <div ref={listBox} id="concept-results" aria-busy={searching} inert={searching}
                   data-searching={searching || undefined}
                   className={searching ? "opacity-60" : undefined}
                   style={held ? { minHeight: held } : undefined}>
                <p id="concept-summary" className="mb-3 text-sm text-muted-foreground" aria-live="polite">
                  {tn("ontology.count", concepts.data.total)}
                  {query.q ? ` ${t("ontology.matching", { q: query.q })}` : ""}
                  {origin ? ` · ${ORIGIN_LABEL[origin] ?? origin}` : ""}
                </p>
                {!concepts.data.items.length ? (
                  <EmptyState icon={BookOpen} title={t("ontology.noMatch.title")}
                              hint={t("ontology.noMatch.hint")} />
                ) : (
                  // a new answer is a new list, not the old items moved around: React keeps a
                  // concept's <li> by id, so a reused node would jump from its old position to its
                  // new one (a layout shift) when a search reorders the results
                  <ul id="concept-list" key={concepts.dataUpdatedAt}
                      className="grid grid-cols-[minmax(0,1fr)] gap-2">
                    {concepts.data.items.map((c) => (
                      <li key={c.id} className="min-w-0">
                        <button type="button" data-concept={c.id} data-origin={c.origin}
                                onClick={() => update({ concept: c.id })}
                                className="w-full rounded-xl border bg-card px-4 py-3 text-left text-card-foreground
                                           shadow-xs transition-colors outline-none hover:bg-accent/50
                                           focus-visible:focus-ring">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-medium">{c.name}</span>
                            <OriginBadge origin={c.origin} />
                            <TrustBadge status={c.status} />
                            <Badge variant="outline" className="font-normal">{CKIND_LABEL[c.kind] ?? c.kind}</Badge>
                            {c.source && <Badge variant="secondary" className="max-w-full font-normal"><span className="truncate">{c.source}</span></Badge>}
                            {c.folded_into && <RelationChip relation="same" term={c.folded_into.name} />}
                            {!c.folded_into && c.alignment.best && c.alignment.best.accepted && (
                              <RelationChip relation={c.alignment.best.relation} term={c.alignment.best.label} />
                            )}
                            <span className="text-xs text-muted-foreground">{t("ontology.evidence", { n: c.evidence_count })}</span>
                          </div>
                          {c.definition && <p className="mt-1 line-clamp-2 text-sm text-muted-foreground">{c.definition}</p>}
                          {c.merged_concepts.length > 0 && (
                            <p className="mt-1 truncate text-xs text-muted-foreground">{t("ontology.mergedList", { list: c.merged_concepts.join(", ") })}</p>
                          )}
                          {c.synonyms.length > 0 && (
                            <p className="mt-1 truncate text-xs text-muted-foreground">{t("ontology.synonymsList", { list: c.synonyms.join(", ") })}</p>
                          )}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
                {concepts.data.pages > 1 && (
                  <nav aria-label={t("ontology.pages")} className="mt-4 flex items-center justify-center gap-3">
                    <Button variant="outline" size="sm" disabled={page <= 1}
                            onClick={() => update({ page: String(page - 1) })}>
                      <ChevronLeft aria-hidden /> {t("ontology.previous")}
                    </Button>
                    <span className="text-sm text-muted-foreground">{page} / {concepts.data.pages}</span>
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
