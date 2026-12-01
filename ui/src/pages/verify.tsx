import { useMutation, useQuery } from "@tanstack/react-query"
import {
  AlertTriangle, Braces, Check, CheckCircle2, ChevronRight, Clock, Copy, FileText, Fingerprint, HelpCircle,
  Loader2, ShieldCheck, Trash2, XCircle, type LucideIcon,
} from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"

import { ProjectLink as Link } from "@/components/project-link"
import { PageHeader } from "@/components/page-header"
import { TrustBadge } from "@/components/trust-badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip"
import { keys, useOntology } from "@/hooks/queries"
import { tn, useT, type MessageKey } from "@/i18n"
import { api, ApiError, errorMessage, type Verdict, type VerifyCitation, type VerifyResult } from "@/lib/api"
import {
  agentJson, clearHistory, examplesFor, explanationParts, fingerprint, highlight, MAX_CLAIM, pushHistory, readHistory,
  type HistoryEntry,
} from "@/lib/verify"
import { cn } from "@/lib/utils"

/** One look per verdict: the Geist scale, the icon and the words (colour is never alone). */
const LOOK: Record<Verdict, { icon: LucideIcon; block: string; icon_: string; text: string; dot: string }> = {
  supported: { icon: CheckCircle2, block: "border-green-400 bg-green-100", icon_: "bg-green-700 text-white", text: "text-green-900", dot: "bg-green-700" },
  contradicted: { icon: XCircle, block: "border-red-400 bg-red-100", icon_: "bg-red-800 text-white", text: "text-red-900", dot: "bg-red-800" },
  not_found: { icon: HelpCircle, block: "border-gray-400 bg-gray-100", icon_: "bg-gray-700 text-background-100", text: "text-gray-1000", dot: "bg-gray-700" },
  stale: { icon: AlertTriangle, block: "border-amber-400 bg-amber-100", icon_: "bg-amber-700 text-gray-1000", text: "text-amber-900", dot: "bg-amber-700" },
}

const STAGES: MessageKey[] = ["verify.stage.concepts", "verify.stage.evidence", "verify.stage.judge"]
const STAGE_MS = 1400

/** What shows while the one request runs: a skeleton of the answer and a label that steps
    through the stages. The stages are only a visual rhythm (the server does one call). */
function Checking() {
  const t = useT()
  const [stage, setStage] = useState(0)
  useEffect(() => {
    const id = window.setInterval(() => setStage((s) => Math.min(s + 1, STAGES.length - 1)), STAGE_MS)
    return () => window.clearInterval(id)
  }, [])
  return (
    <section aria-busy="true" data-checking className="grid gap-4 rounded-xl p-5 shadow-border">
      <p role="status" className="flex items-center gap-2 text-label-14 text-gray-900">
        <Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden />
        <span data-stage={stage}>{t(STAGES[stage])}</span>
      </p>
      <Skeleton className="h-9 w-2/3 motion-reduce:animate-none" />
      <Skeleton className="h-4 w-full motion-reduce:animate-none" />
      <Skeleton className="h-4 w-4/5 motion-reduce:animate-none" />
    </section>
  )
}

function Fingerprint10({ sha }: { sha: string }) {
  const t = useT()
  const short = fingerprint(sha)
  if (!short) return null
  return (
    <TooltipProvider delayDuration={200}>
      <Tooltip>
        <TooltipTrigger asChild>
          <code data-fingerprint={sha} tabIndex={0} aria-label={`${t("verify.fingerprint")}: ${short}`}
                className="inline-flex items-center gap-1 rounded-md bg-gray-100 px-1.5 py-0.5 text-label-12-mono text-gray-900 focus-visible:focus-ring">
            <Fingerprint className="size-3" aria-hidden />{short}
          </code>
        </TooltipTrigger>
        <TooltipContent>{t("verify.fingerprint")}</TooltipContent>
      </Tooltip>
    </TooltipProvider>
  )
}

const FLASH_MS = 1600

/** Scroll to an evidence card and light it up for a moment (no smooth scroll under
    prefers-reduced-motion). */
function revealCitation(id: string) {
  const el = document.getElementById(`evidence-${id}`)
  if (!el) return
  const calm = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches
  el.scrollIntoView?.({ behavior: calm ? "auto" : "smooth", block: "center" })
  el.focus({ preventScroll: true })
  el.setAttribute("data-flash", "")
  window.setTimeout(() => el.removeAttribute("data-flash"), FLASH_MS)
}

