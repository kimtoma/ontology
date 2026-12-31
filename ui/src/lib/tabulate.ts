/* Turns the engine's executed-SQL payload into columns and rows (Workbench · SQL). */

export type Cell = string | number | boolean | null | undefined
export interface Tabular { columns: string[]; rows: Cell[][] }

const parse = (text: string): [boolean, unknown] => {
  try { return [true, JSON.parse(text)] } catch { return [false, null] }
}

/** The engine's `sql_response_from_db` as columns and rows, or null when it is not tabular.
    It stores a list of JSON-records strings (`['[{"n": 40}]']`); the value may also be one JSON
    string, records or positional rows. Mirrors `_sql_rows` in `ontology/cli_ops.py`. */
export function tabulate(value: unknown, columns: string[] = []): Tabular | null {
  let v = value
  if (typeof v === "string") {
    const [ok, parsed] = parse(v)
    if (!ok) return null
    v = parsed
  }
  if (Array.isArray(v) && v.length && v.every((x) => typeof x === "string")) {
    const parts = (v as string[]).map(parse)
    if (parts.every(([ok, p]) => ok && Array.isArray(p))) v = parts.flatMap(([, p]) => p as unknown[])
  }
  if (!Array.isArray(v)) return null
  if (!v.length) return { columns, rows: [] }
  if (v.every((r) => Array.isArray(r))) {
    const rows = v as Cell[][]
    // a loop, not a spread: a large result must not overflow the call stack
    let width = 0
    for (const r of rows) if (r.length > width) width = r.length
    return { columns: columns.length === width ? columns : Array.from({ length: width }, (_, i) => `col${i + 1}`), rows }
  }
  if (v.every((r) => r !== null && typeof r === "object" && !Array.isArray(r))) {
    const records = v as Record<string, Cell>[]
    const cols: string[] = []
    for (const r of records) for (const k of Object.keys(r)) if (!cols.includes(k)) cols.push(k)
    return { columns: cols, rows: records.map((r) => cols.map((c) => r[c])) }
  }
  return { columns: columns.length === 1 ? columns : ["value"], rows: (v as Cell[]).map((x) => [x]) }
}
