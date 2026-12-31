import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { CheckCheck, ChevronLeft, ChevronRight, Inbox, Loader2 } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { useSearchParams } from "react-router"
import { toast } from "sonner"

import { ApplyBanner } from "@/components/apply-banner"
import { EmptyState, ErrorState } from "@/components/empty-state"
import { PageHeader } from "@/components/page-header"
import { RoleNotice } from "@/components/role-notice"
import { ReviewCard } from "@/components/review-card"
import { RunSheet } from "@/components/run-sheet"
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { invalidateAfterDecision, keys, retryServerErrors, usePendingCount } from "@/hooks/queries"
import { isAlignment, primaryDecision, suggestedRelation, useBuildChanged, useReviewActions } from "@/hooks/use-review"
import { fmtDate, fmtNumber, useT } from "@/i18n"
import {
  api, errorMessage, REVIEW_CATEGORIES, WAITING_CATEGORIES, type AcceptRelation, type ReviewCategory, type ReviewItem,
  type ReviewListing, type ReviewStatus,
} from "@/lib/api"
import { useCan } from "@/lib/auth"
import { useArchived } from "@/lib/project"

export const PAGE_SIZE = 20
const STATUSES: ReviewStatus[] = ["pending", "decided", "all"]

const isCategory = (v: string | null): v is ReviewCategory => !!v && (REVIEW_CATEGORIES as string[]).includes(v)
/** The tabs in order: Agent proposals come right after the alias list. */
const TABS: ReviewCategory[] = [...REVIEW_CATEGORIES.slice(0, REVIEW_CATEGORIES.indexOf("aliases") + 1), "agent",
                               ...REVIEW_CATEGORIES.slice(REVIEW_CATEGORIES.indexOf("aliases") + 1).filter((c) => c !== "agent")]
/** The batch action accepts undecided items the build itself scored this high or higher. */
const HIGH_CONFIDENCE = 0.9
const BATCH_CATEGORIES: ReviewCategory[] = ["proposals", "axioms", "aliases"]
/** Undecided, scored at least HIGH_CONFIDENCE, and of a kind a plain accept settles (never an
    agent's proposal, a definition to write or a source to rebuild). */
const isHighConfidence = (item: ReviewItem) =>
  !item.decision && BATCH_CATEGORIES.includes(item.category) && (item.confidence ?? 0) >= HIGH_CONFIDENCE

const isStatus = (v: string | null): v is ReviewStatus => !!v && (STATUSES as string[]).includes(v)

/** Typing in a field, or a shortcut with a modifier: not ours. */
function ignoreKey(e: KeyboardEvent): boolean {
  if (e.metaKey || e.ctrlKey || e.altKey) return true
  const el = e.target as HTMLElement | null
  if (!el) return false
  return ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.isContentEditable || el.getAttribute("role") === "combobox"
    || !!el.closest("[role=listbox],[role=dialog]")
}

