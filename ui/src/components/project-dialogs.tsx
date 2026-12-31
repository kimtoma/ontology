/* "New project" and "Edit project" dialogs: name, slug (suggested from the name, editable,
   checked against ^[a-z][a-z0-9-]{1,23}$ and the existing slugs) and description. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Loader2 } from "lucide-react"
import { useState, type FormEvent, type ReactNode } from "react"
import { useNavigate } from "react-router"
import { toast } from "sonner"

import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { invalidateAfterPublish, keys, retryServerErrors, useProjects } from "@/hooks/queries"
import { useT, type MessageKey } from "@/i18n"
import { api, EXISTING_SLUG_RE, RESERVED_SLUG_RE, SLUG_RE, type Project, type ProjectChange } from "@/lib/api"
import { setTryPending } from "@/lib/sample-try"
import { freeSlug, projectErrorMessage, projectName, rememberProject, suggestSlug } from "@/lib/project"
import { toastError } from "@/lib/toast-error"

type SlugProblem = "format" | "taken" | null

function slugProblem(slug: string, taken: Set<string>, own?: string): SlugProblem {
  // an unchanged slug passes as it is; a new one follows the stricter creation rules
  if (slug === own ? !EXISTING_SLUG_RE.test(slug) : !SLUG_RE.test(slug) || RESERVED_SLUG_RE.test(slug)) return "format"
  if (slug !== own && taken.has(slug)) return "taken"
  return null
}

type ProjectValues = { name: string; slug: string; description: string; sample?: boolean }

function ProjectForm({ id, initial, own, busy, submitLabel, offerSample, onSubmit, onCancel, extra }: {
  id: string
  initial: { name: string; slug: string; description: string }
  own?: string
  busy: boolean
  submitLabel: string
  /** the new-project form offers "Start with sample data" (off unless ticked) */
  offerSample?: boolean
  onSubmit: (v: ProjectValues) => void
  onCancel: () => void
  /** more fields between the description and the buttons (the edit form's publish switch) */
  extra?: ReactNode
}) {
  const t = useT()
  const projects = useProjects()
  const taken = new Set((projects.data?.projects ?? []).map((p) => p.slug))
  const [name, setName] = useState(initial.name)
  const [slug, setSlug] = useState(initial.slug)
  const [slugEdited, setSlugEdited] = useState(!!own)
  const [description, setDescription] = useState(initial.description)
  const [touched, setTouched] = useState(false)
  const [sample, setSample] = useState(false)
  const shownSlug = slugEdited ? slug : (suggestSlug(name) || freeSlug(taken))
  const problem = slugProblem(shownSlug, taken, own)
  const submit = (e: FormEvent) => {
    e.preventDefault()
    setTouched(true)
    if (problem || !name.trim()) return
    onSubmit({ name: name.trim(), slug: shownSlug, description: description.trim(), ...(offerSample ? { sample } : {}) })
  }
  const showProblem: SlugProblem = touched || slugEdited ? problem : null
  return (
    <form id={id} onSubmit={submit} className="grid gap-4" noValidate>
      <div className="grid gap-2">
        <Label htmlFor={`${id}-name`}>{t("projects.form.name")}</Label>
        <Input id={`${id}-name`} value={name} autoFocus maxLength={200} required
               placeholder={t("projects.form.name.placeholder")}
               aria-invalid={touched && !name.trim()}
               onChange={(e) => setName(e.target.value)} />
        {touched && !name.trim() && <p className="text-xs text-destructive">{t("projects.form.name.required")}</p>}
      </div>
      <div className="grid gap-2">
        <Label htmlFor={`${id}-slug`}>{t("projects.form.slug")}</Label>
        <Input id={`${id}-slug`} value={shownSlug} maxLength={24} spellCheck={false} autoCapitalize="off"
               className="font-mono" aria-invalid={!!showProblem} aria-describedby={`${id}-slug-hint`}
               onChange={(e) => { setSlugEdited(true); setSlug(e.target.value.toLowerCase()) }} />
        <p id={`${id}-slug-hint`} className={showProblem ? "text-xs text-destructive" : "text-xs text-muted-foreground"}
           data-slug-problem={showProblem ? problem : undefined}>
          {showProblem === "taken" ? t("projects.form.slug.taken")
            : showProblem === "format" ? t("projects.form.slug.format")
              : t("projects.form.slug.hint", { url: `/ui/p/${shownSlug}` })}
        </p>
        {own && shownSlug !== own && <p className="text-xs text-muted-foreground">{t("projects.form.slug.changeNote")}</p>}
      </div>
      <div className="grid gap-2">
        <Label htmlFor={`${id}-description`}>{t("projects.form.description")}</Label>
        <Textarea id={`${id}-description`} value={description} maxLength={2000} rows={3}
                  placeholder={t("projects.form.description.placeholder")}
                  onChange={(e) => setDescription(e.target.value)} />
      </div>
      {extra}
      {offerSample && (
        <div className="flex items-start gap-2">
          <input type="checkbox" id={`${id}-sample`} checked={sample} onChange={(e) => setSample(e.target.checked)}
                 className="mt-1 size-4 accent-primary" />
          <div className="grid gap-0.5">
            <Label htmlFor={`${id}-sample`}>{t("projects.new.sample")}</Label>
            <p className="text-xs text-muted-foreground">{t("projects.new.sample.hint")}</p>
          </div>
        </div>
      )}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>{t("common.cancel")}</Button>
        <Button type="submit" disabled={busy} id={`${id}-submit`}>
          {busy && <Loader2 className="animate-spin" aria-hidden />} {submitLabel}
        </Button>
      </DialogFooter>
    </form>
  )
}

