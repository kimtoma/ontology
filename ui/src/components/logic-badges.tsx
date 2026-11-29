import { Bot, CalendarClock, Terminal, User } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { useT, type MessageKey } from "@/i18n"
import { cn } from "@/lib/utils"

const TONE: Record<string, string> = {
  active: "border-green-400 bg-green-100 text-green-900",
  applied: "border-green-400 bg-green-100 text-green-900",
  succeeded: "border-green-400 bg-green-100 text-green-900",
  approved: "border-green-400 bg-green-100 text-green-900",
  draft: "border-border bg-muted text-muted-foreground",
  proposed: "border-blue-400 bg-blue-100 text-blue-900",
  running: "border-blue-400 bg-blue-100 text-blue-900",
  pending_approval: "border-amber-400 bg-amber-100 text-amber-900",
  paused: "border-amber-400 bg-amber-100 text-amber-900",
  retired: "border-border bg-muted text-muted-foreground",
  reverted: "border-border bg-muted text-muted-foreground",
  cancelled: "border-border bg-muted text-muted-foreground",
  previewed: "border-border bg-muted text-muted-foreground",
  broken: "border-red-400 bg-red-100 text-destructive",
  failed: "border-red-400 bg-red-100 text-destructive",
  rejected: "border-red-400 bg-red-100 text-destructive",
}

/** The status of a definition, an object type, an action run or a workflow run. */
export function StateBadge({ status, title, className }: { status: string; title?: string; className?: string }) {
  const t = useT()
  const key = `logic.state.${status}` as MessageKey
  const label = t(key)
  return (
    <Badge variant="outline" data-state={status} title={title}
           className={cn("font-normal", TONE[status] ?? TONE.draft, className)}>
      {label === key ? status : label}
    </Badge>
  )
}

/** Who asked for an action run: a person (UI / CLI), an agent token or a workflow. */
export function ViaBadge({ via, who }: { via: string; who?: string | null }) {
  const t = useT()
  const Icon = via === "agent" ? Bot : via === "workflow" ? CalendarClock : via === "cli" ? Terminal : User
  const key = `logic.via.${via}` as MessageKey
  const label = t(key)
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 text-xs" data-via={via}>
      <Badge variant="secondary" className="gap-1 font-normal"><Icon aria-hidden />{label === key ? via : label}</Badge>
      {who && <span className="truncate text-muted-foreground">{who}</span>}
    </span>
  )
}

/** function / action / workflow */
export function KindBadge({ kind }: { kind: string }) {
  const t = useT()
  const key = `logic.kind.${kind}` as MessageKey
  const label = t(key)
  return <Badge variant="outline" className="font-normal" data-kind={kind}>{label === key ? kind : label}</Badge>
}
