/* Playground: question the unified ontology, laid out like a developer console. Three panes
   under one bar: the conversations on the left (the caller's own and the ones shared with
   the project), the thread with its input box in the middle, and a side panel on the right
   that shows what an answer points at (a concept's details, or its neighbourhood in the
   graph) beside the answer instead of over it. A grounded chat answer and SPARQL run on the
   latest snapshot; data questions go through the upstream NL->SQL agent of one structured
   source. Lazy-loaded from App. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  Bot, Check, FlaskConical, Hammer, Link2, History, Lock, PanelRight, Pencil, Share2, Users,
} from "lucide-react"
import { useCallback, useState, type CSSProperties, type FormEvent } from "react"
import { useSearchParams } from "react-router"
import { toast } from "sonner"

import { EmptyState, ErrorState } from "@/components/empty-state"
import { ConceptOpener } from "@/components/playground/concept-opener"
import { HistoryList } from "@/components/playground/history"
import { Inspector, type InspectorTab } from "@/components/playground/inspector"
import { ResizeHandle } from "@/components/playground/resize-handle"
import { PlaygroundThread } from "@/components/playground/thread"
import { ProjectLink as Link } from "@/components/project-link"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuRadioGroup, DropdownMenuRadioItem,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Skeleton } from "@/components/ui/skeleton"
import { keys, useOntology, useSources, useStatus } from "@/hooks/queries"
import { t, useLang, useT } from "@/i18n"
import { api, errorMessage, isNoSnapshot } from "@/lib/api"
import { useAccounts } from "@/lib/auth"
import { usePaneWidth } from "@/lib/pane-width"
import { COMPOSER_MODES, type ComposerMode } from "@/lib/playground"
import { cn } from "@/lib/utils"

function ProviderBadge() {
  const { data } = useStatus()
  const p = data?.providers
  if (!p) return null
  return (
    <Link to="/status" title={t("playground.providerTitle")} id="playground-provider" className="hidden min-w-0 md:block">
      <Badge variant="outline" className="max-w-full gap-1.5 font-normal">
        <Bot aria-hidden /> <span className="truncate">{p.chat_provider} · {p.chat_model}</span>
        <span className="hidden text-muted-foreground xl:inline">{t("playground.embeddings", { model: p.embed_model })}</span>
      </Badge>
    </Link>
  )
}

/** `?mode=`; the earlier `?tab=chat|sql|sparql` links still pick their mode. */
function modeOf(params: URLSearchParams): ComposerMode {
  const raw = params.get("mode") ?? params.get("tab")
  return COMPOSER_MODES.includes(raw as ComposerMode) ? (raw as ComposerMode) : "auto"
}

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
    onError: (err) => toast.error(errorMessage(err)),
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
      <div className="flex min-w-0 flex-1 items-center gap-2">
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
  const sources = useSources()
  const structured = (sources.data ?? []).filter((s) => s.kind !== "documents" && s.built).map((s) => s.name)
  const sqlSource = structured.find((name) => name === params.get("source")) ?? null
  const conversationId = params.get("c")
  const conceptId = params.get("concept")
  const node = params.get("node")
  const shown = params.get("panel")
  const tab: InspectorTab = shown === "graph" || shown === "checks" ? shown : "details"
  const [lang] = useLang()
  const tips = useQuery({
    queryKey: keys.playgroundSuggestions(lang), queryFn: () => api.playground.suggestions(lang),
    staleTime: 5 * 60_000, enabled: !!ontology.data,
  })
  const historyWidth = usePaneWidth("ontology.playground.history", 256, 200, 420)
  const panelWidth = usePaneWidth("ontology.playground.panel", 448, 320, 760)
  const [history, setHistory] = useState(() => wide(1024))
  const [panel, setPanel] = useState(() => wide(1280) || !!params.get("concept") || !!params.get("panel"))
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
  // a source of an answer opens beside the answer: its details, and the graph around it
  const openConcept = (id: string, at?: string | null) => {
    set({ concept: id, node: at && at !== id ? at : null })
    setPanel(true)
  }
  // the thread is one conversation: picking another one (the list, "new") mounts a new
  // thread; the id a thread gets for its own first turn does not
  const [session, setSession] = useState({ key: 0, own: new Set<string>() })
  const threadKey = conversationId && !session.own.has(conversationId) ? `c:${conversationId}` : `s:${session.key}`
  const pickConversation = (id: string | null) => {
    setSession((s) => ({ key: s.key + 1, own: new Set() }))
    set({ c: id, concept: null, node: null })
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
      <div className="flex h-[calc(100svh-3.5rem)] min-h-0 flex-col" id="playground">
        <div className="flex h-11 shrink-0 items-center gap-2 border-b px-2" id="playground-bar">
          <Button type="button" size="icon" variant="ghost" className="size-7 shrink-0" onClick={() => setHistory(!history)}
                  aria-pressed={history} aria-label={history ? t("playground.history.hide") : t("playground.history.show")}
                  id="history-toggle">
            <History aria-hidden />
          </Button>
          <span className="hidden shrink-0 text-sm text-muted-foreground sm:inline">{t("playground.title")}</span>
          <span className="hidden text-muted-foreground sm:inline" aria-hidden>/</span>
          {ready ? <TitleBar key={conversationId ?? "new"} conversationId={conversationId} /> : <span className="flex-1" />}
          <ProviderBadge />
          <Button type="button" size="icon" variant="ghost" className="size-7 shrink-0" onClick={() => setPanel(!panel)}
                  aria-pressed={panel} aria-label={panel ? t("playground.panel.close") : t("playground.panel.show")}
                  id="panel-toggle">
            <PanelRight aria-hidden />
          </Button>
        </div>
        {isNoSnapshot(ontology.error) ? (
          <div className="p-6">
            <EmptyState icon={FlaskConical} title={t("ontology.empty.title")}
                        hint={t("playground.empty.hint")}
                        action={<Button asChild><Link to="/build"><Hammer aria-hidden /> {t("ontology.goBuild")}</Link></Button>} />
          </div>
        ) : ontology.error ? <div className="p-6"><ErrorState error={ontology.error} onRetry={() => ontology.refetch()} /></div>
          : !ontology.data ? <div className="p-6"><Skeleton className="h-64" /></div>
          : (
            <div className="relative flex min-h-0 flex-1">
              {history && (
                <aside className={cn(pane, "left-0 border-r lg:w-(--pane) lg:max-w-[28%] lg:min-w-44 lg:shrink")} id="history-pane"
                       style={{ "--pane": `${historyWidth.width}px` } as CSSProperties}>
                  <HistoryList activeId={conversationId} onSelect={pickConversation} onNew={() => pickConversation(null)} />
                  <ResizeHandle pane={historyWidth} edge="right" id="history-resize" label={t("playground.history.resize")} />
                </aside>
              )}
              <section className="flex min-w-0 flex-1 flex-col lg:min-w-[22rem] lg:shrink-0" id="thread-pane">
                <PlaygroundThread key={threadKey} mode={modeOf(params)} source={sqlSource} sources={structured}
                                  conversationId={conversationId} onConversation={keptConversation}
                                  onMode={(m) => set({ mode: m === "auto" ? null : m, tab: null })}
                                  onSource={(s) => set({ source: s })} />
              </section>
              {panel && (
                <aside className={cn(pane, "right-0 w-[min(26rem,92vw)] border-l lg:w-(--pane) lg:max-w-[42%] lg:min-w-64 lg:shrink")} id="panel-pane"
                       style={{ "--pane": `${panelWidth.width}px` } as CSSProperties}>
                  <ResizeHandle pane={panelWidth} edge="left" id="panel-resize" label={t("playground.panel.resize")} />
                  <Inspector conceptId={conceptId} node={node} tab={tab} start={tips.data?.graph?.center ?? null}
                             onTab={(next) => set({ panel: next === "details" ? null : next })}
                             onOpen={openConcept} onNode={(id) => set({ node: id, concept: /^(term|concept)-/.test(id) ? id : conceptId })} />
                </aside>
              )}
            </div>
          )}
      </div>
    </ConceptOpener.Provider>
  )
}