/** "New project": creates it and opens its home (the first-run checklist). */
export function NewProjectDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const t = useT()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const create = useMutation({
    mutationFn: ({ sample: _sample, ...v }: ProjectValues) => api.projects.create(v),
    onSuccess: (p, v) => {
      // the new project's home starts the sample build once (see SampleOnboarding)
      if (v.sample) setTryPending(p.slug, true)
      qc.invalidateQueries({ queryKey: keys.projects })
      onOpenChange(false)
      rememberProject(p.slug)
      toast.success(t("projects.created", { name: projectName(p) }))
      navigate(`/p/${encodeURIComponent(p.slug)}`)
    },
    onError: (e) => toastError(e, t("projects.createFailed"), { description: projectErrorMessage(e) }),
  })
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!create.isPending) onOpenChange(o) }}>
      <DialogContent className="sm:max-w-md" id="new-project-dialog">
        <DialogHeader>
          <DialogTitle>{t("projects.new.title")}</DialogTitle>
          <DialogDescription>{t("projects.new.description")}</DialogDescription>
        </DialogHeader>
        {open && (
          <ProjectForm id="new-project" initial={{ name: "", slug: "", description: "" }}
                       busy={create.isPending} submitLabel={t("projects.new.submit")} offerSample
                       onSubmit={(v) => create.mutate(v)} onCancel={() => onOpenChange(false)} />
        )}
      </DialogContent>
    </Dialog>
  )
}

/** The "Publish approval" switch of the edit form. It reads `can_enable` of the project's
    publish state; a refusal is written under the switch (not only in a tooltip). */
function ApprovalField({ id, project, value, onChange }: {
  id: string; project: Project; value: boolean; onChange: (v: boolean) => void
}) {
  const t = useT()
  const state = useQuery({
    queryKey: [...keys.projects, "publish", project.slug],
    queryFn: () => api.projects.publishState(project.slug),
    retry: retryServerErrors,
  })
  const was = project.publish_approval === true
  // turning it on needs `can_enable`, turning it off `can_disable` (not for the creator of an
  // unpublished revision: that would publish it); while loading the server decides
  const refusal = was
    ? (state.data && !state.data.can_disable ? `off.${state.data.disable_refusal ?? "forbidden"}` : null)
    : state.isPending ? "loading"
    : state.error ? "unknown"
    : state.data && !state.data.can_enable ? (state.data.enable_refusal ?? "unknown") : null
  const reason = refusal === "loading" ? t("publish.switch.loading")
    : refusal === "accounts_off" ? t("publish.switch.accounts_off")
    : refusal === "needs_two_owners" ? t("publish.switch.needs_two_owners")
    : refusal === "off.own_candidate" ? t("publish.switch.off.own_candidate")
    : refusal === "off.accounts_off" ? t("publish.switch.off.accounts_off")
    : refusal?.startsWith("off.") ? t("publish.switch.off.forbidden")
    : refusal ? t("publish.switch.unknown") : null
  // warnings that matter without a candidate (fewer than two owners, accounts off)
  const warnings = was ? (state.data?.warnings ?? []).filter((w) => w.code === "needs_two_owners" || w.code === "accounts_off") : []
  return (
    <div className="flex items-start gap-3" data-publish-approval>
      <Switch id={`${id}-approval`} checked={value} onCheckedChange={onChange} disabled={!!refusal}
              aria-describedby={`${id}-approval-hint${reason ? ` ${id}-approval-reason` : ""}`} className="mt-0.5" />
      <div className="grid gap-0.5">
        <Label htmlFor={`${id}-approval`}>{t("publish.switch.label")}</Label>
        <p id={`${id}-approval-hint`} className="text-xs text-muted-foreground">{t("publish.switch.hint")}</p>
        {reason && <p className="text-xs text-destructive" id={`${id}-approval-reason`} data-approval-refusal={refusal}
                      role={refusal === "loading" ? undefined : "note"}>{reason}</p>}
        {warnings.map((w) => {
          const key = `publish.warning.${w.code}` as MessageKey
          return <p key={w.code} className="text-xs text-muted-foreground" data-warning={w.code}>{t(key)}</p>
        })}
      </div>
    </div>
  )
}

