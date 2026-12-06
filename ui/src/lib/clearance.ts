import { useT, type MessageKey } from "@/i18n"
import type { GradeCode } from "@/lib/api"
import { useMe } from "@/lib/auth"
import { useProject } from "@/lib/project"

/** Pages of a project that still work when the caller's clearance is below its grade: they
    manage the project and show no content (sources list, members, audit, settings, status). */
const OPEN_WHEN_LOCKED = ["/sources", "/members", "/audit", "/settings", "/status"]

/** Whether the page at *pathname* (project-relative, "/ontology") is refused for a locked project. */
export const isBlockedPage = (pathname: string) =>
  !OPEN_WHEN_LOCKED.some((p) => pathname === p || pathname.startsWith(`${p}/`))

/** The sentence for the project's grade and the caller's clearance ("—" where unknown). */
export function useClearanceSentence(key: "clearance.blocked.text" | "clearance.blocked.profile"): string {
  const t = useT()
  const required = useProject()?.project?.grade
  const clearance: GradeCode | undefined = useMe().user?.clearance
  const name = (g: GradeCode | undefined) => (g ? t(`grade.${g}` as MessageKey) : "—")
  return t(key, { required: name(required), clearance: name(clearance) })
}
