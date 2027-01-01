/* The playground as one conversation: every question goes through one box at the foot of the
   thread and is answered by the grounded chat, with its sources. The whole conversation is kept
   on the service (`POST /chat`); opening a stored conversation rebuilds the turns from its
   messages, and one shared by somebody else is read-only. */

import { useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowUp, Eye, Square } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { useSearchParams } from "react-router"

import { ChatAnswer, type ChatState } from "@/components/playground/answers"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { keys } from "@/hooks/queries"
import { useLang, useT } from "@/i18n"
import { api, errorMessage, streamErrorMessage, type ElementChip, type RetrievedElement, type SseEvent } from "@/lib/api"
import { turnsOf, type Turn } from "@/lib/playground-turns"
import { cn } from "@/lib/utils"

/** The suggestion chips while they load: the same section (title line, chip rows) so the start
    card keeps its height when the examples arrive. At most four examples exist (the service
    caps them); on a phone each wraps to about two lines. */
function SuggestionSkeleton() {
  return (
    <section className="grid gap-2" aria-hidden data-suggest-loading>
      <Skeleton className="h-4 w-32" />
      <div className="flex flex-wrap gap-2">
        {[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-10 w-full rounded-md sm:h-[34px] sm:w-[calc(50%-4px)]" />)}
      </div>
    </section>
  )
}

function Suggestion({ children, onClick }: { children: string; onClick: () => void }) {
  return (
    <Button type="button" size="sm" variant="outline" onClick={onClick} data-suggestion
            className="h-auto max-w-full justify-start py-1.5 text-left whitespace-normal">
      {children}
    </Button>
  )
}

interface ThreadProps {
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

function ThreadBody({ conversationId, onConversation, openedId, initial, readOnly, owner }:
  ThreadProps & { openedId: string | null; initial: Turn[]; readOnly: boolean; owner: string }) {
  const t = useT()
  const [lang] = useLang()
  const qc = useQueryClient()
  const [turns, setTurns] = useState<Turn[]>(initial)
  // `?q=` prefills a new conversation's question (the sample onboarding links to it)
  const [params] = useSearchParams()
  const [input, setInput] = useState(() => (openedId ? "" : params.get("q")?.slice(0, 500) ?? ""))
  const [busy, setBusy] = useState(false)
  /** the conversation the turns on screen belong to (set before the URL follows) */
  const live = useRef<string | null>(openedId)
  const nextId = useRef(-1)  // local turns count down, stored ones keep their message id
  const abort = useRef<AbortController | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLTextAreaElement>(null)
  const tips = useQuery({
    queryKey: keys.playgroundSuggestions(lang), queryFn: () => api.playground.suggestions(lang),
    staleTime: 5 * 60_000,
  })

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
        chat((c) => ({ ...c, citations: d.citations as Record<string, ElementChip>, unknown: d.unknown as string[], noBasis: d.no_basis === true, partialBasis: d.partial_basis === true }))
      } else if (ev.event === "done") {
        if (d.conversation_id) kept(String(d.conversation_id))
        if (typeof d.message_id === "number") patch(id, (turn) => ({ ...turn, answerId: d.message_id as number }))
      } else if (ev.event === "stream_truncated") chat((c) => ({ ...c, incomplete: true }))
      else if (ev.event === "error") patch(id, (turn) => ({ ...turn, error: streamErrorMessage(d) }))
    }
    await api.playground.chat({ question, conversation_id: live.current }, onEvent, signal)
  }

  const ask = async (text: string) => {
    const question = text.trim()
    if (!question || busy || readOnly) return
    const id = nextId.current--
    setInput("")
    setBusy(true)
    setTurns((prev) => [...prev, { id, question, pending: true }])
    const ctrl = new AbortController()
    abort.current = ctrl
    try {
      await runChat(id, question, ctrl.signal)
    } catch (err) {
      if ((err as Error).name !== "AbortError") patch(id, (turn) => ({ ...turn, error: errorMessage(err) }))
    } finally {
      patch(id, (turn) => ({ ...turn, pending: false }))
      setBusy(false)
      abort.current = null
      box.current?.focus()
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col" id="playground-thread">
      {/* the thread scrolls; the input box below it stays at the foot of the page */}
      <div className="min-h-0 flex-1 overflow-y-auto" id="playground-scroll">
        <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col gap-6 px-4 py-5" aria-live="polite" id="chat-messages">
          {!turns.length && !conversationId && (
            <div className="m-auto grid w-full gap-6 py-4" id="playground-start">
              <div className="grid gap-1 text-center">
                <h2 className="text-lg font-semibold">{t("playground.start.title")}</h2>
                <p className="text-sm text-muted-foreground">{t("playground.start.hint")}</p>
              </div>
              {tips.isPending && <SuggestionSkeleton />}
              {!!tips.data?.chat.examples.length && (
                <section className="grid gap-2" aria-labelledby="suggest-chat" data-suggest="chat">
                  <h3 className="text-xs font-medium text-muted-foreground" id="suggest-chat">{t("playground.suggest.chat")}</h3>
                  <div className="flex flex-wrap gap-2">
                    {tips.data.chat.examples.map((e) => <Suggestion key={e} onClick={() => ask(e)}>{e}</Suggestion>)}
                  </div>
                </section>
              )}
            </div>
          )}
          {turns.map((turn) => (
            <article key={turn.id} className="grid gap-4" data-turn="chat">
              {/* the question: a tinted block on the right; the answer is the page itself.
                  The shapes tell them apart, the names are for screen readers only */}
              <div className="flex justify-end" data-role="user">
                <span className="sr-only">{t("playground.role.user")}</span>
                <p className="max-w-[85%] min-w-0 rounded-2xl rounded-tr-sm bg-muted px-4 py-2.5 text-sm break-words whitespace-pre-wrap">
                  {turn.question}
                </p>
              </div>
              <div data-role="assistant">
                <span className="sr-only">{t("playground.role.assistant")}</span>
                <div className="grid min-w-0 gap-2">
                  {turn.chat && (
                    <ChatAnswer state={turn.chat} pending={turn.pending} question={turn.question}
                                conversationId={conversationId ?? openedId} answerId={turn.answerId} feedback={!readOnly} />
                  )}
                  {turn.error && (
                    <p role="alert" className="rounded-md border border-red-400 bg-red-100 px-3 py-2 text-sm text-destructive break-words">
                      {turn.error}
                    </p>
                  )}
                </div>
              </div>
            </article>
          ))}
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
                        rows={1} maxLength={2000} placeholder={tips.data?.chat.placeholder || t("playground.composer.ask")}
                        aria-label={t("playground.composer.label")}
                        className={cn("field-sizing-content max-h-64 min-h-11 w-full resize-none rounded-2xl bg-transparent px-4 pt-3 pb-1 text-base outline-none placeholder:text-muted-foreground md:text-copy-14",
                                      // field-sizing sizes an empty box to its placeholder, and the service's
                                      // placeholder (longer than the default) wraps to a second line on a phone:
                                      // an empty box is one fixed line instead (the placeholder ends in an
                                      // ellipsis, never a clipped second line), typing grows it as before
                                      !input && "h-11 overflow-hidden placeholder:overflow-hidden placeholder:text-ellipsis placeholder:whitespace-nowrap")}
                        onKeyDown={(e) => {
                          if (e.key !== "Enter" || e.nativeEvent.isComposing) return
                          if (!e.shiftKey) {
                            e.preventDefault()
                            ask(input)
                          }
                        }} />
              <div className="flex flex-wrap items-center gap-2 px-2 pb-2">
                <span className="ml-auto hidden text-xs text-muted-foreground sm:inline">{t("playground.composer.keys")}</span>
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
        </div>
      </div>
    </div>
  )
}
