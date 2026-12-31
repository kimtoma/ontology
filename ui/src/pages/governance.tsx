/* The Governance hub: members, the audit log, settings, the service status and the setup guide
   of one project under one underline tab strip (`?tab=members|audit|settings|status|setup`).
   Each section is the page it always was, rendered inline; a section the caller's role may
   not use has no tab (the server refuses it too). */

import { useSearchParams } from "react-router"

import { ProjectLink as Link } from "@/components/project-link"
import { useT, type MessageKey } from "@/i18n"
import { allows, useMe, type InstallationPermission, type ProjectPermission } from "@/lib/auth"
import { useProject } from "@/lib/project"
import { cn } from "@/lib/utils"
import { ProjectAuditPage } from "@/pages/audit"
import HomePage from "@/pages/home"
import MembersPage from "@/pages/members"
import SettingsPage from "@/pages/settings"
import StatusPage from "@/pages/status"

type GovernanceTabId = "members" | "audit" | "settings" | "status" | "setup"

interface GovernanceTab {
  id: GovernanceTabId
  label: MessageKey
  permission?: ProjectPermission | InstallationPermission
  Page: React.ComponentType
}

const GOVERNANCE_TABS: GovernanceTab[] = [
  { id: "members", label: "nav.members", permission: "members.manage", Page: MembersPage },
  { id: "audit", label: "nav.audit", permission: "audit.read", Page: ProjectAuditPage },
  { id: "settings", label: "nav.settings", permission: "settings.manage", Page: SettingsPage },
  { id: "status", label: "nav.status", Page: StatusPage },
  { id: "setup", label: "nav.setup", Page: HomePage },
]

/** The sections the caller may open, in tab order. */
function useGovernanceTabs(): GovernanceTab[] {
  const me = useMe()
  const scope = useProject()
  return GOVERNANCE_TABS.filter((tab) =>
    !tab.permission || allows(me, tab.permission, scope?.slug, scope?.project?.permissions))
}

export default function GovernancePage() {
  const t = useT()
  const me = useMe()
  const [params] = useSearchParams()
  const tabs = useGovernanceTabs()
  const asked = params.get("tab")
  // no (or a hidden) tab in the URL: members where there are accounts, else settings, else status
  const fallback = (me.auth === "accounts" ? tabs.find((x) => x.id === "members") : undefined)
    ?? tabs.find((x) => x.id === "settings") ?? tabs.find((x) => x.id === "status") ?? tabs[0]
  const current = tabs.find((x) => x.id === asked) ?? fallback
  // the other query parameters (?user= of the audit log, ...) belong to the tab they came with
  const hrefOf = (id: GovernanceTabId) => `/governance?tab=${id}`
  return (
    <div id="governance" data-tab={current.id}>
      <nav aria-label={t("governance.tabs")} id="governance-tabs"
           className="no-scrollbar mb-8 flex h-10 items-stretch gap-5 overflow-x-auto border-b border-gray-400">
        {tabs.map((tab) => {
          const active = tab.id === current.id
          return (
            <Link key={tab.id} to={hrefOf(tab.id)} replace data-governance-tab={tab.id}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "relative inline-flex shrink-0 items-center text-label-14 whitespace-nowrap transition-colors outline-none focus-visible:focus-ring",
                    active ? "font-medium text-gray-1000" : "text-gray-900 hover:text-gray-1000",
                  )}>
              {t(tab.label)}
              {active && <span aria-hidden className="absolute inset-x-0 -bottom-px h-0.5 bg-gray-1000" />}
            </Link>
          )
        })}
      </nav>
      {/* a new section remounts: no state of the previous one stays */}
      <current.Page key={current.id} />
    </div>
  )
}
