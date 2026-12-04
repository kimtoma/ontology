import { Badge } from "@/components/ui/badge"
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip"
import { useT, type MessageKey } from "@/i18n"
import type { GradeCode, SourceGrade } from "@/lib/api"
import { GRADE_TONE } from "@/lib/grade-tone"
import { fmtTime } from "@/lib/labels"
import { cn } from "@/lib/utils"

const isCode = (c: unknown): c is GradeCode => typeof c === "string" && Object.hasOwn(GRADE_TONE, c)

/** A plain tone chip with the grade name (no tooltip), for tables inside the side panel. */
export function GradeLabel({ code, className }: { code: GradeCode | string; className?: string }) {
  const t = useT()
  if (!isCode(code)) return <span>{code}</span>
  const tone = GRADE_TONE[code]
  return (
    <Badge variant="outline" data-grade={code}
           className={cn("max-w-full gap-1.5 font-normal", tone.chip, className)}>
      <span className={cn("size-1.5 shrink-0 rounded-full", tone.dot)} aria-hidden />
      <span className="truncate">{t(`grade.${code}` as MessageKey)}</span>
    </Badge>
  )
}

/** The grade of a source: the confirmed grade, or "Restricted · unconfirmed" (dashed border)
    until an owner confirms. A tooltip says which; keyboard focus opens it too. */
export function GradeChip({ grade, className }: { grade: SourceGrade; className?: string }) {
  const t = useT()
  const confirmed = grade.confirmed != null
  const code: GradeCode = grade.effective
  const tone = GRADE_TONE[isCode(code) ? code : "R"]
  const label = confirmed ? t(`grade.${code}` as MessageKey) : t("grade.unconfirmed")
  const tip = confirmed
    ? t("grade.tip.confirmed", { by: grade.confirmed_by ?? "", date: fmtTime(grade.confirmed_at) })
    : t("grade.tip.unconfirmed")
  return (
    <TooltipProvider delayDuration={200}>
      <Tooltip>
        <TooltipTrigger asChild>
          <Badge variant="outline" data-grade={code} data-confirmed={confirmed ? "true" : "false"} tabIndex={0}
                 className={cn("max-w-full gap-1.5 font-normal focus-visible:focus-ring", tone.chip,
                               !confirmed && "border-dashed", className)}>
            <span className={cn("size-1.5 shrink-0 rounded-full", tone.dot)} aria-hidden />
            <span className="truncate">{label}</span>
          </Badge>
        </TooltipTrigger>
        <TooltipContent className="max-w-64 text-wrap">{tip}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  )
}
