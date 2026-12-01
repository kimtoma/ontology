/* The playground as one conversation: every input goes through one box at the foot of the
   thread. In the automatic mode the service's router decides between a grounded chat answer,
   the NL-to-SQL agent and a SPARQL query the user wrote; the mode switch overrides it. Each
   turn keeps the answer of the way it was asked, and the whole conversation is kept on the
   service: chat turns by `POST /chat`, data questions and queries by `recordTurn`. Opening a
   stored conversation rebuilds the turns from its messages; one shared by somebody else is
   read-only. */

import { useQuery, useQueryClient } from "@tanstack/react-query"
import {
  ArrowUp, Database, Eye, ListChecks, MessagesSquare, RotateCcw, Sparkles, Square, Wand2, type LucideIcon,
} from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"

import {
  ChatAnswer, SparqlAnswer, SqlAnswer, type ChatState, type SqlAnswerBody, type SqlState,
} from "@/components/playground/answers"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select"
import { keys } from "@/hooks/queries"
import { useCan } from "@/lib/auth"
import { fmtNumber, useLang, useT, type MessageKey } from "@/i18n"
import {
  api, errorMessage, type ElementChip, type PlaygroundMode, type RetrievedElement, type SparqlExample,
  type SseEvent,
} from "@/lib/api"
import { COMPOSER_MODES, SPARQL_HINT, SQL_NODE_LABEL, sqlAnswerKind, type ComposerMode } from "@/lib/playground"
import { checkable, EMPTY_SQL, sparqlPayload, sqlPayload, turnsOf, type Turn } from "@/lib/playground-turns"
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

const newConversation = () =>
  (globalThis.crypto?.randomUUID?.() ?? "00000000-0000-4000-8000-" + Date.now().toString(16).padStart(12, "0").slice(-12))

const stepLabel = (node: string, label: string) =>
  (Object.hasOwn(SQL_NODE_LABEL, node) ? SQL_NODE_LABEL[node] : label || node)

function Suggestion({ children, onClick, mono }: { children: string; onClick: () => void; mono?: boolean }) {
  return (
    <Button type="button" size="sm" variant="outline" onClick={onClick} data-suggestion
            className={cn("h-auto max-w-full justify-start py-1.5 text-left whitespace-normal", mono && "font-mono text-xs")}>
      {children}
    </Button>
  )
}

interface ThreadProps {
  mode: ComposerMode
  onMode: (mode: ComposerMode) => void
  /** the structured source data questions go to; null = the snapshot's first one */
  source: string | null
  sources: string[]
  onSource: (source: string | null) => void
  /** the stored conversation shown (null = a new one) */
  conversationId: string | null
  /** the id a new conversation got with its first turn; null = start a new one */
  onConversation: (id: string | null) => void
}

/** The thread of one conversation. The page gives it a new `key` when another conversation
    is picked, so a stored one is loaded first and the thread starts from its turns. */
export function PlaygroundThread(props: ThreadProps) {
  const t = useT()
  const [openedId] = useState(props.conversationId)  // the conversation this thread was opened on
  const stored = useQuery({
    queryKey: keys.playgroundConversation(openedId ?? ""), enabled: !!openedId,
    queryFn: () => api.playground.conversation(openedId!), retry: false,
  })
  if (openedId && stored.error) {
    return (
      <div className="mx-auto w-full max-w-3xl p-4">
        <p role="alert" className="rounded-md border border-red-400 bg-red-100 px-3 py-2 text-sm text-destructive" id="conversation-missing">
          {t("playground.history.missing")}
        </p>
        <Button type="button" size="sm" variant="outline" className="mt-3" onClick={() => props.onConversation(null)}>
          {t("playground.readOnly.start")}
        </Button>
      </div>
    )
  }
  if (openedId && !stored.data) {
    return <div className="mx-auto grid w-full max-w-3xl gap-3 p-4"><Skeleton className="h-6 w-1/2" /><Skeleton className="h-24" /></div>
  }
  return (
    <ThreadBody {...props} openedId={openedId} initial={stored.data ? turnsOf(stored.data.messages) : []}
                readOnly={stored.data?.can_write === false} owner={stored.data?.owner ?? ""} />
  )
}

