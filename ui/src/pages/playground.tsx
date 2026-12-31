/* Workbench (Playground): one bar of modes over the unified ontology, synced with `?mode=`
   and `?q=`: Ask (grounded chat), SQL (a question becomes a query on a structured source),
   SPARQL (a read-only query on the graph) and Verify (one claim against the evidence).
   Ask is laid out like a developer console. Three panes
   under one bar: the conversations on the left (the caller's own and the ones shared with
   the project), the thread with its input box in the middle, and a side panel on the right
   that shows the concept an answer points at beside the answer instead of over it. Answers are
   grounded chat answers on the latest snapshot. Lazy-loaded from App. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  Bot, Check, FlaskConical, Hammer, Link2, History, Lock, PanelRight, Pencil, Share2, Users,
} from "lucide-react"
import { useCallback, useState, type CSSProperties, type FormEvent } from "react"
import { useSearchParams } from "react-router"
import { toast } from "sonner"

import { EmptyState, ErrorState } from "@/components/empty-state"
import { ConceptOpener } from "@/components/playground/concept-opener"
import { HistoryList, HistorySkeleton } from "@/components/playground/history"
import { Inspector } from "@/components/playground/inspector"
import { ResizeHandle } from "@/components/playground/resize-handle"
import { SparqlWorkbench } from "@/components/playground/sparql-workbench"
import { SqlWorkbench } from "@/components/playground/sql-workbench"
import { PlaygroundThread } from "@/components/playground/thread"
import { ProjectLink as Link } from "@/components/project-link"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuRadioGroup, DropdownMenuRadioItem,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Skeleton } from "@/components/ui/skeleton"
import { VerifyCard } from "@/components/verify-card"
import { keys, useOntology, useStatus } from "@/hooks/queries"
import { t, useT } from "@/i18n"
import { api, errorMessage, isNoSnapshot } from "@/lib/api"
import { useAccounts } from "@/lib/auth"
import { usePaneWidth } from "@/lib/pane-width"
import { cn } from "@/lib/utils"
import { toastError } from "@/lib/toast-error"

function ProviderBadge() {
  const { data } = useStatus()
  const p = data?.providers
  if (!p) return null
  return (
    <div title={t("playground.providerTitle")} id="playground-provider" className="hidden min-w-0 md:block">
      <Badge variant="outline" className="max-w-full gap-1.5 font-normal">
        <Bot aria-hidden /> <span className="truncate">{p.chat_provider} · {p.chat_model}</span>
        <span className="hidden text-muted-foreground xl:inline">{t("playground.embeddings", { model: p.embed_model })}</span>
      </Badge>
    </div>
  )
}

const WORKBENCH_MODES = ["ask", "sql", "sparql", "verify"] as const
type WorkbenchMode = typeof WORKBENCH_MODES[number]
const modeOf = (raw: string | null): WorkbenchMode =>
  (WORKBENCH_MODES as readonly string[]).includes(raw ?? "") ? raw as WorkbenchMode : "ask"

const wide = (px: number) => typeof window === "undefined" || window.innerWidth >= px

/** The conversation's name (click to rename, the owner only) and who may read it. */
function TitleBar({ conversationId }: { conversationId: string | null }) {
  const t = useT()
  const qc = useQueryClient()
  const accounts = useAccounts()
  const conv = useQuery({
    queryKey: keys.playgroundConversation(conversationId ?? ""), enabled: !!conversationId,
    queryFn: () => api.playground.conversation(conversationId!), retry: false,
  })
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState("")
  const change = useMutation({
    mutationFn: (body: { title?: string; visibility?: "private" | "project" }) =>
      api.playground.updateConversation(conversationId!, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.playgroundConversation(conversationId ?? "") })
      qc.invalidateQueries({ queryKey: keys.playgroundConversations })
    },
    onError: (err) => toastError(err, errorMessage(err)),
  })
  const c = conv.data
  const mine = !!c?.can_write
  const rename = (e: FormEvent) => {
    e.preventDefault()
    const title = draft.trim()
    if (title && title !== c?.title) change.mutate({ title })
    setEditing(false)
  }
  const copyLink = () => {
    navigator.clipboard?.writeText(window.location.href)
      .then(() => toast.success(t("playground.share.copied"))).catch(() => {})
  }
  return (
    <>
      {/* h-7 = the rename button's height: the line box is the same before and after the title
          answers and the pencil appears (it was 20 px, then 28 px) */}
      <div className="flex h-7 min-w-0 flex-1 items-center gap-2">
        {editing ? (
          <form onSubmit={rename} className="flex min-w-0 flex-1 items-center gap-1">
            <input value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus maxLength={200}
                   aria-label={t("playground.title.rename")} onBlur={rename} id="conversation-title-input"
                   onKeyDown={(e) => { if (e.key === "Escape") setEditing(false) }}
                   className="h-7 min-w-0 flex-1 rounded-md border border-gray-400 bg-background-100 px-2 text-sm outline-none focus-visible:focus-ring" />
            <Button type="submit" size="icon" variant="ghost" className="size-7" aria-label={t("playground.title.rename")}><Check aria-hidden /></Button>
          </form>
        ) : (
          <>
            <h1 className="truncate text-sm font-medium" id="conversation-title">
              {c?.title || t("playground.title.new")}
            </h1>
            {mine && conversationId && (
              <Button type="button" size="icon" variant="ghost" className="size-7 shrink-0 text-muted-foreground"
                      aria-label={t("playground.title.rename")} onClick={() => { setDraft(c?.title ?? ""); setEditing(true) }}>
                <Pencil aria-hidden />
              </Button>
            )}
            {c && !mine && <Badge variant="outline" className="shrink-0 font-normal" id="conversation-owner">{t("playground.share.by", { owner: c.owner })}</Badge>}
          </>
        )}
      </div>
      {accounts && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button type="button" size="sm" variant="outline" className="h-7 shrink-0" id="conversation-share"
                    data-visibility={c?.visibility ?? "private"}>
              {c?.visibility === "project" ? <Users aria-hidden /> : <Share2 aria-hidden />}
              <span className="hidden sm:inline">{c?.visibility === "project" ? t("playground.share.shared") : t("playground.share.button")}</span>
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-72" id="conversation-share-menu">
            {!conversationId || !c ? (
              <p className="px-2 py-1.5 text-xs leading-relaxed text-muted-foreground">{t("playground.share.first")}</p>
            ) : (
              <>
                <DropdownMenuRadioGroup value={c.visibility}
                                        onValueChange={(v) => { if (mine && v !== c.visibility) change.mutate({ visibility: v as "private" | "project" }) }}>
                  {([["private", Lock], ["project", Users]] as const).map(([key, Icon]) => (
                    <DropdownMenuRadioItem key={key} value={key} disabled={!mine} data-visibility-option={key} className="items-start">
                      <span className="grid gap-0.5">
                        <span className="flex items-center gap-1.5"><Icon className="size-3.5" aria-hidden /> {t(`playground.share.${key}`)}</span>
                        <span className="text-xs text-muted-foreground">{t(`playground.share.${key}Hint`)}</span>
                      </span>
                    </DropdownMenuRadioItem>
                  ))}
                </DropdownMenuRadioGroup>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={copyLink} id="conversation-copy-link">
                  <Link2 aria-hidden /> {t("playground.share.copy")}
                </DropdownMenuItem>
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </>
  )
}

export default function PlaygroundPage() {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const ontology = useOntology()
  const conversationId = params.get("c")
  const conceptId = params.get("concept")
  const mode = modeOf(params.get("mode"))
  // the `?q=` a link arrived with: the mode's input starts with it (Verify checks it at once)
  const [arrived] = useState(() => ({ mode, q: params.get("q") ?? "" }))
  const initialQ = arrived.mode === mode ? arrived.q : ""
  const historyWidth = usePaneWidth("ontology.playground.history", 256, 200, 420)
  const panelWidth = usePaneWidth("ontology.playground.panel", 448, 320, 760)
  // below xl the conversation list gives its room to the open side panel
  const [history, setHistory] = useState(() => wide(1280) || (wide(1024) && !params.get("concept")))
  const [panel, setPanel] = useState(() => wide(1280) || !!params.get("concept"))
  const set = useCallback((patch: Record<string, string | null>) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      for (const [k, v] of Object.entries(patch)) {
        if (v) next.set(k, v)
        else next.delete(k)
      }
      return next
    }, { replace: true })
  }, [setParams])
  // a source of an answer opens beside the answer
  const openConcept = (id: string) => {
    set({ concept: id })
    showPanel(true)
  }
  const showPanel = (open: boolean) => {
    setPanel(open)
    if (open && !wide(1280)) setHistory(false)
  }
  const pickMode = (m: WorkbenchMode) => { if (m !== mode) set({ mode: m === "ask" ? null : m, q: null }) }
  const keepQ = useCallback((q: string) => set({ q }), [set])
  // the thread is one conversation: picking another one (the list, "new") mounts a new
  // thread; the id a thread gets for its own first turn does not
  const [session, setSession] = useState({ key: 0, own: new Set<string>() })
  const threadKey = conversationId && !session.own.has(conversationId) ? `c:${conversationId}` : `s:${session.key}`
  const pickConversation = (id: string | null) => {
    setSession((s) => ({ key: s.key + 1, own: new Set() }))
    set({ c: id, concept: null })
    if (!wide(1024)) setHistory(false)
  }
  const keptConversation = (id: string | null) => {
    if (id === null) { pickConversation(null); return }
    setSession((s) => ({ key: s.key, own: new Set([...s.own, id]) }))
    set({ c: id })
  }

  const ready = !!ontology.data && !ontology.error
  const pane = "absolute inset-y-0 z-20 w-[min(20rem,85vw)] bg-background shadow-lg lg:relative lg:z-auto lg:shadow-none"
  return (
    <ConceptOpener.Provider value={openConcept}>
      <div className="flex h-[calc(100svh-3.5rem)] min-h-0 flex-col" id="playground" data-mode={mode}>
        <div className="flex h-11 shrink-0 items-center gap-2 border-b border-gray-400 bg-background-100 px-4 sm:px-6" id="playground-bar">
          <div role="tablist" aria-label={t("workbench.modes")} className="flex h-full shrink-0 items-center gap-4" id="workbench-modes">
            {WORKBENCH_MODES.map((m) => (
              <button key={m} type="button" role="tab" aria-selected={mode === m} data-mode-tab={m} onClick={() => pickMode(m)}
                      className={cn("relative inline-flex h-full items-center text-label-14 whitespace-nowrap transition-colors outline-none focus-visible:focus-ring",
                                    mode === m ? "font-medium text-gray-1000" : "text-gray-900 hover:text-gray-1000")}>
                {t(`workbench.mode.${m}`)}
                {mode === m && <span aria-hidden className="absolute right-0 bottom-0 left-0 h-0.5 bg-gray-1000" />}
              </button>
            ))}
          </div>
          {mode === "ask" ? (
            <>
              <span aria-hidden className="mx-1 h-4 w-px shrink-0 bg-gray-400" />
              <Button type="button" size="icon" variant="ghost" className="size-7 shrink-0" onClick={() => setHistory(!history)}
                      aria-pressed={history} aria-label={history ? t("playground.history.hide") : t("playground.history.show")}
                      id="history-toggle">
                <History aria-hidden />
              </Button>
              {ready ? <TitleBar key={conversationId ?? "new"} conversationId={conversationId} /> : <span className="flex-1" />}
              <ProviderBadge />
              <Button type="button" size="icon" variant="ghost" className="size-7 shrink-0" onClick={() => showPanel(!panel)}
                      aria-pressed={panel} aria-label={panel ? t("playground.panel.close") : t("playground.panel.show")}
                      id="panel-toggle">
                <PanelRight aria-hidden />
              </Button>
            </>
          ) : (
            <>
              <span className="flex-1" />
              <ProviderBadge />
            </>
          )}
        </div>
        {isNoSnapshot(ontology.error) ? (
          <div className="p-6">
            <EmptyState icon={FlaskConical} title={t("ontology.empty.title")}
                        hint={t("playground.empty.hint")}
                        action={<Button asChild><Link to="/sources"><Hammer aria-hidden /> {t("ontology.goBuild")}</Link></Button>} />
          </div>
        ) : ontology.error ? <div className="p-6"><ErrorState error={ontology.error} onRetry={() => ontology.refetch()} /></div>
          : mode !== "ask" ? (
            <div className="min-h-0 flex-1 overflow-y-auto bg-background-200" id="workbench-pane">
              <div className="mx-auto grid w-full max-w-[960px] gap-6 p-6" role="tabpanel" aria-label={t(`workbench.mode.${mode}`)}>
                <p className="text-copy-14 text-gray-900">{t(`workbench.mode.${mode}.hint`)}</p>
                {mode === "sql" ? <SqlWorkbench initialQuestion={initialQ} onQuestion={keepQ} />
                  : mode === "sparql" ? <SparqlWorkbench initialQuery={initialQ} onQuery={keepQ} />
                  : <VerifyCard initialStatement={initialQ} autoRun={!!initialQ} onStatementChange={keepQ} />}
              </div>
            </div>
          ) : (
            // The three panes are laid out from the first paint; while the snapshot answers
            // their contents are placeholders of the same boxes, so no pane resizes or appears.
            <div className="relative flex min-h-0 flex-1" data-loading={!ontology.data || undefined}>
              {history && (
                <aside className={cn(pane, "left-0 border-r lg:w-(--pane) lg:max-w-[28%] lg:min-w-44 lg:shrink")} id="history-pane"
                       style={{ "--pane": `${historyWidth.width}px` } as CSSProperties}>
                  {ontology.data
                    ? <HistoryList activeId={conversationId} onSelect={pickConversation} onNew={() => pickConversation(null)} />
                    : <div className="h-full p-1.5"><HistorySkeleton /></div>}
                  <ResizeHandle pane={historyWidth} edge="right" id="history-resize" label={t("playground.history.resize")} />
                </aside>
              )}
              <section className="flex min-w-0 flex-1 flex-col lg:min-w-[22rem] lg:shrink-0" id="thread-pane">
                {ontology.data
                  ? <PlaygroundThread key={threadKey} conversationId={conversationId} onConversation={keptConversation} />
                  : (
                    <div className="flex min-h-0 flex-1 flex-col" aria-hidden>
                      <div className="min-h-0 flex-1" />
                      <div className="h-[118px] shrink-0 border-t px-4 pt-3 pb-3">
                        <Skeleton className="mx-auto h-[82px] w-full max-w-3xl rounded-2xl" />
                      </div>
                    </div>
                  )}
              </section>
              {panel && (
                <aside className={cn(pane, "right-0 w-[min(26rem,92vw)] border-l lg:w-(--pane) lg:max-w-[42%] lg:min-w-64 lg:shrink")} id="panel-pane"
                       style={{ "--pane": `${panelWidth.width}px` } as CSSProperties}>
                  <ResizeHandle pane={panelWidth} edge="left" id="panel-resize" label={t("playground.panel.resize")} />
                  {ontology.data ? <Inspector conceptId={conceptId} onOpen={openConcept} /> : null}
                </aside>
              )}
            </div>
          )}
      </div>
    </ConceptOpener.Provider>
  )
}