/** The explanation with its "E3" ids turned into numbered markers that jump to the card. */
function Explanation({ text, ids }: { text: string; ids: string[] }) {
  const t = useT()
  return (
    <p className="max-w-prose text-copy-16 text-foreground [overflow-wrap:anywhere]" data-explanation>
      {explanationParts(text, ids).map((p, i) => "cite" in p
        ? (
          <button key={i} type="button" data-cite-ref={p.cite} aria-label={t("verify.evidence.n", { n: p.n })}
                  onClick={() => revealCitation(p.cite)}
                  className="mx-0.5 inline-grid size-4 -translate-y-1 place-items-center rounded-full bg-gray-1000 align-baseline text-[10px] leading-none font-medium text-background-100 hover:bg-gray-900 focus-visible:focus-ring">
            {p.n}
          </button>
        )
        : <span key={i}>{p.text}</span>)}
    </p>
  )
}

function Citation({ c, n, claim, conceptId }: { c: VerifyCitation; n: number; claim: string; conceptId?: string }) {
  const t = useT()
  const parts = highlight(c.quote, claim)
  return (
    <li id={`evidence-${c.id}`} tabIndex={-1} data-citation={c.id}
        className="grid min-w-0 gap-3 rounded-xl p-4 shadow-border outline-none transition-colors motion-reduce:transition-none data-[flash]:bg-blue-100 data-[flash]:ring-2 data-[flash]:ring-blue-600">
      <span data-citation-number aria-label={t("verify.evidence.n", { n })}
            className="grid size-5 place-items-center rounded-full bg-gray-1000 text-label-12 font-medium text-background-100">{n}</span>
      <blockquote className="border-l-2 border-gray-500 pl-3 text-copy-16 [overflow-wrap:anywhere]">
        {parts.map((p, i) => p.mark
          ? <mark key={i} data-match className="rounded-xs bg-blue-200 px-0.5 text-foreground">{p.text}</mark>
          : <span key={i}>{p.text}</span>)}
      </blockquote>
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5 text-label-13 text-gray-900">
        <span className="inline-flex min-w-0 items-center gap-1.5">
          <FileText className="size-3.5 shrink-0" aria-hidden />
          <span className="truncate font-medium text-foreground">{c.document}</span>
          {c.page != null && <span className="shrink-0">· {t("verify.cite.page", { n: c.page })}</span>}
        </span>
        <Fingerprint10 sha={c.sha256} />
        {!c.verified && (
          <span className="inline-flex items-center gap-1 text-amber-900" data-unverified>
            <AlertTriangle className="size-3.5" aria-hidden />{t("verify.cite.unverified")}
          </span>
        )}
      </div>
      <div className="flex min-w-0 flex-wrap items-center gap-2 border-t pt-3 text-label-13">
        <span className="text-gray-900">{t("verify.cite.concept")}</span>
        {conceptId
          ? <Link to={`/ontology?concept=${encodeURIComponent(conceptId)}`} aria-label={`${t("verify.cite.open")}: ${c.concept}`}
                  className="font-medium underline-offset-4 hover:underline">{c.concept}</Link>
          : <span className="font-medium">{c.concept}</span>}
        <TrustBadge status={c.status} />
      </div>
    </li>
  )
}

/** The footer: which revision answered, how many documents stood behind it and whether any
    source changed since. */
function BasisLine({ r, documents }: { r: VerifyResult; documents: number | null }) {
  const t = useT()
  const b = r.basis
  const parts: string[] = []
  const rev = b.revision ?? r.revision
  if (rev != null) parts.push(t("verify.basis.revision", { n: rev }))
  if (documents != null) parts.push(tn("verify.basis.docs", documents))
  if (b.stale_sources && b.stale !== null) parts.push(tn("verify.basis.stale", b.stale_sources.length))
  else parts.push(t("verify.basis.unknown"))
  parts.push(t(r.model_called ? "verify.verdict.model" : "verify.verdict.noModel"))
  return <p data-basis className="text-label-13 text-gray-900">{parts.join(" · ")}</p>
}

