/* How much of an answer's evidence a person confirmed: the strip above a Workbench answer and
   a claim check, the line that keeps the answer text itself unmarked, and the two group
   headings (confirmed evidence first, then the model's). */

import { useState, type ReactNode } from "react"

import { ExpertWord, SealShape } from "@/components/verified-badge"
import { useT } from "@/i18n"
import type { HumanVerified } from "@/lib/api"
import { cn } from "@/lib/utils"
import { confirmersOf } from "@/lib/verified-seal"

/** How many pieces of one group show before "and N more". */
export const EVIDENCE_FOLD = 6

function Seal({ className }: { className?: string }) {
  return <svg viewBox="0 0 24 24" aria-hidden className={cn("size-4 shrink-0", className)}><SealShape /></svg>
}

/** How the answer stands to the evidence it cites: it rests on it, it says the evidence does
    not cover the question or part of it, the evidence speaks against the claim, or does not back it. */
export type EvidenceStance = "rests" | "declined" | "partial" | "against" | "unsupported"

const STANCE_LABEL = {
  declined: "evidence.basis.declined",
  partial: "evidence.basis.partial",
  against: "evidence.basis.against",
  unsupported: "evidence.basis.unsupported",
} as const

/** The strip: blue "Based on confirmed evidence" only when every cited piece is confirmed and
    the answer rests on it; otherwise gray, with how many are confirmed. It describes the
    evidence, never the answer. */
export function EvidenceStrip({ total, confirmed, stance = "rests", className }: {
  total: number; confirmed: number; stance?: EvidenceStance; className?: string
}) {
  const t = useT()
  if (total <= 0) return null
  const all = confirmed === total
  const blue = all && stance === "rests"
  // an answer that declines, even in part, does not wholly rest on what it cites; the other stances only matter
  // when everything cited is confirmed (else "includes model inference" already says it)
  const aside = stance === "declined" || stance === "partial" || (all && stance !== "rests") ? stance : null
  return (
    <div data-evidence-basis={aside ?? (all ? "confirmed" : confirmed ? "mixed" : "model")}
         className={cn("flex flex-wrap items-center gap-x-2 gap-y-0.5 border-b pb-2 text-xs", className)}>
      {blue ? <Seal /> : <span aria-hidden className="size-2 shrink-0 rounded-full bg-gray-700" />}
      <span className={cn("font-medium", blue ? "text-blue-900" : "text-foreground")}>
        {aside ? t(STANCE_LABEL[aside]) : all ? t("evidence.basis.confirmed") : t("evidence.basis.model")}
      </span>
      <span className="ml-auto text-muted-foreground tabular-nums">
        {all ? t("evidence.count.all", { n: total })
          : confirmed ? t("evidence.count.some", { n: total, m: confirmed }) : t("evidence.count.none")}
      </span>
    </div>
  )
}

/** "The answer text is the model's synthesis": the marks are on the evidence only. */
export function SynthesisNote({ className }: { className?: string }) {
  const t = useT()
  return <p data-synthesis-note className={cn("text-xs text-muted-foreground", className)}>{t("evidence.synthesis")}</p>
}

/** Who confirmed the pieces of the confirmed group, once for the group: "Confirmed: A 9 ·
    B 3". Nothing when nobody is named (accounts off): the heading already says a person did. */
export function Confirmers({ marks }: { marks: (HumanVerified | null | undefined)[] }) {
  const t = useT()
  const people = confirmersOf(marks).filter((p) => p.name)
  if (!people.length) return null
  return (
    <p className="flex flex-wrap items-center gap-x-1.5 text-xs text-muted-foreground" data-confirmers={people.length}>
      <span>{t("verified.byLabel")}</span>
      {people.map((p, i) => (
        <span key={p.name} className="inline-flex items-center gap-1">
          {i > 0 && <span aria-hidden>·</span>}
          <span className="text-foreground">{p.name}</span>
          <span className="tabular-nums">{p.count}</span>
          {p.expert && <ExpertWord />}
        </span>
      ))}
    </p>
  )
}

/** A list that shows its first *limit* items and folds the rest behind "and N more". */
export function Folded<T>({ items, limit = EVIDENCE_FOLD, className, children }: {
  items: T[]
  limit?: number
  className?: string
  children: (item: T) => ReactNode
}) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const rest = items.length - limit
  const shown = open || rest <= 0 ? items : items.slice(0, limit)
  return (
    <ul className={className} data-folded={rest > 0 && !open ? rest : undefined}>
      {shown.map(children)}
      {rest > 0 && (
        <li className="inline-flex items-center">
          <button type="button" data-fold-toggle aria-expanded={open} onClick={() => setOpen((v) => !v)}
                  className="rounded-sm text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground focus-visible:focus-ring">
            {open ? t("evidence.fold.less") : t("evidence.fold.more", { n: rest })}
          </button>
        </li>
      )}
    </ul>
  )
}

/** The heading of one of the two groups; *marks* of the confirmed group name who confirmed. */
export function EvidenceGroup({ kind, count, marks, children }: {
  kind: "confirmed" | "model"
  count: number
  marks?: (HumanVerified | null | undefined)[]
  children: ReactNode
}) {
  const t = useT()
  if (!count) return null
  return (
    <section className="grid gap-1.5" data-evidence-group={kind} data-count={count}>
      <h4 className="flex flex-wrap items-center gap-1.5 text-xs font-medium text-foreground">
        {kind === "confirmed" ? <Seal className="size-3.5" /> : <span aria-hidden className="size-2 rounded-full bg-purple-700" />}
        {kind === "confirmed" ? t("evidence.group.confirmed", { n: count }) : t("evidence.group.model", { n: count })}
        {kind === "model" && <span className="font-normal text-muted-foreground">{t("evidence.group.model.hint")}</span>}
      </h4>
      {kind === "confirmed" && marks && <Confirmers marks={marks} />}
      {children}
    </section>
  )
}
