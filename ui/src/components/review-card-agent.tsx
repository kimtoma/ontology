import { Bot, Check, Loader2, Undo2, X } from "lucide-react"
import { forwardRef } from "react"

import { ProjectLink as Link } from "@/components/project-link"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { itemName } from "@/hooks/use-review"
import { fmtDate, useT } from "@/i18n"
import { useCan } from "@/lib/auth"
import { ago } from "@/lib/ops"
import { useArchived } from "@/lib/project"
import { cn } from "@/lib/utils"
import type { ReviewCardProps } from "@/components/review-card"

/** What an outside agent suggested: a synonym, a definition or a conflict, with the quotes
    it cites and which token (and revision) it came from. Everything in it is the agent's
    text: it is only ever rendered as React text, never as markup. Accept records the
    decision a person would have taken (an alias or a definition: the next apply reflects
    it; a conflict is only noted); nothing changes before. */
export const AgentReviewCard = forwardRef<HTMLLIElement, ReviewCardProps>(function AgentReviewCard(
  { item, onDecide, onUndo, busy, compact, selected }, ref,
) {
  const t = useT()
  const can = useCan("review.decide")
  const archived = useArchived()
  const readOnly = archived || !can
  const p = item.proposal!
  const decided = item.decision
  const evidence = (item.evidence ?? []).slice(0, 5)
  const isConflict = p.kind === "conflict"
  const refusedStale = p.stale && !isConflict
  return (
    <li ref={ref} tabIndex={-1} data-review-item={item.id} data-category="agent" data-kind={p.kind}
        data-decided={decided ? decided.decision : undefined} aria-current={selected || undefined}
        className={cn("grid min-w-0 gap-2 rounded-xl border bg-card p-4 outline-none", selected && "ring-2 ring-primary/50", decided && "bg-muted/30")}>
      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
        <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{itemName(item)}</span>
        <Badge variant="outline" className="font-normal" data-kind-chip>{t(`review.agent.kind.${p.kind}`)}</Badge>
        <Badge variant="secondary" className="max-w-full gap-1 font-normal" data-agent-badge>
          <Bot className="size-3.5 shrink-0" aria-hidden />
          <span className="truncate">{p.token.name || p.token.id}</span>
        </Badge>
        {p.revision != null && <span className="text-xs text-muted-foreground tabular-nums">r{p.revision}</span>}
      </div>
      <p className={cn("rounded-md border-l-2 border-amber-400 bg-muted/40 px-3 py-1.5 text-sm [overflow-wrap:anywhere]", compact && "line-clamp-2")}
         data-proposal-value>
        {p.kind === "synonym" && item.term
          ? t("review.agent.synonymOf", { value: p.value, term: item.term.name })
          : p.value}
      </p>
      {!compact && item.rationale && <p className="text-xs text-muted-foreground [overflow-wrap:anywhere]">{t("review.agent.note", { note: item.rationale })}</p>}
      {refusedStale && <p className="text-xs text-destructive" data-stale role="alert">{t("review.agent.stale")}</p>}
      {!compact && evidence.length > 0 && (
        <ul className="grid gap-1.5" aria-label={t("review.evidence")}>
          {evidence.map((e, i) => (
            <li key={i} className="rounded-md border-l-2 border-primary/40 bg-muted/40 px-3 py-1.5">
              <blockquote className="text-sm [overflow-wrap:anywhere]">“{e.quote}”</blockquote>
              <p className="text-xs break-all text-muted-foreground">{e.document || e.path}</p>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {decided ? (
          <>
            <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground" data-decision={decided.decision}>
              <Badge variant="outline" className={cn("font-normal", decided.decision === "reject"
                ? "border-red-400 bg-red-100 text-destructive" : "border-green-400 bg-green-100 text-green-900")}>
                {decided.decision === "reject" ? t("review.decided.reject")
                  : isConflict ? t("review.agent.confirmed") : t("review.decided.accept")}
              </Badge>
              <span title={fmtDate(decided.decided_at)}>{t("review.decided.by", { who: decided.decided_by, ago: ago(decided.decided_at) })}</span>
              {decided.decision === "accept" && !isConflict && <span>· {t("review.agent.nextApply")}</span>}
            </span>
            <Button size="sm" variant="ghost" disabled={busy || readOnly} data-action="undo" onClick={() => onUndo(item)}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Undo2 aria-hidden />} {t("review.undo")}
            </Button>
          </>
        ) : (
          <>
            <Button size="sm" disabled={busy || readOnly || refusedStale} data-action="accept"
                    onClick={() => onDecide({ item, decision: "accept" })}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Check aria-hidden />}{" "}
              {isConflict ? t("review.agent.confirm") : t("review.accept")}
            </Button>
            <Button size="sm" variant="outline" disabled={busy || readOnly} data-action="reject"
                    onClick={() => onDecide({ item, decision: "reject" })}>
              <X aria-hidden /> {t("review.reject")}
            </Button>
          </>
        )}
        {item.concept?.node && !compact && (
          <Link to={`/ontology?concept=${encodeURIComponent(item.concept.node)}`}
                className="ml-auto text-xs text-muted-foreground underline-offset-4 hover:underline">
            {t("nav.ontology")}
          </Link>
        )}
      </div>
    </li>
  )
})