function AgentJson({ r }: { r: VerifyResult }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const [done, setDone] = useState(false)
  const text = agentJson(r)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setDone(true)
      window.setTimeout(() => setDone(false), 1500)
    } catch { toast.error(t("connect.copyFailed")) }
  }
  return (
    <section className="grid gap-2" data-agent-json>
      <button type="button" aria-expanded={open} aria-controls="agent-json-body" onClick={() => setOpen((o) => !o)}
              className="flex w-fit items-center gap-1.5 rounded-md text-label-14 font-medium focus-visible:focus-ring">
        <ChevronRight className={cn("size-4 transition-transform motion-reduce:transition-none", open && "rotate-90")} aria-hidden />
        <Braces className="size-4 text-gray-900" aria-hidden />
        {t("verify.agent.toggle")}
      </button>
      {open && (
        <div id="agent-json-body" className="grid gap-2 rounded-xl bg-background-200 p-3 shadow-border">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-label-13 text-gray-900">{t("verify.agent.hint")}</p>
            <Button type="button" size="sm" variant="outline" onClick={copy}>
              {done ? <Check aria-hidden /> : <Copy aria-hidden />}
              <span aria-live="polite">{done ? t("connect.copied") : t("verify.agent.copy")}</span>
            </Button>
          </div>
          <pre tabIndex={0} className="max-h-96 overflow-auto rounded-md bg-background-100 p-3 text-label-12-mono whitespace-pre-wrap [overflow-wrap:anywhere] focus-visible:focus-ring"
               data-json>{text}</pre>
        </div>
      )}
    </section>
  )
}

function Result({ r, claim, documents }: { r: VerifyResult; claim: string; documents: number | null }) {
  const t = useT()
  const look = LOOK[r.verdict] ?? LOOK.not_found
  const Icon = look.icon
  const conceptId = (label: string) => r.concepts.find((c) => c.label === label)?.id
  return (
    <div className="grid gap-5" data-result data-verdict={r.verdict}>
      <section aria-labelledby="verdict-title" className={cn("grid gap-3 rounded-xl border p-5 sm:p-6", look.block)}>
        <div className="flex items-center gap-3">
          <span className={cn("grid size-11 shrink-0 place-items-center rounded-full", look.icon_)} aria-hidden>
            <Icon className="size-6" />
          </span>
          <h2 id="verdict-title" className={cn("text-heading-24 sm:text-heading-32", look.text)}>
            {t(`verify.verdict.${r.verdict}` as MessageKey)}
          </h2>
        </div>
        <Explanation text={r.explanation} ids={r.citations.map((c) => c.id)} />
        <p className="text-label-13 text-gray-900 [overflow-wrap:anywhere]">
          <span className="font-medium">{t("verify.verdict.claim")}</span> · {claim}
        </p>
      </section>
      <section className="grid gap-3" aria-labelledby="cite-title">
        <h2 id="cite-title" className="text-heading-16">{t("verify.citations")}</h2>
        {r.citations.length ? (
          <ul className="grid gap-3">
            {r.citations.map((c, i) => <Citation key={c.id} c={c} n={i + 1} claim={claim} conceptId={conceptId(c.concept)} />)}
          </ul>
        ) : <p className="text-copy-14 text-gray-900">{t("verify.citations.none")}</p>}
      </section>
      <BasisLine r={r} documents={documents} />
      <AgentJson r={r} />
    </div>
  )
}

