import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router"

import App from "@/App"
import { TooltipProvider } from "@/components/ui/tooltip"
import { LangProvider } from "@/i18n"
import { setCurrentProject, setImplicitProject, type Project } from "@/lib/api"
import type { Me } from "@/lib/auth"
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
  status: "ok", version: "0.3.0", kordoc_available: true, ocr_ready: false, vision_model: null,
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

function routes(accounts: boolean) {
  return {
    "GET /auth/me": accounts ? ME : () => json(404, { error: "unknown", detail: "no accounts" }),
    "GET /projects": () => ({ projects: [MAIN], default: "main" }),
    "GET /status": STATUS, "GET /sources": { sources: [] },
    "GET /ontology": () => json(404, { error: "no_snapshot", detail: "no ontology yet" }),
    "GET /runs": { runs: [] }, "GET /exports": { exports: [] }, "GET /samples": [],
    "GET /review/pending-count": { pending: 0, unapplied: 0, by_category: {} },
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
const footer = () => document.getElementById("sidebar-user-area")!

beforeEach(() => {
  vi.stubGlobal("EventSource", FakeEventSource)
  setCurrentProject(null)
})
afterEach(() => { setCurrentProject(null); setImplicitProject(null) })

describe("sidebar footer controls", () => {
  it("keeps the account row in the sidebar footer, with language and theme in its menu", async () => {
    mockFetch(routes(true))
    renderApp("/p/main/sources")
    const account = await screen.findByRole("button", { name: "Account: Kim" })
    expect(footer()).toBeInTheDocument()
    expect(footer().closest("[data-sidebar=footer]")).not.toBeNull()

    // the header keeps the status badge only
    expect(within(header()).queryByRole("button", { name: /Language/ })).toBeNull()
    expect(within(header()).queryByRole("button", { name: "Change theme" })).toBeNull()
    expect(header().querySelector("#lang-toggle, #user-menu")).toBeNull()
    expect(header().querySelector("#status-badge")).not.toBeNull()
    expect(header().querySelector("#status-badge")).toHaveAttribute("href", "/p/main/status")

    expect(footer()).toContainElement(account)
    expect(account.id).toBe("user-menu")
    // with accounts the footer is the account row alone
    expect(document.getElementById("lang-toggle")).toBeNull()
    expect(within(footer()).queryByRole("button", { name: "Change theme" })).toBeNull()
    // the profile row shows who is signed in
    expect(within(account).getByText("Kim")).toBeInTheDocument()
    expect(within(account).getByText("kim@example.com")).toBeInTheDocument()

    // the dropdown keeps its items
    const user = userEvent.setup()
    await user.click(account)
    const menu = await screen.findByRole("menu")
    expect(menu.id).toBe("user-menu-content")
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toBeInTheDocument()
    // and holds the language and theme choices
    const languages = within(menu).getByRole("group", { name: "Language" })
    expect(within(languages).getByRole("menuitemradio", { name: "English" })).toBeChecked()
    expect(within(languages).getByRole("menuitemradio", { name: "한국어" })).not.toBeChecked()
    const themes = within(menu).getByRole("group", { name: "Theme" })
    for (const name of ["Light", "Dark", "System"]) {
      expect(within(themes).getByRole("menuitemradio", { name })).toBeInTheDocument()
    }
  })

  it("switches the language from the account menu and gives the focus back to the account row", async () => {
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
    localStorage.clear()
  })

  it("keeps the controls (without the account row) when accounts are off", async () => {
    mockFetch(routes(false))
    renderApp("/sources")
    await screen.findByRole("heading", { name: "Sources" })
    expect(document.getElementById("user-menu")).toBeNull()
    expect(footer()).toContainElement(document.getElementById("lang-toggle"))
    expect(within(footer()).getByRole("button", { name: "Change theme" })).toBeInTheDocument()
    expect(within(header()).queryByRole("button", { name: "Change theme" })).toBeNull()
  })

  it("keeps the controls reachable in the collapsed icon sidebar", async () => {
    mockFetch(routes(true))
    renderApp("/p/main/sources")
    await screen.findByRole("button", { name: "Account: Kim" })
    const user = userEvent.setup()
    await user.click(within(header()).getByRole("button", { name: "Toggle menu" }))
    await waitFor(() =>
      expect(document.querySelector("[data-slot=sidebar][data-state=collapsed]")).not.toBeNull())
    expect(footer()).toContainElement(screen.getByRole("button", { name: "Account: Kim" }))
    expect(footer().dataset.state).toBe("collapsed")
    // the account menu still opens from the rail, with the language and theme choices
    await user.click(screen.getByRole("button", { name: "Account: Kim" }))
    const menu = await screen.findByRole("menu")
    expect(within(menu).getByRole("group", { name: "Language" })).toBeInTheDocument()
    expect(within(menu).getByRole("group", { name: "Theme" })).toBeInTheDocument()
  })

  it("keeps the switches reachable in the collapsed icon sidebar when accounts are off", async () => {
    document.cookie = "sidebar_state=; path=/; max-age=0"
    mockFetch(routes(false))
    renderApp("/sources")
    await screen.findByRole("heading", { name: "Sources" })
    const user = userEvent.setup()
    await user.click(within(header()).getByRole("button", { name: "Toggle menu" }))
    await waitFor(() =>
      expect(document.querySelector("[data-slot=sidebar][data-state=collapsed]")).not.toBeNull())
    expect(footer()).toContainElement(screen.getByRole("button", { name: "Language: English" }))
    expect(within(footer()).getByRole("button", { name: "Change theme" })).toBeInTheDocument()
  })

  it("stays collapsed after a language switch remounts the tree", async () => {
    document.cookie = "sidebar_state=; path=/; max-age=0"
    mockFetch(routes(true))
    renderApp("/p/main/sources")
    await screen.findByRole("button", { name: "Account: Kim" })
    const user = userEvent.setup()
    await user.click(within(header()).getByRole("button", { name: "Toggle menu" }))
    await waitFor(() =>
      expect(document.querySelector("[data-slot=sidebar][data-state=collapsed]")).not.toBeNull())
    await user.click(screen.getByRole("button", { name: "Account: Kim" }))
    await user.click(await screen.findByRole("menuitemradio", { name: "한국어" }))
    await waitFor(() => expect(document.documentElement.lang).toBe("ko"))
    await screen.findByRole("button", { name: "계정: Kim" })
    expect(document.querySelector("[data-slot=sidebar][data-state=collapsed]")).not.toBeNull()
    document.cookie = "sidebar_state=; path=/; max-age=0"
    localStorage.clear()
  })
})
