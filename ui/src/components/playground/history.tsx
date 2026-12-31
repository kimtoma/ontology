/* The conversation list of the playground: the caller's own conversations and the ones other
   members shared with the project. Like the history rail of a developer console: dense,
   one line per conversation, the current one marked. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  Link2, Lock, MoreHorizontal, Pencil, Plus, Trash2, Users,
} from "lucide-react"
import { useState, type FormEvent } from "react"
import { toast } from "sonner"

import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"

import { Button } from "@/components/ui/button"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Skeleton } from "@/components/ui/skeleton"
import { keys } from "@/hooks/queries"
import { fmtDate, useT } from "@/i18n"
import { api, errorMessage, type PlaygroundConversation } from "@/lib/api"
import { useAccounts } from "@/lib/auth"
import { cn } from "@/lib/utils"
import { toastError } from "@/lib/toast-error"

function Row({ c, active, onSelect, onDeleted }: {
  c: PlaygroundConversation; active: boolean; onSelect: (id: string) => void; onDeleted: (id: string) => void
}) {
  const t = useT()
  const qc = useQueryClient()
  const accounts = useAccounts()
  const [confirming, setConfirming] = useState(false)
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState("")
  const refresh = () => {
    qc.invalidateQueries({ queryKey: keys.playgroundConversations })
    qc.invalidateQueries({ queryKey: keys.playgroundConversation(c.id) })
  }
  const remove = useMutation({
    mutationFn: () => api.playground.deleteConversation(c.id),
    onSuccess: () => {
      refresh()
      onDeleted(c.id)
      toast.success(t("playground.history.deleted"))
    },
    onError: (err) => toastError(err, errorMessage(err)),
  })
  const change = useMutation({
    mutationFn: (body: { title?: string; visibility?: "private" | "project" }) => api.playground.updateConversation(c.id, body),
    onSuccess: refresh,
    onError: (err) => toastError(err, errorMessage(err)),
  })
  const title = c.title || t("playground.history.untitled")
  const shared = c.visibility === "project" && !!c.owner
  const rename = (e: FormEvent) => {
    e.preventDefault()
    const next = draft.trim()
    if (next && next !== c.title) change.mutate({ title: next })
    setEditing(false)
  }
  const copyLink = () => {
    const url = new URL(window.location.href)
    url.search = `?c=${c.id}`
    navigator.clipboard?.writeText(url.toString()).then(() => toast.success(t("playground.share.copied"))).catch(() => {})
  }
  return (
    <li className="group relative" data-conversation={c.id} data-active={active || undefined}>
      {editing ? (
        <form onSubmit={rename} className="px-1 py-1">
          <input value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus maxLength={200} onBlur={rename}
                 aria-label={t("playground.title.rename")}
                 onKeyDown={(e) => { if (e.key === "Escape") setEditing(false) }}
                 className="h-8 w-full rounded-md border border-gray-400 bg-background-100 px-2 text-sm outline-none focus-visible:focus-ring" />
        </form>
      ) : (
        <button type="button" onClick={() => onSelect(c.id)} aria-current={active ? "true" : undefined}
                className={cn("grid w-full gap-0.5 rounded-md px-2 py-1.5 pr-8 text-left outline-none hover:bg-accent focus-visible:focus-ring",
                              active && "bg-accent")}>
          <span className="truncate text-sm">{title}</span>
          <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <span className="truncate">{c.mine ? fmtDate(c.updated_at) : `${c.owner} · ${fmtDate(c.updated_at)}`}</span>
            {c.mine && shared && <Users className="size-3 shrink-0" aria-label={t("playground.share.shared")} />}
          </span>
        </button>
      )}
      {!editing && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type="button" aria-label={t("playground.history.options", { title })} data-action="conversation-options"
                    className="absolute top-1.5 right-1 rounded p-1 text-muted-foreground opacity-0 outline-none group-hover:opacity-100 hover:bg-background hover:text-foreground focus-visible:opacity-100 focus-visible:focus-ring data-[state=open]:opacity-100">
              <MoreHorizontal className="size-3.5" aria-hidden />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-52">
            {c.mine && (
              <DropdownMenuItem onSelect={() => { setDraft(c.title); setEditing(true) }}>
                <Pencil aria-hidden /> {t("playground.history.rename")}
              </DropdownMenuItem>
            )}
            {c.mine && accounts && (
              <DropdownMenuItem onSelect={() => change.mutate({ visibility: shared ? "private" : "project" })}>
                {shared ? <Lock aria-hidden /> : <Users aria-hidden />}
                {shared ? t("playground.history.unshare") : t("playground.history.share")}
              </DropdownMenuItem>
            )}
            <DropdownMenuItem onSelect={copyLink}>
              <Link2 aria-hidden /> {t("playground.share.copy")}
            </DropdownMenuItem>
            {c.mine && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuItem variant="destructive" onSelect={() => setConfirming(true)}>
                  <Trash2 aria-hidden /> {t("playground.history.confirm.action")}
                </DropdownMenuItem>
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      {/* deleting cannot be undone: it asks first */}
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("playground.history.confirm.title")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t(shared ? "playground.history.confirm.shared" : "playground.history.confirm.body", { title })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <AlertDialogAction variant="destructive" data-action="confirm-delete" onClick={() => remove.mutate()}>
              {t("playground.history.confirm.action")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </li>
  )
}

/** A section title (px-2 pt-3 pb-1 + a text-xs line) and two rows (py-1.5 + a text-sm and a
    text-xs line = 52 px each), like the loaded list. */
export function HistorySkeleton() {
  return (
    <div aria-hidden data-history-loading>
      <Skeleton className="mx-2 mt-3 mb-1 h-4 w-20" />
      <div className="grid gap-0.5"><Skeleton className="h-[52px]" /><Skeleton className="h-[52px]" /></div>
    </div>
  )
}

export function HistoryList({ activeId, onSelect, onNew }: {
  activeId: string | null
  onSelect: (id: string) => void
  onNew: () => void
}) {
  const t = useT()
  const list = useQuery({ queryKey: keys.playgroundConversations, queryFn: api.playground.conversations })
  const mine = (list.data ?? []).filter((c) => c.mine)
  const shared = (list.data ?? []).filter((c) => !c.mine)
  const section = (title: string, rows: PlaygroundConversation[], id: string) => !!rows.length && (
    <section aria-labelledby={id}>
      <h3 id={id} className="px-2 pt-3 pb-1 text-xs font-medium text-muted-foreground">{title}</h3>
      <ul className="grid gap-0.5">
        {rows.map((c) => (
          <Row key={c.id} c={c} active={c.id === activeId} onSelect={onSelect}
               onDeleted={(id) => { if (id === activeId) onNew() }} />
        ))}
      </ul>
    </section>
  )
  return (
    <nav className="flex h-full min-h-0 flex-col" aria-label={t("playground.history.title")} id="playground-history">
      <div className="flex items-center justify-between gap-2 border-b px-3 py-2">
        <h2 className="text-sm font-medium">{t("playground.history.title")}</h2>
        <Button type="button" size="sm" variant="outline" onClick={onNew} id="playground-new" className="h-7">
          <Plus aria-hidden /> {t("playground.chat.newChat")}
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-1.5">
        {list.isLoading ? <HistorySkeleton />
          : !list.data?.length ? <p className="p-3 text-xs leading-relaxed text-muted-foreground">{t("playground.history.empty")}</p>
          : (
            <>
              {section(t("playground.history.mine"), mine, "history-mine")}
              {section(t("playground.history.shared"), shared, "history-shared")}
            </>
          )}
      </div>
    </nav>
  )
}
