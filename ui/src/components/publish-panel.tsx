/* Publish approval on the Ontology page: the candidate banner (who made it, what changed, the
   evaluation of both revisions, the Publish button with its reason when it is refused) and the
   note shown above a candidate or an older revision (with Restore). Rendered only while the
   project's publish approval is on. */

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { GitPullRequestArrow, History, Loader2, RotateCcw, Upload } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { ProjectLink as Link } from "@/components/project-link"
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { invalidateAfterPublish, keys } from "@/hooks/queries"
import { useT, type MessageKey } from "@/i18n"
import { api, ApiError, type PublishScoreRun, type PublishState } from "@/lib/api"
import { useCan } from "@/lib/auth"
import { pct } from "@/lib/evaluation"
import { projectErrorMessage, useArchived } from "@/lib/project"
import { toastError } from "@/lib/toast-error"

/** Names of the people who made the revisions in the candidate range, each once. */
function creatorNames(state: PublishState): string[] {
  const names = state.creators.map((c) => c.name).filter((n): n is string => !!n)
  if (!names.length && state.candidate?.created_by) names.push(state.candidate.created_by)
  return [...new Set(names)]
}

/** "r2 by A, r3 by B": who made each revision that waits to be published. */
function creatorList(state: PublishState, t: ReturnType<typeof useT>): string {
  const rows = state.creators.filter((c) => !!c.name)
  if (!rows.length) return creatorNames(state).join(", ")
  return rows.map((c) => t("publish.refusal.revisionBy", { n: c.revision, name: c.name! })).join(", ")
}

/** The state's warnings (fewer than two owners, nobody may publish, accounts off): shown on
    the banner, and by themselves while there is no candidate. */
export function PublishWarnings({ state }: { state: PublishState }) {
  const t = useT()
  return (
    <>
      {state.warnings.map((w) => {
        const key = `publish.warning.${w.code}` as MessageKey
        return <p key={w.code} className="text-xs text-muted-foreground" data-warning={w.code}>{t(key) === key ? w.message : t(key)}</p>
      })}
    </>
  )
}

const REFUSALS: Record<string, MessageKey> = {
  accounts_off: "publish.refusal.accounts_off",
  own_candidate: "publish.refusal.own_candidate",
  base_changed: "publish.refusal.base_changed",
  no_candidate: "publish.refusal.no_candidate",
  approval_off: "publish.refusal.approval_off",
  forbidden: "publish.refusal.forbidden",
}

