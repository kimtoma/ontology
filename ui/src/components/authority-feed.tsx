/* Authority · Decision feed: what waits for a person in one calm column. The release line
   (the live revision, or the candidate with Publish while publish approval is on) and the
   pending review items, agent proposals first. Every action is the one the Review and
   Ontology pages take (`POST /review/<id>/decision`, `POST /ontology/publish`). */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Loader2 } from "lucide-react"
import { useMemo, useState } from "react"
import { toast } from "sonner"

import { ErrorState } from "@/components/empty-state"
import { ProjectLink as Link } from "@/components/project-link"
import { RoleNotice } from "@/components/role-notice"
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import {
  invalidateAfterPublish, keys, retryServerErrors, useOntology, usePendingCount, usePublishState,
} from "@/hooks/queries"
import {
  isAlignment, itemName, primaryDecision, suggestedRelation, useReviewActions, type DecideArgs,
} from "@/hooks/use-review"
import { fmtNumber, useT, type MessageKey } from "@/i18n"
import { api, ApiError, DECISION_WORD, type PublishState, type ReviewItem } from "@/lib/api"
import { useCan } from "@/lib/auth"
import { projectErrorMessage, useArchived, useProject } from "@/lib/project"
import { toastError } from "@/lib/toast-error"

/** How many items the feed shows; the rest are one link away in Review. */
const FEED_SIZE = 8

const REFUSALS: Record<string, MessageKey> = {
  accounts_off: "publish.refusal.accounts_off",
  own_candidate: "publish.refusal.own_candidate",
  base_changed: "publish.refusal.base_changed",
  no_candidate: "publish.refusal.no_candidate",
  approval_off: "publish.refusal.approval_off",
  forbidden: "publish.refusal.forbidden",
}

const SECTION = "rounded-lg bg-background-100 shadow-border"

