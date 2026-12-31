import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes, useLocation } from "react-router"
import { Toaster } from "sonner"

import App from "@/App"
import { RequireAuth } from "@/components/auth-gate"
import { TooltipProvider } from "@/components/ui/tooltip"
import { retryUnlessCleared } from "@/hooks/queries"
import { ApiError, setCurrentProject, setImplicitProject, type Project } from "@/lib/api"
import {
  AuthContext, detailSummary, noteSigningOut, passwordStrength, readInviteHash, safeNext, type AuditEntry, type Me, type Member, type UserRow,
} from "@/lib/auth"
import { setLang } from "@/i18n/core"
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

const PERMS = {
  viewer: ["project.read", "exports.read", "playground.ask"],
  reviewer: ["project.read", "exports.read", "playground.ask", "review.decide", "review.apply"],
  editor: ["project.read", "exports.read", "playground.ask", "review.decide", "review.apply", "sources.write",
           "runs.start", "agent.tokens", "playground.manage"],
  owner: ["project.read", "exports.read", "playground.ask", "review.decide", "review.apply", "sources.write",
          "runs.start", "agent.tokens", "playground.manage", "project.manage", "members.manage", "audit.read", "sources.grade"],
}
type RoleName = keyof typeof PERMS | "admin"

const project = (slug: string, role: RoleName, extra: Partial<Project> = {}): Project => ({
  id: `id-${slug}`, slug, name: slug[0].toUpperCase() + slug.slice(1), description: "",
  created_at: "2026-11-01T00:00:00Z", archived_at: null, archived: false, default: slug === "main",
  latest_revision: null, latest_revision_at: null, sources: 0, last_build: null, last_run: null,
  active: false, api_base: `/api/projects/${slug}`,
  role: role === "admin" ? "owner" : role, permissions: PERMS[role === "admin" ? "owner" : role], ...extra,
})

const USER = {
  id: "u1", email: "kim@example.com", name: "Kim", is_admin: false, created_at: "2026-11-01T00:00:00Z",
  disabled_at: null, last_login_at: "2026-11-24T00:00:00Z", has_password: true, active: true,
}

function me(role: RoleName | null, extra: Partial<Me> = {}): Me {
  if (role === null) {
    return {
      auth: "accounts", authenticated: false, actor: null, via: null, user: null, is_admin: false, memberships: [],
      permissions: {}, installation_permissions: [], magic_link_enabled: false, session_expires_at: null, ...extra,
    }
  }
  const admin = role === "admin"
  const r = admin ? "owner" : role
  return {
    auth: "accounts", authenticated: true, actor: USER.email, via: "session", user: { ...USER, is_admin: admin },
    is_admin: admin,
    memberships: admin ? [] : [{ project_id: "id-main", slug: "main", name: "Main", archived: false, role: r, permissions: PERMS[r] }],
    permissions: { main: PERMS[r] },
    installation_permissions: admin ? ["project.create", "settings.manage", "users.manage", "audit.read_all", "project.delete"] : [],
    magic_link_enabled: false, session_expires_at: "2026-11-25T00:00:00Z", ...extra,
  }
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

const SOURCE = { name: "hanbit", kind: "files", locator: "/data/hanbit", database: null, built: true, uploaded: false,
                 created_at: "2026-11-01T00:00:00Z", last_run: null, active_run: null }

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } })
const noSnapshot = () => json(404, { error: "no_snapshot", detail: "no ontology yet" })

function routes(role: RoleName | null, extra: Record<string, unknown> = {}, projects?: Project[]) {
  const list = projects ?? [project("main", role ?? "viewer")]
  return {
    "GET /auth/me": me(role),
    "GET /projects": () => ({ projects: list, default: "main" }),
    "GET /status": STATUS, "GET /sources": { sources: [] }, "GET /ontology": noSnapshot,
    "GET /runs": { runs: [] }, "GET /exports": { exports: [] }, "GET /samples": [],
    "GET /review/pending-count": { pending: 0, unapplied: 0, by_category: {} },
    "GET /ontology/revisions": { revisions: [] },
    "GET /agent/tools": { tools: [], protocol: "2025-06-18", mcp_path: "/mcp", rest_base: "/agent/v1", rate_per_min: 60, max_body_bytes: 1 },
    "GET /agent/tokens": { tokens: [] },
    "GET /agent/usage": { days: 30, total: 0, by_token: [], by_tool: [], by_day: [] },
    ...extra,
  }
}

function Probe() {
  const { pathname, search, hash } = useLocation()
  return <output data-testid="location">{pathname + search + hash}</output>
}
const where = () => screen.getByTestId("location").textContent

function renderApp(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <TooltipProvider><App /><Probe /><Toaster /></TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.stubGlobal("EventSource", FakeEventSource)
  setCurrentProject(null)
})
afterEach(() => { setCurrentProject(null); setImplicitProject(null) })

const bodyOf = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}"))

describe("helpers", () => {
  it("reads an invitation fragment, keeps next paths inside the app and rates passwords", () => {
    expect(readInviteHash("#token=abc&purpose=reset")).toEqual({ token: "abc", purpose: "reset" })
    expect(readInviteHash("#token=abc")).toEqual({ token: "abc", purpose: "invite" })
    expect(readInviteHash("#purpose=invite")).toBeNull()
    expect(safeNext("/p/main/sources?x=1")).toBe("/p/main/sources?x=1")
    for (const bad of [null, "", "https://evil.example", "//evil.example", "/\\evil", "/login?next=/x"]) {
      expect(safeNext(bad)).toBe("/")
    }
    expect(passwordStrength("short")).toBe(0)
    expect(passwordStrength("abcdefghijkl")).toBe(1)
    expect(passwordStrength("Abcdefghijk1!xyz")).toBe(3)
    expect(detailSummary({ role: "editor", from: null, n: 2 })).toBe("role: editor · n: 2")
  })
})

describe("accounts off", () => {
  it("shows the app as before: no login page, no user menu, only GET /auth/me", async () => {
    const { calls } = mockFetch({ ...routes("admin"), "GET /auth/me": { ...me(null), auth: "off", authenticated: true } })
    renderApp("/sources")
    await waitFor(() => expect(where()).toBe("/p/main/sources"))
    expect(await screen.findByRole("heading", { name: "Sources" })).toBeInTheDocument()
    expect(document.getElementById("user-menu")).toBeNull()
    expect(document.getElementById("btn-new-source")).toBeEnabled()
    expect(calls.filter((c) => c.path.startsWith("/auth/")).map((c) => `${c.method} ${c.path}`)).toEqual(["GET /auth/me"])
    // Settings stays reachable under the Governance tab, Users does not appear
    expect(document.querySelector("a[data-nav=governance]")).toHaveAttribute("href", "/p/main/governance")
    expect(document.querySelector("a[data-nav=users]")).toBeNull()
  })

  it("treats a service without /api/auth/me (404) as accounts off", async () => {
    const r: Record<string, unknown> = routes("admin")
    delete r["GET /auth/me"]
    mockFetch(r)
    renderApp("/login")
    await waitFor(() => expect(where()).toBe("/p/main"))
    expect(document.getElementById("login-page")).toBeNull()
  })
})

