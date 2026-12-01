/* The turns of a playground conversation, and how they are kept: what a finished data question
   or query records on the service, and how stored messages become turns again. */

import type { ChatState, SqlAnswerBody, SqlState } from "@/components/playground/answers"
import type { PlaygroundMode, SparqlResult, StoredMessage } from "@/lib/api"
import { tabulate, type SqlAnswerKind } from "@/lib/playground"

export interface Turn {
  id: number
  question: string
  /** null while the router decides */
  mode: PlaygroundMode | null
  /** why the router chose the mode (a code); unset when the user chose it */
  reason?: string
  pending: boolean
  /** the stored answer (its message id), once the turn is kept in a conversation */
  answerId?: number
  error?: string
  chat?: ChatState
  sql?: SqlState
  sparql?: SparqlResult
}

export const EMPTY_SQL: SqlState = { steps: [], sql: "", answer: null, kind: "sql", translating: false, notices: [] }

/** Rows of a recorded result (the stored copy of a turn is capped, the live one is not). */
export const RECORDED_ROWS = 200

/** What is kept of a data question: its SQL, the answer and at most 200 rows as records. */
export function sqlPayload(state: SqlState): Record<string, unknown> {
  const a = state.answer ?? {}
  const table = tabulate(a.sql_response_from_db)
  const records = table
    ? table.rows.slice(0, RECORDED_ROWS).map((r) => Object.fromEntries(table.columns.map((c, i) => [c, r[i]])))
    : null
  return {
    sql: state.sql, kind: state.kind,
    answer: { response: a.response ?? "", response_ko: a.response_ko ?? "", sql_code: a.sql_code ?? "",
              sql_response_from_db: records },
    ...(table && table.rows.length > RECORDED_ROWS ? { rows_total: table.rows.length } : {}),
  }
}

/** Whether a finished turn can be kept as a check: a whole SELECT result, or a chat answer
    that cites something (data questions are not checks: their rows change). */
export function checkable(turn: Turn): boolean {
  if (turn.pending || turn.error || turn.answerId == null) return false
  if (turn.mode === "sparql") return turn.sparql?.type === "SELECT" && !turn.sparql.truncated
  if (turn.mode === "chat") return !turn.chat?.incomplete && Object.keys(turn.chat?.citations ?? {}).length > 0
  return false
}

export function sparqlPayload(result: SparqlResult): Record<string, unknown> {
  const cut = result.rows.length > RECORDED_ROWS
  return { ...result, rows: result.rows.slice(0, RECORDED_ROWS), truncated: result.truncated || cut,
           ...(result.turtle !== undefined ? { turtle: result.turtle.slice(0, 100_000) } : {}) }
}

/** The turns of a stored conversation: each question with the answer that followed it. */
export function turnsOf(messages: StoredMessage[]): Turn[] {
  const turns: Turn[] = []
  for (const m of messages) {
    if (m.role === "user") {
      turns.push({ id: m.id, question: m.content, mode: m.mode, pending: false })
      continue
    }
    const turn = turns[turns.length - 1]
    if (!turn) continue
    turn.mode = m.mode
    turn.answerId = m.id
    if (m.mode === "sparql") turn.sparql = m.payload as unknown as SparqlResult
    else if (m.mode === "sql") {
      const p = m.payload as { sql?: string; kind?: SqlAnswerKind; answer?: SqlAnswerBody }
      turn.sql = { ...EMPTY_SQL, sql: p.sql ?? "", kind: p.kind ?? "sql", answer: p.answer ?? { response: m.content } }
    } else turn.chat = { content: m.content, citations: m.citations, incomplete: m.incomplete }
  }
  return turns
}

