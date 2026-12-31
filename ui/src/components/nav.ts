import { t, type MessageKey } from "@/i18n/core"
import {
  Activity, BookOpen, Bot, ClipboardCheck, Database, FlaskConical, Inbox, LayoutDashboard,
  Network, Plug, Rocket, ScrollText, Settings, Shield, ShieldCheck, UserCog, Users,
  type LucideIcon,
} from "lucide-react"

import { allows, useMe, type InstallationPermission, type ProjectPermission } from "@/lib/auth"
import { useProject } from "@/lib/project"

export const OPEN_CMDK_EVENT = "ontology:open-cmdk"

/** Dispatch the global custom event that opens the ⌘K command menu. */
export function openCommandMenu() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(OPEN_CMDK_EVENT))
  }
}

export interface NavItem {
  path: string
  label: string
  icon: LucideIcon
  hint: string
  id: string
  /** Additional path prefixes that should highlight this item as active. */
  aliases?: string[]
  /** Shown only to callers with this permission (accounts mode). */
  permission?: ProjectPermission | InstallationPermission
}

export type AuthorityTabId = "feed" | "agents" | "verify"

export interface AuthorityTab {
  id: AuthorityTabId
  icon: LucideIcon
  readonly label: string
}

/** One navigation entry; its label and hint are read in the current language. */
function item(
  path: string,
  icon: LucideIcon,
  id: string,
  opts?: { permission?: NavItem["permission"]; aliases?: string[]; labelKey?: MessageKey },
): NavItem {
  return {
    path,
    icon,
    id,
    permission: opts?.permission,
    aliases: opts?.aliases,
    get label() { return t(opts?.labelKey ?? (`nav.${id}` as MessageKey)) },
    get hint() { return t(`nav.${id}.hint` as MessageKey) },
  }
}

/** Primary Workspace navigation (the left sidebar). */
export const NAV: NavItem[] = [
  item("/", LayoutDashboard, "overview"),
  item("/sources", Database, "sources"),
  item("/ontology", BookOpen, "ontology", { aliases: ["/graph"] }),
  item("/review", Inbox, "review"),
  item("/playground", FlaskConical, "playground"),
  item("/eval", ClipboardCheck, "eval"),
  item("/connect", Plug, "connect"),
  item("/governance", Shield, "governance", {
    aliases: ["/members", "/audit", "/settings", "/status", "/setup"],
  }),
]

/** Authority (BYOA) surface sub-tabs via `?tab=`. */
export const AUTHORITY_TABS: AuthorityTab[] = [
  { id: "feed", icon: Inbox, get label() { return t("nav.authority.feed") } },
  { id: "agents", icon: Bot, get label() { return t("nav.authority.agents") } },
  { id: "verify", icon: ShieldCheck, get label() { return t("nav.authority.verify") } },
]

/** Installation-wide, accounts mode only (no project prefix). */
export const USERS: NavItem = item("/users", UserCog, "users", { permission: "users.manage" })

/** Auxiliary & deep-linked pages outside the sidebar (CommandMenu, direct URLs). */
export const GRAPH: NavItem = item("/graph", Network, "graph")
export const AUTHORITY: NavItem = item("/authority", ShieldCheck, "authority", {
  labelKey: "nav.authority.cmd",
})
export const MEMBERS: NavItem = item("/members", Users, "members", { permission: "members.manage" })
export const AUDIT: NavItem = item("/audit", ScrollText, "audit", { permission: "audit.read" })
export const STATUS: NavItem = item("/status", Activity, "status")
export const SETTINGS: NavItem = item("/settings", Settings, "settings", { permission: "settings.manage" })
export const SETUP: NavItem = item("/setup", Rocket, "setup")

/** Where a Governance section opens: inside the hub (`/governance?tab=`), so its tab strip stays
 *  in view. The plain addresses (`/members`, `/settings`, ...) keep working for old links. */
export function hubPath(path: string): string {
  const tab = ["/members", "/audit", "/settings", "/status", "/setup"].includes(path) ? path.slice(1) : null
  return tab ? `/governance?tab=${tab}` : path
}

/** Pages outside the sidebar. */
export const OTHER_PAGES: NavItem[] = [GRAPH, AUTHORITY, SETUP, STATUS, MEMBERS, AUDIT, SETTINGS, USERS]

const matchesPrefix = (target: string, pathname: string) =>
  target === "/" ? pathname === "/" : pathname === target || pathname.startsWith(`${target}/`)

/** Whether *item* is active for *pathname* (including any declared path aliases). */
export const isCurrent = (navItem: NavItem, pathname: string) =>
  matchesPrefix(navItem.path, pathname) || (navItem.aliases?.some((a) => matchesPrefix(a, pathname)) ?? false)

/** The Workspace sidebar entries the caller may use. */
export function useNav(): NavItem[] {
  const me = useMe()
  const scope = useProject()
  const items = NAV.filter((n) => !n.permission || allows(me, n.permission, scope?.slug, scope?.project?.permissions))
  return me.auth === "accounts" && allows(me, "users.manage") ? [...items, USERS] : items
}

/** Complete ordered page list for the ⌘K command menu, filtered by caller permissions. */
export function useCommandPages(): NavItem[] {
  const me = useMe()
  const scope = useProject()
  const ordered: NavItem[] = [
    NAV[0], // overview
    NAV[1], // sources
    NAV[2], // ontology
    GRAPH,
    NAV[3], // review
    NAV[4], // playground (workbench)
    NAV[5], // eval
    NAV[6], // connect (agents)
    NAV[7], // governance
    AUTHORITY,
    MEMBERS,
    AUDIT,
    STATUS,
    SETTINGS,
    SETUP,
  ]
  const allowed = ordered.filter(
    (n) => !n.permission || allows(me, n.permission, scope?.slug, scope?.project?.permissions),
  )
  return me.auth === "accounts" && allows(me, "users.manage") ? [...allowed, USERS] : allowed
}