describe("signing in", () => {
  it("sends a signed-out visitor to the login page and back to the page after signing in", async () => {
    let signedIn = false
    const { calls } = mockFetch(routes("editor", {
      "GET /auth/me": () => (signedIn ? me("editor") : me(null)),
      "POST /auth/login": () => { signedIn = true; return me("editor") },
    }))
    renderApp("/p/main/sources")
    await waitFor(() => expect(where()).toBe("/login?next=%2Fp%2Fmain%2Fsources"))
    expect(calls.some((c) => c.path === "/projects")).toBe(false)
    const user = userEvent.setup()
    await user.type(screen.getByLabelText("Email"), "kim@example.com")
    await user.type(screen.getByLabelText("Password"), "correct horse battery")
    expect(screen.getByLabelText("Email")).toHaveAttribute("autocomplete", "username")
    expect(screen.getByLabelText("Password")).toHaveAttribute("autocomplete", "current-password")
    await user.click(screen.getByRole("button", { name: "Sign in" }))
    await waitFor(() => expect(where()).toBe("/p/main/sources"))
    const login = calls.find((c) => c.path === "/auth/login")!
    expect(bodyOf(login.init)).toEqual({ email: "kim@example.com", password: "correct horse battery" })
    expect(await screen.findByRole("button", { name: "Account: Kim" })).toBeInTheDocument()
  })

  it("says wrong credentials generically and keeps the email", async () => {
    mockFetch(routes(null, { "POST /auth/login": () => json(401, { error: "invalid_credentials", detail: "wrong email or password" }) }))
    renderApp("/login")
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText("Email"), "kim@example.com")
    await user.type(screen.getByLabelText("Password"), "wrong password!")
    await user.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Wrong email or password.")
    expect(screen.getByLabelText("Email")).toHaveValue("kim@example.com")
    expect(screen.getByLabelText("Password")).toHaveValue("")
    expect(where()).toBe("/login")
  })

  it("names the wait after too many attempts (429 Retry-After)", async () => {
    mockFetch(routes(null, {
      "POST /auth/login": () => json(429, { error: "too_many_attempts", detail: "too many" }, { "retry-after": "30" }),
    }))
    renderApp("/login")
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText("Email"), "kim@example.com")
    await user.type(screen.getByLabelText("Password"), "whatever password")
    await user.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Try again in 30 seconds.")
  })

  it("asks for an empty field in Korean too", async () => {
    mockFetch(routes(null))
    setLang("ko", false)
    renderApp("/login")
    const user = userEvent.setup()
    await user.click(await screen.findByRole("button", { name: "로그인" }))
    expect(screen.getByRole("alert")).toHaveTextContent("이메일과 비밀번호를 입력하세요.")
  })

  it("offers a sign-in link only with mail set up and always says to check the mail", async () => {
    mockFetch(routes(null))
    const first = renderApp("/login")
    await screen.findByLabelText("Email")
    expect(screen.queryByRole("button", { name: "Email me a sign-in link" })).toBeNull()
    first.unmount()

    const { calls } = mockFetch(routes(null, {
      "GET /auth/me": me(null, { magic_link_enabled: true }),
      "POST /auth/magic-link": () => json(202, { ok: true }),
    }))
    renderApp("/login")
    const user = userEvent.setup()
    await user.click(await screen.findByRole("button", { name: "Email me a sign-in link" }))
    expect(screen.getByRole("alert")).toHaveTextContent("Enter your email above")
    expect(calls.some((c) => c.path === "/auth/magic-link")).toBe(false)
    await user.type(screen.getByLabelText("Email"), "who@example.com")
    await user.click(screen.getByRole("button", { name: "Email me a sign-in link" }))
    expect(await screen.findByText("Check your email")).toBeInTheDocument()
    expect(screen.getByText(/If who@example.com has an account/)).toBeInTheDocument()
    expect(bodyOf(calls.find((c) => c.path === "/auth/magic-link")!.init)).toEqual({ email: "who@example.com" })
  })

  it("does not claim a sign-in link was sent when the request failed", async () => {
    const user = userEvent.setup()
    for (const [status, text] of [[429, /Too many requests for a sign-in link/], [503, /could not be requested/]] as const) {
      mockFetch(routes(null, {
        "GET /auth/me": me(null, { magic_link_enabled: true }),
        "POST /auth/magic-link": () => json(status, { error: "x", detail: "y" }),
      }))
      const view = renderApp("/login")
      await user.type(await screen.findByLabelText("Email"), "who@example.com")
      await user.click(screen.getByRole("button", { name: "Email me a sign-in link" }))
      expect(await screen.findByRole("alert")).toHaveTextContent(text)
      expect(screen.queryByText("Check your email")).toBeNull()
      view.unmount()
    }
  })

  it("explains a bad sign-in link (?error=link)", async () => {
    mockFetch(routes(null))
    renderApp("/login?error=link")
    expect(await screen.findByText(/sign-in link is invalid, used or expired/)).toBeInTheDocument()
  })

  it("goes back to the login page when the session ends (401 login_required)", async () => {
    mockFetch(routes("editor", { "GET /sources": () => json(401, { error: "login_required", detail: "sign in first" }) }))
    renderApp("/p/main/sources")
    await waitFor(() => expect(where()).toBe("/login?next=%2Fp%2Fmain%2Fsources"))
    expect(await screen.findByRole("heading", { name: "Sign in to Ontology" })).toBeInTheDocument()
  })
})

