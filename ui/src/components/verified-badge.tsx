import { useId, type ReactNode } from "react"

import { ContributorCard } from "@/components/contributor-card"
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip"
import { fmtDate, useT } from "@/i18n"
import type { HumanVerified } from "@/lib/api"
import { cn } from "@/lib/utils"
import { SEAL_PATH as SEAL, shortDay, TICK_PATH as TICK, verifiedWho } from "@/lib/verified-seal"

/** The seal alone, as SVG shapes (the graph draws it inside its own SVG too). Blue and
    filled while the confirmation holds; a dashed gray outline when it needs another look. */
export function SealShape({ stale }: { stale?: boolean }) {
  return stale ? (
    <>
      <path d={SEAL} className="fill-background stroke-gray-700" strokeWidth={1.6} strokeDasharray="2.5 2" />
      <path d={TICK} className="fill-none stroke-gray-700" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" />
    </>
  ) : (
    <>
      <path d={SEAL} className="fill-blue-700" />
      <path d={TICK} className="fill-none stroke-background" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" />
    </>
  )
}

/** The blue check next to a name: a person confirmed it. Nothing when nobody did. The
    tooltip (hover or keyboard focus) says who and when. */
export function VerifiedBadge({ mark, size = "md", className }: {
  mark: HumanVerified | null | undefined
  size?: "sm" | "md" | "lg"
  className?: string
}) {
  const t = useT()
  if (!mark) return null
  const who = verifiedWho(mark)
  const label = mark.stale ? t("verified.stale") : mark.expert ? t("verified.badge.expert") : t("verified.badge")
  const detail = [who, mark.expert && !mark.stale ? t("verified.expert") : null, fmtDate(mark.at)].filter(Boolean).join(" · ")
  return (
    <TooltipProvider delayDuration={200}>
      <Tooltip>
        <TooltipTrigger asChild>
          <span tabIndex={0} role="img" aria-label={`${label}${who ? `: ${who}` : ""}`}
                data-verified={mark.stale ? "stale" : mark.expert ? "expert" : "yes"}
                className={cn("inline-flex shrink-0 rounded-full align-middle focus-visible:focus-ring", className)}>
            <svg viewBox="0 0 24 24" aria-hidden
                 className={size === "lg" ? "size-5" : size === "sm" ? "size-3.5" : "size-4"}>
              <SealShape stale={mark.stale} />
            </svg>
          </span>
        </TooltipTrigger>
        <TooltipContent className="max-w-64 text-wrap">
          <span className="block font-medium">{label}</span>
          <span className="block">{mark.stale ? t("verified.stale.tip") : detail}</span>
          {mark.stale && who && <span className="block">{t("verified.previous", { who })}</span>}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  )
}

/** The blue word next to an expert's name (no second colour). */
export function ExpertWord({ className }: { className?: string }) {
  const t = useT()
  return <span data-expert className={cn("font-medium text-blue-900", className)}>{t("verified.expert")}</span>
}

/** The second line: "Confirmed: <name> · Expert · 12/31". The name opens the contributor
    card. With accounts off nobody is named: "Confirmed by a person · 12/31". */
export function VerifiedLine({ mark, className, extra, plain }: {
  mark: HumanVerified | null | undefined
  className?: string
  /** the name as text, not a button (inside another button, e.g. a list row) */
  plain?: boolean
  /** appended after the date (e.g. the revision it is applied in) */
  extra?: ReactNode
}) {
  const t = useT()
  const id = useId()
  if (!mark) return null
  const who = verifiedWho(mark)
  const name = who && mark.by && plain ? <span className="text-foreground">{who}</span> : who && mark.by ? (
    <ContributorCard actor={mark.by}>
      <button type="button" className="rounded-sm underline underline-offset-2 hover:text-foreground focus-visible:focus-ring">
        {who}
      </button>
    </ContributorCard>
  ) : null
  const day = <span title={fmtDate(mark.at)} className="tabular-nums">{shortDay(mark.at)}</span>
  return (
    <span id={id} data-verified-line={mark.stale ? "stale" : "yes"}
          className={cn("inline-flex flex-wrap items-center gap-x-1 text-xs text-muted-foreground", className)}>
      {mark.stale ? (
        <>
          <span>{t("verified.stale")}</span>
          {name && <><span aria-hidden>·</span><span>{t("verified.previousLabel")}</span>{name}</>}
          <span aria-hidden>·</span>{day}
        </>
      ) : (
        <>
          {name ? <><span>{t("verified.byLabel")}</span>{name}</> : <span>{t("verified.badge")}</span>}
          {mark.expert && <><span aria-hidden>·</span><ExpertWord /></>}
          <span aria-hidden>·</span>{day}
          {mark.agent_assisted && <><span aria-hidden>·</span><span>{t("verified.agentAssisted")}</span></>}
        </>
      )}
      {extra}
    </span>
  )
}
