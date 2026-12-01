/* A query result shown in the form its shape calls for: one value as a figure, a short
   label/number list as bars (with the table one click away), anything else as the table. */

import { BarChart3, Table2 } from "lucide-react"
import { useState } from "react"

import { ResultTable } from "@/components/playground/shared"
import { Button } from "@/components/ui/button"
import { fmtNumber, useT } from "@/i18n"
import { cell, numberOf as num, shapeOf } from "@/lib/playground"

const show = (v: unknown) => { const n = num(v); return n === null ? cell(v) : fmtNumber(n) }

export function AdaptiveResult({ columns, rows, max = 200, csvName, id }: {
  columns: string[]; rows: unknown[][]; max?: number; csvName?: string; id?: string
}) {
  const t = useT()
  const shape = shapeOf(columns, rows)
  const [asTable, setAsTable] = useState(false)
  if (shape === "figure") {
    return (
      <div className="grid w-fit gap-1 rounded-lg border bg-card px-4 py-3" id={id} data-shape="figure">
        <span className="text-xs text-muted-foreground">{columns[0]}</span>
        <span className="text-3xl font-semibold tabular-nums break-all">{show(rows[0][0])}</span>
      </div>
    )
  }
  if (shape === "bars" && !asTable) {
    const top = Math.max(...rows.map((r) => num(r[1]) ?? 0), 0) || 1
    return (
      <div className="grid gap-2" id={id} data-shape="bars">
        <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>{columns[0]} · {columns[1]}</span>
          <Button type="button" size="sm" variant="ghost" onClick={() => setAsTable(true)}>
            <Table2 aria-hidden /> {t("playground.result.asTable")}
          </Button>
        </div>
        <ul className="grid gap-1.5 text-sm">
          {rows.map((r, i) => (
            <li key={i} className="grid grid-cols-[minmax(6rem,14rem)_minmax(0,1fr)_auto] items-center gap-2">
              <span className="truncate" title={cell(r[0])}>{cell(r[0])}</span>
              <span className="h-2.5 rounded-full bg-muted" aria-hidden>
                <span className="block h-full rounded-full bg-primary/70"
                      style={{ width: `${Math.max(2, ((num(r[1]) ?? 0) / top) * 100)}%` }} />
              </span>
              <span className="tabular-nums text-muted-foreground">{show(r[1])}</span>
            </li>
          ))}
        </ul>
      </div>
    )
  }
  return (
    <div className="grid gap-1" data-shape="table">
      {shape === "bars" && (
        <div className="flex justify-end">
          <Button type="button" size="sm" variant="ghost" onClick={() => setAsTable(false)}>
            <BarChart3 aria-hidden /> {t("playground.result.asBars")}
          </Button>
        </div>
      )}
      <ResultTable columns={columns} rows={rows} max={max} csvName={csvName} id={id} />
    </div>
  )
}
