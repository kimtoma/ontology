import { Check, Loader2, PencilLine, Undo2, X } from "lucide-react"
import { forwardRef } from "react"

import { ProjectLink as Link } from "@/components/project-link"
import type { ReviewCardProps } from "@/components/review-card"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { fmtDate, useT } from "@/i18n"
import { useCan } from "@/lib/auth"
import { ago } from "@/lib/ops"
import { useArchived } from "@/lib/project"
import { cn } from "@/lib/utils"

/** A Workbench answer a reader marked wrong: who sent it, the question and the answer, the
    evidence they picked, and what the reviewer can do: the evidence is right (confirm it),
    edit it (opens the concept), or the evidence is wrong. The reader's text is shown as
    text only. */
export const FeedbackReviewCard = forwardRef<HTMLLIElement, ReviewCardProps>(function FeedbackReviewCard(
  { item, onDecide, onUndo, busy, compact, selected }, ref,
) {
  const t = useT()
  const can = useCan("review.decide")
  const readOnly = useArchived() || !can
  const fb = item.feedback!
  const decided = item.decision
  const first = fb.picks.find((p) => p.id)
  return (
    <li ref={ref} tabIndex={-1} data-review-item={item.id} data-category="feedback"
        data-decided={decided ? decided.decision : undefined} aria-current={selected || undefined}
        className={cn("grid min-w-0 gap-2 rounded-xl border bg-card p-4 outline-none",
                      selected && "ring-2 ring-primary/50", decided && "bg-muted/30")}>
      <p className="text-xs text-muted-foreground" data-feedback-from>
        {fb.mine ? t("review.feedback.fromMe") : fb.created_by ? t("review.feedback.from", { who: fb.created_by }) : t("review.feedback.fromAnon")}
        {" · "}<span title={fmtDate(fb.created_at)}>{ago(fb.created_at)}</span>
        {fb.revision ? ` · r${fb.revision}` : ""}
      </p>
      {fb.redacted && <p className="text-sm text-muted-foreground" data-feedback-redacted>{t("review.feedback.redacted")}</p>}
      {fb.question && <p className="font-medium [overflow-wrap:anywhere]">{fb.question}</p>}
      {fb.answer && !compact && (
        <p className="line-clamp-4 rounded-md border-l-2 border-gray-500 bg-muted/40 px-3 py-1.5 text-sm whitespace-pre-wrap">
          {fb.answer}
        </p>
      )}
      {!compact && item.rationale && <p className="text-sm text-pretty">{item.rationale}</p>}
      {fb.picks.length ? (
        <div className="grid gap-1.5">
          <p className="text-xs font-medium text-muted-foreground">{t("review.feedback.picked")}</p>
          <ul className="flex flex-wrap gap-1.5" data-feedback-picks>
            {fb.picks.map((p, i) => (
              <li key={`${p.id}-${i}`}>
                <Badge variant="outline" className="max-w-full font-normal" data-pick={p.id} data-confirmed={p.confirmed || undefined}>
                  <span className="truncate">{p.label || p.id}</span>
                  {p.confirmed && <span className="text-blue-900">· {t("review.feedback.wasConfirmed")}</span>}
                </Badge>
              </li>
            ))}
          </ul>
          {fb.reconfirm && <p className="text-xs text-muted-foreground" data-reconfirm>{t("review.feedback.reconfirm")}</p>}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground" data-feedback-nopick>{t("review.feedback.nonePicked")}</p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {decided ? (
          <>
            <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground" data-decision={decided.decision}>
              <Badge variant="outline" className="font-normal">
                {decided.decision === "accept" ? t("review.feedback.decided.wrong") : t("review.feedback.decided.right")}
              </Badge>
              <span title={fmtDate(decided.decided_at)}>{t("review.decided.by", { who: decided.decided_by, ago: ago(decided.decided_at) })}</span>
            </span>
            <Button size="sm" variant="ghost" disabled={busy || readOnly} data-action="undo" onClick={() => onUndo(item)}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Undo2 aria-hidden />} {t("review.undo")}
            </Button>
          </>
        ) : (
          <>
            <Button size="sm" disabled={busy || readOnly} data-action="reject"
                    title={t("review.feedback.evidenceRight.hint")} onClick={() => onDecide({ item, decision: "reject" })}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Check aria-hidden />}
              {fb.picks.length ? t("review.feedback.evidenceRight") : t("review.feedback.dismiss")}
            </Button>
            {first && (
              <Button size="sm" variant="outline" asChild>
                <Link to={`/ontology?concept=${encodeURIComponent(first.id)}`} data-action="edit">
                  <PencilLine aria-hidden /> {t("review.feedback.edit")}
                </Link>
              </Button>
            )}
            <Button size="sm" variant="outline" disabled={busy || readOnly} data-action="accept"
                    title={t("review.feedback.evidenceWrong.hint")} onClick={() => onDecide({ item, decision: "accept" })}>
              <X aria-hidden /> {fb.picks.length ? t("review.feedback.evidenceWrong") : t("review.feedback.answerWrong")}
            </Button>
          </>
        )}
      </div>
    </li>
  )
})