/** The edit form with its publish switch; turning approval off while a candidate exists asks first. */
function EditBody({ project, busy, onSave, onCancel }: {
  project: Project; busy: boolean
  onSave: (change: ProjectChange) => void
  onCancel: () => void
}) {
  const t = useT()
  const was = project.publish_approval === true
  const [approval, setApproval] = useState(was)
  const [pending, setPending] = useState<ProjectChange | null>(null)
  const candidate = project.candidate_revision ?? null
  const submit = (v: { name: string; slug: string; description: string }) => {
    const change: ProjectChange = {}
    if (v.name !== project.name) change.name = v.name
    if (v.description !== (project.description ?? "")) change.description = v.description
    if (v.slug !== project.slug) change.slug = v.slug
    if (approval !== was) change.publish_approval = approval
    if (!Object.keys(change).length) { onCancel(); return }
    if (was && !approval) setPending(change)
    else onSave(change)
  }
  return (
    <>
      <ProjectForm id="edit-project" own={project.slug}
                   initial={{ name: project.name, slug: project.slug, description: project.description ?? "" }}
                   busy={busy} submitLabel={t("projects.edit.submit")}
                   extra={<ApprovalField id="edit-project" project={project} value={approval} onChange={setApproval} />}
                   onSubmit={submit} onCancel={onCancel} />
      <AlertDialog open={!!pending} onOpenChange={(o) => { if (!o) setPending(null) }}>
        <AlertDialogContent id="approval-off-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>{t("publish.switch.offConfirm.title")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("publish.switch.offConfirm.body")}
              {candidate != null && ` ${t("publish.switch.offConfirm.candidate", { n: candidate })}`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("common.cancel")}</AlertDialogCancel>
            <Button id="btn-confirm-approval-off" onClick={() => { const c = pending; setPending(null); if (c) onSave(c) }}>
              {t("publish.switch.offConfirm.button")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}

/** "Edit project": name, slug and description (a new slug opens the project at its new URL). */
export function EditProjectDialog({ project, onClose }: { project: Project | null; onClose: () => void }) {
  const t = useT()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const save = useMutation({
    mutationFn: ({ slug, change }: { slug: string; change: ProjectChange }) => api.projects.update(slug, change),
    onSuccess: (p, { slug, change }) => {
      qc.invalidateQueries({ queryKey: keys.projects })
      if (change.publish_approval !== undefined) invalidateAfterPublish(qc)
      onClose()
      toast.success(t("projects.saved", { name: projectName(p) }))
      if (p.slug !== slug) {
        rememberProject(p.slug)
        navigate(`/p/${encodeURIComponent(p.slug)}`)
      }
    },
    onError: (e) => toastError(e, t("projects.saveFailed"), { description: projectErrorMessage(e) }),
  })
  return (
    <Dialog open={!!project} onOpenChange={(o) => { if (!o && !save.isPending) onClose() }}>
      <DialogContent className="sm:max-w-md" id="edit-project-dialog">
        <DialogHeader>
          <DialogTitle>{t("projects.edit.title")}</DialogTitle>
          <DialogDescription>{t("projects.edit.description")}</DialogDescription>
        </DialogHeader>
        {project && (
          <EditBody key={project.slug} project={project} busy={save.isPending}
                    onSave={(change) => save.mutate({ slug: project.slug, change })} onCancel={onClose} />
        )}
      </DialogContent>
    </Dialog>
  )
}