export function PublishBanner({ state }: { state: PublishState }) {
  const t = useT()
  const qc = useQueryClient()
  const canPublish = useCan("revisions.publish")
  const canRun = useCan("runs.start")
  const archived = useArchived()
  const [confirming, setConfirming] = useState(false)
  const cand = state.candidate
  const publish = useMutation({
    mutationFn: () => api.publish({ expected_published: state.published_revision, expected_candidate: cand!.revision }),
    onSuccess: ({ published_revision }) => {
      setConfirming(false)
      invalidateAfterPublish(qc)
      toast.success(t("publish.done", { n: published_revision }))
    },
    onError: (e) => {
      setConfirming(false)
      // what is on screen is stale: reload it and say so
      invalidateAfterPublish(qc)
      toastError(e, t("publish.failed"), {
        description: e instanceof ApiError && e.code === "conflict" ? t("publish.conflict.reload") : projectErrorMessage(e),
      })
    },
  })
  const evaluate = useMutation({
    mutationFn: (revision: number) => api.eval.startRun(revision),
    onSuccess: () => { qc.invalidateQueries({ queryKey: keys.publish }); toast.success(t("publish.eval.started")) },
    onError: (e) => toastError(e, t("publish.eval.failed"), { description: projectErrorMessage(e) }),
  })
  if (!cand) return null
  const ev = state.evaluation
  const score = (s: PublishScoreRun | null) =>
    s?.running ? (s.running.done != null && s.running.total ? t("publish.eval.progress", { done: s.running.done, total: s.running.total }) : t("publish.eval.running"))
      : s?.succeeded ? pct(s.succeeded.accuracy)
      : t("publish.eval.missing")
  const missing = (s: PublishScoreRun | null) => !s?.running && !s?.succeeded
  const anyRunning = !!(ev.candidate?.running || ev.published?.running)
  const toScore: number | null = anyRunning ? null : missing(ev.candidate) ? cand.revision
    : state.published_revision != null && missing(ev.published) ? state.published_revision : null
  const names = creatorNames(state)
  const refusal = state.can_publish ? null : state.publish_refusal
  const reason = refusal
    ? `${t(REFUSALS[refusal] ?? "publish.refusal.forbidden")}${refusal === "own_candidate"
        ? `${names.length ? ` ${t("publish.refusal.creators", { names: creatorList(state, t) })}` : ""} ${t("publish.refusal.wayOut")}`
        : ""}`
    : null
  const busy = publish.isPending
  // aria-disabled (not disabled): the button stays focusable, so a screen reader reaches the
  // reason linked by aria-describedby
  const blocked = !state.can_publish || archived || busy
  return (
    <div id="publish-banner" role="region" aria-label={t("publish.banner.region")} data-candidate={cand.revision}
         data-published={state.published_revision ?? ""}
         className="mb-4 grid gap-3 rounded-xl border border-primary/40 bg-primary/5 p-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start">
        <div className="grid min-w-0 flex-1 gap-1">
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 font-medium">
            <GitPullRequestArrow className="size-4" aria-hidden />
            <span>{t("publish.banner.title", { n: cand.revision })}</span>
            {names.length > 0 && <span className="text-sm font-normal text-muted-foreground">· {t("publish.banner.by", { names: names.join(", ") })}</span>}
            <span className="text-sm font-normal">
              · {state.published_revision != null ? (
                <Link id="publish-changes-link" className="underline underline-offset-4"
                      to={`/ontology?revision=${cand.revision}&changed=1&from=${state.published_revision}`}>
                  {t("publish.banner.changes", { n: state.published_revision })}
                </Link>
              ) : t("publish.banner.noPublished")}
            </span>
          </p>
          <p className="text-sm text-muted-foreground" id="publish-eval" aria-live="polite">
            {ev.no_items ? t("publish.eval.noItems")
              : t("publish.eval.scores", { candidate: score(ev.candidate), published: score(ev.published) })}
          </p>
        </div>
        <div className="flex shrink-0 flex-wrap gap-2">
          {!ev.no_items && toScore != null && canRun && !archived && (
            <Button size="sm" variant="outline" id="btn-publish-eval" disabled={evaluate.isPending}
                    onClick={() => evaluate.mutate(toScore)}>
              {evaluate.isPending ? <Loader2 className="animate-spin" aria-hidden /> : null} {t("publish.eval.run")}
            </Button>
          )}
          {canPublish && (
            <Button id="btn-publish" aria-disabled={blocked || undefined}
                    aria-describedby={reason ? "publish-reason" : undefined}
                    className={blocked ? "cursor-not-allowed opacity-50" : undefined}
                    onClick={() => { if (!blocked) setConfirming(true) }}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Upload aria-hidden />} {t("publish.button", { n: cand.revision })}
            </Button>
          )}
        </div>
      </div>
      {canPublish && reason && (
        <p className="text-sm text-muted-foreground" id="publish-reason" data-refusal={refusal}>{reason}</p>
      )}
      <PublishWarnings state={state} />
      <AlertDialog open={confirming} onOpenChange={(o) => { if (!o && !busy) setConfirming(false) }}>
        <AlertDialogContent id="publish-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>{t("publish.confirm.title", { n: cand.revision })}</AlertDialogTitle>
            <AlertDialogDescription>{t("publish.confirm.body")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>{t("common.cancel")}</AlertDialogCancel>
            <Button id="btn-confirm-publish" disabled={busy} onClick={() => publish.mutate()}>
              {busy && <Loader2 className="animate-spin" aria-hidden />} {t("publish.button", { n: cand.revision })}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

/** The note above a revision that is not the published one: a candidate ("not published yet"),
    or an older one (with Restore when it was published before). */
export function ViewingNote({ revision, candidate, wasPublished, onBack, onRestored }: {
  revision: number
  candidate: boolean
  wasPublished: boolean
  onBack: () => void
  onRestored: () => void
}) {
  const t = useT()
  const qc = useQueryClient()
  const canPublish = useCan("revisions.publish")
  const archived = useArchived()
  const [confirming, setConfirming] = useState(false)
  const restore = useMutation({
    mutationFn: () => api.restore(revision),
    onSuccess: ({ published_revision }) => {
      setConfirming(false)
      invalidateAfterPublish(qc)
      toast.success(t("publish.restore.done", { n: published_revision }))
      onRestored()
    },
    onError: (e) => {
      setConfirming(false)
      invalidateAfterPublish(qc)
      toastError(e, t("publish.restore.failed"), { description: projectErrorMessage(e) })
    },
  })
  const canRestore = wasPublished && !candidate && canPublish
  return (
    <div className="mb-4 flex flex-wrap items-center gap-2 rounded-lg border border-amber-400 bg-amber-100 px-3 py-2 text-sm"
         id="old-revision" data-viewing={candidate ? "candidate" : "old"}>
      <History className="size-4" aria-hidden />
      <span>{candidate ? t("publish.viewing.candidate") : t("publish.viewing.old", { n: revision })}</span>
      <Button size="sm" variant="link" className="h-auto px-0" onClick={onBack}>{t("publish.viewing.toPublished")}</Button>
      {canRestore && (
        <Button size="sm" variant="outline" id="btn-restore" disabled={archived || restore.isPending}
                onClick={() => setConfirming(true)}>
          <RotateCcw aria-hidden /> {t("publish.restore.button")}
        </Button>
      )}
      <AlertDialog open={confirming} onOpenChange={(o) => { if (!o && !restore.isPending) setConfirming(false) }}>
        <AlertDialogContent id="restore-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>{t("publish.restore.title", { n: revision })}</AlertDialogTitle>
            <AlertDialogDescription>{t("publish.restore.body")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={restore.isPending}>{t("common.cancel")}</AlertDialogCancel>
            <Button id="btn-confirm-restore" disabled={restore.isPending} onClick={() => restore.mutate()}>
              {restore.isPending && <Loader2 className="animate-spin" aria-hidden />} {t("publish.restore.button")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
