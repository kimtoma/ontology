/* Pure helpers of the Evaluation page: reading an import file, verdict tones and deltas. */

import type { EvalExpected, EvalItemIn, EvalMetrics, EvalVerdict } from "@/lib/api"

export const MAX_CLAIM_CHARS = 500
/** The service takes at most this many items per import call. */
export const IMPORT_BATCH = 500

/** Why a file could not be read as an evaluation set (the page names it in the UI language). */
export type ImportErrorCode = "empty" | "bad_json" | "bad_shape" | "bad_header"

export class ImportError extends Error {
  code: ImportErrorCode
  constructor(code: ImportErrorCode) {
    super(code)
    this.name = "ImportError"
    this.code = code
  }
}

/** Rows of a CSV text (RFC 4180 quoting: `"a, b"`, `""` for a quote, newlines inside quotes). */
export function parseCsv(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let field = ""
  let quoted = false
  const src = text.replace(/^﻿/, "")
  for (let i = 0; i < src.length; i++) {
    const c = src[i]
    if (quoted) {
      if (c === '"' && src[i + 1] === '"') { field += '"'; i++ }
      else if (c === '"') quoted = false
      else field += c
    } else if (c === '"') quoted = true
    else if (c === ",") { row.push(field); field = "" }
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && src[i + 1] === "\n") i++
      row.push(field); field = ""
      rows.push(row); row = []
    } else field += c
  }
  if (field !== "" || row.length) { row.push(field); rows.push(row) }
  return rows.filter((r) => r.some((f) => f.trim() !== ""))
}

const asItem = (v: unknown): EvalItemIn => {
  const o = (v && typeof v === "object" ? v : {}) as Record<string, unknown>
  return { claim: String(o.claim ?? ""), expected: String(o.expected ?? "") as EvalExpected,
           note: o.note == null ? "" : String(o.note) }
}

/** The items of a JSON file (a list, or `{items: [...]}` of `{claim, expected, note}`) or of a
    CSV file (header `claim,expected,note`; the note column is optional). The service judges
    each entry (an unknown `expected` comes back in `invalid`); only the file's shape is
    checked here. Throws ImportError. */
export function parseImportFile(text: string, filename: string): EvalItemIn[] {
  if (!text.trim()) throw new ImportError("empty")
  if (filename.toLowerCase().endsWith(".csv")) {
    const [header, ...rows] = parseCsv(text)
    const cols = (header ?? []).map((h) => h.trim().toLowerCase())
    const at = (name: string) => cols.indexOf(name)
    if (at("claim") < 0 || at("expected") < 0) throw new ImportError("bad_header")
    if (!rows.length) throw new ImportError("empty")
    return rows.map((r) => ({
      claim: (r[at("claim")] ?? "").trim(),
      expected: (r[at("expected")] ?? "").trim().toLowerCase() as EvalExpected,
      note: at("note") >= 0 ? (r[at("note")] ?? "").trim() : "",
    }))
  }
  let data: unknown
  try { data = JSON.parse(text) } catch { throw new ImportError("bad_json") }
  if (data && typeof data === "object" && !Array.isArray(data)) data = (data as { items?: unknown }).items
  if (!Array.isArray(data)) throw new ImportError("bad_shape")
  if (!data.length) throw new ImportError("empty")
  return data.map(asItem)
}

/** The verdict colours: the same hues as the trust badges (green = backed, red = contradicted). */
export const VERDICT_TONE: Record<string, string> = {
  supported: "border-green-400 bg-green-100 text-green-900",
  contradicted: "border-red-400 bg-red-100 text-red-900",
  not_found: "border-gray-400 bg-gray-100 text-gray-900",
  stale: "border-amber-400 bg-amber-100 text-amber-900",
  error: "border-red-400 bg-red-100 text-destructive",
}

export const isVerdict = (v: string): v is EvalVerdict => v in VERDICT_TONE

/** Change of a 0..1 ratio in percentage points, rounded to one decimal; null when either side
    is unknown or nothing changed visibly. */
export function pointDelta(now: number | undefined, before: number | undefined): number | null {
  if (now == null || before == null) return null
  const d = Math.round((now - before) * 1000) / 10
  return d === 0 ? null : d
}

/** Change of a count (fabricated citations, model calls); null when unchanged or unknown. */
export function countDelta(now: number | undefined, before: number | undefined): number | null {
  if (now == null || before == null || now === before) return null
  return now - before
}

export const pct = (v: number | undefined | null, digits = 0) =>
  v == null ? "-" : `${(v * 100).toFixed(digits).replace(/\.0+$/, "")}%`

/** The metrics that exist for a run that has finished (a running run has `{}`). */
export const hasMetrics = (m: Partial<EvalMetrics> | null | undefined): m is EvalMetrics =>
  !!m && typeof m.accuracy === "number"
