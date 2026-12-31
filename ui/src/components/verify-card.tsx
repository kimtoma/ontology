/* Claim proof card: one statement checked against the project's evidence (`POST /verify`,
   read-only). Shows the verdict, the verbatim quotes that back it, what the check was based
   on, and keeps the claim as an evaluation item in one click. Shared by the Workbench
   (`/playground?mode=verify`) and the Authority surface (`/authority?tab=verify`). */

import { EvidenceGroup, EvidenceStrip, Folded, SynthesisNote } from "@/components/evidence-basis"
import { isConfirmed } from "@/lib/verified-seal"
import { VerifiedBadge, VerifiedLine } from "@/components/verified-badge"
import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Check, ListPlus, Loader2, ShieldCheck } from "lucide-react"
import { useEffect, useRef, useState, type FormEvent } from "react"
import { toast } from "sonner"

import { ProjectLink as Link } from "@/components/project-link"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { keys } from "@/hooks/queries"
import { fmtDate, fmtNumber, useT, type MessageKey } from "@/i18n"
import { api, ApiError, conceptLabel, errorMessage, isForbidden, type EvalExpected, type VerifyCitation, type VerifyResult } from "@/lib/api"
import { useCan } from "@/lib/auth"
import { cn } from "@/lib/utils"

const isDuplicate = (err: unknown) => err instanceof ApiError && err.code === "duplicate_claim"

/** One 6px dot per verdict: the only colour on the card. */
const VERDICT_DOT: Record<string, string> = {
  supported: "bg-green-700",
  contradicted: "bg-red-800",
  not_found: "bg-gray-600",
  stale: "bg-amber-700",
}

/** The evaluation label a verdict becomes: a stale verdict keeps what the model judged. */
function expectedOf(r: VerifyResult): EvalExpected | null {
  if (r.verdict === "stale") return r.judged ?? null
  return r.verdict
}

function Quote({ c }: { c: VerifyCitation }) {
  const t = useT()
  return (
    <li className="grid gap-2 py-4 first:pt-0 last:pb-0" data-quote={c.id} data-verified={c.verified}>
      <blockquote className="border-l-2 border-gray-1000 pl-3 text-copy-14 text-gray-1000">
        <mark className="bg-transparent text-inherit">{c.quote}</mark>
      </blockquote>
      <p className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 pl-3.5 text-label-12 text-gray-900">
        <span className="truncate font-medium text-gray-1000" title={c.document}>{c.document}</span>
        {c.page != null && <span className="tabular-nums">{t("verify.quote.page", { n: c.page })}</span>}
        <Link to={`/ontology?concept=${encodeURIComponent(c.concept)}`}
              className="underline-offset-2 hover:text-gray-1000 hover:underline">{t("verify.quote.concept")}</Link>
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden className={cn("size-1.5 rounded-full", c.verified ? "bg-green-700" : "bg-amber-700")} />
          {t(c.verified ? "verify.quote.verified" : "verify.quote.unverified")}
        </span>
        {c.sha256 && <code className="font-mono tabular-nums" title={c.sha256}>{c.sha256.slice(0, 12)}</code>}
        {/* who confirmed is named once, in the group heading: a row keeps the seal (its
            tooltip says who), and the whole line only when it needs another look */}
        {c.human_verified && (
          <span className="inline-flex items-center gap-1" data-quote-confirmed={c.human_verified.stale ? "stale" : "yes"}>
            <VerifiedBadge mark={c.human_verified} size="sm" />
            {c.human_verified.stale && <VerifiedLine mark={c.human_verified} plain />}
          </span>
        )}
      </p>
    </li>
  )
}

function Basis({ r }: { r: VerifyResult }) {
  const t = useT()
  const b = r.basis
  const stale = b.stale_sources ?? []
  const rows: [string, string][] = [
    [t("verify.basis.revision"), b.revision != null ? `r${b.revision}` : "–"],
    [t("verify.basis.built"), b.revision_created_at ? fmtDate(b.revision_created_at) : "–"],
    [t("verify.basis.sources"),
     b.stale == null ? t("verify.basis.unknown")
       : b.stale ? t("verify.basis.stale", { list: stale.join(", ") || fmtNumber(stale.length) })
       : t("verify.basis.fresh")],
    [t("verify.basis.searched"), t("verify.basis.retrieved", {
      concepts: fmtNumber(r.retrieved.concepts), relations: fmtNumber(r.retrieved.relations),
      evidence: fmtNumber(r.retrieved.evidence),
    })],
    [t("verify.basis.model"), t(r.model_called ? "verify.basis.modelCalled" : "verify.basis.modelSkipped")],
    [t("verify.basis.prompt"), r.prompt_version || "–"],
  ]
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3" id="verify-basis">
      {rows.map(([k, v]) => (
        <div key={k} className="min-w-0">
          <dt className="text-label-12 text-gray-900">{k}</dt>
          <dd className="truncate text-label-13 text-gray-1000 tabular-nums" title={v}>{v}</dd>
        </div>
      ))}
    </dl>
  )
}

export interface VerifyCardProps {
  /** The statement to start with (`?q=`). */
  initialStatement?: string
  /** Check `initialStatement` as soon as the card mounts. */
  autoRun?: boolean
  /** Called with the statement each time it is submitted (to keep `?q=` in step). */
  onStatementChange?: (statement: string) => void
  className?: string
}

