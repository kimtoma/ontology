import { useMutation } from "@tanstack/react-query"
import { Check, Hammer, Loader2, Sparkles, Undo2, X } from "lucide-react"
import { forwardRef, useState } from "react"
import { ProjectLink as Link } from "@/components/project-link"

import { RelationChip } from "@/components/concept-sheet"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { isAlignment, itemName, RELATIONS, suggestedRelation, type DecideArgs } from "@/hooks/use-review"
import { fmtDate, type MessageKey, useT } from "@/i18n"
import { api, DECISION_WORD, errorMessage, type AcceptRelation, type Decision, type ReviewItem } from "@/lib/api"
import { CKIND_LABEL } from "@/lib/labels"
import { ago, freshnessText } from "@/lib/ops"
import { cn } from "@/lib/utils"
import { useCan } from "@/lib/auth"
import { useArchived } from "@/lib/project"
import { AgentReviewCard } from "@/components/review-card-agent"
import { FeedbackReviewCard } from "@/components/review-card-feedback"
import { VerifiedBadge } from "@/components/verified-badge"

export function DecisionBadge({ decision }: { decision: Decision }) {
  const t = useT()
  const tone = decision.decision === "reject" ? "border-red-400 bg-red-100 text-destructive"
    : "border-green-400 bg-green-100 text-green-900"
  return (
    <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground" data-decision={decision.decision}>
      <Badge variant="outline" className={cn("font-normal", tone)}>
        {t(`review.decided.${DECISION_WORD[decision.decision]}`)}
        {decision.decision === "accept" && decision.relation ? ` · ${t(`review.rel.${decision.relation}` as MessageKey)}` : ""}
      </Badge>
      <span title={fmtDate(decision.decided_at)}>{t("review.decided.by", { who: decision.decided_by, ago: ago(decision.decided_at) })}</span>
      <span>· {decision.applied_revision ? t("review.decided.applied", { n: decision.applied_revision }) : t("review.decided.pending")}</span>
    </span>
  )
}

const DEFINITION_MIN = 12

/** Writing the definition of a concept that has none: a text box, a first version from
    the chat model on request, and Save. Nothing is saved until the person saves it. */
