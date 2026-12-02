/* The answer of one playground turn: a grounded chat answer with citation chips and its sources. */

import { ChevronDown, Loader2 } from "lucide-react"

import { ChipLink, CitedText } from "@/components/playground/shared"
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
}

/** What an answer rests on, folded under it: the cited elements first, then everything the
    search retrieved. The answer itself stays the first thing read. */
function Sources({ state }: { state: ChatState }) {
  const t = useT()
  const cited = Object.entries(state.citations ?? {})
  const retrieved = state.retrieved ?? []
  if (!cited.length && !retrieved.length && !state.unknown?.length) {
    return <Badge variant="outline" className="mt-3 font-normal" data-citations={0}>{t("playground.chat.noCitations")}</Badge>
  }
  return (
    <details className="group mt-3 text-xs text-muted-foreground" data-citations={cited.length} data-sources>
      <summary className="inline-flex cursor-pointer list-none items-center gap-1 select-none hover:text-foreground">
        <ChevronDown className="size-3.5 transition-transform group-open:rotate-180" aria-hidden />
        {cited.length ? tn("playground.chat.sourceCount", cited.length) : t("playground.chat.noCitations")}
        {!!retrieved.length && <span>· {tn("playground.chat.retrieved", retrieved.length)}</span>}
      </summary>
      <div className="mt-2 grid gap-2 border-l pl-3">
        {!!cited.length && (
          <ul className="flex flex-wrap gap-1.5">
            {cited.map(([ref, chip]) => <li key={ref}><ChipLink chip={chip} refName={ref} /></li>)}
          </ul>
        )}
        {!!state.unknown?.length && (
          <p className="text-amber-900">{t("playground.chat.unknownCitations", { list: state.unknown.join(", ") })}</p>
        )}
        {!!retrieved.length && (
          <div className="grid gap-1.5">
            <span>{t("playground.chat.alsoRetrieved")}</span>
            <ul className="flex flex-wrap gap-1.5" data-retrieved={retrieved.length}>
              {retrieved.map((e) => (
                <li key={e.id} className="inline-flex items-center gap-1">
                  <ChipLink chip={e} refName={e.ref} />
                  <span className="tabular-nums">{e.score === null ? t("playground.chat.neighbour") : e.score.toFixed(2)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </details>
  )
}

export function ChatAnswer({ state, pending }: { state: ChatState; pending: boolean }) {
  const t = useT()
  return (
    <div>
      {state.content ? <CitedText text={state.content} citations={state.citations ?? {}} /> : pending && (
        <span className="inline-flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden /> {state.phase}
        </span>
      )}
      {state.incomplete && <Badge variant="outline" className="mt-2 font-normal">{t("playground.chat.incomplete")}</Badge>}
      {!pending && (state.citations || state.retrieved) && <Sources state={state} />}
    </div>
  )
}
