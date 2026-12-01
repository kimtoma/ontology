/* The playground as one conversation: every input goes through one box pinned to the foot
   of the page. In the automatic mode the service's router decides between a grounded chat
   answer, the NL-to-SQL agent and a SPARQL query the user wrote; the mode switch overrides it.
   Each turn keeps the answer of the way it was asked. */

import { useQuery, useQueryClient } from "@tanstack/react-query"
import {
  ArrowUp, Database, MessageSquarePlus, MessagesSquare, RotateCcw, Sparkles, Square, Wand2, type LucideIcon,
} from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"

import {
  ChatAnswer, SparqlAnswer, SqlAnswer, type ChatState, type SqlAnswerBody, type SqlState,
} from "@/components/playground/answers"
import { Button } from "@/components/ui/button"
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select"
import { keys } from "@/hooks/queries"
import { fmtNumber, useLang, useT, type MessageKey } from "@/i18n"
import {
  api, errorMessage, type ElementChip, type PlaygroundMode, type RetrievedElement, type SparqlExample,
  type SparqlResult, type SseEvent,
} from "@/lib/api"
import { COMPOSER_MODES, SPARQL_HINT, SQL_NODE_LABEL, sqlAnswerKind, type ComposerMode } from "@/lib/playground"
import { cn } from "@/lib/utils"

const MODE_ICON: Record<ComposerMode, LucideIcon> = {
  auto: Wand2, chat: MessagesSquare, sql: Database, sparql: Sparkles,
}
const MODE_LABEL: Record<ComposerMode, MessageKey> = {
  auto: "playground.mode.auto", chat: "playground.mode.chat", sql: "playground.mode.sql",
  sparql: "playground.mode.sparql",
}
const MODE_ABOUT: Record<PlaygroundMode, MessageKey> = {
  chat: "playground.about.chat", sql: "playground.about.sql", sparql: "playground.about.sparql",
}
const REASON: Record<string, MessageKey> = {
  sparql_query: "playground.reason.sparql_query",
  data_question: "playground.reason.data_question",
  sql_text: "playground.reason.sql_text",
  no_structured_source: "playground.reason.no_structured_source",
  ontology_question: "playground.reason.ontology_question",
}
/** Known server notice codes (meta `notice_codes`, parallel to `notices`) in the UI language;
    an unknown code keeps the server's English text. */
const NOTICE_KEYS: Record<string, MessageKey> = {
  conversation_store_missing: "playground.sql.notice.conversationStoreMissing",
}

interface Turn {
  id: number
  question: string
  /** null while the router decides */
  mode: PlaygroundMode | null
  /** why the router chose the mode (a code); unset when the user chose it */
  reason?: string
  pending: boolean
  error?: string
  chat?: ChatState
  sql?: SqlState
  sparql?: SparqlResult
}

const newConversation = () =>
  (globalThis.crypto?.randomUUID?.() ?? "00000000-0000-4000-8000-" + Date.now().toString(16).padStart(12, "0").slice(-12))

const stepLabel = (node: string, label: string) =>
  (Object.hasOwn(SQL_NODE_LABEL, node) ? SQL_NODE_LABEL[node] : label || node)

const EMPTY_SQL: SqlState = { steps: [], sql: "", answer: null, kind: "sql", translating: false, notices: [] }

function Suggestion({ children, onClick, mono }: { children: string; onClick: () => void; mono?: boolean }) {
  return (
    <Button type="button" size="sm" variant="outline" onClick={onClick} data-suggestion
            className={cn("h-auto max-w-full justify-start py-1.5 text-left whitespace-normal", mono && "font-mono text-xs")}>
      {children}
    </Button>
  )
}