function DefinitionEditor({ item, busy, disabled, onDecide }: {
  item: ReviewItem; busy?: boolean; disabled: boolean; onDecide: (args: DecideArgs) => void
}) {
  const t = useT()
  const [text, setText] = useState("")
  // the model's text as it came back: saving it unchanged or edited still records "drafted"
  const [drafted, setDrafted] = useState(false)
  const draft = useMutation({
    mutationFn: () => api.draftDefinition(item.id),
    onSuccess: (d) => { setText(d.text); setDrafted(true) },
  })
  const written = text.trim()
  return (
    <div className="grid gap-2" data-definition-editor>
      <Textarea value={text} rows={3} maxLength={1500} disabled={disabled || draft.isPending}
                aria-label={t("review.definition.label", { name: itemName(item) })}
                placeholder={t("review.definition.placeholder")}
                onChange={(e) => setText(e.target.value)} />
      {draft.error && <p className="text-xs text-destructive" role="alert">{errorMessage(draft.error)}</p>}
      {draft.data && !draft.data.grounded && drafted && (
        <p className="text-xs text-amber-900" data-ungrounded>{t("review.definition.ungrounded")}</p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={busy || disabled || written.length < DEFINITION_MIN} data-action="accept"
                onClick={() => onDecide({ item, decision: "accept", text: written, drafted })}>
          {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Check aria-hidden />} {t("review.definition.save")}
        </Button>
        <Button size="sm" variant="outline" disabled={disabled || draft.isPending} data-action="draft"
                onClick={() => draft.mutate()}>
          {draft.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Sparkles aria-hidden />}
          {draft.isPending ? t("review.definition.drafting") : t("review.definition.draft")}
        </Button>
        {draft.data && drafted && <span className="text-xs text-muted-foreground">{t("review.definition.by", { model: draft.data.model })}</span>}
      </div>
    </div>
  )
}

export interface ReviewCardProps {
  item: ReviewItem
  onDecide: (args: DecideArgs) => void
  onUndo: (item: ReviewItem) => void
  onBuild?: (sources: string[]) => void
  busy?: boolean
  /** the Overview's short form: no rationale nor evidence */
  compact?: boolean
  selected?: boolean
  relation?: AcceptRelation
  onRelation?: (r: AcceptRelation) => void
}

/** One review item: what it is, why it waits, the evidence, and its actions (agent proposals
    have their own card). */
export const ReviewCard = forwardRef<HTMLLIElement, ReviewCardProps>(function ReviewCard(props, ref) {
  if (props.item.category === "agent" && props.item.proposal) return <AgentReviewCard ref={ref} {...props} />
  if (props.item.category === "feedback" && props.item.feedback) return <FeedbackReviewCard ref={ref} {...props} />
  return <ConceptReviewCard ref={ref} {...props} />
})

const ConceptReviewCard = forwardRef<HTMLLIElement, ReviewCardProps>(function ConceptReviewCard(
  { item, onDecide, onUndo, onBuild, busy, compact, selected, relation: relationProp, onRelation }, ref,
) {
  const t = useT()
  const canReviewDecide = useCan("review.decide")
  // read-only: archived, or a role without the permission (the server decides too)
  const canBuild = useCan("runs.start")
  const readOnly = useArchived()
  const archived = readOnly || !canReviewDecide
  const [ownRelation, setOwnRelation] = useState<AcceptRelation>(suggestedRelation(item))
  const relation = relationProp ?? ownRelation
  const setRelation = onRelation ?? setOwnRelation
  const name = itemName(item)
  const decided = item.decision
  const evidence = (item.evidence ?? []).slice(0, 3)
  return (
    <li ref={ref} tabIndex={-1} data-review-item={item.id} data-category={item.category}
        data-decided={decided ? decided.decision : undefined} aria-current={selected || undefined}
        className={cn("grid min-w-0 gap-2 rounded-xl border bg-card p-4 outline-none",
                      selected && "ring-2 ring-primary/50", decided && "bg-muted/30")}>
      <div className="flex min-w-0 flex-wrap items-center gap-1.5">
        <span className="min-w-0 font-medium [overflow-wrap:anywhere]">
          {item.category === "aliases" && item.term ? t("review.alias", { alias: item.alias ?? "", term: item.term.name }) : name}
        </span>
        {item.category !== "aliases" && <VerifiedBadge mark={item.concept?.human_verified} />}
        {item.concept && item.category !== "aliases" && (
          <Badge variant="outline" className="font-normal">{CKIND_LABEL[item.concept.kind] ?? item.concept.kind}</Badge>
        )}
        {item.concept?.source && item.category !== "aliases" && (
          <Badge variant="secondary" className="max-w-full font-normal"><span className="truncate">{item.concept.source}</span></Badge>
        )}
        {item.new && <Badge className="font-normal" data-new>{t("review.new")}</Badge>}
        {isAlignment(item) && item.relation && <RelationChip relation={item.relation} term={item.term?.name} />}
        {isAlignment(item) && <VerifiedBadge mark={item.term?.human_verified} size="sm" />}
        {item.confidence != null && (
          <span className="text-xs text-muted-foreground tabular-nums">{t("review.confidence", { n: item.confidence.toFixed(2) })}</span>
        )}
      </div>
      {item.concept?.definition && item.category !== "aliases" && (
        <p className={cn("text-sm text-muted-foreground", compact && "line-clamp-1")}>{item.concept.definition}</p>
      )}
      {!compact && isAlignment(item) && item.term?.human_verified && !item.term.human_verified.stale && (
        <p className="text-xs text-muted-foreground" data-term-confirmed>{t("review.termConfirmed", { term: item.term.name })}</p>
      )}
      {item.category === "stale_sources" && item.source && (
        <p className="text-sm" data-reasons>{t("review.source.reasons", { list: freshnessText(item.source) })}</p>
      )}
      {!compact && item.reason && item.category !== "stale_sources" && (
        <p className="text-xs text-muted-foreground">
          {t("review.reason", { reason: item.reason === "column_name" ? t("review.alias.reason.column_name") : item.reason })}
        </p>
      )}
      {!compact && item.rationale && <p className="text-sm text-pretty">{item.rationale}</p>}
      {item.category === "definitions" && decided && typeof decided.payload.text === "string" && (
        <p className="rounded-md border-l-2 border-green-400 bg-muted/40 px-3 py-1.5 text-sm" data-saved-definition>{decided.payload.text}</p>
      )}
      {item.category === "definitions" && !decided && (
        <DefinitionEditor item={item} busy={busy} disabled={archived} onDecide={onDecide} />
      )}
      {!compact && evidence.length > 0 && (
        <ul className="grid gap-1.5" aria-label={t("review.evidence")}>
          {evidence.map((e, i) => (
            <li key={i} className="rounded-md border-l-2 border-primary/40 bg-muted/40 px-3 py-1.5">
              <blockquote className="text-sm">“{e.quote.replace(/^["“”]+|["“”]+$/g, "")}”</blockquote>
              <p className="text-xs break-all text-muted-foreground">
                {e.document || e.path}{e.page ? ` · ${t("review.page.n", { n: e.page })}` : ""}
              </p>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {decided ? (
          <>
            <DecisionBadge decision={decided} />
            <Button size="sm" variant="ghost" disabled={busy || archived} data-action="undo" onClick={() => onUndo(item)}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Undo2 aria-hidden />} {t("review.undo")}
            </Button>
          </>
        ) : item.category === "stale_sources" ? (
          onBuild && (
            <Button size="sm" variant="outline" data-action="build" disabled={readOnly || !canBuild} onClick={() => onBuild([name])}>
              <Hammer aria-hidden /> {t("review.buildSource")}
            </Button>
          )
        ) : item.category === "definitions" ? null : item.category === "unaligned" ? (
          <Button size="sm" variant="outline" disabled={busy || archived} data-action="acknowledge"
                  onClick={() => onDecide({ item, decision: "acknowledge" })}>
            <Check aria-hidden /> {t("review.keepSeparate")}
          </Button>
        ) : (
          <>
            {isAlignment(item) && !compact && (
              <Select value={relation} onValueChange={(v) => setRelation(v as AcceptRelation)}>
                <SelectTrigger size="sm" className="w-36" aria-label={t("review.acceptAs")} data-relation-select>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {RELATIONS.map((r) => <SelectItem key={r} value={r} data-relation={r}>{t(`review.rel.${r}`)}</SelectItem>)}
                </SelectContent>
              </Select>
            )}
            <Button size="sm" disabled={busy || archived} data-action="accept"
                    title={isAlignment(item) ? t("review.acceptAsRel", { relation: t(`review.rel.${relation}`) }) : undefined}
                    onClick={() => onDecide({ item, decision: "accept", relation: isAlignment(item) ? relation : undefined })}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Check aria-hidden />} {t("review.accept")}
            </Button>
            <Button size="sm" variant="outline" disabled={busy || archived} data-action="reject"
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
