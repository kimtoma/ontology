import { Badge } from "@/components/ui/badge"
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip"
import { useT, type MessageKey } from "@/i18n"
import type { HumanVerified, TrustStatus } from "@/lib/api"
import { cn } from "@/lib/utils"
import { TRUST_TONE, trustShown } from "@/lib/trust-tone"

const isStatus = (s: unknown): s is TrustStatus => typeof s === "string" && s in TRUST_TONE

/** The trust status of a concept: a chip (default) or a compact dot with a quiet label. A
    tooltip says what the status means; keyboard focus opens it too. An unknown status (an
    older service) renders nothing, and so does a level a person's confirmation replaces
    (`trustShown`). */
export function TrustBadge({ status, variant = "chip", className, mark }: {
  status: TrustStatus | string | null | undefined
  variant?: "chip" | "dot"
  className?: string
  /** the concept's confirmation, where the badge sits next to one */
  mark?: HumanVerified | null
}) {
  const t = useT()
  if (!isStatus(status) || !trustShown(status, mark)) return null
  const tone = TRUST_TONE[status]
  const label = t(`trust.${status}` as MessageKey)
  const tip = t(`trust.${status}.tip` as MessageKey)
  const body = variant === "dot" ? (
    <span data-trust={status} data-variant="dot" tabIndex={0}
          className={cn("inline-flex max-w-full items-center gap-1.5 rounded-sm text-label-12 text-gray-900 focus-visible:focus-ring", className)}>
      <span className={cn("size-2 shrink-0 rounded-full", tone.dot)} aria-hidden />
      <span className="truncate">{label}</span>
    </span>
  ) : (
    <Badge variant="outline" data-trust={status} data-variant="chip" tabIndex={0}
           className={cn("max-w-full gap-1.5 font-normal focus-visible:focus-ring", tone.chip, className)}>
      <span className={cn("size-1.5 shrink-0 rounded-full", tone.dot)} aria-hidden />
      <span className="truncate">{label}</span>
    </Badge>
  )
  return (
    <TooltipProvider delayDuration={200}>
      <Tooltip>
        <TooltipTrigger asChild>{body}</TooltipTrigger>
        <TooltipContent className="max-w-64 text-wrap">{tip}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  )
}