/** *source*: the structured source data questions go to; null = the snapshot's first one. */
export function PlaygroundThread({ mode, onMode, source, sources, onSource }: {
  mode: ComposerMode
  onMode: (mode: ComposerMode) => void
  source: string | null
  sources: string[]
  onSource: (source: string | null) => void
}) {
  const t = useT()
  const [lang] = useLang()
  const qc = useQueryClient()
  const [turns, setTurns] = useState<Turn[]>([])
  const [input, setInput] = useState("")
  const [busy, setBusy] = useState(false)
  const [chatConversation, setChatConversation] = useState<string | null>(null)
  const [sqlConversation, setSqlConversation] = useState(newConversation)
  const nextId = useRef(1)
  const abort = useRef<AbortController | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLTextAreaElement>(null)
  const index = useQuery({ queryKey: keys.playgroundIndex, queryFn: api.playground.index })
  const tips = useQuery({
    queryKey: keys.playgroundSuggestions(lang), queryFn: () => api.playground.suggestions(lang),
    staleTime: 5 * 60_000,
  })
  const sqlAvailable = tips.data ? tips.data.sql.available : sources.length > 0

  useEffect(() => () => abort.current?.abort(), [])
  useEffect(() => { bottom.current?.scrollIntoView?.({ block: "end" }) }, [turns])

  const patch = useCallback((id: number, change: (turn: Turn) => Turn) =>
    setTurns((prev) => prev.map((turn) => (turn.id === id ? change(turn) : turn))), [])

  const runChat = async (id: number, question: string, signal: AbortSignal) => {
    const chat = (change: (c: ChatState) => ChatState) =>
      patch(id, (turn) => ({ ...turn, chat: change(turn.chat ?? { content: "" }) }))
    chat(() => ({ content: "", phase: t("playground.chat.phase.searching") }))
    const onEvent = (ev: SseEvent) => {
      const d = ev.data as Record<string, unknown>
      if (ev.event === "status") chat((c) => ({ ...c, phase: t("playground.chat.phase.checking") }))
      else if (ev.event === "retrieved") {
        chat((c) => ({ ...c, retrieved: d.elements as RetrievedElement[], phase: t("playground.chat.phase.writing") }))
      } else if (ev.event === "delta") chat((c) => ({ ...c, content: c.content + String(d.text ?? "") }))
      else if (ev.event === "citations") {
        chat((c) => ({ ...c, citations: d.citations as Record<string, ElementChip>, unknown: d.unknown as string[] }))
      } else if (ev.event === "done") {
        if (d.conversation_id) setChatConversation(String(d.conversation_id))
      } else if (ev.event === "stream_truncated") chat((c) => ({ ...c, incomplete: true }))
      else if (ev.event === "error") patch(id, (turn) => ({ ...turn, error: String(d.detail ?? d.error) }))
    }
    await api.playground.chat({ question, conversation_id: chatConversation }, onEvent, signal)
  }

  const runSql = async (id: number, question: string, signal: AbortSignal) => {
    const sql = (change: (s: SqlState) => SqlState) =>
      patch(id, (turn) => ({ ...turn, sql: change(turn.sql ?? EMPTY_SQL) }))
    sql(() => EMPTY_SQL)
    const nodes: string[] = []
    const onEvent = (ev: SseEvent) => {
      const d = ev.data as Record<string, unknown>
      if (ev.event === "meta") {
        const texts = Array.isArray(d.notices) ? d.notices.map(String) : []
        const codes = Array.isArray(d.notice_codes) ? d.notice_codes.map(String) : []
        sql((s) => ({ ...s, notices: texts.map((text, i) =>
          (Object.hasOwn(NOTICE_KEYS, codes[i] ?? "") ? t(NOTICE_KEYS[codes[i]]) : text)) }))
      } else if (ev.event === "step") {
        const node = String(d.node ?? "")
        const label = stepLabel(node, String(d.label ?? ""))
        nodes.push(node)
        const startedAt = Date.now()
        sql((s) => {
          const i = s.steps.findIndex((x) => x.node === node && !x.done)
          const steps = d.phase === "end" && i >= 0 ? s.steps.map((x, j) => (j === i ? { ...x, done: true } : x))
            : [...s.steps, { node, label, done: d.phase === "end", startedAt }]
          return { ...s, steps }
        })
      } else if (ev.event === "sql") sql((s) => ({ ...s, sql: String(d.sql ?? "") }))
      else if (ev.event === "result") {
        const a = (d.answer ?? {}) as SqlAnswerBody
        sql((s) => ({ ...s, answer: a, kind: sqlAnswerKind(d.answer_kind, a.sql_code, nodes), sql: a.sql_code || s.sql }))
      } else if (ev.event === "translation") {
        const ko = (d.answer as { response_ko?: unknown } | undefined)?.response_ko
        sql((s) => ({
          ...s, translating: d.phase === "start",
          answer: typeof ko === "string" && ko.trim() && s.answer ? { ...s.answer, response_ko: ko } : s.answer,
        }))
      } else if (ev.event === "error") {
        patch(id, (turn) => ({ ...turn, error: String(d.detail ?? d.message ?? d.error ?? "error") }))
      }
    }
    try {
      await api.playground.sql({ source, question, conversation_id: sqlConversation }, onEvent, signal)
    } finally {
      sql((s) => ({ ...s, translating: false }))
    }
  }

  /** Ask *text*; *forced*: the way to ask it (else the composer's mode, and the router in
      the automatic one). */
  const ask = async (text: string, forced?: PlaygroundMode) => {
    const question = text.trim()
    if (!question || busy) return
    const id = nextId.current++
    const chosen = forced ?? (mode === "auto" ? null : mode)
    setInput("")
    setBusy(true)
    setTurns((prev) => [...prev, { id, question, mode: chosen, pending: true }])
    const ctrl = new AbortController()
    abort.current = ctrl
    try {
      let how = chosen
      if (how === null) {
        const routed = await api.playground.route(question)
        how = routed.mode
        patch(id, (turn) => ({ ...turn, mode: routed.mode, reason: routed.reason }))
      }
      if (ctrl.signal.aborted) return
      if (how === "sparql") {
        const result = await api.playground.sparql({ query: question, limit: 500 })
        patch(id, (turn) => ({ ...turn, sparql: result }))
      } else if (how === "sql") await runSql(id, question, ctrl.signal)
      else await runChat(id, question, ctrl.signal)
    } catch (err) {
      if ((err as Error).name !== "AbortError") patch(id, (turn) => ({ ...turn, error: errorMessage(err) }))
    } finally {
      patch(id, (turn) => ({ ...turn, pending: false, mode: turn.mode ?? "chat" }))
      setBusy(false)
      abort.current = null
      qc.invalidateQueries({ queryKey: keys.playgroundIndex })
      box.current?.focus()
    }
  }

  const reset = () => {
    setTurns([])
    setChatConversation(null)
    setSqlConversation(newConversation())
  }

  const idx = index.data?.index
  const sparqlExamples: SparqlExample[] = tips.data?.sparql.examples ?? []
  const placeholder = mode === "sparql" ? SPARQL_HINT
    : mode === "sql" ? (tips.data?.sql.placeholder || t("playground.composer.sql"))
    : (tips.data?.chat.placeholder || t("playground.composer.ask"))
  const multiline = mode === "sparql"
  const last = turns[turns.length - 1]

  return (
    <div className="flex min-h-[calc(100dvh-13.5rem)] min-w-0 flex-col" id="playground-thread">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span id="playground-scope">
          {t("playground.chat.scope", { scope: index.data
            ? t("playground.chat.scopeRevision", { n: index.data.revision, scope: index.data.scope.join(" + ") })
            : t("playground.chat.scopeLatest") })}
          {" · "}{idx ? t("playground.chat.indexInfo", { n: fmtNumber(idx.elements), model: idx.model })
            : t("playground.chat.indexLater")}
          {index.data?.stale && idx && ` · ${t("playground.chat.stale")}`}
        </span>
        <Button type="button" size="sm" variant="ghost" disabled={busy || !turns.length} onClick={reset} id="playground-new">
          <MessageSquarePlus aria-hidden /> {t("playground.chat.newChat")}
        </Button>
      </div>
      {index.data?.warnings.map((w) => <p key={w} className="mb-2 text-xs text-amber-900">{w}</p>)}

      <div className="flex flex-1 flex-col gap-5 pb-6" aria-live="polite" id="chat-messages">
        {!turns.length && (
          <div className="m-auto grid w-full max-w-3xl gap-6 py-6" id="playground-start">
            <div className="grid gap-1 text-center">
              <h2 className="text-lg font-semibold">{t("playground.start.title")}</h2>
              <p className="text-sm text-muted-foreground">{t("playground.start.hint")}</p>
            </div>
            <dl className="grid gap-2 sm:grid-cols-3" id="playground-modes">
              {(["chat", "sql", "sparql"] as PlaygroundMode[]).map((m) => {
                const Icon = MODE_ICON[m]
                return (
                  <div key={m} className="rounded-lg border bg-card p-3" data-about={m}>
                    <dt className="flex items-center gap-1.5 text-sm font-medium">
                      <Icon className="size-4 text-muted-foreground" aria-hidden /> {t(MODE_LABEL[m])}
                    </dt>
                    <dd className="mt-1 text-xs leading-relaxed text-muted-foreground">
                      {t(MODE_ABOUT[m])}
                      {m === "sql" && !sqlAvailable && <span className="mt-1 block text-amber-900">{t("playground.about.sqlOff")}</span>}
                    </dd>
                  </div>
                )
              })}
            </dl>
            {!!tips.data?.chat.examples.length && (
              <section className="grid gap-2" aria-labelledby="suggest-chat" data-suggest="chat">
                <h3 className="text-xs font-medium text-muted-foreground" id="suggest-chat">{t("playground.suggest.chat")}</h3>
                <div className="flex flex-wrap gap-2">
                  {tips.data.chat.examples.map((e) => <Suggestion key={e} onClick={() => ask(e, "chat")}>{e}</Suggestion>)}
                </div>
              </section>
            )}
            {!!tips.data?.sql.examples.length && (
              <section className="grid gap-2" aria-labelledby="suggest-sql" data-suggest="sql">
                <h3 className="text-xs font-medium text-muted-foreground" id="suggest-sql">{t("playground.suggest.sql")}</h3>
                <div className="flex flex-wrap gap-2">
                  {tips.data.sql.examples.map((e) => <Suggestion key={e} onClick={() => ask(e, "sql")}>{e}</Suggestion>)}
                </div>
              </section>
            )}
            {!!sparqlExamples.length && (
              <section className="grid gap-2" aria-labelledby="suggest-sparql" data-suggest="sparql">
                <h3 className="text-xs font-medium text-muted-foreground" id="suggest-sparql">{t("playground.suggest.sparql")}</h3>
                <div className="flex flex-wrap gap-2">
                  {sparqlExamples.slice(0, 5).map((e) => (
                    <span key={e.id} title={e.description} data-example={e.id}>
                      <Suggestion onClick={() => ask(e.query, "sparql")}>{e.title}</Suggestion>
                    </span>
                  ))}
                </div>
              </section>
            )}
          </div>
        )}
        {turns.map((turn) => {
          const latest = turn === last
          const Icon = turn.mode ? MODE_ICON[turn.mode] : Wand2
          const natural = turn.mode !== "sparql"
          return (
            <article key={turn.id} className="grid gap-2" data-turn={turn.mode ?? "routing"}>
              <div data-role="user"
                   className={cn("ml-auto max-w-[85%] rounded-2xl bg-primary px-3.5 py-2 text-sm text-primary-foreground break-words whitespace-pre-wrap",
                                 turn.mode === "sparql" && "font-mono text-xs")}>
                {turn.question}
              </div>
              <div data-role="assistant" className="grid max-w-full gap-2">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground" data-route={turn.mode ?? ""}>
                  <span className="inline-flex items-center gap-1 font-medium text-foreground">
                    <Icon className="size-3.5" aria-hidden />
                    {turn.mode ? t(MODE_LABEL[turn.mode]) : t("playground.routing")}
                  </span>
                  {turn.reason && Object.hasOwn(REASON, turn.reason) && <span>{t(REASON[turn.reason])}</span>}
                  {!turn.pending && natural && turn.mode === "chat" && sqlAvailable && (
                    <button type="button" className="inline-flex items-center gap-1 underline-offset-2 hover:text-foreground hover:underline"
                            onClick={() => ask(turn.question, "sql")} disabled={busy}>
                      <RotateCcw className="size-3" aria-hidden /> {t("playground.retry.sql")}
                    </button>
                  )}
                  {!turn.pending && turn.mode === "sql" && (
                    <button type="button" className="inline-flex items-center gap-1 underline-offset-2 hover:text-foreground hover:underline"
                            onClick={() => ask(turn.question, "chat")} disabled={busy}>
                      <RotateCcw className="size-3" aria-hidden /> {t("playground.retry.chat")}
                    </button>
                  )}
                </div>
                {turn.chat && <ChatAnswer state={turn.chat} pending={turn.pending} />}
                {turn.sql && <SqlAnswer state={turn.sql} pending={turn.pending} latest={latest} />}
                {turn.sparql && <SparqlAnswer result={turn.sparql} latest={latest} />}
                {turn.error && (
                  <p role="alert" id={latest && turn.mode === "sparql" ? "sparql-error" : undefined}
                     className={cn("rounded-md border border-red-400 bg-red-100 px-3 py-2 text-sm text-destructive break-words",
                                   turn.mode === "sparql" && "text-label-12-mono whitespace-pre-wrap")}>
                    {turn.error}
                  </p>
                )}
              </div>
            </article>
          )
        })}
        <div ref={bottom} />
      </div>

      {/* the input box stays at the foot of the page while the thread scrolls */}
      <div className="sticky bottom-0 z-10 -mx-1 bg-gradient-to-t from-background from-70% to-transparent px-1 pt-4 pb-4" id="playground-composer">
        <form onSubmit={(e) => { e.preventDefault(); ask(input) }}
              className="rounded-2xl border border-gray-400 bg-background-100 shadow-sm transition-colors focus-within:border-gray-600">
          <textarea ref={box} id="chat-input" value={input} onChange={(e) => setInput(e.target.value)}
                    rows={multiline ? 4 : 1} maxLength={mode === "sparql" ? 4000 : 2000} placeholder={placeholder}
                    aria-label={t("playground.composer.label")} spellCheck={!multiline}
                    className={cn("field-sizing-content max-h-64 min-h-11 w-full resize-none rounded-2xl bg-transparent px-4 pt-3 pb-1 text-base outline-none placeholder:text-muted-foreground md:text-copy-14",
                                  multiline && "text-label-12-mono leading-relaxed md:text-label-12-mono")}
                    onKeyDown={(e) => {
                      if (e.key !== "Enter" || e.nativeEvent.isComposing) return
                      // a query is several lines: Enter breaks the line there, ⌘/Ctrl+Enter runs it
                      if (multiline ? (e.metaKey || e.ctrlKey) : !e.shiftKey) {
                        e.preventDefault()
                        ask(input)
                      }
                    }} />
          <div className="flex flex-wrap items-center gap-2 px-2 pb-2">
            <div role="radiogroup" aria-label={t("playground.mode.label")} id="playground-mode"
                 className="flex items-center gap-0.5 rounded-full bg-muted p-0.5">
              {COMPOSER_MODES.map((m) => {
                const Icon = MODE_ICON[m]
                const off = m === "sql" && !sqlAvailable
                return (
                  <button key={m} type="button" role="radio" aria-checked={mode === m} data-mode={m} disabled={off}
                          title={off ? t("playground.about.sqlOff") : m === "auto" ? t("playground.about.auto") : t(MODE_ABOUT[m])}
                          onClick={() => { onMode(m); box.current?.focus() }}
                          className={cn("inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:focus-ring disabled:cursor-not-allowed disabled:opacity-50",
                                        mode === m && "bg-background text-foreground shadow-sm")}>
                    <Icon className="size-3.5" aria-hidden /> {t(MODE_LABEL[m])}
                  </button>
                )
              })}
            </div>
            {mode === "sparql" && !!sparqlExamples.length && (
              <Select value="" onValueChange={(id) => {
                const example = sparqlExamples.find((e) => e.id === id)
                if (example) { setInput(example.query); box.current?.focus() }
              }}>
                <SelectTrigger size="sm" className="h-7 w-auto max-w-56 rounded-full text-xs" aria-label={t("playground.sparql.example")} id="sparql-example">
                  <SelectValue placeholder={t("playground.sparql.pick")} />
                </SelectTrigger>
                <SelectContent>
                  {sparqlExamples.map((e) => <SelectItem key={e.id} value={e.id} data-example={e.id}>{e.title}</SelectItem>)}
                </SelectContent>
              </Select>
            )}
            {(mode === "sql" || mode === "auto") && sources.length > 1 && (
              <Select value={source ?? "__auto"} onValueChange={(v) => onSource(v === "__auto" ? null : v)}>
                <SelectTrigger size="sm" className="h-7 w-auto max-w-56 rounded-full text-xs" aria-label={t("playground.structuredSource")} id="playground-source">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__auto">{t("playground.defaultSource")}</SelectItem>
                  {sources.map((s) => <SelectItem key={s} value={s}>{s}</SelectItem>)}
                </SelectContent>
              </Select>
            )}
            <span className="ml-auto hidden text-xs text-muted-foreground sm:inline">
              {multiline ? t("playground.composer.keysQuery") : t("playground.composer.keys")}
            </span>
            {busy ? (
              <Button type="button" size="icon" variant="outline" className="ml-auto size-8 rounded-full sm:ml-0"
                      aria-label={t("playground.stop")} onClick={() => abort.current?.abort()} id="chat-stop">
                <Square aria-hidden />
              </Button>
            ) : (
              <Button type="submit" size="icon" className="ml-auto size-8 rounded-full sm:ml-0" id="chat-send"
                      aria-label={t("playground.chat.send")} disabled={!input.trim()}>
                <ArrowUp aria-hidden />
              </Button>
            )}
          </div>
        </form>
        <p className="mt-1.5 text-center text-xs text-muted-foreground">{t("playground.composer.note")}</p>
      </div>
    </div>
  )
}