/** The candidate that waits to be published, with Publish (confirmed in a dialog). */
function Candidate({ state }: { state: PublishState }) {
  const t = useT()
  const qc = useQueryClient()
  const canPublish = useCan("revisions.publish")
  const archived = useArchived()
  const [confirming, setConfirming] = useState(false)
  const cand = state.candidate!
  const publish = useMutation({
    mutationFn: () => api.publish({ expected_published: state.published_revision, expected_candidate: cand.revision }),
    onSuccess: ({ published_revision }) => {
      setConfirming(false)
      invalidateAfterPublish(qc)
      toast.success(t("publish.done", { n: published_revision }))
    },
    onError: (e) => {
      setConfirming(false)
      invalidateAfterPublish(qc)  // what is on screen is stale
      toastError(e, t("publish.failed"), {
        description: e instanceof ApiError && e.code === "conflict" ? t("publish.conflict.reload") : projectErrorMessage(e),
      })
    },
  })
  const names = [...new Set(state.creators.map((c) => c.name).filter((n): n is string => !!n))]
  if (!names.length && cand.created_by) names.push(cand.created_by)
  const refusal = state.can_publish ? null : state.publish_refusal
  const busy = publish.isPending
  const blocked = !state.can_publish || archived || busy
  return (
    <div className="flex flex-col gap-4 sm:flex-row sm:items-center" data-candidate={cand.revision}>
      <div className="min-w-0 flex-1 space-y-1">
        <p className="text-heading-16 tabular-nums">{t("publish.banner.title", { n: cand.revision })}</p>
        <p className="text-copy-14 text-gray-900">
          {names.length > 0 && <span>{t("publish.banner.by", { names: names.join(", ") })} · </span>}
          {state.published_revision != null ? (
            <Link className="underline underline-offset-4 hover:text-gray-1000"
                  to={`/ontology?revision=${cand.revision}&changed=1&from=${state.published_revision}`}>
              {t("publish.banner.changes", { n: state.published_revision })}
            </Link>
          ) : t("publish.banner.noPublished")}
        </p>
        {canPublish && refusal && (
          <p className="text-copy-13 text-gray-900" id="authority-publish-reason" data-refusal={refusal}>
            {t(REFUSALS[refusal] ?? "publish.refusal.forbidden")}
          </p>
        )}
      </div>
      {canPublish && (
        <Button id="btn-authority-publish" aria-disabled={blocked || undefined}
                aria-describedby={refusal ? "authority-publish-reason" : undefined}
                className={blocked ? "cursor-not-allowed opacity-50" : undefined}
                onClick={() => { if (!blocked) setConfirming(true) }}>
          {busy && <Loader2 className="animate-spin" aria-hidden />} {t("publish.button", { n: cand.revision })}
        </Button>
      )}
      <AlertDialog open={confirming} onOpenChange={(o) => { if (!o && !busy) setConfirming(false) }}>
        <AlertDialogContent id="authority-publish-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>{t("publish.confirm.title", { n: cand.revision })}</AlertDialogTitle>
            <AlertDialogDescription>{t("publish.confirm.body")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>{t("common.cancel")}</AlertDialogCancel>
            <Button id="btn-authority-confirm-publish" disabled={busy} onClick={() => publish.mutate()}>
              {busy && <Loader2 className="animate-spin" aria-hidden />} {t("publish.button", { n: cand.revision })}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

/** The release line: the candidate while approval is on, else the revision consumers read. */
function Release() {
  const t = useT()
  const approval = !!useProject()?.project?.publish_approval
  const publish = usePublishState(approval)
  const ontology = useOntology()
  const noSnapshot = ontology.error instanceof ApiError && ontology.error.code === "no_snapshot"
  let body: React.ReactNode
  if (approval) {
    const state = publish.data
    body = publish.error ? <ErrorState error={publish.error} onRetry={() => publish.refetch()} />
      : !state ? <Skeleton className="h-12" />
      : state.candidate ? <Candidate state={state} />
      : (
        <div className="space-y-1">
          <p className="text-heading-16 tabular-nums">
            {state.published_revision != null ? t("publish.status.published", { n: state.published_revision }) : t("publish.empty.title")}
          </p>
          <p className="text-copy-14 text-gray-900">{t("authority.feed.noCandidate")}</p>
        </div>
      )
  } else {
    body = ontology.data ? (
      <div className="space-y-1">
        <p className="text-heading-16 tabular-nums">{t("authority.feed.live", { n: ontology.data.revision })}</p>
        <p className="text-copy-14 text-gray-900">{t("authority.feed.approvalOff")}</p>
      </div>
    ) : noSnapshot ? (
      <div className="space-y-1">
        <p className="text-heading-16">{t("authority.feed.noRevision")}</p>
        <p className="text-copy-14 text-gray-900">{t("authority.feed.noRevision.hint")}</p>
      </div>
    ) : ontology.error ? <ErrorState error={ontology.error} onRetry={() => ontology.refetch()} />
      : <Skeleton className="h-12" />
  }
  return (
    <section aria-labelledby="authority-release" id="authority-release-card" className={`${SECTION} p-6`}>
      <h2 id="authority-release" className="mb-3 text-label-13 text-gray-900">{t("authority.feed.release")}</h2>
      {body}
    </section>
  )
}

/** One pending item: what it is, who asked, and the decision buttons. Agent text is only
    ever rendered as React text. */
function FeedRow({ item, busy, readOnly, onDecide, onUndo }: {
  item: ReviewItem
  busy: boolean
  readOnly: boolean
  onDecide: (args: DecideArgs) => void
  onUndo: (item: ReviewItem) => void
}) {
  const t = useT()
  const p = item.proposal
  const decided = item.decision
  const isConflict = p?.kind === "conflict"
  const refusedStale = !!p?.stale && !isConflict
  const accept = primaryDecision(item, "a")
  const reject = primaryDecision(item, "r")
  const detail = p
    ? (p.kind === "synonym" && item.term ? t("review.agent.synonymOf", { value: p.value, term: item.term.name }) : p.value)
    : item.rationale || item.evidence?.[0]?.quote || (item.term ? `→ ${item.term.name}` : "")
  const meta = [
    t(`review.tab.${item.category}`),
    p ? t("authority.feed.from", { agent: p.token.name || p.token.id }) : null,
    p ? t(`review.agent.kind.${p.kind}`) : null,
  ].filter(Boolean).join(" · ")
  const decide = (decision: DecideArgs["decision"]) =>
    onDecide({ item, decision, relation: decision === "accept" && isAlignment(item) ? suggestedRelation(item) : undefined })
  return (
    <li data-feed-item={item.id} data-category={item.category} data-decided={decided ? decided.decision : undefined}
        className="flex flex-col gap-3 px-6 py-4 sm:flex-row sm:items-center">
      <div className="min-w-0 flex-1 space-y-1">
        <p className="flex min-w-0 flex-wrap items-baseline gap-x-2">
          <span className="min-w-0 text-label-14 font-medium text-gray-1000 [overflow-wrap:anywhere]">{itemName(item)}</span>
          <span className="text-label-12 text-gray-900">{meta}</span>
          {item.confidence != null && (
            <span className="text-label-12 text-gray-900 tabular-nums">{t("review.confidence", { n: item.confidence.toFixed(2) })}</span>
          )}
        </p>
        {detail && <p className="line-clamp-2 text-copy-13 text-gray-900 [overflow-wrap:anywhere]">{detail}</p>}
        {refusedStale && <p className="text-label-12 text-destructive">{t("review.agent.stale")}</p>}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {decided ? (
          <>
            <span className="text-label-13 text-gray-900" data-decision={decided.decision}>
              {isConflict && decided.decision === "accept" ? t("review.agent.confirmed")
                : t(`review.decided.${DECISION_WORD[decided.decision]}`)}
            </span>
            <Button size="sm" variant="ghost" disabled={busy || readOnly} data-action="undo" onClick={() => onUndo(item)}>
              {t("review.undo")}
            </Button>
          </>
        ) : item.category === "stale_sources" || item.category === "definitions" ? (
          <Button asChild size="sm" variant="outline">
            <Link to={item.category === "stale_sources" ? "/sources" : "/review?category=definitions"}>
              {item.category === "stale_sources" ? t("authority.feed.openSources") : t("nav.review")}
            </Link>
          </Button>
        ) : (
          <>
            {reject && (
              <Button size="sm" variant="outline" disabled={busy || readOnly} data-action="reject" onClick={() => decide(reject)}>
                {t("review.reject")}
              </Button>
            )}
            {accept && (
              <Button size="sm" disabled={busy || readOnly || refusedStale} data-action={accept} onClick={() => decide(accept)}>
                {busy && <Loader2 className="animate-spin" aria-hidden />}
                {accept === "acknowledge" ? t("review.keepSeparate") : isConflict ? t("review.agent.confirm") : t("review.accept")}
              </Button>
            )}
          </>
        )}
      </div>
    </li>
  )
}

export function AuthorityFeed() {
  const t = useT()
  const can = useCan("review.decide")
  const archived = useArchived()
  const pending = usePendingCount()
  // decided rows keep their place (with Undo) until the feed is opened again: no polling
  const agent = useQuery({
    queryKey: keys.reviewPage({ feed: "agent", size: FEED_SIZE }),
    queryFn: () => api.review({ category: "agent", status: "pending", size: FEED_SIZE }),
    retry: retryServerErrors,
  })
  const rest = useQuery({
    queryKey: keys.reviewPage({ feed: "all", size: FEED_SIZE }),
    queryFn: () => api.review({ status: "pending", size: FEED_SIZE }),
    retry: retryServerErrors,
  })
  const { decide, undo, busyId, announcement } = useReviewActions()
  const items = useMemo(() => {
    const first = agent.data?.items ?? []
    const seen = new Set(first.map((i) => i.id))
    return [...first, ...(rest.data?.items ?? []).filter((i) => !seen.has(i.id))].slice(0, FEED_SIZE)
  }, [agent.data, rest.data])
  const noSnapshot = [agent.error, rest.error].some((e) => e instanceof ApiError && e.code === "no_snapshot")
  const error = noSnapshot ? null : agent.error ?? rest.error
  const loading = !noSnapshot && (agent.isPending || rest.isPending)
  const total = pending.data?.counts.total ?? rest.data?.counts.total ?? 0
  return (
    <>
      <RoleNotice permission="review.decide" message="auth.notice.review" />
      <Release />
      <section aria-labelledby="authority-pending" className={SECTION} id="authority-pending-card">
        <div className="flex items-baseline justify-between gap-3 px-6 pt-6 pb-4">
          <h2 id="authority-pending" className="text-label-13 text-gray-900">{t("authority.feed.pending")}</h2>
          {total > 0 && <span className="text-label-13 text-gray-900 tabular-nums" data-pending-total={total}>{fmtNumber(total)}</span>}
        </div>
        <p className="sr-only" aria-live="polite" id="authority-live">{announcement}</p>
        {error ? <div className="px-6 pb-6"><ErrorState error={error} onRetry={() => { agent.refetch(); rest.refetch() }} /></div>
          : loading ? <div className="space-y-3 px-6 pb-6">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-12" />)}</div>
          : !items.length ? (
            <div className="space-y-1 border-t border-gray-400 px-6 py-10 text-center" id="authority-empty">
              <p className="text-heading-16">{t("authority.feed.empty")}</p>
              <p className="text-copy-14 text-gray-900">{t("authority.feed.empty.hint")}</p>
            </div>
          ) : (
            <>
              <ul id="authority-feed" aria-label={t("authority.feed.list")} className="divide-y divide-gray-400 border-t border-gray-400">
                {items.map((item) => (
                  <FeedRow key={item.id} item={item} busy={busyId === item.id} readOnly={archived || !can}
                           onDecide={decide} onUndo={undo} />
                ))}
              </ul>
              {total > items.length && (
                <p className="border-t border-gray-400 px-6 py-3">
                  <Link to="/review" id="authority-more"
                        className="text-label-13 text-gray-900 underline-offset-4 hover:text-gray-1000 hover:underline">
                    {t("authority.feed.more", { n: fmtNumber(total) })}
                  </Link>
                </p>
              )}
            </>
          )}
      </section>
    </>
  )
}
