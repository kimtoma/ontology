/* The audit log: `/p/:project/audit` (the project's owners) and `/users/audit` (admins: the
   whole installation). Newest first, filters by action and user, "Load more" pages with
   `before_id`. */

import { useInfiniteQuery, useQuery } from "@tanstack/react-query"
import { Loader2, ScrollText } from "lucide-react"
import { useState, type FormEvent } from "react"
import { useSearchParams } from "react-router"

import { EmptyState, ErrorState } from "@/components/empty-state"
import { NativeSelect } from "@/components/native-select"
import { PageHeader } from "@/components/page-header"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { keys } from "@/hooks/queries"
import { fmtDate, useT } from "@/i18n"
import { AUDIT_PAGE_SIZE, auditActionLabel, authApi, detailSummary, useCan, type AuditEntry } from "@/lib/auth"
import { projectName, useProject } from "@/lib/project"
import { cn } from "@/lib/utils"
import { UsersTabs } from "@/pages/users"

/** The `user` filter that lists every agent token's entries (the service matches the prefix). */
const AGENT_PREFIX = "agent:"

function EntryRow({ e, showProject }: { e: AuditEntry; showProject: boolean }) {
  const detail = detailSummary(e.detail)
  return (
    <TableRow data-audit={e.id} className="align-baseline">
      <TableCell className="whitespace-nowrap text-xs text-gray-900 tabular-nums">
        <time dateTime={e.at}>{fmtDate(e.at)}</time>
      </TableCell>
      <TableCell className="max-w-[16rem] truncate" title={e.actor}>
        <span className={e.actor.startsWith(AGENT_PREFIX) ? "font-mono text-[13px]" : undefined}>{e.actor}</span>
      </TableCell>
      <TableCell><span className="font-mono text-[12px] text-gray-1000">{e.action}</span></TableCell>
      <TableCell className="max-w-[14rem] truncate text-gray-900" title={e.target}>{e.target || "—"}</TableCell>
      {showProject && <TableCell className="text-label-12-mono text-gray-900">{e.project ?? "—"}</TableCell>}
      <TableCell className="min-w-[10rem] whitespace-normal break-words text-xs text-gray-900" title={detail}>{detail || "—"}</TableCell>
    </TableRow>
  )
}

/** The audit table of *project* (null: the whole installation). The `?user=` search parameter
    pre-fills the user filter (the Connect page links a token's id as `user=agent:tok_…`). */
