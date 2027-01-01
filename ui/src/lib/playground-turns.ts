/* The turns of a playground conversation: how stored messages become turns again. */

import type { ChatState } from "@/components/playground/answers"
import type { StoredMessage } from "@/lib/api"

export interface Turn {
  id: number
  question: string
  pending: boolean
  /** the stored answer (its message id), once the turn is kept in a conversation */
  answerId?: number
  error?: string
  chat?: ChatState
}

/** The turns of a stored conversation: each question with the answer that followed it. */
export function turnsOf(messages: StoredMessage[]): Turn[] {
  const turns: Turn[] = []
  for (const m of messages) {
    if (m.role === "user") {
      turns.push({ id: m.id, question: m.content, pending: false })
      continue
    }
    const turn = turns[turns.length - 1]
    if (!turn) continue
    turn.answerId = m.id
    turn.chat = { content: m.content, citations: m.citations, incomplete: m.incomplete, noBasis: !!m.no_basis, partialBasis: !!m.partial_basis }
  }
  return turns
}
