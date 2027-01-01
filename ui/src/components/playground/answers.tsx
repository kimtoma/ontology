/* The answer of one playground turn: a grounded chat answer with citation chips and its sources. */

import { ChevronDown, Loader2 } from "lucide-react"

import { EvidenceGroup, EvidenceStrip, Folded, SynthesisNote } from "@/components/evidence-basis"
import { AnswerFeedback } from "@/components/playground/feedback"
import { ChipLink, CitedText } from "@/components/playground/shared"
import { VerifiedBadge } from "@/components/verified-badge"
import { isConfirmed } from "@/lib/verified-seal"
import { Badge } from "@/components/ui/badge"
import { tn, useT } from "@/i18n"
import type { ElementChip, RetrievedElement } from "@/lib/api"

export interface ChatState {
  content: string
  citations?: Record<string, ElementChip>
  retrieved?: RetrievedElement[]
  unknown?: string[]
  phase?: string
  /** truncated stream: the text is partial and was not cited or graded */
  incomplete?: boolean
  /** the answer says the ontology does not cover the question: it does not rest on what it cites */
  noBasis?: boolean
  partialBasis?: boolean
}

/** What an answer rests on, under it: the cited elements in two groups (confirmed by a
    person first, then the model's), then, folded, everything the search retrieved. */
function Sources({ state }: { state: ChatState }) {
  const t = useT()
  const cited = Object.entries(state.citations ?? {})
  const retrieved = state.retrieved ?? []
  if (!cited.length && !retrieved.length && !state.unknown?.length) {
    return <Badge variant="outline" className="mt-3 font-normal" data-citations={0}>{t("playground.chat.noCitations")}</Badge>
  }
  const confirmed = cited.filter(([, chip]) => isConfirmed(chip.human_verified))
  const model = cited.filter(([, chip]) => !isConfirmed(chip.human_verified))
  // who confirmed is said once per group (the heading); a chip of the confirmed group
  // carries nothing more, one of the model group only the dashed "needs another look" seal
  const chips = (rows: [string, ElementChip][], held: boolean) => (
    <Folded items={rows} className="flex flex-wrap items-center gap-1.5">
      {([ref, chip]) => (
        <li key={ref} className="inline-flex max-w-full items-center gap-1">
          <ChipLink chip={chip} refName={ref} />
          {!held && <VerifiedBadge mark={chip.human_verified} size="sm" />}
        </li>
      )}
    </Folded>
  )
  return (
    <div className="mt-3 grid gap-3" data-citations={cited.length} data-sources>
      <EvidenceGroup kind="confirmed" count={confirmed.length} marks={confirmed.map(([, chip]) => chip.human_verified)}>
        {chips(confirmed, true)}
      </EvidenceGroup>
      <EvidenceGroup kind="model" count={model.length}>{chips(model, false)}</EvidenceGroup>
      {!cited.length && <span className="text-xs text-muted-foreground">{t("playground.chat.noCitations")}</span>}
      {!!state.unknown?.length && (
        <p className="text-xs text-amber-900">{t("playground.chat.unknownCitations", { list: state.unknown.join(", ") })}</p>
      )}
      {!!retrieved.length && (
        <details className="group text-xs text-muted-foreground" data-retrieved-fold>
          <summary className="inline-flex cursor-pointer list-none items-center gap-1 select-none hover:text-foreground">
            <ChevronDown className="size-3.5 transition-transform group-open:rotate-180" aria-hidden />
            {tn("playground.chat.retrieved", retrieved.length)}
          </summary>
          <div className="mt-2 grid gap-1.5 border-l pl-3">
            <span>{t("playground.chat.alsoRetrieved")}</span>
            <ul className="flex flex-wrap gap-1.5" data-retrieved={retrieved.length}>
              {retrieved.map((e) => (
                <li key={e.id} className="inline-flex items-center gap-1">
                  <ChipLink chip={e} refName={e.ref} />
                  <VerifiedBadge mark={e.human_verified} size="sm" />
                  <span className="tabular-nums">{e.score === null ? t("playground.chat.neighbour") : e.score.toFixed(2)}</span>
                </li>
              ))}
            </ul>
          </div>
        </details>
      )}
    </div>
  )
}

/** One answer: the strip that says how much of its evidence a person confirmed, the text,
    the line that the text is the model's synthesis, the evidence, and the feedback row. */
export function ChatAnswer({ state, pending, question, conversationId, answerId, feedback = true }: {
  state: ChatState
  pending: boolean
  question?: string
  conversationId?: string | null
  answerId?: number
  /** offer Right / Wrong (not on a conversation that is read-only) */
  feedback?: boolean
}) {
  const t = useT()
  const cited = Object.values(state.citations ?? {})
  const settled = !pending && !state.incomplete && !!state.content
  return (
    <div className="grid gap-2">
      {settled && cited.length > 0 && (
        <EvidenceStrip total={cited.length} confirmed={cited.filter((c) => isConfirmed(c.human_verified)).length}
                       stance={state.noBasis ? "declined" : state.partialBasis ? "partial" : "rests"} />
      )}
      {state.content ? <CitedText text={state.content} citations={state.citations ?? {}} /> : pending && (
        <span className="inline-flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden /> {state.phase}
        </span>
      )}
      {state.incomplete && <Badge variant="outline" className="mt-2 w-fit font-normal">{t("playground.chat.incomplete")}</Badge>}
      {settled && cited.length > 0 && <SynthesisNote />}
      {!pending && (state.citations || state.retrieved) && <Sources state={state} />}
      {settled && feedback && question !== undefined && (
        <AnswerFeedback citations={state.citations ?? {}} conversationId={conversationId} messageId={answerId} />
      )}
    </div>
  )
}
