/* Was this answer right? Under every Workbench answer. "Right" is kept as a signal and marks
   nothing. "Wrong" asks which evidence is wrong and sends it to the review inbox, where a
   reviewer decides: a reader's verdict alone never changes the ontology. */

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Loader2, ThumbsDown, ThumbsUp } from "lucide-react"
import { useState } from "react"

import { isConfirmed } from "@/lib/verified-seal"
import { ProjectLink as Link } from "@/components/project-link"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { keys } from "@/hooks/queries"
import { useT } from "@/i18n"
import { api, conceptLabel, errorMessage, type ElementChip } from "@/lib/api"
import { useCan } from "@/lib/auth"

/** the picker's value for "the evidence is right, but the answer is wrong" */
const NONE = "__none__"

/** The verdict names the stored answer (*conversationId*, *messageId*) and the cited
    elements picked: the service reads the question, the answer and the evidence itself. An
    answer that was not stored takes no verdict. */
export function AnswerFeedback({ citations, conversationId, messageId }: {
  citations: Record<string, ElementChip>
  conversationId?: string | null
  messageId?: number
}) {
  const t = useT()
  const qc = useQueryClient()
  const can = useCan("playground.ask")
  const [open, setOpen] = useState(false)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [note, setNote] = useState("")
  const cited = Object.entries(citations)
  const send = useMutation({
    mutationFn: (verdict: "right" | "wrong") => api.answerFeedback({
      verdict,
      conversation_id: conversationId ?? "", message_id: messageId ? String(messageId) : "",
      note: verdict === "wrong" ? note.trim() : "",
      evidence: verdict === "wrong"
        ? cited.filter(([ref]) => picked.has(ref)).map(([, chip]) => ({ id: chip.id }))
        : [],
    }),
    onSuccess: () => {
      setOpen(false)
      qc.invalidateQueries({ queryKey: keys.review })
      qc.invalidateQueries({ queryKey: keys.pendingCount })
    },
  })
  if (!can || !conversationId || !messageId) return null
  const done = send.data
  if (done) {
    return (
      <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground" data-feedback-done={done.verdict} role="status">
        {done.review_item ? t("feedback.sent") : t("feedback.thanks")}
        {done.review_item && (
          <Link to="/review?category=feedback" className="underline underline-offset-2 hover:text-foreground">{t("feedback.sent.open")}</Link>
        )}
      </p>
    )
  }
  const toggle = (ref: string) => setPicked((prev) => {
    const next = new Set(prev)
    if (ref === NONE) return next.has(NONE) ? new Set() : new Set([NONE])
    next.delete(NONE)
    if (next.has(ref)) next.delete(ref)
    else next.add(ref)
    return next
  })
  return (
    <div className="grid gap-2" data-answer-feedback>
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
        <span>{t("feedback.ask")}</span>
        <Button type="button" size="xs" variant="outline" disabled={send.isPending} data-feedback="right"
                onClick={() => send.mutate("right")}>
          <ThumbsUp aria-hidden /> {t("feedback.right")}
        </Button>
        <Button type="button" size="xs" variant="outline" disabled={send.isPending} data-feedback="wrong"
                aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          <ThumbsDown aria-hidden /> {t("feedback.wrong")}
        </Button>
      </div>
      {open && (
        <fieldset className="grid gap-2 rounded-lg border p-3 text-sm" data-feedback-picker>
          <legend className="px-1 text-xs font-medium">{t("feedback.pick.title")}</legend>
          <ul className="grid gap-1.5">
            {cited.map(([ref, chip]) => (
              <li key={ref}>
                <label className="flex cursor-pointer items-start gap-2">
                  <input type="checkbox" className="mt-0.5" checked={picked.has(ref)} onChange={() => toggle(ref)} data-pick={ref} />
                  <span className="min-w-0">
                    <span className="text-muted-foreground tabular-nums">{ref}</span>{" "}
                    <span className="[overflow-wrap:anywhere]">{conceptLabel(chip.label)}</span>
                    {isConfirmed(chip.human_verified) && (
                      <span className="block text-xs text-blue-900" data-pick-confirmed>{t("feedback.pick.confirmed")}</span>
                    )}
                  </span>
                </label>
              </li>
            ))}
            <li>
              <label className="flex cursor-pointer items-start gap-2">
                <input type="checkbox" className="mt-0.5" checked={picked.has(NONE)} onChange={() => toggle(NONE)} data-pick="none" />
                <span>{t("feedback.pick.none")}</span>
              </label>
            </li>
          </ul>
          <Textarea rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)}
                    placeholder={t("feedback.note.placeholder")} aria-label={t("feedback.note.placeholder")} />
          <p className="text-xs text-muted-foreground" data-feedback-notice>{t("feedback.pick.notice")}</p>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" size="sm" disabled={send.isPending || picked.size === 0} data-feedback-send
                    onClick={() => send.mutate("wrong")}>
              {send.isPending && <Loader2 className="animate-spin" aria-hidden />} {t("feedback.send")}
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(false)}>{t("common.cancel")}</Button>
            <span className="text-xs text-muted-foreground">{t("feedback.pick.hint")}</span>
          </div>
        </fieldset>
      )}
      {/* outside the picker: "Right" has no picker to show a refusal in */}
      {send.error && <p className="text-xs text-destructive" role="alert" data-feedback-error>{errorMessage(send.error)}</p>}
    </div>
  )
}