function History({ list, onPick, onClear }: { list: HistoryEntry[]; onPick: (text: string) => void; onClear: () => void }) {
  const t = useT()
  return (
    <aside aria-labelledby="history-title" className="grid content-start gap-2" data-history>
      <div className="flex items-center justify-between gap-2">
        <h2 id="history-title" className="flex items-center gap-1.5 text-heading-14"><Clock className="size-4 text-gray-900" aria-hidden />{t("verify.history")}</h2>
        {list.length > 0 && (
          <Button type="button" size="xs" variant="ghost" onClick={onClear}><Trash2 aria-hidden />{t("verify.history.clear")}</Button>
        )}
      </div>
      {list.length === 0 ? <p className="text-label-13 text-gray-900">{t("verify.history.none")}</p> : (
        <ul className="grid">
          {list.map((e) => (
            <li key={e.at} className="border-t first:border-t-0" data-history-item data-verdict={e.verdict}>
              <button type="button" onClick={() => onPick(e.text)} aria-label={t("verify.history.rerun", { text: e.text })}
                      className="flex w-full min-w-0 items-start gap-2 rounded-md px-1 py-2 text-left text-label-13 hover:bg-gray-100 focus-visible:focus-ring">
                <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", LOOK[e.verdict].dot)} aria-hidden />
                <span className="min-w-0 flex-1 line-clamp-2 [overflow-wrap:anywhere]">{e.text}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </aside>
  )
}

export default function VerifyPage() {
  const t = useT()
  const [text, setText] = useState("")
  const [asked, setAsked] = useState("")
  const [history, setHistory] = useState<HistoryEntry[]>(() => readHistory())
  const input = useRef<HTMLTextAreaElement>(null)
  const sources = useQuery({ queryKey: keys.sources, queryFn: api.sources })
  const ontology = useOntology()
  const documents = typeof ontology.data?.counts.documents === "number" ? ontology.data.counts.documents : null
  const examples = examplesFor(sources.data)

  const check = useMutation({
    mutationFn: (statement: string) => api.verify(statement),
    onSuccess: (r, statement) => setHistory((h) => pushHistory(h, { text: statement, verdict: r.verdict, at: Date.now() })),
  })
  const run = (value: string) => {
    const statement = value.trim()
    if (!statement || check.isPending) return
    setText(statement)
    setAsked(statement)
    check.mutate(statement)
  }
  const rate = check.error instanceof ApiError && check.error.status === 429
  const busy = check.isPending

  return (
    <>
      <PageHeader title={t("verify.title")} description={t("verify.description")} />
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_17rem] lg:items-start">
        <div className="grid min-w-0 gap-6">
          <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); run(text) }}>
            <label htmlFor="verify-input" className="sr-only">{t("verify.input.label")}</label>
            <Textarea id="verify-input" ref={input} value={text} maxLength={MAX_CLAIM} rows={3} autoFocus
                      placeholder={t("verify.input.placeholder")} data-verify-input
                      className="min-h-28 resize-none px-4 py-3 text-copy-18 md:text-copy-18"
                      onChange={(e) => setText(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); run(text) } }} />
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-label-13 text-gray-900">
                {t("verify.submit.hint")} · <span className="tabular-nums">{t("verify.input.count", { n: text.length })}</span>
              </p>
              <Button type="submit" disabled={busy || !text.trim()} id="btn-verify">
                {busy ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden /> : <ShieldCheck aria-hidden />}
                {busy ? t("verify.checking") : t("verify.submit")}
              </Button>
            </div>
          </form>

          {examples.length > 0 ? (
            <section className="grid gap-2" aria-labelledby="examples-title" data-examples>
              <h2 id="examples-title" className="text-heading-14">{t("verify.examples")}</h2>
              <ul className="flex flex-wrap gap-2">
                {examples.map((e) => (
                  <li key={e.text} className="max-w-full">
                    <button type="button" disabled={busy} onClick={() => run(e.text)} data-example={e.expected}
                            className="inline-flex max-w-full items-center gap-2 rounded-full border border-gray-400 bg-background-100 px-3 py-1.5 text-left text-label-13 hover:border-gray-500 hover:bg-gray-100 focus-visible:focus-ring disabled:opacity-50">
                      <span className={cn("size-2 shrink-0 rounded-full", LOOK[e.expected].dot)} role="img"
                            aria-label={t(`verify.example.${e.expected}` as MessageKey)} />
                      <span className="min-w-0 [overflow-wrap:anywhere]">{e.text}</span>
                    </button>
                  </li>
                ))}
              </ul>
              <p className="text-label-12 text-gray-900">{t("verify.examples.lang")}</p>
            </section>
          ) : sources.data && (
            <p className="text-copy-14 text-gray-900" data-examples-none>{t("verify.examples.none")}</p>
          )}

          <div aria-live="polite" className="min-w-0">
            {busy ? <Checking />
              : check.error ? (
                <div role="alert" data-error className="flex flex-wrap items-center gap-3 rounded-xl border border-red-400 bg-red-100 p-4 text-copy-14 text-red-900">
                  <AlertTriangle className="size-4 shrink-0" aria-hidden />
                  <span className="min-w-0 flex-1">
                    {rate ? t("verify.error.rate") : t("verify.error.generic", { detail: errorMessage(check.error) })}
                  </span>
                  {!rate && <Button size="sm" variant="outline" onClick={() => run(asked)}>{t("verify.error.retry")}</Button>}
                </div>
              ) : check.data ? <Result r={check.data} claim={asked} documents={documents} /> : null}
          </div>
        </div>
        <History list={history} onPick={run} onClear={() => setHistory(clearHistory())} />
      </div>
    </>
  )
}