export default function ReviewPage() {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const pending = usePendingCount()
  const counts = pending.data?.counts
  const status: ReviewStatus = isStatus(params.get("status")) ? params.get("status") as ReviewStatus : "pending"
  // no category in the URL: the first one with something to review
  const urlCategory = params.get("category")
  // ...chosen once: deciding its last item must not move the page to another category while
  // the decided card (and its Undo) is still on screen
  const firstWaiting = counts ? WAITING_CATEGORIES.find((c) => (counts[c] ?? 0) > 0) ?? "proposals" : null
  const [opened, setOpened] = useState<ReviewCategory | null>(null)
  if (opened === null && firstWaiting !== null && !isCategory(urlCategory)) setOpened(firstWaiting)
  const category: ReviewCategory = isCategory(urlCategory) ? urlCategory : opened ?? firstWaiting ?? "proposals"
  const tab = category
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1)
  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params)
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v)
      else next.delete(k)
    }
    setParams(next, { replace: true })
  }

  const query = { category, status, page, size: PAGE_SIZE }
  const list = useQuery({
    queryKey: keys.reviewPage(query),
    queryFn: () => api.review(query),
    placeholderData: keepPreviousData,
    retry: retryServerErrors,
    // the list is not polled: a decided card keeps its place (badge, Undo) until the
    // category, page or filter changes; the counts poll on their own
    enabled: (isCategory(urlCategory) || !!pending.data || pending.isError),
  })
  const { decide, undo, busyId, announcement } = useReviewActions()
  const [runId, setRunId] = useState<string | null>(null)
  const build = useBuildChanged(setRunId)
  const [relations, setRelations] = useState<Record<string, AcceptRelation>>({})
  const [selected, setSelected] = useState(0)
  const cards = useRef<(HTMLLIElement | null)[]>([])
  const items = useMemo(() => list.data?.items ?? [], [list.data])

  // zero-count categories step aside once any category has something (the open one always stays)
  const anyWaiting = TABS.some((c) => (counts?.[c] ?? 0) > 0)
  // ...while looking at what is waiting; decided and all items are reachable in every category
  const visibleTabs = anyWaiting && status === "pending" ? TABS.filter((c) => c === tab || (counts?.[c] ?? 0) > 0) : TABS

  const qc = useQueryClient()
  const archived = useArchived()
  const canDecide = useCan("review.decide") && !archived
  const confident = useMemo(() => items.filter(isHighConfidence), [items])
  // the items the open confirmation names: fixed while it runs
  const [confirmBatch, setConfirmBatch] = useState<ReviewItem[] | null>(null)
  const batch = useMutation({
    // no batch endpoint: one decision per item, in order; a failure leaves that item pending
    mutationFn: async (targets: ReviewItem[]) => {
      let done = 0
      let firstError: unknown = null
      for (const item of targets) {
        try {
          const res = await api.decide(item.id, isAlignment(item)
            ? { decision: "accept", relation: relations[item.id] ?? suggestedRelation(item) } : { decision: "accept" })
          done += 1
          qc.setQueriesData<ReviewListing>({ queryKey: keys.review }, (pageData) =>
            pageData && { ...pageData, items: pageData.items.map((i) => (i.id === item.id ? { ...i, ...res.item, decision: res.decision } : i)) })
        } catch (e) {
          firstError ??= e
        }
      }
      return { done, total: targets.length, firstError }
    },
    onSuccess: ({ done, total, firstError }) => {
      setConfirmBatch(null)
      invalidateAfterDecision(qc)
      if (done === total) toast.success(t("review.batch.done", { n: done }))
      else toast.error(t("review.batch.partial", { done, n: total }), { description: firstError ? errorMessage(firstError) : undefined })
    },
  })

  // a new list: start at its first card
  const listKey = `${category}|${status}|${page}`
  const [seenKey, setSeenKey] = useState(listKey)
  if (seenKey !== listKey) {
    setSeenKey(listKey)
    setSelected(0)
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (ignoreKey(e) || !items.length) return
      const key = e.key.toLowerCase()
      if (key === "j" || key === "k") {
        e.preventDefault()
        const next = Math.min(items.length - 1, Math.max(0, selected + (key === "j" ? 1 : -1)))
        setSelected(next)
        cards.current[next]?.focus()
        cards.current[next]?.scrollIntoView({ block: "nearest" })
        return
      }
      // the buttons are disabled for a role that may not decide: the keys follow them
      if ((key !== "a" && key !== "r") || !canDecide || batch.isPending) return
      const item = items[selected]
      if (!item || item.decision || busyId) return
      const decision = primaryDecision(item, key)
      if (!decision) return
      e.preventDefault()
      decide({ item, decision, relation: decision === "accept" ? relations[item.id] ?? suggestedRelation(item) : undefined })
    }
    document.addEventListener("keydown", onKey)
    return () => document.removeEventListener("keydown", onKey)
  }, [items, selected, relations, busyId, decide, canDecide, batch.isPending])

  // a ?page past the end (decisions shrank the list, an old link): go to the last page. The
  // listing names the page it answered, so a kept (placeholder) answer for another page is
  // never taken for this one, and an empty out-of-range page shows a skeleton, not "Nothing
  // to review", until the last page arrives.
  const lastPage = list.data && !list.isPlaceholderData && list.data.page === page ? Math.max(1, list.data.pages) : null
  useEffect(() => {
    if (lastPage !== null && page > lastPage) update({ page: lastPage > 1 ? String(lastPage) : null })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lastPage, page])
  const outOfRange = !!list.data && !items.length && (list.isPlaceholderData || list.data.page > list.data.pages)

  const checkedAt = list.dataUpdatedAt ? new Date(list.dataUpdatedAt).toISOString() : null
  return (
    <>
      <PageHeader title={t("review.title")} description={t("review.description")} />
      <RoleNotice permission="review.decide" message="auth.notice.review" />
      <ApplyBanner className="mb-4" />
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="no-scrollbar min-w-0 flex-1 overflow-x-auto">{/* a tab strip scrolls without a bar, like the other strips */}
          <Tabs value={tab} onValueChange={(v) => update({ category: v, page: null })}>
            <TabsList id="review-tabs" aria-label={t("review.tabs")}>
              {visibleTabs.map((c) => {
                const n = counts?.[c] ?? 0
                return (
                  <TabsTrigger key={c} value={c} data-tab={c} className="gap-1.5">
                    {t(`review.tab.${c}`)}
                    <Badge variant="secondary" className="h-5 min-w-5 px-1 font-normal tabular-nums" data-count={n}>
                      {fmtNumber(n)}
                    </Badge>
                  </TabsTrigger>
                )
              })}
            </TabsList>
          </Tabs>
        </div>
        <Select value={status} onValueChange={(v) => update({ status: v === "pending" ? null : v, page: null })}>
          <SelectTrigger id="review-status" aria-label={t("review.status")} className="w-full sm:w-40"><SelectValue /></SelectTrigger>
          <SelectContent>
            {STATUSES.map((s) => <SelectItem key={s} value={s} data-status={s}>{t(`review.status.${s}`)}</SelectItem>)}
          </SelectContent>
        </Select>
      </div>
      {/* every tab's help sits in one grid cell, the others invisible: the box keeps the height of
          the longest, so changing tab does not move the list below */}
      <div className="mb-3 grid text-sm text-muted-foreground">
        {TABS.map((c) => (c === tab
          ? <p key={c} className="col-start-1 row-start-1" id="review-help">{t(`review.help.${c}`)}</p>
          : <p key={c} className="invisible col-start-1 row-start-1" aria-hidden>{t(`review.help.${c}`)}</p>))}
      </div>
      <p className="sr-only" aria-live="polite" id="review-live">{announcement}</p>

      {list.error ? <ErrorState error={list.error} onRetry={() => list.refetch()} />
        : !list.data ? <div className="grid gap-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-28" />)}</div>
        : outOfRange ? <Skeleton className="h-28" id="review-clamping" />
        : !items.length ? (
          <EmptyState icon={Inbox} title={status === "decided" ? t("review.empty.decided")
                        : category === "agent" ? t("review.empty.agent") : t("review.empty")}
                      hint={checkedAt ? t("review.empty.hint", { time: fmtDate(checkedAt) }) : undefined} />
        ) : (
          <>
            <div className="mb-2 flex min-h-8 flex-wrap items-center justify-between gap-2">
              <p className="hidden text-xs text-muted-foreground sm:block">{t(canDecide ? "review.keys" : "review.keys.readonly")}</p>
              {canDecide && status === "pending" && confident.length > 0 && (
                <Button variant="outline" size="sm" id="btn-accept-confident" data-count={confident.length}
                        disabled={batch.isPending || !!busyId} onClick={() => setConfirmBatch(confident)}>
                  <CheckCheck aria-hidden /> {t("review.batch.button")}
                  <span className="text-gray-900 tabular-nums">{fmtNumber(confident.length)}</span>
                </Button>
              )}
            </div>
            <ul id="review-list" className="grid grid-cols-[minmax(0,1fr)] gap-3">
              {items.map((item, i) => (
                <ReviewCard key={item.id} ref={(el) => { cards.current[i] = el }} item={item}
                            selected={i === selected} busy={busyId === item.id}
                            relation={relations[item.id]}
                            onRelation={(r) => setRelations((cur) => ({ ...cur, [item.id]: r }))}
                            onDecide={(args) => { setSelected(i); decide(args) }}
                            onUndo={(it) => { setSelected(i); undo(it) }}
                            onBuild={(sources) => build.mutate(sources)} />
              ))}
            </ul>
            {list.data.pages > 1 && (
              <nav aria-label={t("ontology.pages")} className="mt-4 flex items-center justify-center gap-3" id="review-pages">
                <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => update({ page: page > 2 ? String(page - 1) : null })}>
                  <ChevronLeft aria-hidden /> {t("review.previous")}
                </Button>
                <span className="text-sm text-muted-foreground">{t("review.page", { page, pages: list.data.pages })}</span>
                <Button variant="outline" size="sm" disabled={page >= list.data.pages} onClick={() => update({ page: String(page + 1) })}>
                  {t("review.next")} <ChevronRight aria-hidden />
                </Button>
              </nav>
            )}
          </>
        )}
      <AlertDialog open={!!confirmBatch} onOpenChange={(o) => { if (!o && !batch.isPending) setConfirmBatch(null) }}>
        <AlertDialogContent id="batch-accept-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>{t("review.batch.title", { n: confirmBatch?.length ?? 0 })}</AlertDialogTitle>
            <AlertDialogDescription>{t("review.batch.body")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={batch.isPending}>{t("common.cancel")}</AlertDialogCancel>
            <Button id="btn-confirm-batch" disabled={batch.isPending || !confirmBatch?.length} onClick={() => confirmBatch && batch.mutate(confirmBatch)}>
              {batch.isPending && <Loader2 className="animate-spin" aria-hidden />} {t("review.batch.confirm", { n: confirmBatch?.length ?? 0 })}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <RunSheet runId={runId} onClose={() => setRunId(null)} />
    </>
  )
}
