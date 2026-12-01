/* The answer of one playground turn, by the way it was asked: a grounded chat answer with
   citation chips, the NL-to-SQL agent's steps / answer / SQL / rows, or a SPARQL result.
   `latest` puts the element ids on the newest turn only (ids stay unique in the thread). */

import { AlertTriangle, CheckCircle2, ChevronDown, Loader2 } from "lucide-react"
import { useEffect, useState } from "react"

import { AdaptiveResult } from "@/components/playground/result-view"
import { ChipLink, CitedText, CopyButton } from "@/components/playground/shared"
import { Badge } from "@/components/ui/badge"
import { fmtNumber, tn, tx, useT } from "@/i18n"
import type { ElementChip, RetrievedElement, SparqlResult } from "@/lib/api"
import { cell, tabulate, type SqlAnswerKind } from "@/lib/playground"
import { cn } from "@/lib/utils"

export interface ChatState {
  content: string
  citations?: Record<string, ElementChip>
  retrieved?: RetrievedElement[]
  unknown?: string[]
  phase?: string
  /** truncated stream: the text is partial and was not cited or graded */
  incomplete?: boolean
}

export interface SqlStep { node: string; label: string; done: boolean; startedAt: number }
export interface SqlAnswerBody {
  response?: string
  sql_code?: string
  sql_columns?: string[]  // semantic-layer column ids, not result headers
  sql_response_from_db?: unknown
  response_ko?: string  // ours: the Korean translation (a `translation` event)
}
export interface SqlState {
  steps: SqlStep[]
  sql: string
  answer: SqlAnswerBody | null
  kind: SqlAnswerKind
  translating: boolean
  notices: string[]
}

const id = (latest: boolean, name: string) => (latest ? name : undefined)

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

/** Seconds since *since*, ticking every second while *active*. */
function useElapsed(since: number | null, active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active || since == null) return  // a stale `now` reads 0 until the first tick
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [since, active])
  return since == null ? 0 : Math.max(0, Math.floor((now - since) / 1000))
}

export function SqlAnswer({ state, pending, latest }: { state: SqlState; pending: boolean; latest: boolean }) {
  const t = useT()
  const { steps, sql, answer, kind, translating, notices } = state
  const table = answer ? tabulate(answer.sql_response_from_db) : null
  const running = steps.find((s) => !s.done) ?? null
  const elapsed = useElapsed(running?.startedAt ?? null, pending && running != null)
  const translated = answer?.response_ko?.trim() ? answer.response_ko : ""
  return (
    <div className="grid gap-3 text-sm">
      {notices.map((n) => <p key={n} className="text-xs text-amber-900">{n}</p>)}
      {(steps.length > 0 || pending) && (
        // while it runs the steps are the news; once answered they fold under the answer
        <details open={pending || !answer?.response} className={cn("group text-xs text-muted-foreground", !pending && answer?.response && "order-last")}>
          <summary className={cn("inline-flex cursor-pointer list-none items-center gap-1 select-none hover:text-foreground", pending && "sr-only")}>
            <ChevronDown className="size-3.5 transition-transform group-open:rotate-180" aria-hidden />
            {tn("playground.sql.stepCount", steps.length)}
          </summary>
          <ol className="mt-1 grid gap-1" id={id(latest, "sql-steps")}>
            {steps.map((s, i) => (
              <li key={i} className="flex items-center gap-2" data-done={s.done}>
                {s.done ? <CheckCircle2 className="size-3.5 text-green-900" aria-hidden />
                  : <Loader2 className="size-3.5 animate-spin" aria-hidden />}
                {s.label}
                {pending && s === running && (
                  <span className="tabular-nums" id={id(latest, "sql-elapsed")}>{t("playground.sql.elapsed", { s: elapsed })}</span>
                )}
              </li>
            ))}
            {pending && !steps.length && <li>{t("playground.sql.starting")}</li>}
            {translating && (
              <li className="flex items-center gap-2" id={id(latest, "sql-translating")}>
                <Loader2 className="size-3.5 animate-spin" aria-hidden />{t("playground.sql.translating")}
              </li>
            )}
          </ol>
          {pending && running?.node === "react_sql_agent" && (
            <p className="mt-1">{t("playground.sql.longStep")}</p>
          )}
        </details>
      )}
      {answer?.response && (
        <div id={id(latest, "sql-answer")} data-kind={kind} className="grid gap-1.5">
          {kind === "unconstructable" && (
            <p className="flex items-center gap-2 font-medium">
              <AlertTriangle className="size-4 text-amber-900" aria-hidden /> {t("playground.sql.unconstructable")}
            </p>
          )}
          <p className="whitespace-pre-wrap break-words text-[15px] leading-7">{translated || answer.response}</p>
          {translated && (
            <details className="text-xs text-muted-foreground" id={id(latest, "sql-answer-original")}>
              <summary className="cursor-pointer select-none">{t("playground.sql.original")}</summary>
              <p className="mt-1 whitespace-pre-wrap break-words">{answer.response}</p>
            </details>
          )}
          {kind === "information" && <p className="text-xs text-muted-foreground">{t("playground.sql.noSql")}</p>}
          {kind === "unconstructable" && <p className="text-xs text-muted-foreground">{t("playground.sql.unconstructableHint")}</p>}
        </div>
      )}
      {table && <AdaptiveResult columns={table.columns} rows={table.rows} csvName="query-result.csv" id={id(latest, "sql-result")} />}
      {answer && !table && answer.sql_response_from_db != null && (
        <pre className="overflow-x-auto rounded-md border p-3 text-xs">{cell(answer.sql_response_from_db)}</pre>
      )}
      {sql && (
        <details id={id(latest, "sql-code")} className="rounded-md border" open={!table}>
          <summary className="flex cursor-pointer items-center justify-between gap-2 px-3 py-1.5 text-xs font-medium select-none">
            SQL
            <CopyButton text={sql} label={t("playground.sql.copy")} />
          </summary>
          <pre className="overflow-x-auto border-t bg-muted p-3 text-xs"><code>{sql}</code></pre>
        </details>
      )}
    </div>
  )
}

export function SparqlAnswer({ result, latest }: { result: SparqlResult; latest: boolean }) {
  const t = useT()
  return (
    <div className="grid gap-2 text-sm" id={id(latest, "sparql-result")} data-type={result.type}>
      {result.type === "ASK" ? (
        <Badge variant="outline" className="w-fit text-sm">{result.boolean ? "true" : "false"}</Badge>
      ) : result.turtle !== undefined ? (
        <div className="grid gap-2">
          <div className="flex justify-end"><CopyButton text={result.turtle} label={t("playground.sparql.copyTurtle")} /></div>
          <pre className="max-h-[28rem] overflow-auto rounded-md border bg-muted p-3 text-xs">{result.turtle}</pre>
        </div>
      ) : (
        <AdaptiveResult columns={result.columns} rows={result.rows} max={500} csvName="sparql-result.csv" />
      )}
      <p className="text-xs text-muted-foreground">
        {tx("playground.sparql.result", {
          rev: result.revision, ttl: <code key="ttl" className="break-all">{result.ttl}</code>,
          triples: fmtNumber(result.triples), total: `${fmtNumber(result.total)}${result.truncated ? "+" : ""}`,
        })}
        {result.truncated && ` ${t("playground.sparql.truncated")}`}
      </p>
    </div>
  )
}
