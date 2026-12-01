/* The claim-check page's pure helpers: which part of a quote matches the sentence, the short
   history kept in the browser, and the example sentences of the hanbit sample. */

import EXAMPLES from "@/lib/verify-examples.json"
import type { Source, Verdict, VerifyResult } from "@/lib/api"

export const MAX_CLAIM = 500

export interface Segment { text: string; mark: boolean }

/** *quote* cut into plain and emphasised parts: a part is emphasised when 3 characters of it
    (2 around a digit) also occur in *claim*, so "3년" and "대표이사가 승인" light up in Korean
    as well as whole words in English. Gaps of a single space inside a run are bridged. */
export function highlight(quote: string, claim: string): Segment[] {
  const flat = claim.toLocaleLowerCase()
  const q = quote.toLocaleLowerCase()
  const hit = new Array<boolean>(quote.length).fill(false)
  const solid = (s: string) => !/[\s.,;:!?()[\]{}"'“”‘’]/.test(s)
  for (let i = 0; i < q.length; i++) {
    for (const n of [3, 2]) {
      const gram = q.slice(i, i + n)
      if (gram.length < n || !solid(gram)) continue
      if (n === 2 && !/\d/.test(gram)) continue
      if (flat.includes(gram)) { for (let k = i; k < i + n; k++) hit[k] = true; break }
    }
  }
  for (let i = 1; i < hit.length - 1; i++) {
    if (!hit[i] && /\s/.test(quote[i]) && hit[i - 1] && hit[i + 1]) hit[i] = true
  }
  const out: Segment[] = []
  for (let i = 0; i < quote.length; i++) {
    const last = out[out.length - 1]
    if (last && last.mark === hit[i]) last.text += quote[i]
    else out.push({ text: quote[i], mark: hit[i] })
  }
  return out
}

/** The first 10 hex characters of a document's SHA-256 (empty when it has none). */
export const fingerprint = (sha: string | null | undefined) => (sha ?? "").slice(0, 10)

/* --- history ------------------------------------------------------------------------------ */

export interface HistoryEntry { text: string; verdict: Verdict; at: number }
export const HISTORY_KEY = "ontology.verify.history"
export const HISTORY_MAX = 8

const VERDICTS: readonly string[] = ["supported", "contradicted", "not_found", "stale"]

export function readHistory(): HistoryEntry[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(HISTORY_KEY) ?? "[]")
    if (!Array.isArray(raw)) return []
    return raw
      .filter((e): e is HistoryEntry => !!e && typeof e.text === "string" && VERDICTS.includes(e.verdict) && typeof e.at === "number")
      .slice(0, HISTORY_MAX)
  } catch { return [] }
}

function writeHistory(list: HistoryEntry[]) {
  try { localStorage.setItem(HISTORY_KEY, JSON.stringify(list)) } catch { /* private mode */ }
}

/** *entry* first, the same sentence not repeated, at most 8 kept. */
export function pushHistory(list: HistoryEntry[], entry: HistoryEntry): HistoryEntry[] {
  const next = [entry, ...list.filter((e) => e.text !== entry.text)].slice(0, HISTORY_MAX)
  writeHistory(next)
  return next
}

export function clearHistory(): HistoryEntry[] {
  writeHistory([])
  return []
}

/* --- examples ----------------------------------------------------------------------------- */

export interface Example { text: string; expected: Verdict }
export const HANBIT_EXAMPLES = EXAMPLES as Example[]

/** The sample sentences when the project holds a source named hanbit*, else none. */
export const examplesFor = (sources: Pick<Source, "name">[] | undefined): Example[] =>
  sources?.some((s) => s.name.toLowerCase().startsWith("hanbit")) ? HANBIT_EXAMPLES : []

/** The exact JSON an agent receives from the verify_claim tool. */
export const agentJson = (r: VerifyResult) => JSON.stringify(r, null, 2)

/* --- evidence markers in the explanation -------------------------------------------------- */

export type ExplanationPart = { text: string } | { cite: string; n: number }

const CITE_GROUP = /(\s*)(\(\s*)?((?<![A-Za-z0-9])E\d+(?![A-Za-z0-9])(?:\s*(?:,|;|and|&|및)\s*(?<![A-Za-z0-9])E\d+(?![A-Za-z0-9]))*)(\s*\))?/g

/** The model's explanation split into plain text and evidence markers. Every "E<n>" id (alone,
    in a list like "E3, E7" or in parentheses) that matches a returned citation becomes a marker
    carrying that card's number (1-based, in card order); ids that match nothing are removed
    together with their brackets so the sentence still reads. */
export function explanationParts(explanation: string, citationIds: readonly string[]): ExplanationPart[] {
  const parts: ExplanationPart[] = []
  let last = 0
  const push = (text: string) => { if (text) parts.push({ text }) }
  for (const m of explanation.matchAll(CITE_GROUP)) {
    const start = m.index ?? 0
    push(explanation.slice(last, start))
    last = start + m[0].length
    const known = (m[3].match(/E\d+/g) ?? []).filter((id) => citationIds.includes(id))
    if (known.length) {
      push(m[1])
      known.forEach((id, i) => {
        if (i) push(" ")
        parts.push({ cite: id, n: citationIds.indexOf(id) + 1 })
      })
    }
  }
  push(explanation.slice(last))
  return parts
}
