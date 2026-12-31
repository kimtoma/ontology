import { ArrowLeft, Search, ShieldCheck } from "lucide-react"
import { Outlet, useLocation } from "react-router"

import { ArchivedBanner } from "@/components/archived-banner"
import { BrandMark } from "@/components/brand-mark"
import { ClearanceBlocked } from "@/components/clearance-blocked"
import { CommandMenu } from "@/components/command-menu"
import { LangToggle } from "@/components/lang-toggle"
import {
  AUTHORITY, AUTHORITY_TABS, isCurrent, NAV, openCommandMenu, OTHER_PAGES, useNav, type AuthorityTabId,
} from "@/components/nav"
import { ProjectLink as Link } from "@/components/project-link"
import { ProjectSwitcher } from "@/components/project-switcher"
import { ThemeToggle } from "@/components/theme"
import {
  Breadcrumb, BreadcrumbItem, BreadcrumbList, BreadcrumbPage, BreadcrumbSeparator,
} from "@/components/ui/breadcrumb"
import { Separator } from "@/components/ui/separator"
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupContent, SidebarHeader,
  SidebarInset, SidebarMenu, SidebarMenuBadge, SidebarMenuButton, SidebarMenuItem, SidebarProvider, SidebarRail,
  SidebarTrigger, useSidebar,
} from "@/components/ui/sidebar"
import { UserMenu } from "@/components/user-menu"
import { usePendingCount, useStatus } from "@/hooks/queries"
import { LANG_NAMES, useLang, useT } from "@/i18n"
import { allows, useAccounts, useMe } from "@/lib/auth"
import { isBlockedPage } from "@/lib/clearance"
import { pagePathname, projectName, useLocked, useProject } from "@/lib/project"
import { cn } from "@/lib/utils"

/** Rough rendered width of a label: CJK glyphs are about 1.7 Latin ones wide. */
const visualWidth = (s: string) => [...s].reduce((n, c) => n + (c.charCodeAt(0) >= 0x2e80 ? 1.7 : 1), 0)

const LOCAL_HOST_RE = /^(localhost|127\.\d+\.\d+\.\d+|\[::1\]|::1|0\.0\.0\.0)(:\d+)?$/i

const inAuthorityPath = (pathname: string) => pathname === "/authority" || pathname.startsWith("/authority/")

function resolveAuthorityTab(search: string): AuthorityTabId {
  const raw = new URLSearchParams(search).get("tab")
  if (raw === "agents" || raw === "verify" || raw === "feed") return raw
  return "feed"
}

/** The quiet switch between the shared Workspace and the personal Authority (BYOA) surface,
    under the project switcher. The collapsed icon sidebar hides it: there the Authority entry
    (workspace) and the way back (authority) stand in the menu as icons. */
function SurfaceSwitcher({ inAuthority, onNavigate }: { inAuthority: boolean; onNavigate: () => void }) {
  const t = useT()
  const tab = (active: boolean) => cn(
    "inline-flex h-7 flex-1 items-center justify-center rounded-[4px] px-2.5 whitespace-nowrap transition-colors outline-none focus-visible:focus-ring",
    active ? "bg-background-100 font-medium text-gray-1000 shadow-border-small" : "text-gray-900 hover:text-gray-1000")
  return (
    <div role="group" aria-label={t("shell.surface.label")} id="surface-switcher"
         className="flex h-8 items-center rounded-md border border-gray-400 bg-background-200 p-0.5 text-label-13
                    group-data-[collapsible=icon]:hidden">
      <Link to="/" data-surface="workspace" aria-current={!inAuthority ? "page" : undefined}
            className={tab(!inAuthority)} onClick={onNavigate}>
        {t("shell.surface.workspace")}
      </Link>
      <Link to="/authority" data-surface="authority" aria-current={inAuthority ? "page" : undefined}
            className={tab(inAuthority)} onClick={onNavigate}>
        {t("shell.surface.authority")}
      </Link>
    </div>
  )
}

