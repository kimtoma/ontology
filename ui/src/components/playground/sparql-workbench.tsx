/* Workbench · SPARQL: a read-only query on the latest snapshot's graph
   (`POST /playground/sparql`), with the service's own example queries. */

import { useMutation } from "@tanstack/react-query"
import { Loader2, Play } from "lucide-react"
import { useState, type FormEvent } from "react"

import { CopyButton } from "@/components/copy-field"
import { ResultTable } from "@/components/playground/result-table"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { useSparqlExamples } from "@/hooks/queries"
import { fmtNumber, useLang, useT } from "@/i18n"
import { api, errorMessage } from "@/lib/api"
import { cn } from "@/lib/utils"

const SAMPLE_QUERY = "SELECT ?concept ?label WHERE { ?concept rdfs:label ?label } LIMIT 20"

export function SparqlWorkbench({ initialQuery = "", onQuery }: { initialQuery?: string; onQuery?: (q: string) => void }) {
  const t = useT()
  const [lang] = useLang()
  const examples = useSparqlExamples(lang)
  const [query, setQuery] = useState(initialQuery)
  const [picked, setPicked] = useState<string | null>(null)
  const run = useMutation({ mutationFn: (q: string) => api.playgroundSparql({ query: q }) })
  const start = (raw: string) => {
    const q = raw.trim()
    if (!q || run.isPending) return
    onQuery?.(q)
    run.mutate(q)
  }
  const submit = (e: FormEvent) => { e.preventDefault(); start(query) }
  const r = run.data
  return (
    <div className="grid gap-6" id="workbench-sparql">
      <form onSubmit={submit} className="grid gap-3 rounded-lg bg-background-100 p-6 shadow-border">
        <label htmlFor="sparql-query" className="text-label-13 font-medium text-gray-1000">{t("workbench.sparql.label")}</label>
        <Textarea id="sparql-query" value={query} rows={8} spellCheck={false} maxLength={20000}
                  placeholder={SAMPLE_QUERY} className="min-h-44 font-mono text-label-13-mono"
                  onChange={(e) => { setQuery(e.target.value); setPicked(null) }}
                  onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); start(query) } }} />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-label-12 text-gray-900">{t("workbench.sparql.hint")}</p>
          <Button type="submit" size="sm" disabled={!query.trim() || run.isPending} id="btn-sparql-run">
            {run.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />} {t("workbench.run")}
          </Button>
        </div>
        {(examples.data?.length ?? 0) > 0 && (
          <div className="grid gap-2 border-t border-gray-400 pt-4">
            <p className="text-label-12 text-gray-900">{t("workbench.sparql.examples")}</p>
            <ul className="flex flex-wrap gap-x-4 gap-y-1.5" id="sparql-examples">
              {examples.data!.map((ex) => (
                <li key={ex.id}>
                  <button type="button" title={ex.description} data-sparql-example={ex.id} aria-pressed={picked === ex.id}
                          onClick={() => { setQuery(ex.query); setPicked(ex.id) }}
                          className={cn("rounded-sm text-label-13 underline-offset-4 outline-none hover:underline focus-visible:focus-ring",
                                        picked === ex.id ? "font-medium text-gray-1000 underline" : "text-gray-900 hover:text-gray-1000")}>
                    {ex.title}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </form>

      {run.isError && <p role="alert" className="text-copy-13 break-words text-destructive" id="sparql-error">{errorMessage(run.error)}</p>}

      {r && !run.isPending && (
        <section className="grid gap-2" aria-labelledby="sparql-result-title" data-sparql-type={r.type}>
          <h2 className="flex flex-wrap items-baseline gap-x-3 text-label-13 font-medium text-gray-1000 tabular-nums" id="sparql-result-title">
            <span>{r.type}</span>
            <span className="font-normal text-gray-900">
              {/* a graph result counts its own triples (`total`); `triples` is the whole ontology's */}
              {r.turtle != null ? t("workbench.sparql.triples", { n: fmtNumber(r.total) }) : r.boolean == null && t("workbench.rows", { n: r.total })}
              {r.truncated && ` · ${t("workbench.sparql.truncated", { n: fmtNumber(r.turtle != null ? r.total : r.rows.length) })}`}
              {` · r${r.revision}`}
            </span>
          </h2>
          {r.boolean != null ? (
            <p className="text-heading-20 text-gray-1000" id="sparql-boolean">{String(r.boolean)}</p>
          ) : r.turtle != null ? (
            <div className="grid gap-2">
              <div className="flex justify-end"><CopyButton text={r.turtle} what="Turtle" /></div>
              <pre className="max-h-[28rem] overflow-auto rounded-md bg-background-100 p-4 font-mono text-label-13-mono whitespace-pre-wrap text-gray-1000 shadow-border"
                   id="sparql-turtle">{r.turtle}</pre>
            </div>
          ) : <ResultTable columns={r.columns} rows={r.rows} id="sparql-result" caption={r.type} />}
        </section>
      )}
    </div>
  )
}
