/* Projects (`/projects`): every project with its latest revision, sources and last build;
   open, edit (name, slug, description), archive and unarchive. */

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Archive, ArchiveRestore, ArrowRight, FolderKanban, Loader2, Lock, MoreHorizontal, Pencil, Plus, Trash2, Users } from "lucide-react"
import { useRef, useState } from "react"
import { Link } from "react-router"
import { toast } from "sonner"

import { EmptyState, ErrorState } from "@/components/empty-state"
import { PageHeader } from "@/components/page-header"
import { DeleteImpactPanel } from "@/components/project-delete-impact"
import { EditProjectDialog, NewProjectDialog } from "@/components/project-dialogs"
import { StatusChip } from "@/components/status-chip"
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { keys, useProjects } from "@/hooks/queries"
import { fmtDate, fmtNumber, useT, type MessageKey } from "@/i18n"
import { api, type Project, type ProjectList } from "@/lib/api"
import { allows, roleLabel, useAccounts, useCan, useMe } from "@/lib/auth"
import { homeSlug, LAST_PROJECT_KEY, lastProject, projectErrorMessage, projectName, projectPath, publishStatus, rememberProject } from "@/lib/project"
import { cn } from "@/lib/utils"
import { toastError } from "@/lib/toast-error"

/** One labelled figure of a project row; *wrap* lets a longer value (the revision with its date)
    take a second line instead of being cut. */
function Stat({ label, wrap, children }: { label: string; wrap?: boolean; children: React.ReactNode }) {
  return (
    <div className="grid min-w-0 content-start gap-0.5">
      <span className="text-xs text-muted-foreground">{label}</span>
      <span className={cn("text-sm tabular-nums", wrap ? "break-words" : "truncate")}>{children}</span>
    </div>
  )
}

