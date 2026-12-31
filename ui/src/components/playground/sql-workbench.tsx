/* Workbench · SQL: a question in plain language becomes one read-only SQL query on a
   structured source (`POST /playground/sql`, SSE). Shows the generated SQL, the answer and
   the rows the query returned. */

import { Loader2, Play, Square } from "lucide-react"
import { useEffect, useRef, useState, type FormEvent } from "react"

import { CopyButton } from "@/components/copy-field"
import { ResultTable } from "@/components/playground/result-table"
import { NativeSelect } from "@/components/native-select"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { useSources } from "@/hooks/queries"
import { useT } from "@/i18n"
import { api, errorMessage, type SseEvent } from "@/lib/api"
import { tabulate, type Tabular } from "@/lib/tabulate"

interface SqlRun {
  running: boolean
  step: string
  sql: string
  response: string
  kind: string
  table: Tabular | null
  notices: string[]
  error: string
}
const EMPTY: SqlRun = { running: false, step: "", sql: "", response: "", kind: "", table: null, notices: [], error: "" }

const obj = (v: unknown): Record<string, unknown> => (v && typeof v === "object" ? v as Record<string, unknown> : {})
const str = (v: unknown) => (typeof v === "string" ? v : "")

export function SqlWorkbench({ initialQuestion = "", onQuestion }: {
  initialQuestion?: string; onQuestion?: (q: string) => void
}) {
  const t = useT()
  const sources = useSources()
  const structured = (sources.data ?? []).filter((s) => s.kind !== "documents" && s.built)
  const [question, setQuestion] = useState(initialQuestion)
  const [source, setSource] = useState("")
  const [run, setRun] = useState<SqlRun>(EMPTY)
  const abort = useRef<AbortController | null>(null)
  useEffect(() => () => abort.current?.abort(), [])

  const onEvent = (ev: SseEvent) => {
    const d = obj(ev.data)
    if (ev.event === "meta") setRun((r) => ({ ...r, notices: Array.isArray(d.notices) ? d.notices.map(String) : [] }))
    else if (ev.event === "step" && d.phase !== "end") setRun((r) => ({ ...r, step: str(d.label) || str(d.node) }))
    else if (ev.event === "sql") setRun((r) => ({ ...r, sql: str(d.sql) || r.sql }))
    else if (ev.event === "result") {
      const a = obj(d.answer)
      const columns = Array.isArray(a.sql_columns) ? a.sql_columns.map(String) : []
      setRun((r) => ({
        ...r, sql: str(a.sql_code) || r.sql, response: str(a.response), kind: str(d.answer_kind),
        table: a.sql_response_from_db == null ? null : tabulate(a.sql_response_from_db, columns),
      }))
    } else if (ev.event === "translation") {
      const ko = str(obj(d.answer).response_ko)
      if (ko) setRun((r) => ({ ...r, response: ko }))
    } else if (ev.event === "error") setRun((r) => ({ ...r, error: str(d.detail) || str(d.error) }))
  }

  const start = async (raw: string) => {
    const q = raw.trim()
    if (!q || run.running) return
    onQuestion?.(q)
    const ctl = new AbortController()
    abort.current = ctl
    setRun({ ...EMPTY, running: true })
    try {
      await api.playgroundSql({ question: q, source: source || null }, onEvent, ctl.signal)
    } catch (err) {
      if (!ctl.signal.aborted) setRun((r) => ({ ...r, error: errorMessage(err) }))
    } finally {
      setRun((r) => ({ ...r, running: false, step: "" }))
    }
  }
  const submit = (e: FormEvent) => { e.preventDefault(); void start(question) }
  const done = !run.running && (run.sql || run.response || run.table || run.error)

  return (
    <div className="grid gap-6" id="workbench-sql">
      <form onSubmit={submit} className="grid gap-3 rounded-lg bg-background-100 p-6 shadow-border">
        <label htmlFor="sql-question" className="text-label-13 font-medium text-gray-1000">{t("workbench.sql.label")}</label>
        <Textarea id="sql-question" value={question} rows={2} maxLength={2000} className="min-h-16 resize-none"
                  placeholder={t("workbench.sql.placeholder")} onChange={(e) => setQuestion(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void start(question) } }} />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            <label htmlFor="sql-source" className="shrink-0 whitespace-nowrap text-label-12 text-gray-900">{t("workbench.sql.source")}</label>
            <NativeSelect id="sql-source" value={source} onChange={(e) => setSource(e.target.value)} className="h-8 max-w-56">
              <option value="">{t("workbench.sql.source.default")}</option>
              {structured.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
            </NativeSelect>
          </div>
          {run.running ? (
            <Button type="button" size="sm" variant="outline" onClick={() => abort.current?.abort()} id="btn-sql-stop">
              <Square aria-hidden /> {t("playground.stop")}
            </Button>
          ) : (
            <Button type="submit" size="sm" disabled={!question.trim()} id="btn-sql-run"><Play aria-hidden /> {t("workbench.run")}</Button>
          )}
        </div>
      </form>

      {run.running && (
        <p className="flex items-center gap-2 text-label-13 text-gray-900" role="status" id="sql-status">
          <Loader2 className="size-3.5 animate-spin" aria-hidden /> {run.step || t("workbench.sql.working")}
        </p>
      )}
      {run.notices.map((n) => <p key={n} className="text-label-12 text-gray-900" data-sql-notice>{n}</p>)}
      {run.error && <p role="alert" className="text-copy-13 break-words text-destructive" id="sql-error">{run.error}</p>}

      {run.sql && (
        <section className="grid gap-2" aria-labelledby="sql-generated-title">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-label-13 font-medium text-gray-1000" id="sql-generated-title">{t("workbench.sql.generated")}</h2>
            <CopyButton text={run.sql} what={t("workbench.sql.generated")} />
          </div>
          <pre className="max-h-72 overflow-auto rounded-md bg-background-100 p-4 font-mono text-label-13-mono whitespace-pre-wrap text-gray-1000 shadow-border"
               id="sql-generated">{run.sql}</pre>
        </section>
      )}
      {done && run.response && (
        <section className="grid gap-2" aria-labelledby="sql-answer-title">
          <h2 className="text-label-13 font-medium text-gray-1000" id="sql-answer-title">{t("workbench.sql.answer")}</h2>
          <p className="text-copy-14 whitespace-pre-wrap text-gray-1000" id="sql-answer" data-kind={run.kind}>{run.response}</p>
        </section>
      )}
      {run.table && (
        <section className="grid gap-2" aria-labelledby="sql-rows-title">
          <h2 className="text-label-13 font-medium text-gray-1000 tabular-nums" id="sql-rows-title">
            {t("workbench.rows", { n: run.table.rows.length })}
          </h2>
          <ResultTable {...run.table} id="sql-result" caption={t("workbench.sql.generated")} />
        </section>
      )}
    </div>
  )
}
