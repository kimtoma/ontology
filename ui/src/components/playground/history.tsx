/* The conversation list of the playground: the caller's own conversations and the ones other
   members shared with the project. Like the history rail of a developer console: dense,
   one line per conversation, the current one marked. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Database, MessagesSquare, Plus, Sparkles, Trash2, Users, type LucideIcon } from "lucide-react"
import { toast } from "sonner"

import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog"

import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { keys } from "@/hooks/queries"
import { fmtDate, useT } from "@/i18n"
import { api, errorMessage, type PlaygroundConversation, type PlaygroundMode } from "@/lib/api"
import { cn } from "@/lib/utils"

const MODE_ICON: Record<PlaygroundMode, LucideIcon> = { chat: MessagesSquare, sql: Database, sparql: Sparkles }

function Row({ c, active, onSelect, onDeleted }: {
  c: PlaygroundConversation; active: boolean; onSelect: (id: string) => void; onDeleted: (id: string) => void
}) {
  const t = useT()
  const qc = useQueryClient()
  const remove = useMutation({
    mutationFn: () => api.playground.deleteConversation(c.id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.playgroundConversations })
      onDeleted(c.id)
      toast.success(t("playground.history.deleted"))
    },
    onError: (err) => toast.error(errorMessage(err)),
  })
  return (
    <li className="group relative" data-conversation={c.id} data-active={active || undefined}>
      <button type="button" onClick={() => onSelect(c.id)} aria-current={active ? "true" : undefined}
              className={cn("grid w-full gap-0.5 rounded-md px-2 py-1.5 pr-8 text-left outline-none hover:bg-accent focus-visible:focus-ring",
                            active && "bg-accent")}>
        <span className="truncate text-sm">{c.title || t("playground.history.untitled")}</span>
        <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
          {(c.modes ?? []).map((m) => { const Icon = MODE_ICON[m]; return Icon ? <Icon key={m} className="size-3" aria-hidden /> : null })}
          <span className="truncate">{c.mine ? fmtDate(c.updated_at) : `${c.owner} · ${fmtDate(c.updated_at)}`}</span>
          {c.mine && c.visibility === "project" && !!c.owner && (
            <Users className="size-3 shrink-0" aria-label={t("playground.share.shared")} />
          )}
        </span>
      </button>
      {c.mine && (
        // deleting cannot be undone: it asks first
        <AlertDialog>
          <AlertDialogTrigger asChild>
            <button type="button" disabled={remove.isPending}
                    aria-label={t("playground.history.delete", { title: c.title })}
                    className="absolute top-1.5 right-1 rounded p-1 text-muted-foreground opacity-0 outline-none group-hover:opacity-100 hover:text-destructive focus-visible:opacity-100 focus-visible:focus-ring data-[state=open]:opacity-100">
              <Trash2 className="size-3.5" aria-hidden />
            </button>
          </AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>{t("playground.history.confirm.title")}</AlertDialogTitle>
              <AlertDialogDescription>
                {t(c.visibility === "project" && !!c.owner ? "playground.history.confirm.shared" : "playground.history.confirm.body",
                   { title: c.title || t("playground.history.untitled") })}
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
      )}
    </li>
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
        {list.isLoading ? <div className="grid gap-2 p-2"><Skeleton className="h-8" /><Skeleton className="h-8" /></div>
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
