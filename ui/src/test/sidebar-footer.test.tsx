import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router"

import App from "@/App"
import { TooltipProvider } from "@/components/ui/tooltip"
import { LangProvider } from "@/i18n"
import { setLang, t } from "@/i18n/core"
import { setCurrentProject, setImplicitProject, type Project } from "@/lib/api"
import type { Me } from "@/lib/auth"
import { josa, JOSA_EUL_REUL, JOSA_EURO_RO, JOSA_I_GA } from "@/lib/hangul"
import FORMATS from "@/test/fixtures/formats.json"
import { mockFetch } from "@/test/utils"

class FakeEventSource {
  static CLOSED = 2
  readyState = 0
  onopen = null
  onerror = null
  onmessage = null
  url: string
  constructor(url: string) { this.url = url }
  addEventListener() {}
  close() {}
}

const PERMS = ["project.read", "exports.read", "playground.ask"]

const MAIN: Project = {
  id: "id-main", slug: "main", name: "Main", description: "", created_at: "2026-11-01T00:00:00Z",
  archived_at: null, archived: false, default: true, latest_revision: null, latest_revision_at: null, sources: 0,
  last_build: null, last_run: null, active: false, api_base: "/api/projects/main", role: "viewer", permissions: PERMS,
}

const USER = {
  id: "u1", email: "kim@example.com", name: "Kim", is_admin: false, created_at: "2026-11-01T00:00:00Z",
  disabled_at: null, last_login_at: "2026-11-24T00:00:00Z", has_password: true, active: true,
}

const ME: Me = {
  auth: "accounts", authenticated: true, actor: USER.email, via: "session", user: USER, is_admin: false,
  memberships: [{ project_id: "id-main", slug: "main", name: "Main", archived: false, role: "viewer", permissions: PERMS }],
  permissions: { main: PERMS }, installation_permissions: [], magic_link_enabled: false,
  session_expires_at: "2026-11-25T00:00:00Z",
}

const STATUS = {
  status: "ok", version: "0.5.0", kordoc_available: true, ocr_ready: false, vision_model: null,
  formats: FORMATS, service_url: "http://127.0.0.1:7800",
  providers: {
    chat_provider: "claude", chat_model: "claude-sonnet-5-5", embed_provider: "ollama", embed_model: "bge-m3",
    openai_base_url: "",
    chat: { name: "claude", model: "claude-sonnet-5-5", available: true, logged_in: true,
            detail: "logged in", remedy: "", last_test: null },
    embed: { name: "ollama", model: "bge-m3" },
  },
  checks: { backend: { status: "ok", detail: "" }, postgres: { status: "ok", detail: "" } },
  doctor: "uv run onto doctor", upload_max_mb: 200,
}

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } })

function routes(accounts: boolean, statusOver: Partial<typeof STATUS> = {}) {
  return {
    "GET /auth/me": accounts ? ME : () => json(404, { error: "unknown", detail: "no accounts" }),
    "GET /projects": () => ({ projects: [MAIN], default: "main" }),
    "GET /status": { ...STATUS, ...statusOver },
    "GET /sources": { sources: [] },
    "GET /ontology": () => json(404, { error: "no_snapshot", detail: "no ontology yet" }),
    "GET /runs": { runs: [] }, "GET /exports": { exports: [] }, "GET /samples": [],
    "GET /review/pending-count": { pending: 0, unapplied: 0, counts: { total: 0 } },
  }
}

