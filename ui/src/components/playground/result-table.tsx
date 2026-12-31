/* A hairline result table for the Workbench's SQL and SPARQL modes. */

import { fmtNumber, useT } from "@/i18n"
import type { Cell, Tabular } from "@/lib/tabulate"

const show = (v: Cell | object) =>
  v == null ? "" : typeof v === "object" ? JSON.stringify(v) : typeof v === "number" ? fmtNumber(v) : String(v)

export function ResultTable({ columns, rows, id, caption }: Tabular & { id?: string; caption?: string }) {
  const t = useT()
  if (!rows.length) return <p className="text-copy-13 text-gray-900" id={id} data-rows={0}>{t("workbench.rows.none")}</p>
  return (
    <div className="max-h-[28rem] overflow-auto rounded-md bg-background-100 shadow-border" id={id} data-rows={rows.length}>
      <table className="w-full border-collapse text-left text-label-13">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead className="sticky top-0 bg-background-100">
          <tr>
            {columns.map((c, j) => (
              // by position: a query may name two columns alike
              <th key={j} scope="col" className="border-b border-gray-400 px-3 py-2 font-mono text-label-12 font-medium whitespace-nowrap text-gray-900">{c}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-gray-400">
          {rows.map((row, i) => (
            <tr key={i}>
              {columns.map((_, j) => (
                <td key={j} className="max-w-[28rem] px-3 py-2 align-top break-words text-gray-1000 tabular-nums">{show(row[j])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