export function VerifyCard({ initialStatement = "", autoRun = false, onStatementChange, className }: VerifyCardProps) {
  const t = useT()
  const qc = useQueryClient()
  const [statement, setStatement] = useState(initialStatement)
  const [checked, setChecked] = useState(() => (autoRun ? initialStatement.trim() : ""))
  const verify = useMutation({ mutationFn: (s: string) => api.verifyClaim({ statement: s }) })
  const add = useMutation({
    mutationFn: (body: { claim: string; expected: EvalExpected }) => api.eval.addItem(body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.evalItems })
      toast.success(t("verify.addEval.done"))
    },
    // the claim is kept either way, so a duplicate is said plainly, in the page language
    // (a refused permission is already reported once by the auth gate)
    onError: (err) => {
      if (isDuplicate(err)) toast(t("eval.item.duplicate"))
      else if (!isForbidden(err)) toast.error(errorMessage(err))
    },
  })
  const kept = add.isSuccess || isDuplicate(add.error)
  // keeping a claim writes the evaluation set: only roles that manage it are offered the button
  const canKeep = useCan("playground.manage")
  const run = (raw: string) => {
    const s = raw.trim()
    if (!s || verify.isPending) return
    setChecked(s)
    add.reset()
    onStatementChange?.(s)
    verify.mutate(s)
  }
  // a link that carries the claim (`?q=`) checks it once on arrival
  const started = useRef(false)
  const { mutate } = verify
  useEffect(() => {
    const s = initialStatement.trim()
    if (started.current || !autoRun || !s) return
    started.current = true
    mutate(s)
  }, [autoRun, initialStatement, mutate])
  const submit = (e: FormEvent) => { e.preventDefault(); run(statement) }
  const r = verify.data
  const expected = r ? expectedOf(r) : null
  return (
    <section className={cn("rounded-lg bg-background-100 shadow-border", className)} id="verify-card" aria-labelledby="verify-card-label">
      <form onSubmit={submit} className="grid gap-3 p-6">
        <label htmlFor="verify-statement" id="verify-card-label" className="text-label-13 font-medium text-gray-1000">
          {t("verify.label")}
        </label>
        <Textarea id="verify-statement" value={statement} rows={2} maxLength={2000}
                  placeholder={t("verify.placeholder")} onChange={(e) => setStatement(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); run(statement) } }}
                  className="min-h-16 resize-none" />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-label-12 text-gray-900">{t("verify.hint")}</p>
          <Button type="submit" size="sm" disabled={!statement.trim() || verify.isPending} id="btn-verify">
            {verify.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <ShieldCheck aria-hidden />}
            {verify.isPending ? t("verify.running") : t("verify.run")}
          </Button>
        </div>
      </form>

      {verify.isError && (
        <p role="alert" className="border-t border-gray-400 px-6 py-4 text-copy-13 break-words text-destructive" id="verify-error">
          {t("verify.failed", { error: errorMessage(verify.error) })}
        </p>
      )}

      {r && !verify.isPending && (
        <div className="grid divide-y divide-gray-400 border-t border-gray-400" id="verify-result" data-verdict={r.verdict} aria-live="polite">
          <div className="grid gap-3 p-6">
            {r.citations.length > 0 && (
              <EvidenceStrip total={r.citations.length}
                             confirmed={r.citations.filter((c) => isConfirmed(c.human_verified)).length}
                             stance={r.verdict === "supported" ? "rests" : r.verdict === "contradicted" ? "against" : "unsupported"} />
            )}
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="inline-flex items-center gap-2 text-heading-20 text-gray-1000" id="verify-verdict">
                <span aria-hidden className={cn("size-1.5 rounded-full", VERDICT_DOT[r.verdict] ?? "bg-gray-600")} />
                {t(`eval.verdict.${r.verdict}` as MessageKey)}
              </p>
              {canKeep && <Button type="button" size="sm" variant="outline" id="btn-verify-add-eval"
                      disabled={!expected || add.isPending || kept}
                      title={!expected ? t("verify.addEval.unjudged") : undefined}
                      onClick={() => expected && add.mutate({ claim: checked, expected })}>
                {kept ? <Check aria-hidden /> : add.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <ListPlus aria-hidden />}
                {kept ? t("verify.addEval.added") : t("verify.addEval")}
              </Button>}
            </div>
            <p className="text-copy-14 text-gray-1000">{checked}</p>
            {r.explanation && <p className="text-copy-14 text-gray-900" id="verify-explanation">{r.explanation}</p>}
            {r.citations.length > 0 && <SynthesisNote />}
          </div>

          <div className="grid gap-4 p-6">
            <h3 className="text-label-13 font-medium text-gray-1000">{t("verify.quotes")}</h3>
            {r.citations.length ? (
              <div className="grid gap-4" id="verify-quotes">
                {(["confirmed", "model"] as const).map((kind) => {
                  const rows = r.citations.filter((c) => isConfirmed(c.human_verified) === (kind === "confirmed"))
                  return (
                    <EvidenceGroup key={kind} kind={kind} count={rows.length} marks={rows.map((c) => c.human_verified)}>
                      <Folded items={rows} className="divide-y divide-gray-400">{(c) => <Quote key={c.id} c={c} />}</Folded>
                    </EvidenceGroup>
                  )
                })}
              </div>
            ) : <p className="text-copy-13 text-gray-900" id="verify-no-quotes">{t("verify.noQuotes")}</p>}
          </div>

          <div className="grid gap-4 p-6">
            <h3 className="text-label-13 font-medium text-gray-1000">{t("verify.basis")}</h3>
            <Basis r={r} />
            {r.concepts.length > 0 && (
              <p className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1 text-label-12 text-gray-900" id="verify-concepts">
                <span>{t("verify.concepts")}</span>
                {r.concepts.map((c) => (
                  <Link key={c.id} to={`/ontology?concept=${encodeURIComponent(c.id)}`}
                        className="text-gray-1000 underline-offset-2 hover:underline">{conceptLabel(c.label)}</Link>
                ))}
              </p>
            )}
          </div>
        </div>
      )}
    </section>
  )
}
