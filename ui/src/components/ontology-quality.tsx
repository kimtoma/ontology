import { CircleCheck } from "lucide-react"
import { useState } from "react"

import { EmptyState, ErrorState } from "@/components/empty-state"
import { Skeleton } from "@/components/ui/skeleton"
import { useQuality } from "@/hooks/queries"
import { fmtNumber, tn, useT, type MessageKey } from "@/i18n"
import { parseConceptName, type QualityCheck } from "@/lib/api"
import { CKIND_LABEL } from "@/lib/labels"
import { cn } from "@/lib/utils"

const ORDER = ["connected", "defined", "evidenced", "grounded"]

const percent = (c: QualityCheck) => (c.share == null ? "–" : `${Math.round(c.share * 100)}%`)

/** The completeness checks of one revision: four monochrome scorecards (Connected, Defined,
    Evidenced, Grounded); picking one lists the concepts that fail it, each opening its card. */
export function OntologyQuality({ revision, onOpen }: {
  /** null = the revision the page shows by default */
  revision: number | null
  onOpen: (id: string) => void
}) {
  const t = useT()
  const q = useQuality(revision)
  const [picked, setPicked] = useState<string | null>(null)
  if (q.error) return <ErrorState error={q.error} onRetry={() => q.refetch()} />
  if (!q.data) {
    return (
      <div className="space-y-6" id="ontology-quality" data-loading aria-busy aria-hidden>
        <Skeleton className="h-4 w-56" />
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {ORDER.map((id) => <Skeleton key={id} className="h-[132px] rounded-lg" />)}
        </div>
      </div>
    )
  }
  const checks = [...q.data.checks].sort((a, b) => {
    const [x, y] = [ORDER.indexOf(a.id), ORDER.indexOf(b.id)]
    return (x < 0 ? ORDER.length : x) - (y < 0 ? ORDER.length : y)
  })
  const label = (id: string) => {
    const key = `ontology.quality.check.${id}` as MessageKey
    const text = t(key)
    return text === key ? id : text
  }
  const hint = (id: string) => {
    const key = `ontology.quality.check.${id}.desc` as MessageKey
    const text = t(key)
    return text === key ? "" : text
  }
  const failing = checks.filter((c) => c.missing > 0)
  const active = failing.find((c) => c.id === picked) ?? failing[0] ?? null
  return (
    <div className="space-y-6" id="ontology-quality" data-revision={q.data.revision}>
      <p className="text-copy-14 text-gray-900 tabular-nums" id="quality-summary">
        {t("ontology.quality.summary", { n: fmtNumber(q.data.concepts), rev: q.data.revision })}
        <span className="mt-1 block text-label-13" id="quality-summary-note">{t("ontology.quality.summary.note")}</span>
      </p>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {checks.map((c) => {
          const on = active?.id === c.id
          const body = (
            <>
              <span className="text-label-13 text-gray-900">{label(c.id)}</span>
              <span className="text-heading-32 text-gray-1000 tabular-nums">{percent(c)}</span>
              <span aria-hidden className="h-1 w-full overflow-hidden rounded-full bg-gray-alpha-200">
                <span className="block h-full rounded-full bg-gray-1000"
                      style={{ width: `${Math.round((c.share ?? 0) * 100)}%` }} />
              </span>
              <span className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-label-12 text-gray-900 tabular-nums">
                <span>{t("ontology.quality.passed", { passed: fmtNumber(c.passed), total: fmtNumber(c.total) })}</span>
                {c.missing > 0 && (
                  <span className="inline-flex items-center gap-1.5 text-gray-1000">
                    <span aria-hidden className="size-1.5 rounded-full bg-amber-700" />
                    {tn("ontology.quality.missing", c.missing)}
                  </span>
                )}
              </span>
            </>
          )
          const cls = "grid gap-3 rounded-lg bg-background-100 p-6 text-left shadow-border"
          return c.missing > 0 ? (
            <button key={c.id} type="button" data-check={c.id} aria-pressed={on} title={hint(c.id) || undefined}
                    onClick={() => setPicked(c.id)}
                    className={cn(cls, "transition-shadow outline-none hover:shadow-border-small focus-visible:focus-ring",
                                  on && "ring-1 ring-gray-1000")}>
              {body}
            </button>
          ) : (
            <div key={c.id} data-check={c.id} title={hint(c.id) || undefined} className={cls}>{body}</div>
          )
        })}
      </div>
      {!active ? (
        <EmptyState icon={CircleCheck} title={t("ontology.quality.allPassed")} hint={t("ontology.quality.allPassed.hint")} />
      ) : (
        <section className="space-y-3" id="quality-failing" data-check={active.id}>
          <div className="space-y-1">
            <h2 className="text-heading-16 text-gray-1000">{t("ontology.quality.failingTitle", { check: label(active.id) })}</h2>
            {hint(active.id) && <p className="text-copy-13 text-gray-900">{hint(active.id)}</p>}
          </div>
          <ul className="divide-y divide-gray-400 overflow-hidden rounded-lg bg-background-100 shadow-border">
            {active.items.map((c) => {
              const name = parseConceptName(c.label || c.id)
              return (
                <li key={c.id} className="min-w-0">
                  <button type="button" data-concept={c.id} onClick={() => onOpen(c.id)}
                          className="flex w-full min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5 px-4 py-2.5 text-left
                                     transition-colors outline-none hover:bg-gray-alpha-100 focus-visible:focus-ring">
                    <span className="min-w-0 text-label-14 font-medium text-gray-1000 [overflow-wrap:anywhere]">{name.title}</span>
                    {name.tableTag && <span className="text-label-12-mono text-gray-900">{name.tableTag}</span>}
                    <span className="ml-auto text-label-12 text-gray-900">
                      {[CKIND_LABEL[c.kind] ?? c.kind, c.source].filter(Boolean).join(" · ")}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
          {active.items.length < active.missing && (
            <p className="text-label-12 text-gray-900 tabular-nums">
              {t("ontology.quality.showingFirst", { shown: active.items.length, total: fmtNumber(active.missing) })}
            </p>
          )}
        </section>
      )}
    </div>
  )
}