function StatusBadge() {
  const t = useT()
  const { data, isError, isPending } = useStatus()
  const tone = isError ? "error" : data?.status ?? "pending"
  const label = isPending ? t("shell.status.checking") : isError ? t("shell.status.unreachable")
    : ["ok", "warn", "error"].includes(data.status) ? t(`shell.status.${data.status as "ok" | "warn" | "error"}`)
      : data.status
  // Sized for its widest label in the current language so polling never shifts header controls.
  const labels = (["checking", "ok", "warn", "error"] as const).map((k) => t(`shell.status.${k}`))
  const widest = labels.reduce((a, b) => (visualWidth(b) > visualWidth(a) ? b : a))
  const provider = data?.providers?.chat_provider ?? "claude"
  const dot: Record<string, string> = {
    ok: "bg-success", warn: "bg-warning", error: "bg-destructive", pending: "bg-gray-600",
  }
  return (
    <Link
      to="/governance?tab=status"
      id="status-badge"
      data-status={tone}
      title={t("shell.status.title")}
      aria-label={t("shell.status.aria", { label })}
      className="inline-flex h-8 items-center gap-2 rounded-full border border-gray-400 bg-background-100 px-2.5 text-label-12 font-medium whitespace-nowrap text-gray-1000 transition-colors outline-none hover:border-gray-500 hover:bg-gray-100 focus-visible:focus-ring"
    >
      <span className={cn("size-1.5 shrink-0 rounded-full", dot[tone])} aria-hidden />
      <span
        data-sizer={widest}
        data-sizer-wide={`${widest} · ${provider}`}
        id="status-badge-text"
        className="grid before:invisible before:col-start-1 before:row-start-1 before:h-0 before:overflow-hidden before:content-[attr(data-sizer)] sm:before:content-[attr(data-sizer-wide)]"
      >
        <span className="col-start-1 row-start-1">
          {label}
          {data?.providers && <span className="hidden text-gray-900 sm:inline"> · {data.providers.chat_provider}</span>}
        </span>
      </span>
    </Link>
  )
}

/** The deployment line at the foot of the sidebar: "local only" only when served from
    localhost without accounts or remote hosts; otherwise the active host and version. */
