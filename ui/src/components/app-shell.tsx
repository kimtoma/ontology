import { Outlet, useLocation } from "react-router"

import { ArchivedBanner } from "@/components/archived-banner"
import { ClearanceBlocked } from "@/components/clearance-blocked"
import { BrandMark } from "@/components/brand-mark"
import { CommandMenu } from "@/components/command-menu"
import { ProjectLink as Link, ProjectNavLink as NavLink } from "@/components/project-link"
import { ProjectSwitcher } from "@/components/project-switcher"

import { LangToggle } from "@/components/lang-toggle"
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
import { isBlockedPage } from "@/lib/clearance"
import { isCurrent, NAV, OTHER_PAGES, useNav } from "@/components/nav"
import { UserMenu } from "@/components/user-menu"
import { allows, useAccounts, useMe } from "@/lib/auth"
import { usePendingCount, useStatus } from "@/hooks/queries"
import { pagePathname, projectName, useLocked, useProject } from "@/lib/project"
import { cn } from "@/lib/utils"
import { LANG_NAMES, useLang, useT } from "@/i18n"

/** Rough rendered width of a label: CJK glyphs are about 1.7 Latin ones wide. */
const visualWidth = (s: string) => [...s].reduce((n, c) => n + (c.charCodeAt(0) >= 0x2e80 ? 1.7 : 1), 0)

function StatusBadge() {
  const t = useT()
  const { data, isError, isPending } = useStatus()
  const tone = isError ? "error" : data?.status ?? "pending"
  const label = isPending ? t("shell.status.checking") : isError ? t("shell.status.unreachable")
    : ["ok", "warn", "error"].includes(data.status) ? t(`shell.status.${data.status as "ok" | "warn" | "error"}`)
      : data.status
  // The badge is sized for its widest state in the current language (checking / healthy /
  // warning / problem, plus the provider on sm+), not for the one it shows: a hidden sizer
  // string in a ::before stacks under the real text in one grid cell. "Service unreachable"
  // is the exceptional state and may grow the badge.
  const labels = (["checking", "ok", "warn", "error"] as const).map((k) => t(`shell.status.${k}`))
  const widest = labels.reduce((a, b) => (visualWidth(b) > visualWidth(a) ? b : a))
  const provider = data?.providers?.chat_provider ?? "claude"
  const dot: Record<string, string> = {
    ok: "bg-success", warn: "bg-warning", error: "bg-destructive", pending: "bg-muted-foreground",
  }
  return (
    <Link to="/status" id="status-badge" data-status={tone}
          title={t("shell.status.title")}
          aria-label={t("shell.status.aria", { label })}
          className="inline-flex h-8 items-center gap-2 rounded-full border border-gray-400 px-3 text-label-12 font-medium
                     whitespace-nowrap outline-none hover:bg-gray-100 focus-visible:focus-ring">
      <span className={cn("size-2 rounded-full", dot[tone])} aria-hidden />
      <span data-sizer={widest} data-sizer-wide={`${widest} · ${provider}`} id="status-badge-text"
            className="grid before:invisible before:col-start-1 before:row-start-1 before:h-0 before:overflow-hidden
                       before:content-[attr(data-sizer)] sm:before:content-[attr(data-sizer-wide)]">
        <span className="col-start-1 row-start-1">
          {label}
          {data?.providers && <span className="hidden text-muted-foreground sm:inline"> · {data.providers.chat_provider}</span>}
        </span>
      </span>
    </Link>
  )
}

function ServiceFooter() {
  const t = useT()
  const { data } = useStatus()
  const host = data?.service_url ? data.service_url.replace(/^https?:\/\//, "") : "127.0.0.1"
  return (
    <p className="truncate px-2 text-xs text-muted-foreground group-data-[collapsible=icon]:hidden">
      {host} · {t("shell.localOnly")}{data?.version ? ` · v${data.version}` : ""}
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
              className="absolute top-1 right-1 hidden size-2 rounded-full bg-primary group-data-[collapsible=icon]:block" />
      </>
    )
  }
  return (
    <SidebarMenuBadge id="review-badge" data-count={n} aria-hidden
                      className="rounded-full bg-blue-200 text-blue-900">
      {n > 99 ? "99+" : n}
    </SidebarMenuBadge>
  )
}

