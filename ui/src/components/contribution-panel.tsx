/* Overview › Knowledge contributions: per area (source), how much a person confirmed and who
   covers it. It reads the same `/contributors` answer as the contributor card and the Members
   table. No leaderboard: the rows are areas, not people. */

import { ChevronDown } from "lucide-react"
import { useState } from "react"

import { Avatar, ContributorCard, ProgressBar } from "@/components/contributor-card"
import { ErrorState } from "@/components/empty-state"
import { ProjectLink as Link } from "@/components/project-link"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { ExpertWord } from "@/components/verified-badge"
import { useContributors } from "@/hooks/queries"
import { fmtNumber, useT } from "@/i18n"
import type { AreaCoverage, Contributors } from "@/lib/api"
import { cn } from "@/lib/utils"

const pct = (a: AreaCoverage) => (a.subjects > 0 ? Math.round((a.verified / a.subjects) * 100) : 0)

/** Who covers an area: its experts, else whoever confirmed the most there. */
function Covering({ area, data }: { area: AreaCoverage; data: Contributors }) {
  const t = useT()
  if (!data.accounts) return <span className="text-muted-foreground">{t("contrib.panel.anonymous")}</span>
  const nameOf = (actor: string) => data.people.find((p) => p.actor === actor)?.name || t("contrib.someone")
  const person = (actor: string, expert: boolean) => (
    <span key={actor} className="inline-flex min-w-0 items-center gap-1.5">
      <Avatar name={nameOf(actor)} expert={expert} />
      <ContributorCard actor={actor}>
        <button type="button" data-contributor-open={actor}
                className="min-w-0 truncate rounded-sm underline underline-offset-2 hover:text-foreground focus-visible:focus-ring">
          {nameOf(actor)}
        </button>
      </ContributorCard>
      {expert && <ExpertWord className="text-xs" />}
    </span>
  )
  if (area.experts.length) return <span className="flex flex-wrap gap-x-3 gap-y-1">{area.experts.map((a) => person(a, true))}</span>
  const top = area.people[0]
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-1" data-no-expert>
      {top && person(top.actor, false)}
      <span className="rounded-full border px-2 py-0.5 text-xs text-muted-foreground">{t("contrib.panel.noExpert")}</span>
      {data.can_manage && (
        <Link to="/governance?tab=members" data-designate
              className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground">
          {t("contrib.panel.designate")}
        </Link>
      )}
    </span>
  )
}

function Rows({ data }: { data: Contributors }) {
  const t = useT()
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm" id="ops-contrib-table">
        <thead>
          <tr className="text-left text-xs text-muted-foreground">
            <th scope="col" className="py-1 pr-3 font-normal">{t("contrib.panel.col.area")}</th>
            <th scope="col" className="py-1 pr-3 font-normal">{t("contrib.panel.col.ratio")}</th>
            <th scope="col" className="py-1 font-normal">{t("contrib.panel.col.owner")}</th>
          </tr>
        </thead>
        <tbody>
          {data.areas.map((a) => (
            <tr key={a.area} data-area={a.area} data-verified={a.verified} data-subjects={a.subjects} className="border-t align-middle">
              <th scope="row" className="max-w-40 truncate py-2 pr-3 text-left font-medium" title={a.area}>{a.area || t("contrib.noArea")}</th>
              <td className="py-2 pr-3">
                <span className="flex min-w-32 items-center gap-2">
                  <ProgressBar value={a.verified} max={a.subjects} blue />
                  <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
                    {pct(a)}% · {fmtNumber(a.verified)}/{fmtNumber(a.subjects)}
                  </span>
                </span>
                {a.stale > 0 && (
                  <Link to="/ontology?verified=stale" className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground">
                    {t("contrib.panel.stale", { n: a.stale })}
                  </Link>
                )}
              </td>
              <td className="py-2"><Covering area={a} data={data} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** The panel. Phones get one summary row that opens the table. Nothing confirmed yet: one
    line and a link to Review, no empty chart. */
export function ContributionPanel({ className }: { className?: string }) {
  const t = useT()
  const q = useContributors()
  const [open, setOpen] = useState(false)
  const data = q.data
  const people = data?.people.filter((p) => p.total > 0).length ?? 0
  const verified = data?.areas.reduce((n, a) => n + a.verified, 0) ?? 0
  const stale = data?.areas.reduce((n, a) => n + a.stale, 0) ?? 0
  const uncovered = data?.accounts ? data.areas.filter((a) => !a.experts.length).length : 0
  const empty = !!data && data.total === 0 && verified === 0 && stale === 0
  const summary = data && (
    <span className="text-xs text-muted-foreground tabular-nums" id="ops-contrib-summary">
      {data.accounts ? t("contrib.panel.summary", { n: fmtNumber(data.week), people: fmtNumber(people) })
        : t("contrib.panel.summaryAnon", { n: fmtNumber(data.week) })}
      {data.accounts && uncovered > 0 ? ` · ${t("contrib.panel.uncovered", { n: uncovered })}` : ""}
    </span>
  )
  return (
    <Card id="ops-contrib" className={cn("min-w-0 gap-4", className)} role="region" aria-labelledby="ops-contrib-title"
          data-empty={empty || undefined}>
      <CardHeader>
        <CardTitle id="ops-contrib-title" className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-base">
          {t("contrib.panel.title")} {!empty && summary}
        </CardTitle>
      </CardHeader>
      <CardContent className="grid min-w-0 gap-3">
        {q.error ? <ErrorState error={q.error} onRetry={() => q.refetch()} />
          : !data ? <Skeleton className="h-16 w-full" />
          : empty ? (
            <p className="text-sm text-muted-foreground" id="ops-contrib-empty">
              {t("contrib.panel.empty")}{" "}
              <Link to="/review" className="underline underline-offset-2 hover:text-foreground">{t("contrib.panel.empty.link")}</Link>
            </p>
          ) : (
            <>
              <p className="text-xs text-muted-foreground">
                {t("contrib.panel.hint", { verified: fmtNumber(verified) })}
                {stale > 0 ? ` ${t("contrib.panel.staleTotal", { n: fmtNumber(stale) })}` : ""}
              </p>
              {/* phones: one summary row that opens the table */}
              <button type="button" id="ops-contrib-compact" aria-expanded={open} aria-controls="ops-contrib-rows"
                      onClick={() => setOpen((v) => !v)}
                      className="flex items-center justify-between gap-2 rounded-md border px-3 py-2 text-sm focus-visible:focus-ring sm:hidden">
                <span>{t("contrib.panel.areas", { n: data.areas.length })}</span>
                <ChevronDown className={cn("size-4 transition-transform", open && "rotate-180")} aria-hidden />
              </button>
              <div id="ops-contrib-rows" className={cn(open ? "block" : "hidden", "sm:block")}><Rows data={data} /></div>
            </>
          )}
      </CardContent>
    </Card>
  )
}