function ServiceFooter() {
  const t = useT()
  const { data } = useStatus()
  const me = useMe()
  const rawApiHost = data?.service_url ? data.service_url.replace(/^https?:\/\//, "").replace(/\/.*$/, "") : ""
  const browserHost = typeof window !== "undefined" ? window.location.host : ""
  const apiIsLocal = !rawApiHost || LOCAL_HOST_RE.test(rawApiHost)
  const browserIsRemote = !!browserHost && !LOCAL_HOST_RE.test(browserHost)
  const host = !apiIsLocal ? rawApiHost : browserIsRemote ? browserHost : (rawApiHost || browserHost || "127.0.0.1")
  const hasRemoteHosts = (data?.remote?.tailscale_hosts?.length ?? 0) > 0
  const isLocalOnly = LOCAL_HOST_RE.test(host) && me.auth !== "accounts" && !hasRemoteHosts
  const parts = [host]
  if (isLocalOnly) parts.push(t("shell.localOnly"))
  if (data?.version) parts.push(`v${data.version}`)
  return (
    <p className="truncate px-2 text-xs text-muted-foreground group-data-[collapsible=icon]:hidden" id="service-footer">
      {parts.join(" · ")}
    </p>
  )
}

/** The foot of the sidebar. With accounts: the account row alone, whose menu holds the
    language and theme choices. Without accounts there is no account row, so the language and
    theme switches stand here: the collapsed icon sidebar stacks them as icons, with tooltips,
    and opens their menus beside the rail; the open sidebar (and the mobile sheet) opens them
    above. */
function SidebarUserArea() {
  const t = useT()
  const { state, isMobile } = useSidebar()
  const [lang] = useLang()
  const me = useMe()
  const hasAccountMenu = me.auth === "accounts" && !!me.user
  const collapsed = state === "collapsed" && !isMobile
  const side = collapsed ? "right" : "top"
  const align = collapsed ? "end" : "start"
  return (
    <div id="sidebar-user-area" data-state={collapsed ? "collapsed" : "expanded"} className="flex flex-col gap-1">
      <UserMenu />
      {!hasAccountMenu && (
        <div className="flex items-center gap-1 group-data-[collapsible=icon]:flex-col">
          <LangToggle menuSide={side} menuAlign={align}
                      tooltip={collapsed ? t("shell.lang.label", { lang: LANG_NAMES[lang] }) : undefined} />
          <ThemeToggle menuSide={side} menuAlign={align} className="size-8"
                       tooltip={collapsed ? t("shell.theme") : undefined} />
        </div>
      )}
    </div>
  )
}

/** The number of review items waiting (pending-count, polled every 30 s). */
function ReviewBadge({ sr = false }: { sr?: boolean }) {
  const t = useT()
  const { data } = usePendingCount()
  const n = data?.counts?.total ?? 0
  if (!n) return null
  // the visible badge sits outside the link; the link itself carries the count for readers
  if (sr) {
    return (
      <>
        <span className="sr-only"> ({t("nav.review.badge", { n })})</span>
        {/* the collapsed (icon) sidebar hides the number badge: a dot on the icon instead */}
        <span aria-hidden data-review-dot
              className="absolute top-1 right-1 hidden size-1.5 rounded-full bg-gray-1000 group-data-[collapsible=icon]:block" />
      </>
    )
  }
  return (
    <SidebarMenuBadge id="review-badge" data-count={n} aria-hidden
                      className="rounded-full bg-gray-200 text-gray-1000 tabular-nums">
      {n > 99 ? "99+" : n}
    </SidebarMenuBadge>
  )
}

function AppSidebar() {
  const { pathname: routerPath, search } = useLocation()
  const pathname = pagePathname(routerPath)
  const { state, setOpenMobile, isMobile } = useSidebar()
  const collapsed = state === "collapsed" && !isMobile
  const t = useT()
  const nav = useNav()
  // the review badge polls the project: not on pages without one (accounts: no membership yet)
  const scope = useProject()
  const accounts = useAccounts()
  const hasProject = !(accounts && scope && !scope.project)
  const inAuthority = inAuthorityPath(pathname)
  const authorityTab = resolveAuthorityTab(search)
  const close = () => { if (isMobile) setOpenMobile(false) }
  return (
    <Sidebar collapsible="icon" aria-label={inAuthority ? t("shell.authorityMenu") : t("shell.mainMenu")}>
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton size="lg" asChild tooltip="Ontology">
              <Link to="/" onClick={close}>
                <span className="flex aspect-square size-8 items-center justify-center" aria-hidden>
                  <BrandMark size={28} />
                </span>
                <span className="grid flex-1 text-left leading-tight">
                  <span className="text-heading-14">Ontology</span>
                  <span className="truncate text-xs text-muted-foreground">
                    {t("shell.tagline")}
                  </span>
                </span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
        <ProjectSwitcher />
        {hasProject && <SurfaceSwitcher inAuthority={inAuthority} onNavigate={close} />}
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupContent>
            {inAuthority ? (
              <SidebarMenu>
                {AUTHORITY_TABS.map((tab) => {
                  const active = authorityTab === tab.id
                  return (
                    <SidebarMenuItem key={tab.id}>
                      <SidebarMenuButton asChild tooltip={tab.label} isActive={active}>
                        <Link to={`/authority?tab=${tab.id}`} data-authority-tab={tab.id}
                              aria-label={collapsed ? tab.label : undefined}
                              aria-current={active ? "page" : undefined} onClick={close}>
                          <tab.icon aria-hidden />
                          <span>{tab.label}</span>
                        </Link>
                      </SidebarMenuButton>
                    </SidebarMenuItem>
                  )
                })}
                <SidebarMenuItem>
                  <SidebarMenuButton asChild tooltip={t("shell.surface.backToWorkspace")}>
                    <Link to="/" data-surface-back className="text-muted-foreground" onClick={close}>
                      <ArrowLeft aria-hidden />
                      <span>{t("shell.surface.backToWorkspace")}</span>
                    </Link>
                  </SidebarMenuButton>
                </SidebarMenuItem>
              </SidebarMenu>
            ) : (
              <SidebarMenu>
                {nav.map((item) => (
                  <SidebarMenuItem key={item.path}>
                    <SidebarMenuButton asChild tooltip={item.label}
                                       isActive={isCurrent(item, pathname)}>
                      <Link to={item.path} data-nav={item.id} className="relative"
                               aria-label={collapsed && item.id !== "review" ? item.label : undefined}
                               aria-current={isCurrent(item, pathname) ? "page" : undefined}
                               onClick={close}>
                        <item.icon aria-hidden />
                        <span>{item.label}</span>
                        {item.id === "review" && hasProject && <ReviewBadge sr />}
                      </Link>
                    </SidebarMenuButton>
                    {item.id === "review" && hasProject && <ReviewBadge />}
                  </SidebarMenuItem>
                ))}
                {/* the surface switch is hidden in the icon sidebar: the way to Authority as an icon */}
                {hasProject && (
                  <SidebarMenuItem className="hidden group-data-[collapsible=icon]:block">
                    <SidebarMenuButton asChild tooltip={AUTHORITY.label}>
                      <Link to="/authority" data-surface-icon="authority" onClick={close}>
                        <ShieldCheck aria-hidden />
                        <span>{AUTHORITY.label}</span>
                      </Link>
                    </SidebarMenuButton>
                  </SidebarMenuItem>
                )}
              </SidebarMenu>
            )}
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
      <SidebarFooter>
        <SidebarUserArea />
        <ServiceFooter />
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  )
}

function Crumbs() {
  const { pathname: routerPath, search } = useLocation()
  const pathname = pagePathname(routerPath)
  const t = useT()
  const scope = useProject()
  const me = useMe()
  const onProjects = pathname.startsWith("/projects")
  const unscoped = onProjects || pathname.startsWith("/users")
  const name = projectName(scope?.project, scope?.slug)
  const inAuthority = inAuthorityPath(pathname)
  // a page outside the sidebar hangs under the entry that lights up for it
  // (Graph under Ontology; Members, Audit log, Settings, Status and Setup under Governance)
  const page = OTHER_PAGES.find((n) => isCurrent(n, pathname))
  const entry = NAV.find((n) => isCurrent(n, pathname))
  const parent = inAuthority ? AUTHORITY : page && entry && entry !== page ? entry : undefined
  const parentOpen = !!parent && (!parent.permission || allows(me, parent.permission, scope?.slug, scope?.project?.permissions))
  const parentLabel = inAuthority ? t("shell.surface.authority") : parent?.label
  const current = onProjects ? t("projects.title")
    : inAuthority ? AUTHORITY_TABS.find((tab) => tab.id === resolveAuthorityTab(search))!.label
      : (page ?? entry)?.label ?? t("shell.notFound")
  return (
    <Breadcrumb>
      <BreadcrumbList>
        <BreadcrumbItem className="hidden sm:inline-flex">
          <Link to="/" className="flex items-center gap-1.5 hover:text-foreground">
            <BrandMark size={16} />Ontology
          </Link>
        </BreadcrumbItem>
        <BreadcrumbSeparator className="hidden sm:inline-flex" />
        {!unscoped && name && (
          <>
            <BreadcrumbItem className="hidden min-w-0 md:inline-flex">
              <Link to="/" className="max-w-48 truncate hover:text-foreground" id="crumb-project">{name}</Link>
            </BreadcrumbItem>
            <BreadcrumbSeparator className="hidden md:inline-flex" />
          </>
        )}
        {parent && (
          <>
            <BreadcrumbItem className="hidden sm:inline-flex">
              {parentOpen
                ? <Link to={parent.path} className="hover:text-foreground" id="crumb-parent">{parentLabel}</Link>
                : <span id="crumb-parent">{parentLabel}</span>}
            </BreadcrumbItem>
            <BreadcrumbSeparator className="hidden sm:inline-flex" />
          </>
        )}
        <BreadcrumbItem>
          <BreadcrumbPage>{current}</BreadcrumbPage>
        </BreadcrumbItem>
      </BreadcrumbList>
    </Breadcrumb>
  )
}

export function AppShell() {
  const routerPath = useLocation().pathname
  const pathname = pagePathname(routerPath)
  const slug = useProject()?.slug
  // below the project's grade: content pages show one blocked state, management pages work
  const blocked = useLocked() && isBlockedPage(routerPath)
  // the graph canvas and the workbench's panes fill the area under the header
  const fullBleed = !blocked && (pathname.startsWith("/graph") || pathname.startsWith("/playground"))
  const wide = typeof window === "undefined" || window.innerWidth >= 1024
  // the language switch remounts the tree: keep the user's collapsed/expanded choice (sidebar cookie)
  const saved = typeof document === "undefined" ? undefined
    : document.cookie.match(/(?:^|;\s*)sidebar_state=(true|false)/)?.[1]
  const t = useT()
  return (
    <SidebarProvider defaultOpen={wide && saved !== "false"}>
      <a href="#main" id="skip-to-content"
         className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-gray-1000 focus:px-3 focus:py-2 focus:text-button-14 focus:text-background-100 focus:focus-ring">
        {t("shell.skipToContent")}
      </a>
      <AppSidebar />
      <SidebarInset className="min-w-0 bg-background-200">
        <header className="sticky top-0 z-10 flex h-14 shrink-0 items-center gap-2 border-b border-gray-400
                           bg-background-100/95 px-4 backdrop-blur">
          <SidebarTrigger className="-ml-1" aria-label={t("shell.toggleMenu")} />
          <Separator orientation="vertical" className="mr-1 data-[orientation=vertical]:h-4" />
          <Crumbs />
          <div className="ml-auto flex shrink-0 items-center gap-2">
            <button type="button" id="cmd-trigger" onClick={openCommandMenu} aria-label={t("shell.search.aria")}
                    className="inline-flex h-8 items-center gap-2 rounded-md border border-gray-400 bg-background-100 px-2.5 text-label-13 text-gray-900 transition-colors outline-none hover:border-gray-500 hover:text-gray-1000 focus-visible:focus-ring">
              <Search className="size-3.5 shrink-0" aria-hidden />
              <span className="hidden lg:inline">{t("shell.search")}</span>
              <kbd className="hidden items-center rounded-sm border border-gray-400 bg-background-200 px-1.5 py-0.5 font-mono text-[11px] leading-none text-gray-900 sm:inline-flex">
                ⌘K
              </kbd>
            </button>
            <StatusBadge />
          </div>
        </header>
        <main id="main" className={cn("w-full min-w-0 flex-1",
                                      fullBleed ? "p-0" : "mx-auto max-w-[1200px] px-4 py-8 sm:px-6 sm:py-10")}>
          <div className={cn(fullBleed && "[&>#archived-banner]:m-4")}><ArchivedBanner /></div>
          {/* a new project remounts the page: no state of the previous project's page stays */}
          {blocked ? <ClearanceBlocked /> : <Outlet key={slug} />}
        </main>
      </SidebarInset>
      <CommandMenu />
    </SidebarProvider>
  )
}