function AppSidebar() {
  const pathname = pagePathname(useLocation().pathname)
  const { setOpenMobile, isMobile } = useSidebar()
  const t = useT()
  const nav = useNav()
  // the review badge polls the project: not on pages without one (accounts: no membership yet)
  const scope = useProject()
  const accounts = useAccounts()
  const hasProject = !(accounts && scope && !scope.project)
  return (
    <Sidebar collapsible="icon" aria-label={t("shell.mainMenu")}>
      <SidebarHeader>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton size="lg" asChild tooltip="Ontology">
              <Link to="/" onClick={() => isMobile && setOpenMobile(false)}>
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
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupContent>
            <SidebarMenu>
              {nav.map((item) => (
                <SidebarMenuItem key={item.path}>
                  <SidebarMenuButton asChild tooltip={item.label}
                                     isActive={isCurrent(item, pathname)}>
                    <NavLink to={item.path} data-nav={item.id} end={item.path === "/"} className="relative"
                             onClick={() => isMobile && setOpenMobile(false)}>
                      <item.icon aria-hidden />
                      <span>{item.label}</span>
                      {item.id === "review" && hasProject && <ReviewBadge sr />}
                    </NavLink>
                  </SidebarMenuButton>
                  {item.id === "review" && hasProject && <ReviewBadge />}
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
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
  const pathname = pagePathname(useLocation().pathname)
  const item = [...NAV, ...OTHER_PAGES].find((n) => isCurrent(n, pathname))
  const t = useT()
  const scope = useProject()
  const onProjects = pathname.startsWith("/projects")
  const unscoped = onProjects || pathname.startsWith("/users")
  const name = projectName(scope?.project, scope?.slug)
  const me = useMe()
  // the status page hangs under Settings, which only owners may open
  const parent = pathname.startsWith("/status") ? NAV.find((n) => n.id === "settings") : undefined
  const parentOpen = !!parent && (!parent.permission || allows(me, parent.permission, scope?.slug, scope?.project?.permissions))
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
                ? <Link to={parent.path} className="hover:text-foreground" id="crumb-parent">{parent.label}</Link>
                : <span id="crumb-parent">{parent.label}</span>}
            </BreadcrumbItem>
            <BreadcrumbSeparator className="hidden sm:inline-flex" />
          </>
        )}
        <BreadcrumbItem>
          <BreadcrumbPage>{onProjects ? t("projects.title") : item?.label ?? t("shell.notFound")}</BreadcrumbPage>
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
  // the graph canvas and the playground's panes fill the area under the header
  const fullBleed = !blocked && (pathname.startsWith("/graph") || pathname.startsWith("/playground"))
  const wide = typeof window === "undefined" || window.innerWidth >= 1024
  // the language switch remounts the tree: keep the user's collapsed/expanded choice (sidebar cookie)
  const saved = typeof document === "undefined" ? undefined
    : document.cookie.match(/(?:^|;\s*)sidebar_state=(true|false)/)?.[1]
  const t = useT()
  return (
    <SidebarProvider defaultOpen={wide && saved !== "false"}>
      <AppSidebar />
      <SidebarInset className="min-w-0">
        <header className="sticky top-0 z-10 flex h-14 shrink-0 items-center gap-2 border-b border-gray-400
                           bg-background-100/95 px-4 backdrop-blur">
          <SidebarTrigger className="-ml-1" aria-label={t("shell.toggleMenu")} />
          <Separator orientation="vertical" className="mr-1 data-[orientation=vertical]:h-4" />
          <Crumbs />
          <div className="ml-auto flex items-center gap-1">
            <StatusBadge />
          </div>
        </header>
        <main id="main" className={cn("mx-auto w-full min-w-0 flex-1",
                                      fullBleed ? "p-0" : "max-w-6xl px-4 py-6 sm:px-6")}>
          <div className={cn(fullBleed && "[&>#archived-banner]:m-4")}><ArchivedBanner /></div>
          {/* a new project remounts the page: no state of the previous project's page stays */}
          {blocked ? <ClearanceBlocked /> : <Outlet key={slug} />}
        </main>
      </SidebarInset>
      <CommandMenu />
    </SidebarProvider>
  )
}