describe("invitation page", () => {
  it("reads the token from the fragment, drops it from the URL and signs in with the new password", async () => {
    const { calls } = mockFetch(routes(null, { "POST /auth/accept-invite": () => me("viewer") }))
    renderApp("/invite#token=tok-123&purpose=invite")
    expect(await screen.findByRole("heading", { name: "Choose your password" })).toBeInTheDocument()
    await waitFor(() => expect(where()).toBe("/invite"))
    const user = userEvent.setup()
    const pw = screen.getByLabelText("New password")
    expect(pw).toHaveAttribute("autocomplete", "new-password")
    await user.type(pw, "short")
    await user.click(screen.getByRole("button", { name: "Set password and sign in" }))
    expect(calls.some((c) => c.path === "/auth/accept-invite")).toBe(false)
    expect(pw).toHaveAttribute("aria-invalid", "true")
    await user.clear(pw)
    await user.type(pw, "a much longer password")
    await user.type(screen.getByLabelText("Confirm the password"), "a much longer passwort")
    expect(screen.getByText("The two passwords differ.")).toBeInTheDocument()
    await user.clear(screen.getByLabelText("Confirm the password"))
    await user.type(screen.getByLabelText("Confirm the password"), "a much longer password")
    await user.click(screen.getByRole("button", { name: "Set password and sign in" }))
    await waitFor(() => expect(where()).toBe("/p/main"))
    expect(bodyOf(calls.find((c) => c.path === "/auth/accept-invite")!.init))
      .toEqual({ token: "tok-123", password: "a much longer password" })
  })

  it("titles a reset link and explains a link without a token", async () => {
    mockFetch(routes(null))
    const first = renderApp("/invite#token=t&purpose=reset")
    expect(await screen.findByRole("heading", { name: "Choose a new password" })).toBeInTheDocument()
    first.unmount()
    renderApp("/invite")
    expect(await screen.findByText(/needs the link from your invitation/)).toBeInTheDocument()
  })

  it("shows an expired link's error", async () => {
    mockFetch(routes(null, { "POST /auth/accept-invite": () => json(400, { error: "invalid_token", detail: "x" }) }))
    renderApp("/invite#token=old")
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText("New password"), "a much longer password")
    await user.type(screen.getByLabelText("Confirm the password"), "a much longer password")
    await user.click(screen.getByRole("button", { name: "Set password and sign in" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("This link is invalid, used or expired.")
  })
})

describe("user menu", () => {
  it("shows who is signed in with the role, changes the password and signs out", async () => {
    let signedIn = true
    const { calls } = mockFetch(routes("reviewer", {
      "GET /auth/me": () => (signedIn ? me("reviewer") : me(null)),
      "POST /auth/password": { ok: true, revoked_sessions: 1 },
      "POST /auth/logout": () => { signedIn = false; return { ok: true } },
    }))
    renderApp("/p/main/sources")
    const user = userEvent.setup()
    await user.click(await screen.findByRole("button", { name: "Account: Kim" }))
    const menu = await screen.findByRole("menu")
    expect(within(menu).getByText("kim@example.com")).toBeInTheDocument()
    expect(within(menu).getByText("Role here: Reviewer")).toBeInTheDocument()
    expect(within(menu).queryByText("Admin")).toBeNull()
    await user.click(within(menu).getByRole("menuitem", { name: "Change password" }))
    const dialog = await screen.findByRole("dialog")
    await user.type(within(dialog).getByLabelText("Current password"), "old password 123")
    await user.type(within(dialog).getByLabelText("New password"), "new password 4567")
    await user.type(within(dialog).getByLabelText("Confirm the new password"), "new password 4567")
    await user.click(within(dialog).getByRole("button", { name: "Change password" }))
    expect(await screen.findByText("Password changed")).toBeInTheDocument()
    expect(bodyOf(calls.find((c) => c.path === "/auth/password")!.init))
      .toEqual({ current: "old password 123", new: "new password 4567" })

    await user.click(screen.getByRole("button", { name: "Account: Kim" }))
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }))
    await waitFor(() => expect(where()).toBe("/login"))
    expect(calls.some((c) => c.method === "POST" && c.path === "/auth/logout")).toBe(true)
  })

  it("sends a deliberate sign-out to the bare login page even when the gate still sees the old page", async () => {
    // what the gate renders when the cache says signed out before the navigation has landed
    const out = me(null)
    const view = (path: string) => render(
      <MemoryRouter initialEntries={[path]}>
        <AuthContext.Provider value={out}>
          <Routes>
            <Route path="login" element={<Probe />} />
            <Route element={<RequireAuth />}><Route path="*" element={<Probe />} /></Route>
          </Routes>
        </AuthContext.Provider>
      </MemoryRouter>,
    )
    noteSigningOut(true)
    view("/p/main/sources")
    expect(where()).toBe("/login")
    cleanup()
    // a session that merely ended keeps the way back
    noteSigningOut(false)
    view("/p/main/sources")
    expect(where()).toBe("/login?next=%2Fp%2Fmain%2Fsources")
  })

  it("marks an admin and links the users page", async () => {
    mockFetch(routes("admin", { "GET /users": { users: [] } }))
    renderApp("/p/main/sources")
    const user = userEvent.setup()
    await user.click(await screen.findByRole("button", { name: "Account: Kim" }))
    const menu = await screen.findByRole("menu")
    expect(within(menu).getByText("Admin")).toBeInTheDocument()
    await user.click(within(menu).getByRole("menuitem", { name: "Users" }))
    await waitFor(() => expect(where()).toBe("/users"))
  })
})

describe("role-aware pages", () => {
  it("lets a viewer look at sources but not change them", async () => {
    mockFetch(routes("viewer"))
    renderApp("/p/main/sources")
    expect(await screen.findByRole("note")).toHaveTextContent("Your role (Viewer) can look at the sources")
    expect(document.getElementById("btn-new-source")).toBeDisabled()
    // no users page for non-admins (the Governance hub shows a viewer only what the role allows)
    expect(document.querySelector("a[data-nav=governance]")).not.toBeNull()
    expect(document.querySelector("a[data-nav=users]")).toBeNull()
  })

  it("keeps a reviewer from builds and an editor from members", async () => {
    mockFetch(routes("reviewer", { "GET /sources": { sources: [SOURCE] } }))
    const first = renderApp("/p/main/sources")
    await screen.findByRole("heading", { name: "Sources" })
    await waitFor(() => expect(document.getElementById("btn-build")).toBeDisabled())
    expect(screen.getByRole("note")).toHaveTextContent("Reviewer")
    first.unmount()

    mockFetch(routes("editor"))
    renderApp("/p/main/sources")
    await screen.findByRole("heading", { name: "Sources" })
    expect(document.getElementById("btn-new-source")).toBeEnabled()
    expect(screen.queryByRole("note")).toBeNull()
    const user = userEvent.setup()
    await user.click(document.getElementById("project-switcher")!)
    await screen.findByRole("menu")
    expect(document.getElementById("project-menu-members")).toBeNull()
    expect(document.getElementById("project-menu-new")).toBeNull()
  })

  it("keeps the members and audit pages under the Governance tab, out of the switcher", async () => {
    mockFetch(routes("owner", { "GET /members": { members: [] } }))
    renderApp("/p/main/members")
    expect(await screen.findByRole("heading", { name: "Members" })).toBeInTheDocument()
    expect(document.querySelector("a[data-nav=governance]")).toHaveAttribute("aria-current", "page")
    const user = userEvent.setup()
    await user.click(await screen.findByRole("button", { name: /Project: Main/ }))
    await screen.findByRole("menu")
    expect(screen.queryByRole("menuitem", { name: "Members" })).toBeNull()
    expect(screen.queryByRole("menuitem", { name: "Audit log" })).toBeNull()
  })

  it("gives admins settings, users and new projects", async () => {
    mockFetch(routes("admin"))
    renderApp("/p/main/sources")
    await screen.findByRole("heading", { name: "Sources" })
    expect(document.querySelector("a[data-nav=governance]")).toHaveAttribute("href", "/p/main/governance")
    expect(document.querySelector("a[data-nav=users]")).toHaveAttribute("href", "/users")
    const user = userEvent.setup()
    await user.click(document.getElementById("project-switcher")!)
    expect(await screen.findByRole("menuitem", { name: "New project" })).toBeInTheDocument()
  })

  it("explains agent tokens to a viewer without asking for them", async () => {
    const { calls } = mockFetch(routes("viewer"))
    renderApp("/p/main/connect")
    expect(await screen.findByText(/Managing agent tokens needs the editor role/)).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/agent/tokens" || c.path === "/agent/usage")).toBe(false)
    expect(calls.some((c) => c.path === "/agent/tools")).toBe(true)
  })

  it("keeps the settings page and the provider test from non-admins", async () => {
    const { calls } = mockFetch(routes("owner"))
    const first = renderApp("/p/main/settings")
    expect(await screen.findByText("Only administrators can change the settings.")).toBeInTheDocument()
    expect(calls.some((c) => c.path.startsWith("/settings"))).toBe(false)
    first.unmount()
    renderApp("/p/main/setup")
    await waitFor(() => expect(document.getElementById("provider-card")).not.toBeNull())
    expect(document.getElementById("btn-provider-test")).toBeNull()
  })

  it("lists only the caller's projects with their role on the projects page", async () => {
    const list = [project("main", "viewer"), project("side", "owner")]
    mockFetch(routes("viewer", { "GET /auth/me": me("viewer", { permissions: { main: PERMS.viewer, side: PERMS.owner } }) }, list))
    renderApp("/projects")
    const side = await screen.findByText("Side", { selector: "[data-project-row=side] a" })
    const row = side.closest("[data-project-row]") as HTMLElement
    expect(within(row).getByText("Owner")).toBeInTheDocument()
    expect(within(row).getByRole("link", { name: "Members of Side" })).toHaveAttribute("href", "/p/side/governance?tab=members")
    const mainRow = document.querySelector("[data-project-row=main]") as HTMLElement
    expect(within(mainRow).getByText("Viewer")).toBeInTheDocument()
    expect(within(mainRow).queryByRole("button", { name: /Edit/ })).toBeNull()
    expect(within(row).getByRole("button", { name: "Edit Side" })).toBeInTheDocument()
    expect(document.getElementById("btn-new-project")).toBeNull()
    // the switcher lists the memberships only
    const user = userEvent.setup()
    await user.click(document.getElementById("project-switcher")!)
    const menu = await screen.findByRole("menu")
    expect([...menu.querySelectorAll("[data-project]")].map((e) => e.getAttribute("data-project"))).toEqual(["main", "side"])
  })

  it("opens the user's own project when the default one is not theirs", async () => {
    const list = [project("side", "editor")]
    mockFetch(routes("editor", { "GET /auth/me": me("editor", { permissions: { side: PERMS.editor } }) }, list))
    renderApp("/")
    await waitFor(() => expect(where()).toBe("/p/side"))
  })

  it("says so when the user is in no project yet", async () => {
    mockFetch(routes("viewer", { "GET /auth/me": me("viewer", { permissions: {}, memberships: [] }) }, []))
    renderApp("/")
    await waitFor(() => expect(where()).toBe("/projects"))
    expect(await screen.findByText("You are not in any project yet")).toBeInTheDocument()
  })

  it("shows a toast naming the permission on 403 forbidden", async () => {
    mockFetch(routes("viewer", {
      "GET /sources": () => json(403, { error: "forbidden", detail: "this needs the 'project.read' permission", permission: "project.read" }),
    }))
    renderApp("/p/main/sources")
    expect(await screen.findByText("You do not have permission (project.read)", { selector: "[data-title]" })).toBeInTheDocument()
  })
})

