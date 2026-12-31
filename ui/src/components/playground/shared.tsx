/* Pieces shared by the Playground tabs: citation chips, answer text with [E1] tokens, copy button. Every model / ontology string is rendered as
   text (React escapes it), never as HTML. */

import { Check, Copy } from "lucide-react"
import { useContext, useState } from "react"
import { ProjectLink as Link } from "@/components/project-link"

import { ConceptOpener } from "@/components/playground/concept-opener"
import { Button } from "@/components/ui/button"
import { cleanDbRefs, conceptIdOfChip, conceptLabel, type ElementChip } from "@/lib/api"
import { t } from "@/i18n"
import { ELEMENT_LABEL } from "@/lib/playground"
import { cn } from "@/lib/utils"

const CHIP_CLASS = "inline-flex min-w-0 items-center gap-1 rounded-md border bg-muted/60 px-1.5 py-0.5 text-xs font-medium hover:bg-accent focus-visible:focus-ring outline-none"
/** the inline form: just the citation number, so the sentence stays readable */
const PILL_CLASS = "inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-muted px-1 align-[0.1em] text-[10px] font-medium tabular-nums text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:focus-ring outline-none"

/** A cited element. In the playground it opens the concept in the side panel, beside the
    answer; elsewhere it links to the Ontology page. *compact*: the inline form, only the
    citation number (the name is its accessible label and tooltip). */
export function ChipLink({ chip, refName, className, compact = false }: {
  chip: ElementChip; refName?: string; className?: string; compact?: boolean
}) {
  const open = useContext(ConceptOpener)
  const conceptId = conceptIdOfChip(chip)
  const label = conceptLabel(chip.label)
  const title = `${ELEMENT_LABEL[chip.type] ?? chip.type}: ${label}`
  const body = compact ? (refName ?? "").replace(/^E/, "") || "•" : (
    <>
      {refName && <span className="text-muted-foreground tabular-nums">{refName}</span>}
      <span className="truncate">{label}</span>
    </>
  )
  const look = compact ? PILL_CLASS : CHIP_CLASS
  return (
    <span className={cn("inline-flex max-w-full items-center gap-0.5 align-baseline", className)}
          data-citation={refName ?? chip.id} data-concept={conceptId ?? undefined}>
      {conceptId && open ? (
        <button type="button" title={title} aria-label={compact ? title : undefined} className={look}
                onClick={() => open(conceptId)}>{body}</button>
      ) : (
        <Link to={conceptId ? `/ontology?concept=${encodeURIComponent(conceptId)}` : "/ontology"}
              title={title} aria-label={compact ? title : undefined} className={look}>{body}</Link>
      )}
    </span>
  )
}

const CITE = /\[\s*(E\d+(?:\s*[,;/]?\s*E\d+)*)\s*\]/g
/** `**bold**` and `` `code` `` inside one line (nothing else of Markdown is inline here). */
const INLINE = /\*\*([^*\n]+)\*\*|`([^`\n]+)`/g
const BULLET = /^\s*(?:[-*•]|\d+[.)])\s+(.*)$/
const HEADING = /^\s*#{1,6}\s+(.*)$/

/** One line of an answer: its [E1] / [E1, E2] tokens become chips of the cited elements, and
    `**bold**` / `` `code` `` are set as such. Everything else stays text. */
function inline(text: string, citations: Record<string, ElementChip>, key: string): React.ReactNode[] {
  const parts: React.ReactNode[] = []
  const plain = (chunk: string, at: number) => {
    let last = 0
    for (const m of chunk.matchAll(INLINE)) {
      const i = m.index ?? 0
      if (i > last) parts.push(chunk.slice(last, i))
      parts.push(m[1] !== undefined
        ? <strong key={`${key}-b${at}-${i}`} className="font-semibold">{m[1]}</strong>
        : <code key={`${key}-c${at}-${i}`} className="rounded bg-muted px-1 py-0.5 text-[0.85em]">{m[2]}</code>)
      last = i + m[0].length
    }
    if (last < chunk.length) parts.push(chunk.slice(last))
  }
  let last = 0
  for (const m of text.matchAll(CITE)) {
    const at = m.index ?? 0
    if (at > last) plain(text.slice(last, at), last)
    const refs = m[1].match(/E\d+/g) ?? []
    refs.forEach((r, i) => {
      const chip = citations[r]
      parts.push(chip
        ? <ChipLink key={`${key}-${at}-${i}`} chip={chip} refName={r} className="mx-0.5" compact />
        : <span key={`${key}-${at}-${i}`} className="text-xs text-muted-foreground">[{r}]</span>)
    })
    last = at + m[0].length
  }
  if (last < text.length) plain(text.slice(last), last)
  return parts
}

/** Answer text laid out by what it holds: paragraphs, bullet or numbered lines as a list,
    `#` lines as small headings, with citation chips in place. Model output is never HTML:
    every piece is rendered as text. */
export function CitedText({ text: raw, citations }: {
  text: string; citations: Record<string, ElementChip>
}) {
  // the model repeats a Term's stored name; its internal database is not for the reader
  const text = cleanDbRefs(raw)
  const blocks: React.ReactNode[] = []
  let items: React.ReactNode[] = []
  let para: string[] = []
  const flushList = () => {
    if (items.length) blocks.push(<ul key={`l${blocks.length}`} className="grid list-disc gap-1 pl-5">{items}</ul>)
    items = []
  }
  const flushPara = () => {
    if (para.length) {
      const body = para.join("\n")
      blocks.push(<p key={`p${blocks.length}`} className="whitespace-pre-wrap">{inline(body, citations, `p${blocks.length}`)}</p>)
    }
    para = []
  }
  text.split("\n").forEach((line, n) => {
    const bullet = BULLET.exec(line)
    const heading = HEADING.exec(line)
    if (bullet) {
      flushPara()
      items.push(<li key={n}>{inline(bullet[1], citations, `i${n}`)}</li>)
    } else if (heading) {
      flushPara(); flushList()
      blocks.push(<p key={`h${n}`} className="font-semibold">{inline(heading[1], citations, `h${n}`)}</p>)
    } else if (!line.trim()) {
      flushPara(); flushList()
    } else {
      flushList()
      para.push(line)
    }
  })
  flushPara(); flushList()
  return <div className="grid gap-3 break-words text-[15px] leading-7" data-answer-text>{blocks}</div>
}

export function CopyButton({ text, label = t("playground.copy") }: { text: string; label?: string }) {
  const [done, setDone] = useState(false)
  return (
    <Button type="button" size="sm" variant="ghost" aria-label={label}
            onClick={() => {
              navigator.clipboard?.writeText(text).then(() => {
                setDone(true)
                window.setTimeout(() => setDone(false), 1500)
              }).catch(() => {})
            }}>
      {done ? <Check aria-hidden /> : <Copy aria-hidden />} {done ? t("playground.copied") : label}
    </Button>
  )
}
