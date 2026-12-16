import type { ReactNode } from "react"
import { CheckCircle2, CircleDashed, Loader2, MinusCircle, XCircle } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { STATUS_LABEL } from "@/lib/labels"
import { cn } from "@/lib/utils"

const TONE: Record<string, string> = {
  succeeded: "border-green-400 bg-green-100 text-green-900",
  failed: "border-red-400 bg-red-100 text-destructive",
  running: "border-blue-400 bg-blue-100 text-blue-900",
  cancelled: "border-amber-400 bg-amber-100 text-amber-900",
  pending: "border-border bg-muted text-muted-foreground",
  queued: "border-border bg-muted text-muted-foreground",
  skipped: "border-border bg-muted text-muted-foreground",
}

const ICON: Record<string, typeof CheckCircle2> = {
  succeeded: CheckCircle2,
  failed: XCircle,
  running: Loader2,
  cancelled: MinusCircle,
  pending: CircleDashed,
  queued: CircleDashed,
  skipped: MinusCircle,
}

/** Run / step status as a colored chip (label defaults to the status name). */
export function StatusChip({ status, label, className }: {
  status: string | null | undefined
  label?: ReactNode
  className?: string
}) {
  const key = status || "pending"
  const Icon = ICON[key] ?? CircleDashed
  return (
    <Badge variant="outline" data-status={key} className={cn("font-normal", TONE[key], className)}>
      <Icon className={cn(key === "running" && "animate-spin")} aria-hidden />
      {label ?? STATUS_LABEL[key] ?? key}
    </Badge>
  )
}

const CHECK_TONE: Record<string, string> = {
  ok: "succeeded",
  warn: "cancelled",
  error: "failed",
}

/** ok / warn / error (status checks, providers). */
export function CheckChip({ status, label }: { status: string; label: string }) {
  return <StatusChip status={CHECK_TONE[status] ?? "pending"} label={label} />
}
