import type { ReactNode } from "react"

import { ProjectLink as Link } from "@/components/project-link"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { Skeleton } from "@/components/ui/skeleton"
import { useContributors } from "@/hooks/queries"
import { useT } from "@/i18n"
import type { Contributors } from "@/lib/api"
import { findContributor, initialOf } from "@/lib/verified-seal"
import { ago } from "@/lib/ops"
import { cn } from "@/lib/utils"

export function Avatar({ name, expert, className }: { name: string; expert?: boolean; className?: string }) {
  return (
    <span aria-hidden
          className={cn("inline-flex size-5 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold",
                        expert ? "bg-blue-700 text-background" : "bg-gray-200 text-foreground", className)}>
      {initialOf(name)}
    </span>
  )
}

/** A thin bar: how far a count is toward the expert threshold (full and blue once an
    expert). */
export function ProgressBar({ value, max, blue, className }: { value: number; max: number; blue?: boolean; className?: string }) {
  const pct = max > 0 ? Math.max(0, Math.min(100, Math.round((value / max) * 100))) : 0
  return (
    <span className={cn("block h-1.5 min-w-16 flex-1 overflow-hidden rounded-full bg-gray-200", className)} aria-hidden>
      <span className={cn("block h-full rounded-full", blue ? "bg-blue-700" : "bg-gray-700")} style={{ width: `${pct}%` }} />
    </span>
  )
}

/** What the card shows about one person: counts for every member, the overturned figure
    only when the service sent it (owners). */
export function ContributorBody({ actor, data }: { actor: string; data: Contributors }) {
  const t = useT()
  const person = findContributor(data, actor)
  const name = person?.name || t("contrib.someone")
  const expertAreas = person?.areas.filter((a) => a.expert).map((a) => a.area) ?? []
  return (
    <div className="grid gap-3 text-sm" data-contributor={actor}>
      <div className="flex items-center gap-2.5">
        <Avatar name={name} expert={person?.expert} className="size-8 text-sm" />
        <div className="min-w-0">
          <div className="truncate font-medium">{name}</div>
          <div className="truncate text-xs text-muted-foreground">
            {person?.email ?? null}
            {expertAreas.length > 0 && (
              <span>
                {person?.email ? " · " : ""}
                {t("contrib.expertOf", { area: expertAreas.join(", ") })}
              </span>
            )}
          </div>
        </div>
      </div>
      {!person ? (
        <p className="text-xs text-muted-foreground">{t("contrib.none")}</p>
      ) : (
        <>
          <dl className="grid grid-cols-3 gap-2 tabular-nums">
            <div>
              <dd className="text-heading-16">{person.total}</dd>
              <dt className="text-xs text-muted-foreground">{t("contrib.standing")}</dt>
            </div>
            {person.overturned !== undefined && (
              <div data-owner-only>
                <dd className="text-heading-16">{person.overturned}</dd>
                <dt className="text-xs text-muted-foreground">{t("contrib.overturned")}</dt>
                <dd className="text-[11px] text-muted-foreground">{t("contrib.ownerOnly")}</dd>
              </div>
            )}
            <div>
              <dd className="text-heading-16">{person.last_at ? ago(person.last_at) : "-"}</dd>
              <dt className="text-xs text-muted-foreground">{t("contrib.lastActive")}</dt>
            </div>
          </dl>
          <ul className="grid gap-1.5">
            {person.areas.map((a) => (
              <li key={a.area} className="flex items-center gap-2 text-xs">
                <span className="w-24 shrink-0 truncate" title={a.area}>{a.area || t("contrib.noArea")}</span>
                <ProgressBar value={a.expert ? 1 : a.count} max={a.expert ? 1 : data.threshold} blue={a.expert} />
                <span className="shrink-0 whitespace-nowrap text-muted-foreground tabular-nums">
                  {a.expert ? <>{a.count} · <span className="font-medium text-blue-900">{t("verified.expert")}</span></>
                    : `${a.count} / ${data.threshold}`}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {data.can_manage && (
        <Link to="/governance?tab=members" className="text-xs underline underline-offset-2 hover:text-foreground">
          {t("contrib.viewMembers")}
        </Link>
      )}
    </div>
  )
}

/** Wraps a "Confirmed: <name>" trigger: clicking it opens the person's card. The figures
    are read only once the card opens. */
export function ContributorCard({ actor, children }: { actor: string; children: ReactNode }) {
  return (
    <Popover>
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent align="start" className="w-80" data-contributor-card>
        <CardContent actor={actor} />
      </PopoverContent>
    </Popover>
  )
}

function CardContent({ actor }: { actor: string }) {
  const t = useT()
  const { data, isError } = useContributors()
  if (isError) return <p className="text-xs text-muted-foreground">{t("common.couldNotLoad")}</p>
  if (!data) return <Skeleton className="h-24 w-full" />
  return <ContributorBody actor={actor} data={data} />
}