const member = (email: string, role: string, extra: Partial<Member> = {}): Member => ({
  ...USER, id: `id-${email.split("@")[0]}`, email, name: email.split("@")[0], role, member_since: "2026-11-02T00:00:00Z", ...extra,
})

describe("members page", () => {
  it("lists members, adds one with an invitation link, changes a role and reports the last owner", async () => {
    let members = [member("kim@example.com", "owner", { id: "u1" }), member("lee@example.com", "viewer")]
    const { calls } = mockFetch(routes("owner", {
      "GET /members": () => ({ members }),
      "POST /members": (_u: string, init?: RequestInit) => {
        const b = bodyOf(init)
        const m = member(b.email, b.role, { has_password: false })
        members = [...members, m]
        return json(201, { member: m, created: true, mail_sent: false, invite_link: "https://onto.example/ui/invite#token=xyz&purpose=invite", expires_at: "2026-12-01T00:00:00Z" })
      },
      "PATCH /members/id-lee": (_u: string, init?: RequestInit) => {
        members = members.map((m) => (m.email === "lee@example.com" ? { ...m, role: bodyOf(init).role } : m))
        return members[1]
      },
      "DELETE /members/u1": () => json(409, { error: "last_owner", detail: "a project keeps at least one owner" }),
    }))
    renderApp("/p/main/members")
    const list = await screen.findByRole("table", { name: "Members" })
    expect(within(list).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Email", "Name", "Role", "Confirmations", "Member since", "Actions"])
    await within(list).findByText("lee@example.com")
    expect(within(list).getByText("you")).toBeInTheDocument()

    const user = userEvent.setup()
    await user.type(screen.getByLabelText("Email"), "new@example.com")
    await user.selectOptions(screen.getByLabelText("Role"), "editor")
    await user.click(screen.getByRole("button", { name: "Add" }))
    expect(await screen.findByText("Invitation link for new@example.com")).toBeInTheDocument()
    expect(document.getElementById("member-invite-link")).toHaveTextContent("https://onto.example/ui/invite#token=xyz&purpose=invite")
    expect(screen.getByRole("button", { name: /Copy Invitation link/ })).toBeInTheDocument()
    const add = calls.find((c) => c.method === "POST" && c.path === "/members")!
    expect(add.project).toBe("main")
    expect(bodyOf(add.init)).toEqual({ email: "new@example.com", role: "editor" })

    await user.selectOptions(screen.getByLabelText("Role of lee@example.com"), "reviewer")
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true))
    expect(bodyOf(calls.find((c) => c.method === "PATCH")!.init)).toEqual({ role: "reviewer" })
    expect(await screen.findByText("lee@example.com is now Reviewer")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Remove kim@example.com" }))
    const dialog = await screen.findByRole("alertdialog")
    await user.click(within(dialog).getByRole("button", { name: "Remove" }))
    expect(await screen.findByText(/keeps at least one owner/)).toBeInTheDocument()
  })

  it("does not tell an admin there are no members: admins already have access", async () => {
    mockFetch(routes("admin", { "GET /members": { members: [] } }))
    renderApp("/p/main/members")
    expect(await screen.findByText("No project members yet")).toBeInTheDocument()
    expect(screen.getByText(/Administrators can already open every project/)).toBeInTheDocument()
    expect(screen.queryByText("No members yet")).toBeNull()
    // one-line role options; what the picked role may do stands under the form
    const role = screen.getByLabelText("Role")
    expect(within(role).getAllByRole("option").map((o) => o.textContent)).toEqual(["Viewer", "Reviewer", "Editor", "Owner"])
    expect(role).toHaveAccessibleDescription(/^Viewer · /)
    await userEvent.setup().selectOptions(role, "editor")
    expect(role).toHaveAccessibleDescription(/^Editor · /)
  })

  it("tells an owner who is not an admin to ask an administrator for a new account", async () => {
    mockFetch(routes("owner", {
      "GET /members": () => ({ members: [member("kim@example.com", "owner", { id: "u1" })] }),
      "POST /members": () => json(403, { error: "admin_required_for_new_user", detail: "ask an administrator" }),
    }))
    renderApp("/p/main/members")
    expect(await screen.findByText(/For someone new, ask an administrator to invite them/)).toBeInTheDocument()
    const user = userEvent.setup()
    await user.type(screen.getByLabelText("Email"), "stranger@example.com")
    await user.click(screen.getByRole("button", { name: "Add" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Ask an administrator to invite this person.")
  })

  it("is closed to non-owners", async () => {
    const { calls } = mockFetch(routes("editor"))
    renderApp("/p/main/members")
    expect(await screen.findByText("Only the project's owners can see and manage its members.")).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/members")).toBe(false)
  })
})

const userRow = (email: string, extra: Partial<UserRow> = {}): UserRow => ({
  ...USER, id: `id-${email.split("@")[0]}`, email, name: "", memberships: [], ...extra,
})

describe("users page", () => {
  it("lists users, invites one with a link, and reports the last admin", async () => {
    let users = [userRow("kim@example.com", { id: "u1", is_admin: true, name: "Kim" }),
                 userRow("lee@example.com", { memberships: [{ project_id: "id-main", slug: "main", role: "viewer" }] })]
    const { calls } = mockFetch(routes("admin", {
      "GET /users": () => ({ users }),
      "POST /users": (_u: string, init?: RequestInit) => {
        const b = bodyOf(init)
        const u = userRow(b.email, { has_password: false, is_admin: !!b.is_admin })
        users = [...users, u]
        return json(201, { user: u, invite_link: "https://onto.example/ui/invite#token=inv&purpose=invite", expires_at: "2026-12-01T00:00:00Z", mail_sent: false })
      },
      "PATCH /users/u1": () => json(409, { error: "last_admin", detail: "keeps one admin" }),
      "POST /users/id-lee/link": (_u: string, init?: RequestInit) => ({
        email: "lee@example.com", purpose: bodyOf(init).purpose, link: "https://onto.example/auth/magic/m1",
        expires_at: "2026-11-24T12:15:00Z", mail_sent: false,
      }),
    }))
    renderApp("/users")
    const list = await screen.findByRole("list", { name: "Users" })
    const lee = await within(list).findByText("lee@example.com")
    expect(within(lee.closest("li")!).getByText("main")).toBeInTheDocument()

    const user = userEvent.setup()
    await user.click(screen.getByRole("button", { name: "Invite user" }))
    const dialog = await screen.findByRole("dialog")
    await user.type(within(dialog).getByLabelText("Email"), "park@example.com")
    await user.click(within(dialog).getByLabelText(/Administrator/))
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }))
    expect(await within(dialog).findByText(/Mail is not set up/)).toBeInTheDocument()
    expect(document.getElementById("invite-link")).toHaveTextContent("token=inv")
    expect(bodyOf(calls.find((c) => c.method === "POST" && c.path === "/users")!.init))
      .toEqual({ email: "park@example.com", is_admin: true })
    await user.click(within(dialog).getByRole("button", { name: "Done" }))

    await user.click(screen.getByRole("button", { name: "Actions for kim@example.com" }))
    await user.click(await screen.findByRole("menuitem", { name: "Remove admin" }))
    expect(await screen.findByText("The installation keeps at least one active admin.")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Actions for lee@example.com" }))
    await user.click(await screen.findByRole("menuitem", { name: "Create sign-in link" }))
    const linkDialog = await screen.findByRole("dialog")
    await user.selectOptions(within(linkDialog).getByLabelText("Kind of link"), "reset")
    await user.click(within(linkDialog).getByRole("button", { name: "Create link" }))
    expect(await within(linkDialog).findByText("https://onto.example/auth/magic/m1")).toBeInTheDocument()
    expect(bodyOf(calls.find((c) => c.path.endsWith("/link"))!.init)).toEqual({ purpose: "reset", send: false })
  })

  it("disables and enables a user", async () => {
    let active = true
    const { calls } = mockFetch(routes("admin", {
      "GET /users": () => ({ users: [userRow("lee@example.com", { active, disabled_at: active ? null : "x" })] }),
      "PATCH /users/id-lee": (_u: string, init?: RequestInit) => {
        active = !bodyOf(init).disabled
        return userRow("lee@example.com", { active })
      },
    }))
    renderApp("/users")
    const user = userEvent.setup()
    await user.click(await screen.findByRole("button", { name: "Actions for lee@example.com" }))
    await user.click(await screen.findByRole("menuitem", { name: "Disable" }))
    await waitFor(() => expect(document.querySelector("[data-user='lee@example.com']")).toHaveAttribute("data-active", "false"))
    expect(bodyOf(calls.find((c) => c.method === "PATCH")!.init)).toEqual({ disabled: true })
  })

  it("is for admins only", async () => {
    const { calls } = mockFetch(routes("owner"))
    renderApp("/users")
    expect(await screen.findByText("Only administrators can manage users.")).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/users")).toBe(false)
  })
})

const entry = (id: number, action = "member.add"): AuditEntry => ({
  id, at: "2026-11-24T10:00:00Z", user_id: "u1", actor: "kim@example.com", project_id: "id-main", project: "main",
  action, target: `t${id}@example.com`, detail: { role: "viewer" }, ip: "127.0.0.1",
})

describe("audit log", () => {
  it("pages a project's log with before_id and filters by action", async () => {
    const { calls } = mockFetch(routes("owner", {
      "GET /audit/actions": { actions: ["eval.run.start", "samples.try", "token.create", "legacy.thing"] },
      "GET /audit": (url: string) => {
        const sp = new URL(url, "http://x").searchParams
        if (sp.get("action")) return { entries: [entry(3, sp.get("action")!)], next_before_id: null }
        return sp.get("before_id") === "4"
          ? { entries: [entry(3), entry(2)], next_before_id: null }
          : { entries: [entry(5), entry(4)], next_before_id: 4 }
      },
    }))
    renderApp("/p/main/audit")
    const list = await screen.findByRole("table", { name: "Audit log" })
    expect(within(list).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Time", "Who", "Action", "Target", "Detail"])
    expect(await within(list).findByText("t5@example.com")).toBeInTheDocument()
    expect(within(list).getAllByText("role: viewer")).toHaveLength(2)
    const first = new URL(calls.find((c) => c.path === "/audit")!.url, "http://x").searchParams
    expect(first.get("project")).toBe("main")
    const user = userEvent.setup()
    await user.click(screen.getByRole("button", { name: "Load more" }))
    expect(await within(list).findByText("t2@example.com")).toBeInTheDocument()
    expect(screen.getByText("That is everything.")).toBeInTheDocument()
    expect(new URL(calls.filter((c) => c.path === "/audit")[1].url, "http://x").searchParams.get("before_id")).toBe("4")

    await user.selectOptions(screen.getByLabelText("Action"), "token.create")
    expect(await screen.findByText("token.create", { selector: "[data-audit] *" })).toBeInTheDocument()
  })

  it("offers eval and samples actions (labelled) and filters by them", async () => {
    const { calls } = mockFetch(routes("owner", {
      "GET /audit/actions": { actions: ["eval.run.start", "samples.try", "legacy.thing"] },
      "GET /audit": (url: string) => {
        const a = new URL(url, "http://x").searchParams.get("action")
        return { entries: [entry(1, a ?? "member.add")], next_before_id: null }
      },
    }))
    renderApp("/p/main/audit")
    const select = await screen.findByLabelText("Action")
    expect(await within(select).findByRole("option", { name: "Eval run started (eval.run.start)" })).toBeInTheDocument()
    expect(within(select).getByRole("option", { name: "Sample data tried (samples.try)" })).toBeInTheDocument()
    expect(within(select).getByRole("option", { name: "legacy.thing" })).toBeInTheDocument()
    expect(new URL(calls.find((c) => c.path === "/audit/actions")!.url, "http://x").searchParams.get("project")).toBe("main")
    const user = userEvent.setup()
    await user.selectOptions(select, "eval.run.start")
    expect(await screen.findByText("eval.run.start", { selector: "[data-audit] *" })).toBeInTheDocument()
    await user.selectOptions(select, "samples.try")
    expect(await screen.findByText("samples.try", { selector: "[data-audit] *" })).toBeInTheDocument()
    expect(calls.filter((c) => c.path === "/audit").some((c) => new URL(c.url, "http://x").searchParams.get("action") === "samples.try")).toBe(true)
  })

  it("pre-fills the user filter from ?user= and offers All and Agents chips", async () => {
    const { calls } = mockFetch(routes("owner", {
      "GET /audit/actions": { actions: ["token.create"] },
      "GET /audit": (url: string) => {
        const u = new URL(url, "http://x").searchParams.get("user")
        return { entries: [{ ...entry(1), actor: u?.startsWith("agent:") ? "agent:tok_abc123" : "kim@example.com" }], next_before_id: null }
      },
    }))
    renderApp("/p/main/audit?user=agent:tok_abc123")
    expect(await screen.findByText("agent:tok_abc123", { selector: "[data-audit] *" })).toBeInTheDocument()
    expect(screen.getByLabelText("User (email)")).toHaveValue("agent:tok_abc123")
    const asked = () => calls.filter((c) => c.path === "/audit").map((c) => new URL(c.url, "http://x").searchParams.get("user"))
    expect(asked()).toEqual(["agent:tok_abc123"])
    const chips = screen.getByRole("group", { name: "Quick filters" })
    expect(within(chips).getByRole("button", { name: "Agents" })).toHaveAttribute("aria-pressed", "true")
    expect(within(chips).getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "false")

    const user = userEvent.setup()
    await user.click(within(chips).getByRole("button", { name: "All" }))
    expect(await screen.findByText("kim@example.com", { selector: "[data-audit] *" })).toBeInTheDocument()
    expect(screen.getByLabelText("User (email)")).toHaveValue("")
    expect(asked().at(-1)).toBeNull()
    expect(where()).toBe("/p/main/audit")

    await user.click(within(chips).getByRole("button", { name: "Agents" }))
    await waitFor(() => expect(asked().at(-1)).toBe("agent:"))
    expect(screen.getByLabelText("User (email)")).toHaveValue("agent:")
    expect(within(chips).getByRole("button", { name: "Agents" })).toHaveAttribute("aria-pressed", "true")
  })

  it("shows admins the whole log with a project column", async () => {
    const { calls } = mockFetch(routes("admin", { "GET /audit": { entries: [entry(1)], next_before_id: null } }))
    renderApp("/users/audit")
    expect(await screen.findByText("t1@example.com")).toBeInTheDocument()
    expect(new URL(calls.find((c) => c.path === "/audit")!.url, "http://x").searchParams.get("project")).toBeNull()
    expect(screen.getByRole("link", { name: "Audit log" })).toHaveAttribute("aria-current", "page")
  })

  it("is closed to non-owners", async () => {
    mockFetch(routes("editor"))
    renderApp("/p/main/audit")
    expect(await screen.findByText("Only the project's owners can read its audit log.")).toBeInTheDocument()
  })
})

/* --- clearance: shown only when the service sends the keys (accounts + data grades) ------ */

const cleared = (role: RoleName, clearance: "O" | "S" | "C" | "R"): Me => {
  const m = me(role)
  return { ...m, user: { ...m.user!, clearance } }
}
const SENSITIVE = { effective: "C", detected: "C", detected_at: null, confirmed: "C", confirmed_by: "a@b.c", confirmed_at: null, findings: {} }

describe("clearance (feature off: the API sends no clearance keys)", () => {
  it("shows the users, members and project pages exactly as before", async () => {
    mockFetch(routes("admin", {
      "GET /users": { users: [userRow("lee@example.com")] },
      "GET /members": { members: [member("lee@example.com", "viewer")] },
    }))
    renderApp("/users")
    await screen.findByText("lee@example.com")
    const headers = [...document.querySelectorAll("#user-list [aria-hidden] > span")].map((e) => e.textContent)
    expect(headers).toEqual(["Email", "Name", "State", "Last sign-in", "Projects", "Actions"])
    expect(screen.queryByRole("combobox")).toBeNull()
    cleanup()
    renderApp("/p/main/members")
    await screen.findByText("lee@example.com")
    expect(document.querySelector("[data-clearance]")).toBeNull()
    expect(screen.queryByText("Clearance")).toBeNull()
    cleanup()
    renderApp("/projects")
    await waitFor(() => expect(document.querySelector("[data-project-row=main]")).not.toBeNull())
    expect(document.querySelector("[data-badge=locked]")).toBeNull()
    expect(document.querySelector("[data-locked]")).toBeNull()
  })
})

describe("clearance (feature on)", () => {
  it("lets an admin change a user's clearance from the row and invite with one", async () => {
    let users = [userRow("lee@example.com", { clearance: "O" })]
    const { calls } = mockFetch(routes("admin", {
      "GET /auth/me": cleared("admin", "R"),
      "GET /users": () => ({ users }),
      "PATCH /users/id-lee": (_u: string, init?: RequestInit) => {
        users = [{ ...users[0], clearance: bodyOf(init).clearance }]
        return users[0]
      },
      "POST /users": (_u: string, init?: RequestInit) => {
        const u = userRow(bodyOf(init).email, { has_password: false, clearance: bodyOf(init).clearance })
        return json(201, { user: u, invite_link: "https://onto.example/ui/invite#token=i", expires_at: "2026-12-01T00:00:00Z", mail_sent: false })
      },
    }))
    renderApp("/users")
    const select = await screen.findByLabelText("Clearance of lee@example.com")
    expect(select).toHaveValue("O")
    expect(screen.getAllByText("Clearance").length).toBeGreaterThan(0)
    const user = userEvent.setup()
    await user.selectOptions(select, "C")
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true))
    expect(bodyOf(calls.find((c) => c.method === "PATCH")!.init)).toEqual({ clearance: "C" })
    await waitFor(() => expect(screen.getByLabelText("Clearance of lee@example.com")).toHaveValue("C"))

    await user.click(screen.getByRole("button", { name: "Invite user" }))
    const dialog = await screen.findByRole("dialog")
    expect(within(dialog).getByLabelText("Clearance")).toHaveValue("O")
    await user.type(within(dialog).getByLabelText("Email"), "park@example.com")
    await user.selectOptions(within(dialog).getByLabelText("Clearance"), "S")
    await user.click(within(dialog).getByRole("button", { name: "Create invitation" }))
    await within(dialog).findByText(/Mail is not set up/)
    expect(bodyOf(calls.find((c) => c.method === "POST" && c.path === "/users")!.init))
      .toEqual({ email: "park@example.com", is_admin: false, clearance: "S" })
  })

  it("names the grade in Korean", async () => {
    setLang("ko")
    try {
      mockFetch(routes("admin", {
        "GET /auth/me": cleared("admin", "R"),
        "GET /users": { users: [userRow("lee@example.com", { clearance: "C" })] },
      }))
      renderApp("/users")
      const select = await screen.findByLabelText("lee@example.com의 열람 등급")
      expect(select).toHaveValue("C")
      expect(within(select).getByRole("option", { name: "대외비" })).toBeInTheDocument()
      expect(screen.getAllByText("열람 등급").length).toBeGreaterThan(0)
    } finally { setLang("en") }
  })

  it("marks members below the project's grade on the members page", async () => {
    mockFetch(routes("owner", {
      "GET /auth/me": cleared("owner", "R"),
      "GET /members": { members: [member("kim@example.com", "owner", { id: "u1", clearance: "R" }),
                                  member("lee@example.com", "viewer", { clearance: "O" })] },
    }, [project("main", "owner", { grade: "C", locked: false })]))
    renderApp("/p/main/members")
    const list = await screen.findByRole("table", { name: "Members" })
    const lee = (await within(list).findByText("lee@example.com")).closest("tr")!
    expect(within(lee).getByText(/Cannot open this project's content/)).toHaveTextContent("Needs Confidential")
    expect(within(lee).getByText("Public")).toBeInTheDocument()
    const kim = within(list).getByText("kim@example.com").closest("tr")!
    expect(within(kim).getByText("Restricted")).toBeInTheDocument()
    expect(kim.querySelector("[data-clearance-warning]")).toBeNull()
  })

  const lockedProjects = () => [
    project("main", "admin", { grade: "O", locked: false }),
    project("secret", "admin", { grade: "C", locked: true }),
  ]

  it("marks a locked project in the project list and the switcher", async () => {
    mockFetch(routes("admin", { "GET /auth/me": cleared("admin", "O") }, lockedProjects()))
    renderApp("/projects")
    const row = (await screen.findByText("Secret")).closest("[data-project-row]")!
    expect(within(row as HTMLElement).getByText("Clearance required: Confidential")).toBeInTheDocument()
    expect(document.querySelector("[data-project-row=main] [data-badge=locked]")).toBeNull()
    const user = userEvent.setup()
    await user.click(document.getElementById("project-switcher")!)
    const item = await waitFor(() => {
      const el = document.querySelector("[data-project=secret]")
      expect(el).not.toBeNull()
      return el!
    })
    expect(item.querySelector("[data-locked]")).toHaveAttribute("aria-label", "Clearance required: Confidential")
    expect(document.querySelector("[data-project=main] [data-locked]")).toBeNull()
  })

  it("shows one blocked state on a content page of a locked project and sends no content request", async () => {
    const { calls } = mockFetch(routes("admin", { "GET /auth/me": cleared("admin", "O") }, lockedProjects()))
    renderApp("/p/secret/ontology")
    expect(await screen.findByText("Your clearance is too low")).toBeInTheDocument()
    expect(screen.getByText("This project's data is graded Confidential. Your clearance is Public. Ask an administrator to raise your clearance."))
      .toBeInTheDocument()
    expect(calls.some((c) => c.path === "/ontology" || c.path === "/review/pending-count" || c.path === "/samples")).toBe(false)
    expect(document.querySelector("[data-nav=review] .sr-only")).toBeNull()
  })

  it("keeps the installation pages (projects, users) open while the current project is locked", async () => {
    localStorage.setItem("ontology.project", "secret")
    try {
      mockFetch(routes("admin", {
        "GET /auth/me": cleared("admin", "O"),
        "GET /users": { users: [userRow("lee@example.com")] },
      }, lockedProjects()))
      renderApp("/projects")
      await waitFor(() => expect(document.querySelector("[data-project-row=secret]")).not.toBeNull())
      expect(screen.queryByText("Your clearance is too low")).toBeNull()
      cleanup()
      renderApp("/users")
      expect(await screen.findByText("lee@example.com")).toBeInTheDocument()
      expect(screen.queryByText("Your clearance is too low")).toBeNull()
      cleanup()
      renderApp("/p/secret/exports")  // a legacy path of a project: the redirect decides
      expect(await screen.findByText("Your clearance is too low")).toBeInTheDocument()
    } finally { localStorage.removeItem("ontology.project") }
  })

  it("says it in Korean with the exact wording", async () => {
    setLang("ko")
    try {
      mockFetch(routes("admin", { "GET /auth/me": cleared("admin", "O") }, lockedProjects()))
      renderApp("/p/secret/graph")
      expect(await screen.findByText("열람 등급이 부족합니다")).toBeInTheDocument()
      expect(screen.getByText("이 프로젝트의 데이터는 대외비 등급입니다. 내 열람 등급은 공개입니다. 관리자에게 열람 등급을 요청하세요."))
        .toBeInTheDocument()
    } finally { setLang("en") }
  })

  it("keeps the sources page working in a locked project, without the side panel", async () => {
    const { calls } = mockFetch(routes("admin", {
      "GET /auth/me": cleared("admin", "O"),
      "GET /sources": { sources: [{ ...SOURCE, grade: SENSITIVE }] },
    }, lockedProjects()))
    renderApp("/p/secret/sources")
    expect(await screen.findByText("hanbit")).toBeInTheDocument()
    expect(screen.queryByText("Your clearance is too low")).toBeNull()
    expect(screen.queryByRole("button", { name: "Details of hanbit" })).toBeNull()
    expect(calls.some((c) => c.path.startsWith("/samples") || c.path === "/review/pending-count")).toBe(false)
  })

  it("opens the side panel of an unlocked project as before", async () => {
    mockFetch(routes("admin", {
      "GET /auth/me": cleared("admin", "R"),
      "GET /sources": { sources: [{ ...SOURCE, grade: SENSITIVE }] },
    }, [project("main", "admin", { grade: "C", locked: false })]))
    renderApp("/p/main/sources")
    expect(await screen.findByRole("button", { name: "Details of hanbit" })).toBeInTheDocument()
  })

  it("raises no forbidden toast and does not retry on a 403 clearance", async () => {
    const { calls } = mockFetch(routes("admin", {
      "GET /auth/me": cleared("admin", "O"),
      "GET /ontology": () => json(403, { error: "clearance", detail: "graded C", required: "C", clearance: "O" }),
    }, [project("main", "admin", { grade: "O", locked: false })]))
    renderApp("/p/main/ontology")
    await waitFor(() => expect(calls.some((c) => c.path === "/ontology")).toBe(true))
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.queryByText(/You do not have permission/)).toBeNull()
    expect(calls.filter((c) => c.path === "/ontology")).toHaveLength(1)
  })

  it("does not retry a 403 clearance by default", () => {
    const err = new ApiError("graded C", 403, "clearance")
    expect(retryUnlessCleared(0, err)).toBe(false)
    expect(retryUnlessCleared(0, new ApiError("boom", 500, "x"))).toBe(true)
    expect(retryUnlessCleared(1, new ApiError("boom", 500, "x"))).toBe(false)
  })
})

describe("single sign-on", () => {
  const sso = (label = "") => ({ enabled: true, label })

  it("is the login page of today while the service sends no sso keys", async () => {
    mockFetch(routes(null))
    renderApp("/login")
    await screen.findByLabelText("Email")
    expect(document.querySelector("#btn-sso")).toBeNull()
    expect(document.querySelector("#login-sso-error")).toBeNull()
    expect(screen.getByLabelText("Password")).toBeInTheDocument()
    expect(screen.getByText("No account yet? Ask an administrator for an invitation.")).toBeInTheDocument()
  })

  it("adds a button that navigates to the start route, with the return path under /ui/", async () => {
    mockFetch(routes(null, { "GET /auth/me": me(null, { sso: sso(), password_login: true, magic_link_enabled: true }) }))
    renderApp("/login?next=%2Fp%2Fmain%2Fsources%3Fx%3D1")
    const button = await screen.findByRole("link", { name: "Sign in with SSO" })
    expect(button).toHaveAttribute("href", "/api/auth/sso/start?next=%2Fui%2Fp%2Fmain%2Fsources%3Fx%3D1")
    expect(screen.getByLabelText("Password")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Email me a sign-in link" })).toBeInTheDocument()
  })

  it("uses the configured label, and Korean text", async () => {
    mockFetch(routes(null, { "GET /auth/me": me(null, { sso: sso("Acme Okta"), password_login: true }) }))
    const first = renderApp("/login")
    expect(await screen.findByRole("link", { name: "Acme Okta" })).toHaveAttribute("href", "/api/auth/sso/start?next=%2Fui%2F")
    first.unmount()
    mockFetch(routes(null, { "GET /auth/me": me(null, { sso: sso(), password_login: true }) }))
    setLang("ko")
    try {
      renderApp("/login")
      expect(await screen.findByRole("link", { name: "SSO로 로그인" })).toBeInTheDocument()
    } finally { setLang("en") }
  })

  it("shows only the SSO button when password sign-in is off", async () => {
    mockFetch(routes(null, { "GET /auth/me": me(null, { sso: sso(), password_login: false, magic_link_enabled: true }) }))
    renderApp("/login")
    expect(await screen.findByRole("link", { name: "Sign in with SSO" })).toBeInTheDocument()
    expect(screen.queryByLabelText("Email")).toBeNull()
    expect(screen.queryByLabelText("Password")).toBeNull()
    expect(screen.queryByRole("button", { name: "Sign in" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Email me a sign-in link" })).toBeNull()
    expect(screen.queryByText(/Ask an administrator for an invitation/)).toBeNull()
  })

  it("says one plain sentence for ?error=sso, in both languages", async () => {
    mockFetch(routes(null, { "GET /auth/me": me(null, { sso: sso(), password_login: true }) }))
    const first = renderApp("/login?error=sso")
    expect(await screen.findByRole("alert")).toHaveTextContent("SSO sign-in failed. Try again or contact your administrator.")
    first.unmount()
    setLang("ko")
    try {
      renderApp("/login?error=sso")
      expect(await screen.findByRole("alert")).toHaveTextContent("SSO 로그인에 실패했습니다. 다시 시도하거나 관리자에게 문의하세요.")
    } finally { setLang("en") }
  })

  it("marks SSO-linked users and keeps the badge off without the key", async () => {
    mockFetch(routes("admin", {
      "GET /auth/me": me("admin", { sso: sso(), password_login: true }),
      "GET /users": { users: [userRow("kim@example.com", { sso: true }), userRow("lee@example.com", { sso: false })] },
    }))
    renderApp("/users")
    await screen.findByRole("list", { name: "Users" })
    expect(document.querySelector("[data-user='kim@example.com'] [data-badge=sso]")).toHaveTextContent("SSO")
    expect(document.querySelector("[data-user='lee@example.com'] [data-badge=sso]")).toBeNull()
  })

  it("shows an SSO-linked user without a password as active, not invited", async () => {
    mockFetch(routes("admin", {
      "GET /auth/me": me("admin", { sso: sso(), password_login: true }),
      "GET /users": { users: [
        userRow("kim@example.com", { sso: true, has_password: false }),
        userRow("new@example.com", { sso: false, has_password: false, last_login_at: null }),
      ] },
    }))
    renderApp("/users")
    await screen.findByRole("list", { name: "Users" })
    const badge = (e: string) => document.querySelector(`[data-user='${e}'] [data-state]`)
    expect(badge("kim@example.com")).toHaveTextContent("Active")
    expect(badge("new@example.com")).toHaveTextContent("Invited")
  })

  it("has no SSO badge when the API sends no sso key", async () => {
    mockFetch(routes("admin", { "GET /users": { users: [userRow("kim@example.com")] } }))
    renderApp("/users")
    await screen.findByRole("list", { name: "Users" })
    expect(document.querySelector("[data-badge=sso]")).toBeNull()
  })

  it("hides the link action while password sign-in is off, and shows it otherwise", async () => {
    const users = { users: [userRow("lee@example.com")] }
    mockFetch(routes("admin", { "GET /auth/me": me("admin", { sso: sso(), password_login: false }), "GET /users": users }))
    const first = renderApp("/users")
    const user = userEvent.setup()
    await user.click(await screen.findByRole("button", { name: /Actions for lee@example.com/ }))
    expect(await screen.findByRole("menuitem", { name: /Disable/ })).toBeInTheDocument()
    expect(screen.queryByRole("menuitem", { name: /Create sign-in link/ })).toBeNull()
    first.unmount()
    cleanup()

    mockFetch(routes("admin", { "GET /auth/me": me("admin", { sso: sso(), password_login: true }), "GET /users": users }))
    renderApp("/users")
    await user.click(await screen.findByRole("button", { name: /Actions for lee@example.com/ }))
    expect(await screen.findByRole("menuitem", { name: /Create sign-in link/ })).toBeInTheDocument()
  })
})

describe("a sign-in state that cannot be read", () => {
  it("does not open the app as if accounts were off: it says so and tries again", async () => {
    let up = false
    const { calls } = mockFetch(routes("editor", {
      "GET /auth/me": () => (up ? me(null) : json(503, { error: "unavailable", detail: "starting" })),
    }))
    renderApp("/p/main/sources")
    const retry = await screen.findByRole("button", { name: "Try again" })
    expect(document.getElementById("auth-unreachable")).toHaveAttribute("role", "alert")
    expect(calls.some((c) => c.path === "/projects" || c.path === "/sources")).toBe(false)
    expect(document.getElementById("btn-new-source")).toBeNull()
    up = true
    await userEvent.setup().click(retry)
    await waitFor(() => expect(where()).toBe("/login?next=%2Fp%2Fmain%2Fsources"))
  })

  it("does the same when the request itself fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch") }))
    renderApp("/")
    expect(await screen.findByRole("button", { name: "Try again" })).toBeInTheDocument()
  })
})

describe("a session that ended", () => {
  it("forgets what the user had loaded (401 login_required)", async () => {
    let ended = false
    mockFetch(routes("editor", {
      "GET /sources": () => (ended ? json(401, { error: "login_required", detail: "sign in first" }) : { sources: [SOURCE] }),
    }))
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/p/main/sources"]}>
          <TooltipProvider><App /><Probe /><Toaster /></TooltipProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByText("hanbit")).toBeInTheDocument()
    const cached = () => client.getQueryCache().getAll().filter((q) => q.queryKey[0] !== "auth" && q.state.data !== undefined)
    expect(cached().length).toBeGreaterThan(0)
    ended = true
    await client.invalidateQueries({ predicate: (q) => q.queryKey.includes("sources") })
    await waitFor(() => expect(where()).toBe("/login?next=%2Fp%2Fmain%2Fsources"))
    expect(cached()).toEqual([])
  })
})