export function AuditLog({ project }: { project: string | null }) {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const user = (params.get("user") ?? "").trim()
  const [action, setAction] = useState("")
  const [userText, setUserText] = useState(user)
  // a link to another `?user=` while the log is open (a token id on Connect) refills the field
  const [seen, setSeen] = useState(user)
  if (seen !== user) { setSeen(user); setUserText(user) }
  const setUser = (value: string) => {
    setUserText(value)
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      if (value) next.set("user", value); else next.delete("user")
      return next
    }, { replace: true })
  }
  const query = { project, action, user }
  const pages = useInfiniteQuery({
    queryKey: keys.audit(query),
    queryFn: ({ pageParam }) => authApi.audit({ ...query, before_id: pageParam, limit: AUDIT_PAGE_SIZE }),
    initialPageParam: null as number | null,
    getNextPageParam: (last) => last.next_before_id,
  })
  const actions = useQuery({ queryKey: keys.auditActions(project), queryFn: () => authApi.auditActions(project) })
  const options = actions.data?.actions ?? []
  const entries = pages.data?.pages.flatMap((p) => p.entries) ?? []
  const showProject = project === null
  const apply = (e: FormEvent) => { e.preventDefault(); setUser(userText.trim()) }
  const clear = () => { setAction(""); setUser("") }
  const agents = user.startsWith(AGENT_PREFIX)
  const chips: { id: string; label: string; on: boolean; pick: () => void }[] = [
    { id: "all", label: t("audit.chip.all"), on: !user, pick: () => setUser("") },
    { id: "agents", label: t("audit.chip.agents"), on: agents, pick: () => setUser(AGENT_PREFIX) },
  ]
  return (
    <div className="grid min-w-0 grid-cols-1 gap-4">
      <form onSubmit={apply} className="grid gap-3 sm:flex sm:flex-wrap sm:items-end" id="audit-filters">
        <div role="group" aria-label={t("audit.chip.label")} className="flex h-10 items-center gap-1" id="audit-chips">
          {chips.map((c) => (
            <button key={c.id} type="button" aria-pressed={c.on} data-chip={c.id} onClick={c.pick}
                    className={cn("h-8 rounded-md px-2.5 text-button-14 outline-none transition-colors focus-visible:focus-ring",
                                  c.on ? "bg-gray-1000 text-background-100" : "text-gray-900 hover:bg-gray-100 hover:text-gray-1000")}>
              {c.label}
            </button>
          ))}
        </div>
        <div className="grid gap-2 sm:w-56">
          <Label htmlFor="audit-action">{t("audit.filter.action")}</Label>
          <NativeSelect id="audit-action" value={action} onChange={(e) => setAction(e.target.value)}>
            <option value="">{t("audit.filter.action.all")}</option>
            {action && !options.includes(action) && <option value={action}>{auditActionLabel(action)}</option>}
            {options.map((a) => <option key={a} value={a}>{auditActionLabel(a)}</option>)}
          </NativeSelect>
        </div>
        <div className="grid gap-2 sm:w-72">
          <Label htmlFor="audit-user">{t("audit.filter.user")}</Label>
          <Input id="audit-user" type="search" value={userText} autoComplete="off" spellCheck={false} maxLength={320}
                 onChange={(e) => setUserText(e.target.value)} />
        </div>
        <Button type="submit" variant="secondary" id="btn-audit-filter">{t("audit.filter.apply")}</Button>
        {(action || user) && <Button type="button" variant="ghost" onClick={clear}>{t("audit.filter.clear")}</Button>}
      </form>
      <Card className="gap-3 py-4" id="audit-log">
        <CardContent className="px-4">
          {pages.error ? <ErrorState error={pages.error} onRetry={() => pages.refetch()} />
            : pages.isPending ? <Skeleton className="h-40" />
            : !entries.length ? <EmptyState icon={ScrollText} title={t("audit.empty")} />
            : (
              <>
                <Table aria-label={t("audit.title")}>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead scope="col">{t("audit.col.time")}</TableHead>
                      <TableHead scope="col">{t("audit.col.actor")}</TableHead>
                      <TableHead scope="col">{t("audit.col.action")}</TableHead>
                      <TableHead scope="col">{t("audit.col.target")}</TableHead>
                      {showProject && <TableHead scope="col">{t("audit.col.project")}</TableHead>}
                      <TableHead scope="col">{t("audit.col.detail")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {entries.map((e) => <EntryRow key={e.id} e={e} showProject={showProject} />)}
                  </TableBody>
                </Table>
                <div className="mt-3 flex justify-center">
                  {pages.hasNextPage ? (
                    <Button variant="outline" size="sm" id="btn-audit-more" disabled={pages.isFetchingNextPage}
                            onClick={() => pages.fetchNextPage()}>
                      {pages.isFetchingNextPage && <Loader2 className="animate-spin" aria-hidden />}
                      {t("audit.more")}
                    </Button>
                  ) : <p className="text-xs text-gray-900" id="audit-end">{t("audit.end")}</p>}
                </div>
              </>
            )}
        </CardContent>
      </Card>
    </div>
  )
}

export function ProjectAuditPage() {
  const t = useT()
  const scope = useProject()
  const allowed = useCan("audit.read")
  const name = projectName(scope?.project, scope?.slug)
  return (
    <>
      <PageHeader title={t("audit.title")} description={allowed ? t("audit.description.project", { name }) : undefined} />
      {allowed && scope?.slug ? <AuditLog project={scope.slug} /> : <EmptyState icon={ScrollText} title={t("audit.denied")} />}
    </>
  )
}

export function InstallationAuditPage() {
  const t = useT()
  const allowed = useCan("audit.read_all")
  return (
    <>
      <PageHeader title={t("users.title")} description={t("audit.description")} />
      <UsersTabs current="audit" />
      {allowed ? <AuditLog project={null} /> : <EmptyState icon={ScrollText} title={t("users.denied")} />}
    </>
  )
}