function renderApp(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <TooltipProvider><LangProvider><App /></LangProvider></TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const header = () => document.querySelector("header")!
const sidebarFooter = () => document.querySelector<HTMLElement>("[data-sidebar=footer]")!
const userArea = () => document.getElementById("sidebar-user-area")!
const footer = () => document.getElementById("service-footer")!

beforeEach(() => {
  vi.stubGlobal("EventSource", FakeEventSource)
  setCurrentProject(null)
  setLang("en", false)
  localStorage.clear()
})
afterEach(() => {
  setCurrentProject(null)
  setImplicitProject(null)
  setLang("en", false)
  localStorage.clear()
})

describe("sidebar footer, header controls & deployment line", () => {
  it("renders the account menu in the sidebar footer, the ⌘K trigger and status badge in the header", async () => {
    mockFetch(routes(true))
    renderApp("/p/main/sources")
    const account = await screen.findByRole("button", { name: "Account: Kim" })
    expect(userArea()).toBeInTheDocument()
    expect(sidebarFooter()).toContainElement(account)
    expect(header()).not.toContainElement(account)
    expect(sidebarFooter()).toContainElement(footer())
    expect(account.id).toBe("user-menu")

    // With accounts, language and theme live inside the account menu rather than separate footer buttons
    expect(document.getElementById("lang-toggle")).toBeNull()
    expect(within(userArea()).queryByRole("button", { name: "Change theme" })).toBeNull()
    expect(header().querySelector("#status-badge")).toHaveAttribute("href", "/p/main/governance?tab=status")
    expect(header().querySelector("#cmd-trigger")).not.toBeNull()
    expect(document.getElementById("skip-to-content")).toHaveAttribute("href", "#main")

    // The dropdown keeps Sign out, Language and Theme choices
    const user = userEvent.setup()
    await user.click(account)
    const menu = await screen.findByRole("menu")
    expect(menu.id).toBe("user-menu-content")
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toBeInTheDocument()
    const languages = within(menu).getByRole("group", { name: "Language" })
    expect(within(languages).getByRole("menuitemradio", { name: "English" })).toBeChecked()
    expect(within(languages).getByRole("menuitemradio", { name: "한국어" })).not.toBeChecked()
    const themes = within(menu).getByRole("group", { name: "Theme" })
    for (const name of ["Light", "Dark", "System"]) {
      expect(within(themes).getByRole("menuitemradio", { name })).toBeInTheDocument()
    }
  })

  it("switches the language from the account menu and restores focus to the trigger", async () => {
    mockFetch(routes(true))
    renderApp("/p/main/sources")
    const user = userEvent.setup()
    await user.click(await screen.findByRole("button", { name: "Account: Kim" }))
    await user.click(await screen.findByRole("menuitemradio", { name: "한국어" }))
    await waitFor(() => expect(document.documentElement.lang).toBe("ko"))
    await waitFor(() => expect(document.activeElement?.id).toBe("user-menu"))
    await user.click(document.getElementById("user-menu")!)
    const languages = await screen.findByRole("group", { name: "언어" })
    expect(within(languages).getByRole("menuitemradio", { name: "한국어" })).toBeChecked()
  })

  it("renders LangToggle and ThemeToggle in the sidebar footer when accounts are off", async () => {
    mockFetch(routes(false))
    renderApp("/sources")
    await screen.findByRole("heading", { name: "Sources" })
    expect(document.getElementById("user-menu")).toBeNull()
    expect(sidebarFooter()).toContainElement(userArea())
    expect(userArea()).toContainElement(document.getElementById("lang-toggle"))
    expect(within(userArea()).getByRole("button", { name: "Change theme" })).toBeInTheDocument()
  })

  it("opens the command menu when clicking the visible ⌘K search trigger", async () => {
    mockFetch(routes(false))
    renderApp("/sources")
    await screen.findByRole("heading", { name: "Sources" })
    const user = userEvent.setup()
    await user.click(document.getElementById("cmd-trigger")!)
    expect(await screen.findByPlaceholderText("Pages, concepts…")).toBeInTheDocument()
    expect(screen.getAllByText("Authority (BYOA)").length).toBeGreaterThanOrEqual(1)
    // the sidebar and the command menu both name it
    expect(screen.getAllByText("Governance").length).toBeGreaterThanOrEqual(2)
  })

  it("shows accurate deployment topology in the footer instead of hardcoded local-only", async () => {
    // Local + accounts off => includes "local only"
    mockFetch(routes(false))
    const first = renderApp("/sources")
    await screen.findByRole("heading", { name: "Sources" })
    await waitFor(() => expect(footer().textContent).toContain("127.0.0.1:7800 · local only · v0.5.0"))
    first.unmount()

    // Accounts mode on remote domain => never shows "local only"
    mockFetch(routes(true, { service_url: "https://ontology.kimtoma.com" }))
    renderApp("/p/main/sources")
    await screen.findByRole("button", { name: "Account: Kim" })
    await waitFor(() => expect(footer().textContent).toContain("ontology.kimtoma.com · v0.5.0"))
    expect(footer().textContent).not.toContain("local only")
  })

  it("switches the sidebar between the Workspace entries and the Authority entries", async () => {
    mockFetch(routes(false))
    renderApp("/p/main/sources")
    await screen.findByRole("heading", { name: "Sources" })
    const tabs = [...document.querySelectorAll("[data-sidebar=group] [data-nav]")].map((e) => e.getAttribute("data-nav"))
    expect(tabs).toEqual(["overview", "sources", "ontology", "review", "playground", "eval", "connect", "governance"])

    const user = userEvent.setup()
    await user.click(document.querySelector("#surface-switcher [data-surface=authority]")!)
    await waitFor(() => expect(document.querySelectorAll("[data-sidebar=group] [data-authority-tab]")).toHaveLength(3))
    const authorityTabs = [...document.querySelectorAll("[data-sidebar=group] [data-authority-tab]")].map(
      (e) => e.getAttribute("data-authority-tab"),
    )
    expect(authorityTabs).toEqual(["feed", "agents", "verify"])
    expect(document.querySelector("[data-sidebar=group] [data-nav]")).toBeNull()
    expect(document.querySelector("[data-authority-tab=feed]")).toHaveAttribute("aria-current", "page")
    expect(document.querySelector("header [aria-current=page]")).toHaveTextContent("Decision feed")
    expect(document.getElementById("crumb-parent")).toHaveTextContent("Authority")

    await user.click(document.querySelector("[data-surface-back]")!)
    await waitFor(() => expect(document.querySelectorAll("[data-sidebar=group] [data-nav]")).toHaveLength(8))
  })

  it("selects natural Korean particles via josa() and t()", () => {
    expect(josa("ops-ui", JOSA_EUL_REUL)).toBe("ops-ui를")
    expect(josa("main", JOSA_EUL_REUL)).toBe("main을")
    expect(josa("r2", JOSA_EUL_REUL)).toBe("r2를")
    expect(josa("r3", JOSA_EUL_REUL)).toBe("r3을")
    expect(josa("r1", JOSA_EURO_RO)).toBe("r1로")
    expect(josa("r3", JOSA_EURO_RO)).toBe("r3으로")
    expect(josa("서울", JOSA_EURO_RO)).toBe("서울로")
    expect(josa("계약", JOSA_I_GA)).toBe("계약이")
    expect(josa("문서", JOSA_I_GA)).toBe("문서가")

    setLang("ko", false)
    expect(t("projects.delete.confirmLabel", { slug: "ops-ui" })).toBe("확인하려면 ops-ui를 입력하세요")
    expect(t("publish.done", { n: 2 })).toBe("r2를 게시했습니다")
    expect(t("publish.done", { n: 3 })).toBe("r3을 게시했습니다")
  })
})
