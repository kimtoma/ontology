import { useT, type MessageKey } from "@/i18n"
import type { GradeCode } from "@/lib/api"
import { useMe } from "@/lib/auth"
import { pagePathname, pathnameProject, useProject } from "@/lib/project"

/** Pages of a project that still work when the caller's clearance is below its grade: they
    manage the project and show no content (sources list, members, audit, settings, status),
    plus the old paths that only redirect (the page they land on decides). Any other project
    page, including one added later, is blocked. */
const OPEN_WHEN_LOCKED = [
  "/sources", "/members", "/audit", "/settings", "/status",
  "/runs", "/build", "/concepts", "/exports", "/verify",
]

/** Installation pages (no project prefix): they show no project content, so the current
    project's lock never applies. */
const INSTALLATION_PAGES = ["/projects", "/users"]

const under = (pathname: string, p: string) => pathname === p || pathname.startsWith(`${p}/`)

/** Whether the page at the router *pathname* ("/p/main/ontology", "/projects") is refused
    while the current project is locked. */
export const isBlockedPage = (pathname: string) => {
  if (pathnameProject(pathname) === null) return !INSTALLATION_PAGES.some((p) => under(pathname, p))
  const page = pagePathname(pathname)
  return !OPEN_WHEN_LOCKED.some((p) => under(page, p))
}

/** The sentence for the project's grade and the caller's clearance ("—" where unknown). */
export function useClearanceSentence(key: "clearance.blocked.text" | "clearance.blocked.profile"): string {
  const t = useT()
  const required = useProject()?.project?.grade
  const clearance: GradeCode | undefined = useMe().user?.clearance
  const name = (g: GradeCode | undefined) => (g ? t(`grade.${g}` as MessageKey) : "—")
  return t(key, { required: name(required), clearance: name(clearance) })
}
