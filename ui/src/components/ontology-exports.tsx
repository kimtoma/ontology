import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Check, Copy, Download, PackageOpen, Upload } from "lucide-react"
import { useEffect, useState } from "react"
import { toast } from "sonner"

import { EmptyState, ErrorState } from "@/components/empty-state"
import { Button } from "@/components/ui/button"
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { keys, retryServerErrors, useExports } from "@/hooks/queries"
import { fmtDate, useT } from "@/i18n"
import { api, errorMessage, type ExportEntry } from "@/lib/api"
import { useCan } from "@/lib/auth"
import { fmtBytes } from "@/lib/labels"
import { useArchived } from "@/lib/project"
import { cn } from "@/lib/utils"
import { toastError } from "@/lib/toast-error"

/** Files read as text in the preview well; anything else is offered as a download only. */
const TEXT_RE = /\.(ttl|jsonld|json|graphml|html?|md|txt|csv|ya?ml|nt|owl|rdf|xml|sql)$/i
/** The preview shows this much of a file; the rest is in the download. */
const PREVIEW_BYTES = 200 * 1024
/** Shown first when an export opens: the formats people come for. */
const PREFERRED = [/\.ttl$/i, /\.jsonld$/i, /\.graphml$/i, /\.json$/i, /\.html?$/i]

function firstFile(entry: ExportEntry): string | null {
  for (const re of PREFERRED) {
    const hit = entry.files.find((f) => re.test(f.name) && !f.name.includes("/"))
      ?? entry.files.find((f) => re.test(f.name))
    if (hit) return hit.name
  }
  return entry.files[0]?.name ?? null
}

/** The exported bundles: pick a revision, browse its files (.ttl, .jsonld, .graphml, .json,
    .html), read one in a mono well, copy it, download it or the whole folder as a zip, and
    export the revision the page shows. */
