/* `/p/:project/members` (owners and admins): the project's members with their role, add one
   by email (admins only: an unknown email becomes a new account with an invitation link, shown
   with a copy button when mail is not set up; an owner who is not an admin adds existing users
   and gets 403 admin_required_for_new_user otherwise), change a role, remove a member (a
   project keeps an owner: 409 last_owner). */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Loader2, ScrollText, Trash2, UserPlus, Users } from "lucide-react"
import { useRef, useState, type FormEvent } from "react"
import { toast } from "sonner"

import { CopyField } from "@/components/copy-field"
import { EmptyState, ErrorState } from "@/components/empty-state"
import { NativeSelect } from "@/components/native-select"
import { PageHeader } from "@/components/page-header"
import { ProjectLink } from "@/components/project-link"
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { GradeLabel } from "@/components/grade-chip"
import { ExpertThreshold, MemberExpertise } from "@/components/member-expertise"
import { keys, useContributors } from "@/hooks/queries"
import { gradeRank } from "@/lib/grade-tone"
import { fmtDate, useT, type MessageKey } from "@/i18n"
import type { Contributors, GradeCode } from "@/lib/api"
import { authApi, authErrorMessage, roleLabel, ROLES, useCan, useMe, type Member } from "@/lib/auth"
import { projectName, useProject } from "@/lib/project"
import { toastError } from "@/lib/toast-error"


interface Invite { email: string; link: string; expires: string }

function AddMember({ slug, onInvite }: { slug: string; onInvite: (i: Invite) => void }) {
  const t = useT()
  const qc = useQueryClient()
  const [email, setEmail] = useState("")
  const [role, setRole] = useState<string>("viewer")
  const [problem, setProblem] = useState<string | null>(null)
  const emailRef = useRef<HTMLInputElement>(null)
  const isAdmin = useMe().is_admin
  const add = useMutation({
    mutationFn: () => authApi.members.add(slug, { email: email.trim(), role }),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: keys.members(slug) })
      const who = res.member.email
      setEmail("")
      setProblem(null)
      if (res.created && res.invite_link && !res.mail_sent) {
        onInvite({ email: who, link: res.invite_link, expires: res.expires_at ?? "" })
      } else {
        toast.success(t(res.created && res.mail_sent ? "members.added.mailed" : "members.added", { email: who }))
      }
      emailRef.current?.focus()
    },
    onError: (err) => setProblem(authErrorMessage(err)),
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!email.trim() || !emailRef.current?.checkValidity()) {
      setProblem(t("auth.error.invalid_email"))
      emailRef.current?.focus()
      return
    }
    add.mutate()
  }
  return (
    <Card className="gap-3 py-4" id="member-add">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-base"><UserPlus className="size-4" aria-hidden /> {t("members.add.title")}</CardTitle>
        <CardDescription>{t(isAdmin ? "members.add.description" : "members.add.description.owner")}</CardDescription>
      </CardHeader>
      <CardContent className="px-4">
        <form onSubmit={submit} noValidate className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_12rem_auto] sm:items-end">
          <div className="grid gap-2">
            <Label htmlFor="member-email">{t("members.add.email")}</Label>
            <Input ref={emailRef} id="member-email" type="email" autoComplete="off" spellCheck={false} value={email}
                   maxLength={320} required onChange={(e) => setEmail(e.target.value)}
                   aria-invalid={problem ? true : undefined} aria-describedby={problem ? "member-add-error" : undefined} />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="member-role">{t("members.add.role")}</Label>
            {/* one-line options: what the picked role may do is the line under the form */}
            <NativeSelect id="member-role" value={role} onChange={(e) => setRole(e.target.value)} aria-describedby="member-role-hint">
              {ROLES.map((r) => <option key={r} value={r}>{roleLabel(r)}</option>)}
            </NativeSelect>
          </div>
          <Button type="submit" disabled={add.isPending} id="btn-member-add">
            {add.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <UserPlus aria-hidden />}
            {t("members.add.submit")}
          </Button>
        </form>
        <p id="member-role-hint" className="mt-2 text-copy-13 text-gray-900">
          <span className="font-medium text-gray-1000">{roleLabel(role)}</span> · {t(`auth.role.${role}.hint` as MessageKey)}
        </p>
        {problem && <p id="member-add-error" role="alert" className="mt-2 text-sm text-destructive">{problem}</p>}
      </CardContent>
    </Card>
  )
}