function ThreadBody({ mode, onMode, source, sources, onSource, conversationId, onConversation, openedId, initial, readOnly, owner }:
  ThreadProps & { openedId: string | null; initial: Turn[]; readOnly: boolean; owner: string }) {
  const t = useT()
  const [lang] = useLang()
  const qc = useQueryClient()
  const [turns, setTurns] = useState<Turn[]>(initial)
  const [input, setInput] = useState("")
  const [busy, setBusy] = useState(false)
  const [sqlConversation] = useState(newConversation)
  /** the conversation the turns on screen belong to (set before the URL follows) */
  const live = useRef<string | null>(openedId)
  const nextId = useRef(-1)  // local turns count down, stored ones keep their message id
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

  /** The conversation got its id (or a new turn): the URL and the list follow. */
  const kept = (id: string) => {
    if (live.current !== id) {
      live.current = id
      onConversation(id)
    }
    qc.invalidateQueries({ queryKey: keys.playgroundConversations })
    qc.invalidateQueries({ queryKey: keys.playgroundConversation(id) })
  }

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
        if (d.conversation_id) kept(String(d.conversation_id))
        if (typeof d.message_id === "number") patch(id, (turn) => ({ ...turn, answerId: d.message_id as number }))
      } else if (ev.event === "stream_truncated") chat((c) => ({ ...c, incomplete: true }))
      else if (ev.event === "error") patch(id, (turn) => ({ ...turn, error: String(d.detail ?? d.error) }))
    }
    await api.playground.chat({ question, conversation_id: live.current }, onEvent, signal)
  }

  const runSql = async (id: number, question: string, signal: AbortSignal) => {
    // the state is kept here too: what is recorded at the end must not wait for a render
    let state: SqlState = EMPTY_SQL
    const sql = (change: (s: SqlState) => SqlState) => {
      state = change(state)
      const next = state
      patch(id, (turn) => ({ ...turn, sql: next }))
    }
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
    return state
  }

  const canCheck = useCan("playground.manage")
  const [keeping, setKeeping] = useState<number | null>(null)
  /** Keep a stored answer as a check question of the project. */
  const keepCheck = async (turn: Turn) => {
    if (turn.answerId == null || !live.current) return
    setKeeping(turn.id)
    try {
      await api.playground.addCheck({ conversation_id: live.current, message_id: turn.answerId })
      qc.invalidateQueries({ queryKey: keys.playgroundChecks })
      toast.success(t("playground.check.kept"))
    } catch (err) {
      toast.error(t("playground.check.keepFailed"), { description: errorMessage(err) })
    } finally {
      setKeeping(null)
    }
  }

  /** Keep a finished data question or query in the conversation (never fails the turn). */
  const record = async (id: number, body: Parameters<typeof api.playground.recordTurn>[0]) => {
    try {
      const saved = await api.playground.recordTurn({ ...body, conversation_id: live.current })
      kept(saved.conversation_id)
      patch(id, (turn) => ({ ...turn, answerId: saved.message_id }))
    } catch { /* the answer is on screen; only its copy in the history is missing */ }
  }

  /** Ask *text*; *forced*: the way to ask it (else the composer's mode, and the router in
      the automatic one). */
  const ask = async (text: string, forced?: PlaygroundMode) => {
    const question = text.trim()
    if (!question || busy || readOnly) return
    const id = nextId.current--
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
        await record(id, { mode: "sparql", question, payload: sparqlPayload(result) })
      } else if (how === "sql") {
        const state = await runSql(id, question, ctrl.signal)
        if (state.answer) {
          await record(id, { mode: "sql", question, answer: state.answer.response_ko || state.answer.response || "",
                         payload: sqlPayload(state) })
        }
      } else await runChat(id, question, ctrl.signal)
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

  const idx = index.data?.index
  const sparqlExamples: SparqlExample[] = tips.data?.sparql.examples ?? []
  const placeholder = mode === "sparql" ? SPARQL_HINT
    : mode === "sql" ? (tips.data?.sql.placeholder || t("playground.composer.sql"))
    : (tips.data?.chat.placeholder || t("playground.composer.ask"))
  const multiline = mode === "sparql"
  const last = turns[turns.length - 1]

  const scopeLine = (
    <>
      {t("playground.chat.scope", { scope: index.data
        ? t("playground.chat.scopeRevision", { n: index.data.revision, scope: index.data.scope.join(" + ") })
        : t("playground.chat.scopeLatest") })}
      {" · "}{idx ? t("playground.chat.indexInfo", { n: fmtNumber(idx.elements), model: idx.model })
        : t("playground.chat.indexLater")}
      {index.data?.stale && idx && ` · ${t("playground.chat.stale")}`}
    </>
  )
  const role = "w-10 shrink-0 pt-1 text-[11px] font-medium tracking-wide text-muted-foreground uppercase"

  return (
    <div className="flex min-h-0 flex-1 flex-col" id="playground-thread">
      {/* the thread scrolls; the input box below it stays at the foot of the page */}
      <div className="min-h-0 flex-1 overflow-y-auto" id="playground-scroll">
        <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col gap-6 px-4 py-5" aria-live="polite" id="chat-messages">
          {index.data?.warnings.map((w) => <p key={w} className="text-xs text-amber-900">{w}</p>)}
          {!turns.length && !conversationId && (
            <div className="m-auto grid w-full gap-6 py-4" id="playground-start">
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
            return (
              <article key={turn.id} className="grid gap-3 border-b pb-6 last:border-b-0" data-turn={turn.mode ?? "routing"}>
                {/* the question: one quiet line above its answer */}
                <div className="flex gap-3" data-role="user">
                  <span className={role}>{t("playground.role.user")}</span>
                  <p className={cn("min-w-0 flex-1 text-sm text-muted-foreground break-words whitespace-pre-wrap",
                                   turn.mode === "sparql" && "font-mono text-xs")}>
                    {turn.question}
                  </p>
                </div>
                {/* the answer: the content first, how it was asked and its sources after */}
                <div className="flex gap-3" data-role="assistant">
                  <span className={role}>{t("playground.role.assistant")}</span>
                  <div className="grid min-w-0 flex-1 gap-2">
                    {!turn.mode && (
                      <span className="inline-flex items-center gap-2 text-sm text-muted-foreground">
                        <Wand2 className="size-4" aria-hidden /> {t("playground.routing")}
                      </span>
                    )}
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
                    {turn.mode && !turn.pending && (
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground" data-route={turn.mode}>
                        <span className="inline-flex items-center gap-1">
                          <Icon className="size-3" aria-hidden /> {t(MODE_LABEL[turn.mode])}
                        </span>
                        {turn.reason && Object.hasOwn(REASON, turn.reason) && <span>· {t(REASON[turn.reason])}</span>}
                        {!readOnly && turn.mode === "chat" && sqlAvailable && (
                          <button type="button" className="inline-flex items-center gap-1 underline-offset-2 hover:text-foreground hover:underline"
                                  onClick={() => ask(turn.question, "sql")} disabled={busy}>
                            <RotateCcw className="size-3" aria-hidden /> {t("playground.retry.sql")}
                          </button>
                        )}
                        {canCheck && checkable(turn) && conversationId && (
                          <button type="button" data-action="keep-check" disabled={keeping === turn.id}
                                  className="inline-flex items-center gap-1 underline-offset-2 hover:text-foreground hover:underline"
                                  onClick={() => keepCheck(turn)}>
                            <ListChecks className="size-3" aria-hidden /> {t("playground.check.keep")}
                          </button>
                        )}
                        {!readOnly && turn.mode === "sql" && (
                          <button type="button" className="inline-flex items-center gap-1 underline-offset-2 hover:text-foreground hover:underline"
                                  onClick={() => ask(turn.question, "chat")} disabled={busy}>
                            <RotateCcw className="size-3" aria-hidden /> {t("playground.retry.chat")}
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              </article>
            )
          })}
          <div ref={bottom} />
        </div>
      </div>

      <div className="shrink-0 border-t bg-background px-4 pt-3 pb-3" id="playground-composer">
        <div className="mx-auto w-full max-w-3xl">
          {readOnly ? (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border bg-muted/40 px-4 py-3 text-sm" id="playground-readonly">
              <span className="inline-flex items-center gap-2 text-muted-foreground">
                <Eye className="size-4" aria-hidden /> {t("playground.readOnly", { owner })}
              </span>
              <Button type="button" size="sm" variant="outline" onClick={() => onConversation(null)}>
                {t("playground.readOnly.start")}
              </Button>
            </div>
          ) : (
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
          )}
          <p className="mt-1.5 truncate text-center text-[11px] text-muted-foreground" id="playground-scope">{scopeLine}</p>
        </div>
      </div>
    </div>
  )
}