export function OntologyExports({ revision }: {
  /** the revision the page shows (the one "Export revision" exports); null = none yet */
  revision: number | null
}) {
  const t = useT()
  const qc = useQueryClient()
  const exportsQ = useExports()
  const canStart = useCan("runs.start")
  const archived = useArchived()
  const [dir, setDir] = useState<string | null>(null)
  const [path, setPath] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [runId, setRunId] = useState<string | null>(null)

  const run = useQuery({
    queryKey: keys.run(runId ?? ""), queryFn: () => api.run(runId as string), enabled: !!runId,
    refetchInterval: (q) => (q.state.data && !["pending", "queued", "running"].includes(q.state.data.status) ? false : 1500),
  })
  const runStatus = run.data?.status
  useEffect(() => {
    if (!runId || !runStatus || ["pending", "queued", "running"].includes(runStatus)) return
    setRunId(null)
    qc.invalidateQueries({ queryKey: keys.exports })
    qc.invalidateQueries({ queryKey: keys.runs })
    if (runStatus === "failed" || runStatus === "cancelled") {
      toast.error(t("ontology.exports.failed"), { description: run.data?.error ?? undefined })
    } else if (revision) {
      setDir(null)
      setPath(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId, runStatus])
  const start = useMutation({
    mutationFn: () => api.startRun({ kind: "export", revision }),
    onSuccess: ({ run_id }) => { setRunId(run_id); qc.invalidateQueries({ queryKey: keys.runs }) },
    onError: (e) => toastError(e, t("ontology.exports.failed"), { description: errorMessage(e) }),
  })
  const exporting = start.isPending || !!runId

  const list = exportsQ.data ?? []
  // the export of the revision the page shows, else the newest one
  const entry = list.find((e) => e.dir === dir) ?? list.find((e) => e.revision === revision) ?? list[0] ?? null
  const file = entry ? (entry.files.find((f) => f.name === path)?.name ?? firstFile(entry)) : null
  const previewable = !!file && TEXT_RE.test(file)
  const content = useQuery({
    queryKey: [...keys.exports, "file", entry?.dir ?? "", file ?? ""],
    queryFn: () => api.exportFile(entry!.dir, file!),
    enabled: !!entry && previewable, retry: retryServerErrors, staleTime: 60_000,
  })
  const text = content.data ?? ""
  const truncated = text.length > PREVIEW_BYTES
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      toast.error(t("connect.copyFailed"))
    }
  }
  const exportButton = revision != null && canStart && !archived && (
    <Button size="sm" variant={list.length ? "outline" : "default"} id="btn-export-revision" disabled={exporting}
            onClick={() => start.mutate()}>
      <Upload aria-hidden /> {exporting ? t("ontology.exports.running") : t("ontology.exports.run")}
    </Button>
  )

  if (exportsQ.error) return <ErrorState error={exportsQ.error} onRetry={() => exportsQ.refetch()} />
  if (!exportsQ.data) {
    return (
      <div className="space-y-4" id="ontology-exports" data-loading aria-busy aria-hidden>
        <Skeleton className="h-8 w-72" />
        <Skeleton className="h-96 rounded-lg" />
      </div>
    )
  }
  if (!entry) {
    return (
      <div id="ontology-exports">
        <EmptyState icon={PackageOpen} title={t("ontology.exports.empty.title")} hint={t("ontology.exports.empty.hint")}
                    action={exportButton || undefined} />
      </div>
    )
  }
  return (
    <div className="space-y-4" id="ontology-exports" data-dir={entry.dir}>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <Select value={entry.dir} onValueChange={(v) => { setDir(v); setPath(null) }}>
          <SelectTrigger aria-label={t("ontology.exports.selectRevision")} id="export-select" className="w-full sm:w-72">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {list.map((e) => (
              <SelectItem key={e.dir} value={e.dir} data-export={e.dir}>
                <span className="tabular-nums">{e.dir} · {fmtDate(e.created_at)}</span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <div className="flex flex-wrap gap-2">
          {exportButton}
          <Button asChild size="sm">
            <a href={api.exportZipUrl(entry.dir)} download id="btn-export-zip">
              <Download aria-hidden /> {t("ontology.exports.downloadZip")}
            </a>
          </Button>
        </div>
      </div>
      <div className="grid min-w-0 overflow-hidden rounded-lg bg-background-100 shadow-border md:grid-cols-[16rem_minmax(0,1fr)]">
        <nav aria-label={t("ontology.exports.files")} className="max-h-64 min-w-0 overflow-y-auto border-b border-gray-400 md:max-h-[34rem] md:border-r md:border-b-0">
          <ul className="divide-y divide-gray-400" id="export-files">
            {entry.files.map((f) => {
              const on = f.name === file
              return (
                <li key={f.name} className="min-w-0">
                  <button type="button" data-file={f.name} aria-current={on ? "true" : undefined}
                          onClick={() => setPath(f.name)}
                          className={cn("flex w-full min-w-0 items-baseline justify-between gap-3 px-4 py-2 text-left transition-colors outline-none hover:bg-gray-alpha-100 focus-visible:focus-ring",
                                        on && "bg-gray-alpha-100")}>
                    <span className={cn("min-w-0 text-label-13-mono break-all", on ? "text-gray-1000" : "text-gray-900")}>{f.name}</span>
                    <span className="shrink-0 text-label-12 text-gray-900 tabular-nums">{fmtBytes(f.bytes)}</span>
                  </button>
                </li>
              )
            })}
          </ul>
        </nav>
        <div className="flex min-w-0 flex-col" id="export-preview" data-file={file ?? ""}>
          {file ? (
            <>
              <div className="flex min-w-0 items-center justify-between gap-2 border-b border-gray-400 px-4 py-2">
                <span className="min-w-0 truncate text-label-13-mono text-gray-1000">{file}</span>
                <div className="flex shrink-0 gap-2">
                  {previewable && (
                    <Button type="button" size="sm" variant="outline" id="btn-export-copy" disabled={!content.data} onClick={copy}>
                      {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
                      <span aria-live="polite">{copied ? t("ontology.exports.copied") : t("ontology.exports.copy")}</span>
                    </Button>
                  )}
                  <Button asChild size="sm" variant="outline">
                    <a href={api.exportFileUrl(entry.dir, file)} download id="btn-export-file">
                      <Download aria-hidden /> {t("ontology.exports.downloadFile")}
                    </a>
                  </Button>
                </div>
              </div>
              {!previewable ? (
                <p className="p-4 text-copy-14 text-gray-900">{t("ontology.exports.noPreview")}</p>
              ) : content.error ? (
                <div className="p-4"><ErrorState error={content.error} onRetry={() => content.refetch()} /></div>
              ) : content.data === undefined ? (
                <div className="grid gap-2 p-4" aria-busy aria-hidden>
                  {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-4" style={{ width: `${90 - i * 12}%` }} />)}
                </div>
              ) : (
                <>
                  <pre className="max-h-[30rem] min-w-0 flex-1 overflow-auto bg-background-200 p-4 text-copy-13-mono text-gray-1000"
                       tabIndex={0} id="export-content">{truncated ? text.slice(0, PREVIEW_BYTES) : text}</pre>
                  {truncated && (
                    <p className="border-t border-gray-400 px-4 py-2 text-label-12 text-gray-900 tabular-nums">
                      {t("ontology.exports.truncated", { kb: PREVIEW_BYTES / 1024 })}
                    </p>
                  )}
                </>
              )}
            </>
          ) : (
            <p className="p-4 text-copy-14 text-gray-900">{t("ontology.exports.previewEmpty")}</p>
          )}
        </div>
      </div>
    </div>
  )
}
