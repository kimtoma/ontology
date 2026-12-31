import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Database, FileText, Hammer, Loader2, Plus, Trash2 } from "lucide-react"
import { useState, type FormEvent, type MouseEvent } from "react"
import { useSearchParams } from "react-router"
import { toast } from "sonner"

import { EmptyState, ErrorState } from "@/components/empty-state"
import { PageHeader } from "@/components/page-header"
import { GradeChip } from "@/components/grade-chip"
import { KindBadge } from "@/components/kind-badge"
import { RunSheet } from "@/components/run-sheet"
import { DetectedHigher, GradeCheckbox, GradeSelectionBar } from "@/components/source-grades"
import { SourceSheet } from "@/components/source-sheet"
import { StatusChip } from "@/components/status-chip"
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { isStaleUpward } from "@/hooks/use-confirm-grades"
import { keys, REVIEW_POLL_MS, useRuns, useSources, useStatus } from "@/hooks/queries"
import { api, errorMessage, type Run, type RunRequest, type Source, type SourceKind, SOURCE_NAME_RE } from "@/lib/api"
import { isActiveRun } from "@/lib/checklist"
import { ago, staleSources } from "@/lib/ops"
import { fmtBytes, fmtTime, KIND_LABEL, RUN_LABEL, sourceState } from "@/lib/labels"
import { cn } from "@/lib/utils"
import { fmtDate, t, tn, tx, useT, type MessageKey } from "@/i18n"
import { FilePreview, FolderCheck, type PickedName } from "@/components/file-preview"
import { Code } from "@/components/provider-card"
import { useCan } from "@/lib/auth"
import { useArchived, useLocked } from "@/lib/project"
import { RoleNotice } from "@/components/role-notice"
import {
  acceptList, classifyFile, extensionOf, extensionsByEngine, extLabel, isIgnoredName, KORDOC_INSTALL,
  type Family, type Formats,
} from "@/lib/formats"
import { toastError } from "@/lib/toast-error"

/** Server default of ONTOLOGY_UPLOAD_MAX_MB when /status has not answered yet. */
const DEFAULT_UPLOAD_MAX_MB = 200

/** The last (or running) run of a source; a click opens its run sheet. */
function LastRun({ s, onOpen }: { s: Source; onOpen: (runId: string) => void }) {
  const open = "rounded-sm text-left hover:underline focus-visible:focus-ring"
  if (s.active_run) {
    const id = s.active_run.id
    return (
      <button type="button" className={open} aria-label={t("sources.openRun", { id })} data-run={id} onClick={() => onOpen(id)}>
        <StatusChip status="running" label={t("sources.runRunning", { kind: RUN_LABEL[s.active_run.kind] ?? s.active_run.kind })} />
      </button>
    )
  }
  if (!s.last_run) return <span className="text-muted-foreground">-</span>
  const id = s.last_run.id
  return (
    <button type="button" className={cn(open, "flex flex-col gap-1")} aria-label={t("sources.openRun", { id })}
            data-run={id} onClick={() => onOpen(id)}>
      <span className="flex flex-wrap items-center gap-1.5">
        <span>{RUN_LABEL[s.last_run.kind] ?? s.last_run.kind}</span>
        <StatusChip status={s.last_run.status} />
      </span>
      <span className="text-xs text-muted-foreground tabular-nums">{fmtTime(s.last_run.finished_at)}</span>
    </button>
  )
}