function MemberRow({ m, slug, self, grade, onRemove, contributors }: {
  m: Member; slug: string; self: boolean; grade: GradeCode | undefined; onRemove: (m: Member) => void
  contributors: Contributors | undefined
}) {
  const t = useT()
  const withClearance = m.clearance !== undefined
  // the member's clearance is below the project's grade: its content is refused to them
  const below = withClearance && !!grade && gradeRank(m.clearance!) < gradeRank(grade)
  const qc = useQueryClient()
  const change = useMutation({
    mutationFn: (role: string) => authApi.members.setRole(slug, m.id, role),
    onSuccess: (row) => {
      qc.invalidateQueries({ queryKey: keys.members(slug) })
      if (self) qc.invalidateQueries({ queryKey: keys.projects })
      toast.success(t("members.roleChanged", { email: row.email, role: roleLabel(row.role) }))
    },
    onError: (err) => toastError(err, t("members.failed"), { description: authErrorMessage(err) }),
  })
  return (
    <TableRow data-member={m.email}>
      <TableCell className="max-w-[18rem]">
        <span className="flex min-w-0 items-center gap-2">
          <span className="truncate font-medium" title={m.email}>{m.email}</span>
          {self && <Badge variant="secondary">{t("members.you")}</Badge>}
          {!m.active && <Badge variant="outline">{t("users.disabled")}</Badge>}
          {m.active && !m.has_password && <Badge variant="outline">{t("users.invited")}</Badge>}
        </span>
      </TableCell>
      <TableCell className="max-w-[12rem] truncate text-gray-900">{m.name || "—"}</TableCell>
      <TableCell className="w-44 min-w-36">
        <Label htmlFor={`role-${m.id}`} className="sr-only">{t("members.roleLabel", { email: m.email })}</Label>
        <NativeSelect id={`role-${m.id}`} value={m.role} disabled={change.isPending} data-role-select={m.email} className="h-8"
                      onChange={(e) => change.mutate(e.target.value)}>
          {ROLES.map((r) => <option key={r} value={r}>{roleLabel(r)}</option>)}
        </NativeSelect>
      </TableCell>
      {withClearance && (
        <TableCell className="whitespace-normal" data-clearance={m.clearance}>
          <span className="grid min-w-0 justify-items-start gap-1">
            <GradeLabel code={m.clearance!} />
            {below && (
              <span role="note" data-clearance-warning className="text-xs text-amber-900">
                {t("clearance.member.warn")} · {t("clearance.member.need", { grade: t(`grade.${grade}` as MessageKey) })}
              </span>
            )}
          </span>
        </TableCell>
      )}
      <TableCell className="align-top" data-contrib><MemberExpertise email={m.email} data={contributors} /></TableCell>
      <TableCell className="whitespace-nowrap text-gray-900 tabular-nums">{fmtDate(m.member_since)}</TableCell>
      <TableCell className="text-right">
        <Button size="sm" variant="ghost" className="text-destructive hover:text-destructive" data-action="remove"
                aria-label={t("members.remove.aria", { email: m.email })} onClick={() => onRemove(m)}>
          <Trash2 aria-hidden /> {t("members.remove")}
        </Button>
      </TableCell>
    </TableRow>
  )
}