function ProjectRow({ p, onEdit, onArchive, onDelete }: {
  p: Project; onEdit: (p: Project) => void; onArchive: (p: Project) => void; onDelete: (p: Project) => void
}) {
  const t = useT()
  const me = useMe()
  const accounts = me.auth === "accounts"
  const manage = allows(me, "project.manage", p.slug, p.permissions)
  const members = accounts && allows(me, "members.manage", p.slug, p.permissions)
  const canDelete = useCan("project.delete") && p.archived
  return (
    <Card className={cn("grid gap-4 p-4 md:grid-cols-[minmax(0,1.4fr)_minmax(0,2fr)_18rem] md:items-center lg:col-span-3 lg:grid-cols-subgrid",
                        p.archived && "bg-muted/40")}
          data-project-row={p.slug} data-archived={p.archived || undefined}>
      <div className="grid min-w-0 gap-1">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <Link to={projectPath(p.slug, "/")}
                className={cn("truncate font-semibold hover:underline", p.archived && "text-muted-foreground")}>
            {projectName(p)}
          </Link>
          {p.default && <Badge variant="secondary">{t("projects.default")}</Badge>}
          {p.active && <Badge variant="outline" className="border-blue-400 bg-blue-100 text-blue-900" data-badge="active">
            <Loader2 className="animate-spin" aria-hidden /> {t("projects.active")}
          </Badge>}
          {p.locked && p.grade && (
            <Badge variant="outline" className="border-red-400 bg-red-100 text-red-900" data-badge="locked">
              <Lock aria-hidden /> {t("clearance.locked", { grade: t(`grade.${p.grade}` as MessageKey) })}
            </Badge>
          )}
          {p.archived && <Badge variant="outline" className="border-amber-400 bg-amber-100 text-amber-900" data-badge="archived">
            <Archive aria-hidden /> {t("projects.archived")}
          </Badge>}
        </div>
        <span className="truncate text-label-12-mono text-muted-foreground">{p.slug}</span>
        {p.description && <p className="text-sm break-words text-muted-foreground" data-project-description>{p.description}</p>}
      </div>
      <div className={cn("grid gap-3", accounts ? "grid-cols-2 sm:grid-cols-4 lg:grid-cols-2 xl:grid-cols-4" : "grid-cols-3")}>
        {accounts && (
          <Stat label={t("projects.col.role")}>
            <span data-role={me.is_admin ? "admin" : p.role}>{roleLabel(me.is_admin ? "admin" : p.role)}</span>
          </Stat>
        )}
        <Stat label={t("projects.col.revision")} wrap>
          {p.latest_revision
            ? <span className="grid gap-0.5" data-project-revision>
                <span>{publishStatus(p) ?? `r${p.latest_revision}`}</span>
                <time dateTime={p.latest_revision_at ?? undefined} className="text-xs whitespace-nowrap text-muted-foreground">{fmtDate(p.latest_revision_at)}</time>
              </span>
            : <span className="text-muted-foreground">{t("projects.notBuilt")}</span>}
        </Stat>
        <Stat label={t("projects.col.sources")}>{fmtNumber(p.sources)}</Stat>
        <Stat label={t("projects.col.lastBuild")}>
          {p.last_build ? <StatusChip status={p.last_build.status} /> : <span className="text-muted-foreground">—</span>}
        </Stat>
      </div>
      <div className="flex flex-wrap items-center gap-1 md:justify-end lg:flex-nowrap">
        <Button size="sm" variant="outline" asChild>
          <Link to={projectPath(p.slug, "/")} data-action="open"
                aria-label={t("projects.open.aria", { name: projectName(p) })}>
            {t("projects.open")} <ArrowRight aria-hidden />
          </Link>
        </Button>
        {members && (
          <Button variant="ghost" size="sm" asChild>
            <Link to={projectPath(p.slug, "/governance?tab=members")} data-action="members"
                  aria-label={t("projects.members.aria", { name: projectName(p) })}>
              <Users aria-hidden /> {t("projects.members")}
            </Link>
          </Button>
        )}
        {manage && (
          <Button variant="ghost" size="sm" onClick={() => onEdit(p)} data-action="edit"
                  aria-label={t("projects.edit.aria", { name: projectName(p) })}>
            <Pencil aria-hidden /> {t("projects.edit")}
          </Button>
        )}
        {(manage || canDelete) && (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="sm" data-project-actions={p.slug}
                      aria-label={t("projects.more.aria", { name: projectName(p) })}>
                <MoreHorizontal aria-hidden />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {manage && (
                <DropdownMenuItem disabled={p.default} onSelect={() => onArchive(p)}
                                  data-action={p.archived ? "unarchive" : "archive"}>
                  {p.archived ? <ArchiveRestore aria-hidden /> : <Archive aria-hidden />}
                  <span className="grid">
                    {p.archived ? t("projects.unarchive") : t("projects.archive")}
                    {p.default && <span className="block text-xs text-muted-foreground">{t("projects.archive.defaultHint")}</span>}
                  </span>
                </DropdownMenuItem>
              )}
              {manage && canDelete && <DropdownMenuSeparator />}
              {canDelete && (
                <DropdownMenuItem variant="destructive" onSelect={() => onDelete(p)} data-action="delete">
                  <Trash2 aria-hidden /> {t("projects.delete")}
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
      </div>
    </Card>
  )
}

/** Hand focus back to the project's More trigger (the menu item that opened the dialog is gone). */
function restoreFocus(ref: { current: HTMLElement | null }, e: Event) {
  const el = ref.current
  if (el?.isConnected) { e.preventDefault(); el.focus() }
}

function DeleteProjectDialog({ project, onClose, returnFocus }: {
  project: Project | null; onClose: () => void; returnFocus: { current: HTMLElement | null }
}) {
  const t = useT()
  const qc = useQueryClient()
  const [typed, setTyped] = useState("")
  const remove = useMutation({
    mutationFn: (p: Project) => api.projects.delete(p.slug),
    onSuccess: (r, p) => {
      toast.success(t("projects.deleted.done", { name: projectName(p) }), {
        description: t("projects.deleted.detail", { sources: r.sources, revisions: r.revisions }),
      })
      qc.removeQueries({ queryKey: ["p", p.slug] })
      qc.invalidateQueries({ queryKey: keys.projects })
      if (lastProject() === p.slug) {
        const left = qc.getQueryData<ProjectList>(keys.projects)
        const next = left ? homeSlug({ ...left, projects: left.projects.filter((x) => x.slug !== p.slug) }) : null
        try { if (next) rememberProject(next); else localStorage.removeItem(LAST_PROJECT_KEY) } catch { /* private mode */ }
      }
      setTyped("")  // a prop-driven close fires no onOpenChange
      onClose()
    },
    onError: (e) => {
      // a partial remove_failed already dropped some sources: refresh the counts
      qc.invalidateQueries({ queryKey: keys.projects })
      toastError(e, t("projects.deleteFailed"), { description: projectErrorMessage(e) })
    },
  })
  const ready = !!project && typed === project.slug
  return (
    <AlertDialog open={!!project} onOpenChange={(o) => { if (!o && !remove.isPending) { setTyped(""); onClose() } }}>
      <AlertDialogContent id="delete-project-dialog" onCloseAutoFocus={(e) => restoreFocus(returnFocus, e)} className="max-h-[calc(100dvh-2rem)] overflow-y-auto">
        <AlertDialogHeader>
          <AlertDialogTitle>{project && t("projects.delete.title", { name: projectName(project) })}</AlertDialogTitle>
          <AlertDialogDescription>{t("projects.delete.body")}</AlertDialogDescription>
        </AlertDialogHeader>
        {project && <DeleteImpactPanel slug={project.slug} />}
        <div className="grid gap-2">
          <Label htmlFor="delete-project-confirm">{project && t("projects.delete.confirmLabel", { slug: project.slug })}</Label>
          <Input id="delete-project-confirm" value={typed} onChange={(e) => setTyped(e.target.value)}
                 disabled={remove.isPending} autoComplete="off" spellCheck={false} autoCapitalize="off" />
        </div>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={remove.isPending}>{t("common.cancel")}</AlertDialogCancel>
          <Button id="btn-confirm-delete" variant="destructive" disabled={!ready || remove.isPending}
                  onClick={() => project && remove.mutate(project)}>
            {remove.isPending && <Loader2 className="animate-spin" aria-hidden />}
            {remove.isPending ? t("projects.deleting") : t("projects.delete.confirm")}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

export default function ProjectsPage() {
  const t = useT()
  const qc = useQueryClient()
  const projects = useProjects()
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<Project | null>(null)
  const [confirm, setConfirm] = useState<Project | null>(null)
  const [deleting, setDeleting] = useState<Project | null>(null)
  const trigger = useRef<HTMLElement | null>(null)
  const remember = (p: Project) => {
    trigger.current = document.querySelector<HTMLElement>(`[data-project-actions="${CSS.escape(p.slug)}"]`)
  }
  const toggle = useMutation({
    mutationFn: (p: Project) => (p.archived ? api.projects.unarchive(p.slug) : api.projects.archive(p.slug)),
    onSuccess: (p) => {
      qc.invalidateQueries({ queryKey: keys.projects })
      setConfirm(null)
      toast.success(t(p.archived ? "projects.archived.done" : "projects.unarchived.done", { name: projectName(p) }))
    },
    onError: (e) => toastError(e, t("projects.saveFailed"), { description: projectErrorMessage(e) }),
  })
  const canCreate = useCan("project.create")
  const accounts = useAccounts()
  const list = projects.data?.projects ?? []
  const sorted = [...list].sort((a, b) => Number(a.archived) - Number(b.archived))
  return (
    <>
      <PageHeader title={t("projects.title")} description={t("projects.description")}
                  actions={canCreate && <Button onClick={() => setCreating(true)} id="btn-new-project"><Plus aria-hidden /> {t("projects.new")}</Button>} />
      {projects.error ? <ErrorState error={projects.error} onRetry={() => projects.refetch()} />
        : projects.isPending ? <Skeleton className="h-40" />
          : !list.length ? (accounts && !canCreate
            ? <EmptyState icon={FolderKanban} title={t("projects.none.title")} hint={t("projects.none.hint")} />
            : <EmptyState title={t("projects.empty")} />)
            : (
              <div className="grid gap-3 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,2fr)_auto]" id="project-list">
                {sorted.map((p) => <ProjectRow key={p.slug} p={p} onEdit={setEditing} onArchive={(p) => { remember(p); setConfirm(p) }} onDelete={(p) => { remember(p); setDeleting(p) }} />)}
              </div>
            )}
      <NewProjectDialog open={creating} onOpenChange={setCreating} />
      <EditProjectDialog project={editing} onClose={() => setEditing(null)} />
      <DeleteProjectDialog project={deleting} onClose={() => setDeleting(null)} returnFocus={trigger} />
      <AlertDialog open={!!confirm} onOpenChange={(o) => { if (!o && !toggle.isPending) setConfirm(null) }}>
        <AlertDialogContent id="archive-dialog" onCloseAutoFocus={(e) => restoreFocus(trigger, e)}>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirm && t(confirm.archived ? "projects.unarchive.title" : "projects.archive.title", { name: projectName(confirm) })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirm && t(confirm.archived ? "projects.unarchive.body" : "projects.archive.body")}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={toggle.isPending}>{t("common.cancel")}</AlertDialogCancel>
            <Button id="btn-confirm-archive" disabled={toggle.isPending} onClick={() => confirm && toggle.mutate(confirm)}>
              {toggle.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {confirm && t(confirm.archived ? "projects.unarchive" : "projects.archive")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