/** "42s", "3m 05s", "1h 02m": how long a run took (or has been running). */
function runDuration(r: Run, now = Date.now()): string {
  if (!r.started_at) return "-"
  const end = r.finished_at ? new Date(r.finished_at).getTime() : isActiveRun(r) ? now : NaN
  const sec = Math.round((end - new Date(r.started_at).getTime()) / 1000)
  if (!Number.isFinite(sec) || sec < 0) return "-"
  const pad = (n: number) => String(n).padStart(2, "0")
  if (sec < 60) return `${sec}s`
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${pad(sec % 60)}s`
  return `${Math.floor(sec / 3600)}h ${pad(Math.floor((sec % 3600) / 60))}m`
}

/** The `Runs` tab: the recent build, apply and export runs, newest first; a row opens its sheet. */
function RunsList({ onOpen }: { onOpen: (runId: string) => void }) {
  const t = useT()
  const { data: runs, isPending, error, refetch } = useRuns(30)
  if (error) return <ErrorState error={error} onRetry={() => refetch()} />
  if (isPending) return <Skeleton className="h-48 w-full" />
  if (!runs.length) return <EmptyState icon={Hammer} title={t("sources.runs.empty")} hint={t("sources.runs.empty.hint")} />
  return (
    <Card className="py-0">
      <CardContent className="px-0">
        <Table id="runs-table">
          <TableHeader>
            <TableRow>
              <TableHead className="pl-4">{t("sources.runs.col.run")}</TableHead>
              <TableHead>{t("sources.runs.col.status")}</TableHead>
              <TableHead className="hidden text-right sm:table-cell">{t("sources.runs.col.duration")}</TableHead>
              <TableHead className="hidden pr-4 md:table-cell">{t("sources.runs.col.started")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {runs.map((r) => (
              <TableRow key={r.id} data-run={r.id} className="cursor-pointer" onClick={() => onOpen(r.id)}>
                <TableCell className="pl-4 whitespace-normal">
                  <button type="button" aria-label={t("sources.runs.open", { id: r.id })}
                          className="rounded-sm text-left font-medium hover:underline focus-visible:focus-ring"
                          onClick={(e) => { e.stopPropagation(); onOpen(r.id) }}>
                    {RUN_LABEL[r.kind] ?? r.kind}
                  </button>
                  <div className="text-xs break-all text-muted-foreground">
                    {r.source ?? t("sources.runs.allSources")} · <span className="text-label-12-mono">{r.id}</span>
                  </div>
                </TableCell>
                <TableCell><StatusChip status={r.status} /></TableCell>
                <TableCell className="hidden text-right tabular-nums sm:table-cell">{runDuration(r)}</TableCell>
                <TableCell className="hidden pr-4 text-muted-foreground tabular-nums md:table-cell">{fmtTime(r.started_at)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  )
}

/** A click on a row opens it, unless it landed on a control of its own (checkbox, button, link). */
const onOwnControl = (e: MouseEvent) => !!(e.target as HTMLElement).closest("button, a, input, label, [role=checkbox]")

export default function SourcesPage() {
  const t = useT()
  // read-only: an archived project, or a role without sources.write (viewer, reviewer)
  const canWrite = useCan("sources.write")
  const archived = useArchived() || !canWrite
  const { data: sources, isPending, error, refetch } = useSources()
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<Source | null>(null)
  const [runId, setRunId] = useState<string | null>(null)
  const [openName, setOpenName] = useState<string | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const canGradeRole = useCan("sources.grade")
  const canRunsStart = useCan("runs.start")
  const qc = useQueryClient()
  const [params, setParams] = useSearchParams()
  const tab = params.get("tab") === "runs" ? "runs" : "sources"
  const setTab = (v: string) => setParams((prev) => {
    const next = new URLSearchParams(prev)
    if (v === "runs") next.set("tab", "runs"); else next.delete("tab")
    return next
  }, { replace: true })
  // which sources changed since the last build (a failed check just means "build everything")
  const fresh = useQuery({ queryKey: keys.freshness, queryFn: () => api.freshness(), retry: false,
                           refetchInterval: REVIEW_POLL_MS })
  const stale = staleSources(fresh.data?.sources).filter((n) => (sources ?? []).some((s) => s.name === n))
  // when a build last read each source's data (not the same as the last run, which may have reused it)
  const readAt: Record<string, string> = {}
  for (const r of fresh.data?.sources ?? []) if (r.last_built_at) readAt[r.name] = r.last_built_at
  // only some changed, and something is built already: resume with just those
  const changedOnly = stale.length > 0 && stale.length < (sources ?? []).length && (sources ?? []).some((s) => s.built)
  const build = useMutation({
    mutationFn: (body: RunRequest) => api.startRun(body),
    onSuccess: ({ run_id }) => {
      setRunId(run_id)
      qc.invalidateQueries({ queryKey: keys.sources })
      qc.invalidateQueries({ queryKey: keys.runs })
    },
    onError: (e) => toastError(e, t("home.runFailed", { kind: RUN_LABEL.build }), { description: errorMessage(e) }),
  })
  const graded = (sources ?? []).some((s) => s.grade)
  // below the project's grade: the side panel (profile of the data) is not offered
  const locked = useLocked()
  const gradeArchived = useArchived()
  const canSelect = graded && canGradeRole && !gradeArchived
  // only names still in the list count as selected
  const picked = (sources ?? []).filter((s) => selected.has(s.name))
  const toggle = (name: string, on: boolean) =>
    setSelected((prev) => { const next = new Set(prev); if (on) next.add(name); else next.delete(name); return next })
  const building = build.isPending || (sources ?? []).some((s) => s.active_run?.kind === "build")

  return (
    <>
      <PageHeader
        title={t("sources.title")}
        description={tx("sources.description", {
          structured: <b key="s">{t("sources.description.structured")}</b>,
          documents: <b key="d">{t("sources.description.documents")}</b>,
          build: <b key="b">{t("sources.description.build")}</b>,
        })}
        actions={<>
          <Button variant={sources?.length ? "outline" : "default"} onClick={() => setAdding(true)} id="btn-new-source" disabled={archived}>
            <Plus aria-hidden /> {t("sources.add")}</Button>
          {!!sources?.length && (
            <Button id="btn-build" data-mode={changedOnly ? "changed" : "all"}
                    disabled={archived || !canRunsStart || building}
                    onClick={() => build.mutate(changedOnly ? { kind: "build", resume: true, sources: stale } : { kind: "build" })}>
              {building ? <Loader2 className="animate-spin" aria-hidden /> : <Hammer aria-hidden />}
              {building ? t("sources.building") : changedOnly ? t("sources.buildChanged") : t("sources.buildOntology")}
            </Button>
          )}
        </>}
      />
      <RoleNotice permission="sources.write" message="auth.notice.sources" />
      <Tabs value={tab} onValueChange={setTab} className="mb-6">
        <TabsList variant="line" id="sources-tabs" className="w-full justify-start">
          <TabsTrigger value="sources" className="flex-none">{t("sources.tab.sources")}</TabsTrigger>
          <TabsTrigger value="runs" className="flex-none">{t("sources.tab.runs")}</TabsTrigger>
        </TabsList>
      </Tabs>
      {tab === "runs" ? <RunsList onOpen={setRunId} />
        : error ? <ErrorState error={error} onRetry={() => refetch()} />
        : isPending ? <Skeleton className="h-48 w-full" />
        : !sources.length ? (
          <EmptyState icon={Database} title={t("sources.empty")}
                      hint={t("sources.empty.hint")}
                      action={<Button onClick={() => setAdding(true)} disabled={archived}><Plus aria-hidden /> {t("sources.add")}</Button>} />
        ) : (
          <>
            {canSelect && <GradeSelectionBar selected={picked} onClear={() => setSelected(new Set())} />}
            <Card className="py-0">
              <CardContent className="px-0">
                <Table id="sources-table">
                  <TableHeader>
                    <TableRow>
                      {canSelect && (
                        <TableHead className="w-10 pl-4">
                          <GradeCheckbox label={t("sources.grade.selectAll")}
                                         checked={picked.length === sources.length}
                                         indeterminate={picked.length > 0 && picked.length < sources.length}
                                         onChange={(on) => setSelected(on ? new Set(sources.map((s) => s.name)) : new Set())} />
                        </TableHead>
                      )}
                      <TableHead className={canSelect ? undefined : "pl-4"}>{t("sources.col.name")}</TableHead>
                      <TableHead>{t("sources.col.kind")}</TableHead>
                      {graded && <TableHead>{t("sources.col.grade")}</TableHead>}
                      <TableHead className="hidden lg:table-cell">{t("sources.col.location")}</TableHead>
                      <TableHead className="hidden md:table-cell">{t("sources.col.state")}</TableHead>
                      <TableHead className="hidden sm:table-cell">{t("sources.col.lastRun")}</TableHead>
                      <TableHead className="w-12 pr-4"><span className="sr-only">{t("sources.col.actions")}</span></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {sources.map((s) => (
                      <TableRow key={s.name} data-source={s.name} className={locked ? undefined : "cursor-pointer"}
                                onClick={(e) => { if (!locked && !onOwnControl(e)) setOpenName(s.name) }}>
                        {canSelect && (
                          <TableCell className="pl-4">
                            <GradeCheckbox label={t("sources.grade.select", { name: s.name })}
                                           checked={selected.has(s.name)} onChange={(on) => toggle(s.name, on)} />
                          </TableCell>
                        )}
                        <TableCell className={cn("max-w-48 whitespace-normal", !canSelect && "pl-4")}>
                          {!locked ? (
                            <button type="button" aria-label={t("sources.grade.open", { name: s.name })}
                                    onClick={() => setOpenName(s.name)}
                                    className="rounded-sm text-left font-medium break-all hover:underline focus-visible:focus-ring">
                              {s.name}
                            </button>
                          ) : <div className="font-medium break-all">{s.name}</div>}
                          {s.database && <div className="text-xs break-all text-muted-foreground">{s.database}</div>}
                          <div className="text-xs text-muted-foreground md:hidden">{sourceState(s)}</div>
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-col items-start gap-1">
                            <KindBadge kind={s.kind} />
                            <span className="text-xs text-muted-foreground">
                              {KIND_LABEL[s.kind]}{s.uploaded ? t("sources.uploaded") : ""}
                            </span>
                          </div>
                        </TableCell>
                        {graded && (
                          <TableCell>
                            {s.grade && (
                              <div className="flex flex-col items-start gap-1">
                                <GradeChip grade={s.grade} />
                                {!s.grade.confirmed && (
                                  <span className="text-xs text-muted-foreground">
                                    {s.grade.detected
                                      ? t("grade.detected", { label: t(`grade.${s.grade.detected}` as MessageKey) })
                                      : s.grade.findings.incomplete ? t("grade.notChecked") : t("grade.notBuilt")}
                                  </span>
                                )}
                                {isStaleUpward(s.grade.confirmed, s.grade.detected) && (
                                  <DetectedHigher detected={s.grade.detected!} />
                                )}
                              </div>
                            )}
                          </TableCell>
                        )}
                        <TableCell className="hidden max-w-72 lg:table-cell">
                          <span className="block truncate text-label-12-mono" title={s.locator}>{s.locator}</span>
                        </TableCell>
                        <TableCell className="hidden md:table-cell">
                          <div className="flex flex-col gap-1">
                            <span>{sourceState(s)}</span>
                            {/* the same read time the Overview shows for this source */}
                            {readAt[s.name] && (
                              <span className="text-xs text-muted-foreground" data-read
                                    title={t("fresh.lastBuilt.title", { date: fmtDate(readAt[s.name]) })}>
                                {t("fresh.lastBuilt", { ago: ago(readAt[s.name]) })}
                              </span>
                            )}
                          </div>
                        </TableCell>
                        <TableCell className="hidden sm:table-cell"><LastRun s={s} onOpen={setRunId} /></TableCell>
                        <TableCell className="pr-4 text-right">
                          <Button variant="ghost" size="icon" aria-label={t("sources.delete.aria", { name: s.name })}
                                  data-delete={s.name} disabled={!!s.active_run || archived}
                                  onClick={() => setRemoving(s)}>
                            <Trash2 aria-hidden />
                          </Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          </>
        )}
      <NewSourceDialog open={adding} onOpenChange={setAdding} />
      <RunSheet runId={runId} onClose={() => setRunId(null)} />
      <SourceSheet source={(sources ?? []).find((s) => s.name === openName) ?? null} onClose={() => setOpenName(null)} />
      <DeleteSourceDialog key={removing?.name ?? ""} source={removing} onClose={() => setRemoving(null)} />
    </>
  )
}

type Mode = "upload" | "path" | "database"

/** What the add dialog sends: an upload (files/documents) or a locator (path or DB URL). */
function sourceRequest(family: Family, mode: Mode): { kind: SourceKind; upload: boolean } {
  if (family === "documents") return { kind: "documents", upload: mode === "upload" }
  if (mode === "database") return { kind: "database", upload: false }
  return { kind: "files", upload: mode === "upload" }
}

export function NewSourceDialog({ open, onOpenChange }: {
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const t = useT()
  const qc = useQueryClient()
  const [name, setName] = useState("")
  const [family, setFamily] = useState<Family>("structured")
  const [mode, setMode] = useState<Mode>("upload")
  const [files, setFiles] = useState<File[]>([])
  const [locator, setLocator] = useState("")
  const [recursive, setRecursive] = useState(false)
  const [error, setError] = useState("")
  const effectiveMode: Mode = family === "documents" && mode === "database" ? "upload" : mode
  const { kind, upload } = sourceRequest(family, effectiveMode)

  const reset = () => {
    setName(""); setFamily("structured"); setMode("upload"); setFiles([]); setLocator("")
    setRecursive(false); setError(""); setChecked([])
  }

  const status = useStatus()
  const limitMb = status.data?.upload_max_mb ?? DEFAULT_UPLOAD_MAX_MB
  const kordoc = status.data?.kordoc_available
  const ocr = status.data?.ocr_ready
  const formats = status.data?.formats
  const [checked, setChecked] = useState<PickedName[]>([])
  const engines = { kordoc: !!kordoc, ocr: !!ocr }
  const fileChecks = files.map((f) => classifyFile(f.name, f.size, family, formats, engines))
  const locatorName = locator.trim()
  const pathChecks = (checked.length ? checked.filter((n) => !isIgnoredName(n.name))
    : effectiveMode === "path" && extensionOf(locatorName) ? [{ name: locatorName.split(/[\\/]/).pop()!, size: null }]
    : []).map((n) => classifyFile(n.name, n.size, family, formats, engines))
  const unsupported = fileChecks.filter((c) => c.state === "unsupported")
  const totalBytes = files.reduce((sum, f) => sum + f.size, 0)
  const tooLarge = totalBytes > limitMb * 1024 * 1024
  // the server refuses "__" and a leading/trailing "_" in a new structured source name
  const nameBad = family === "structured" && name.trim() !== "" && !SOURCE_NAME_RE.test(name.trim())

  const add = useMutation({
    mutationFn: () => {
      if (upload) {
        if (!files.length) throw new Error(t("sources.err.noFiles"))
        if (unsupported.length) {
          throw new Error(tn("sources.err.unsupported", unsupported.length, { names: unsupported.map((c) => c.name).join(", ") }))
        }
        if (tooLarge) {
          throw new Error(t("sources.err.tooLarge", { size: fmtBytes(totalBytes), mb: limitMb }))
        }
        return api.addSourceUpload(name.trim(), kind as "files" | "documents", files)
      }
      return api.addSourceLocator({ name: name.trim(), kind, locator: locator.trim(), recursive })
    },
    onSuccess: (s) => {
      toast.success(t("sources.added", { name: s.name }), { description: t("sources.added.next") })
      qc.invalidateQueries({ queryKey: keys.sources })
      onOpenChange(false)
      reset()
    },
    onError: (e) => setError(errorMessage(e)),
  })

  const submit = (ev: FormEvent) => {
    ev.preventDefault()
    setError("")
    if (nameBad) return
    add.mutate()
  }

  return (
    <Dialog open={open} onOpenChange={(o) => { onOpenChange(o); if (!o) reset() }}>
      <DialogContent className="max-h-[92svh] overflow-y-auto sm:max-w-lg">
        <form onSubmit={submit} className="grid min-w-0 gap-4" id="form-source">
          <DialogHeader>
            <DialogTitle>{t("sources.dialog.title")}</DialogTitle>
            <DialogDescription>{t("sources.dialog.description")}</DialogDescription>
          </DialogHeader>
          <div className="grid gap-2">
            <Label>{t("sources.dialog.kind")}</Label>
            <Tabs value={family} onValueChange={(v) => { setFamily(v as Family); setChecked([]) }}>
              <TabsList className="w-full" id="source-kind">
                <TabsTrigger value="structured" data-family="structured"><Database aria-hidden /> {t("family.structured")}</TabsTrigger>
                <TabsTrigger value="documents" data-family="documents"><FileText aria-hidden /> {t("family.documents")}</TabsTrigger>
              </TabsList>
            </Tabs>
            <FormatHint family={family} formats={formats} kordoc={!!kordoc} ocr={!!ocr} />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="source-name">{t("sources.dialog.name")}</Label>
            <Input id="source-name" required value={name} onChange={(e) => setName(e.target.value)}
                   pattern={family === "documents" ? "[a-z0-9][a-z0-9_\\-]*" : "[a-z0-9]+(_[a-z0-9]+)*"} autoComplete="off"
                   aria-invalid={nameBad || undefined} aria-describedby={nameBad ? "source-name-hint" : undefined}
                   placeholder={family === "documents" ? t("sources.dialog.name.docs") : t("sources.dialog.name.structured")} />
            {nameBad && <p id="source-name-hint" className="text-label-12 text-destructive">{t("sources.dialog.name.invalid")}</p>}
          </div>
          <div className="grid gap-2">
            <Label>{t("sources.dialog.from")}</Label>
            <Tabs value={effectiveMode} onValueChange={(v) => setMode(v as Mode)}>
              <TabsList className="w-full">
                <TabsTrigger value="upload">{t("sources.dialog.upload")}</TabsTrigger>
                <TabsTrigger value="path">{t("sources.dialog.folder")}</TabsTrigger>
                {family === "structured" && <TabsTrigger value="database">{t("sources.dialog.db")}</TabsTrigger>}
              </TabsList>
            </Tabs>
          </div>
          {upload ? (
            <div className="grid gap-2">
              <Label htmlFor="source-files">{t("sources.dialog.files")}</Label>
              <Input id="source-files" type="file" multiple accept={acceptList(formats, family) || undefined}
                     onChange={(e) => setFiles([...(e.target.files ?? [])])} />
              <p className={tooLarge ? "text-xs text-destructive" : "text-xs text-muted-foreground"}
                 id="upload-limit">
                {files.length > 0 && t("sources.dialog.selected", { n: files.length, size: fmtBytes(totalBytes) })}
                {t("sources.dialog.limit", { mb: limitMb })}
              </p>
              <FilePreview checks={fileChecks} />
              {unsupported.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 text-xs text-destructive" role="alert" id="unsupported-files">
                  <span className="min-w-0 flex-1">{t("sources.dialog.refuses")}</span>
                  <Button type="button" size="sm" variant="outline"
                          onClick={() => setFiles(files.filter((f) => classifyFile(f.name, f.size, family, formats, engines).state !== "unsupported"))}>
                    {t("sources.dialog.removeUnsupported", { n: unsupported.length })}
                  </Button>
                </div>
              )}
            </div>
          ) : (
            <>
              <div className="grid gap-2">
                <Label htmlFor="source-locator">{effectiveMode === "database" ? t("sources.dialog.dbUrl") : t("sources.dialog.serverFolder")}</Label>
                <Input id="source-locator" required value={locator}
                       onChange={(e) => setLocator(e.target.value)} autoComplete="off"
                       className="text-label-12-mono"
                       placeholder={effectiveMode === "database" ? "postgresql://user:pass@host:5432/db"
                         : "/absolute/path/to/folder"} />
                {effectiveMode === "path" && (
                  <p className="text-xs text-muted-foreground">{t("sources.dialog.serverFolder.hint")}</p>
                )}
              </div>
              {effectiveMode === "path" && (
                <>
                  <div className="flex items-center gap-2">
                    <Switch id="source-recursive" checked={recursive} onCheckedChange={setRecursive} />
                    <Label htmlFor="source-recursive">{t("sources.dialog.recursive")}</Label>
                  </div>
                  <FolderCheck recursive={recursive} onNames={setChecked} />
                  <FilePreview checks={pathChecks} />
                </>
              )}
            </>
          )}
          {error && <p role="alert" className="text-sm break-words text-destructive">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => { onOpenChange(false); reset() }}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={add.isPending || (upload && (tooLarge || unsupported.length > 0))}>
              {add.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {add.isPending ? t("sources.dialog.adding") : t("sources.dialog.add")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** What a *family* source reads, from `/api/status.formats`, with the install command for
    the engines that are missing. */
function FormatHint({ family, formats, kordoc, ocr }: {
  family: Family
  formats: Formats | undefined
  kordoc: boolean
  ocr: boolean
}) {
  const t = useT()
  const by = extensionsByEngine(formats, family)
  if (!formats) return <p className="text-xs text-muted-foreground" id="source-kind-hint">{t("sources.hint.checking")}</p>
  if (family === "structured") {
    return (
      <p className="text-xs text-muted-foreground" id="source-kind-hint">
        {t("sources.hint.tables", { exts: extLabel(by.native) })}
      </p>
    )
  }
  return (
    <div className="grid gap-1 text-xs text-muted-foreground" id="source-kind-hint">
      <p>{t("sources.hint.native", { exts: extLabel(by.native) })}</p>
      <p>
        {t(kordoc ? "sources.hint.kordocInstalled" : "sources.hint.kordoc", { exts: extLabel(by.kordoc) })}
        {!kordoc && tx("sources.hint.kordocNeeded", { cmd: <Code key="cmd">{KORDOC_INSTALL}</Code> })}
      </p>
      <p>
        {t(kordoc && ocr ? "sources.hint.imagesReady" : "sources.hint.images", { exts: extLabel(by["kordoc-ocr"]) })}
        {kordoc && !ocr && tx("sources.hint.ocrMissing", { cmd: <Code key="cmd">{KORDOC_INSTALL}</Code> })}
        {!kordoc && tx("sources.hint.imagesNeedKordoc", { cmd: <Code key="cmd">{KORDOC_INSTALL}</Code> })}
      </p>
    </div>
  )
}

function DeleteSourceDialog({ source, onClose }: { source: Source | null; onClose: () => void }) {
  const t = useT()
  const qc = useQueryClient()
  const [dropDb, setDropDb] = useState(false)
  const remove = useMutation({
    mutationFn: (s: Source) => api.deleteSource(s.name, s.kind === "files" && dropDb),
    onSuccess: (r) => {
      toast.success(t("sources.delete.ok", { name: r.removed }), {
        description: r.messages.length ? r.messages.join(" · ") : t("sources.delete.rebuild"),
      })
      setDropDb(false)  // a prop-driven close fires no onOpenChange
      onClose()
    },
    onError: (e) => toastError(e, t("sources.delete.failed"), { description: errorMessage(e) }),
    onSettled: () => qc.invalidateQueries({ queryKey: keys.sources }),
  })
  const what = source?.kind === "documents" ? t("sources.delete.what.docs") : t("sources.delete.what.files")
  return (
    <AlertDialog open={!!source} onOpenChange={(o) => { if (!o && !remove.isPending) { onClose(); setDropDb(false) } }}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{t("sources.delete.title", { name: source?.name })}</AlertDialogTitle>
          <AlertDialogDescription>
            {t("sources.delete.body", { what })}
            {remove.isPending && t("sources.delete.wait")}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {source?.kind === "files" && (
          <div className="flex items-start gap-3 rounded-md border p-3">
            <Switch id="drop-db" checked={dropDb} onCheckedChange={setDropDb} />
            <Label htmlFor="drop-db" className="grid gap-1 leading-snug">
              <span>{t("sources.delete.dropDb")}</span>
              <span className="text-label-12-mono font-normal break-all text-muted-foreground">{source.database}</span>
            </Label>
          </div>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={remove.isPending}>{t("common.cancel")}</AlertDialogCancel>
          <Button variant="destructive" disabled={remove.isPending}
                  onClick={() => source && remove.mutate(source)}>
            {remove.isPending && <Loader2 className="animate-spin" aria-hidden />}
            {remove.isPending ? t("sources.delete.deleting") : t("sources.delete.button")}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