export default function MembersPage() {
  const t = useT()
  const qc = useQueryClient()
  const scope = useProject()
  const me = useMe()
  const slug = scope?.slug ?? ""
  const allowed = useCan("members.manage")
  const canAudit = useCan("audit.read")
  const members = useQuery({ queryKey: keys.members(slug), queryFn: () => authApi.members.list(slug), enabled: allowed && !!slug })
  const [invite, setInvite] = useState<Invite | null>(null)
  const [confirm, setConfirm] = useState<Member | null>(null)
  const remove = useMutation({
    mutationFn: (m: Member) => authApi.members.remove(slug, m.id),
    onSuccess: (_r, m) => {
      qc.invalidateQueries({ queryKey: keys.members(slug) })
      setConfirm(null)
      toast.success(t("members.removed", { email: m.email }))
    },
    onError: (err) => {
      setConfirm(null)
      toastError(err, t("members.failed"), { description: authErrorMessage(err) })
    },
  })
  const name = projectName(scope?.project, slug)
  const withClearance = !!members.data?.some((m) => m.clearance !== undefined)
  const contributors = useContributors(allowed)
  if (!allowed) {
    return (
      <>
        <PageHeader title={t("members.title")} />
        <EmptyState icon={Users} title={t("members.denied")} />
      </>
    )
  }
  return (
    <>
      <PageHeader title={t("members.title")} description={t("members.description", { name })}
                  actions={canAudit && (
                    <Button variant="outline" asChild>
                      <ProjectLink to="/governance?tab=audit" id="link-project-audit"><ScrollText aria-hidden /> {t("members.audit")}</ProjectLink>
                    </Button>
                  )} />
      <div className="grid min-w-0 grid-cols-1 gap-4">
        <AddMember slug={slug} onInvite={setInvite} />
        {invite && (
          <Card className="gap-3 border-primary/30 bg-primary/5 py-4" id="member-invite" role="status">
            <CardHeader className="px-4">
              <CardTitle className="text-base">{t("members.invite.title", { email: invite.email })}</CardTitle>
              <CardDescription>{t("members.invite.hint", { email: invite.email, expires: fmtDate(invite.expires) })}</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3 px-4">
              <CopyField label={t("members.invite.label")} value={invite.link} id="member-invite-link" />
              <div><Button variant="outline" size="sm" onClick={() => setInvite(null)}>{t("common.done")}</Button></div>
            </CardContent>
          </Card>
        )}
        <Card className="gap-3 py-4" id="member-list">
          <CardContent className="px-4">
            {members.error ? <ErrorState error={members.error} onRetry={() => members.refetch()} />
              : members.isPending ? <Skeleton className="h-32" />
              // an admin reaches a project without being a member: "no members" would contradict that
              : !members.data.length ? (me.is_admin
                ? <EmptyState icon={Users} title={t("members.empty.admins")} hint={t("members.empty.admins.hint")} />
                : <EmptyState icon={Users} title={t("members.empty")} />)
              : (
                <Table aria-label={t("members.title")}>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead scope="col">{t("members.col.email")}</TableHead>
                      <TableHead scope="col">{t("members.col.name")}</TableHead>
                      <TableHead scope="col">{t("members.col.role")}</TableHead>
                      {withClearance && <TableHead scope="col">{t("clearance.col")}</TableHead>}
                      <TableHead scope="col">{t("members.col.contrib")}</TableHead>
                      <TableHead scope="col">{t("members.col.since")}</TableHead>
                      <TableHead scope="col" className="text-right">{t("members.col.actions")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {members.data.map((m) => (
                      <MemberRow key={m.id} m={m} slug={slug} self={m.id === me.user?.id} grade={scope?.project?.grade} onRemove={setConfirm}
                                 contributors={contributors.data} />
                    ))}
                  </TableBody>
                </Table>
              )}
            {!!members.data?.length && <ExpertThreshold data={contributors.data} />}
          </CardContent>
        </Card>
      </div>
      <AlertDialog open={!!confirm} onOpenChange={(o) => { if (!o && !remove.isPending) setConfirm(null) }}>
        <AlertDialogContent id="member-remove-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>{confirm && t("members.remove.title", { email: confirm.email })}</AlertDialogTitle>
            <AlertDialogDescription>{t("members.remove.body")}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>{t("common.cancel")}</AlertDialogCancel>
            <Button variant="destructive" disabled={remove.isPending} id="btn-member-remove"
                    onClick={() => confirm && remove.mutate(confirm)}>
              {remove.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {t("members.remove")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
