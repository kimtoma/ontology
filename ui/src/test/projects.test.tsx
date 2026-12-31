import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, useLocation } from "react-router"
import { Toaster } from "sonner"

import App from "@/App"
import { TooltipProvider } from "@/components/ui/tooltip"
import { keys } from "@/hooks/queries"
import {
  api, ApiError, errorMessage, getCurrentProject, RESERVED_SLUG_RE, setCurrentProject, setImplicitProject,
  SLUG_RE, SOURCE_NAME_RE,
  type Project,
} from "@/lib/api"
import { pagePathname, projectPath, suggestSlug } from "@/lib/project"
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

const project = (slug: string, extra: Partial<Project> = {}): Project => ({
  id: `id-${slug}`, slug, name: slug[0].toUpperCase() + slug.slice(1), description: "",
  created_at: "2026-11-01T00:00:00Z", archived_at: null, archived: false, default: false,
  latest_revision: null, latest_revision_at: null, sources: 0, last_build: null, last_run: null,
  active: false, api_base: `/api/projects/${slug}`, ...extra,
})

const MAIN = project("main", { name: "Main ontology", default: true, latest_revision: 3,
                               latest_revision_at: "2026-11-20T10:00:00Z", sources: 2,
                               last_build: { id: "r1", kind: "build", status: "succeeded",
                                             started_at: "2026-11-20T09:00:00Z", finished_at: "2026-11-20T10:00:00Z" } })
const OLD = project("old", { name: "Old contracts", archived: true, archived_at: "2026-11-21T00:00:00Z" })
const SIDE = project("side", { name: "Side project" })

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

const noSnapshot = () => new Response(JSON.stringify({ error: "no_snapshot", detail: "no ontology yet" }),
                                      { status: 404, headers: { "content-type": "application/json" } })

function routes(list: Project[], extra: Record<string, unknown> = {}) {
  return {
    "GET /projects": () => ({ projects: list, default: "main" }),
    "GET /status": STATUS, "GET /sources": { sources: [] }, "GET /ontology": noSnapshot,
    "GET /runs": { runs: [] }, "GET /exports": { exports: [] }, "GET /samples": [],
    "GET /review/pending-count": { pending: 0, unapplied: 0, by_category: {} },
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
  const result = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <TooltipProvider><App /><Probe /><Toaster /></TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...result, client }
}

beforeEach(() => {
  vi.stubGlobal("EventSource", FakeEventSource)
  setCurrentProject(null)
})
afterEach(() => { setCurrentProject(null); setImplicitProject(null) })

describe("project paths", () => {
  it("put app paths under a project and read them back", () => {
    expect(projectPath("main", "/")).toBe("/p/main")
    expect(projectPath("main", "/build?x=1")).toBe("/p/main/build?x=1")
    expect(projectPath("main", "/?lang=ko")).toBe("/p/main?lang=ko")
    expect(projectPath("main", "/projects")).toBe("/projects")
    expect(projectPath("main", "/p/other/sources")).toBe("/p/other/sources")
    expect(projectPath(null, "/build")).toBe("/build")
    expect(pagePathname("/p/main/ontology")).toBe("/ontology")
    expect(pagePathname("/p/main")).toBe("/")
    expect(pagePathname("/projects")).toBe("/projects")
    expect(suggestSlug("Contracts 2026")).toBe("contracts-2026")
    expect(suggestSlug("계약 관리")).toBe("")
    // legacy export folder names (r0001) are not project slugs
    expect(["r0001", "r20261"].every((x) => RESERVED_SLUG_RE.test(x))).toBe(true)
    expect(["r12", "rx2026", "main"].some((x) => RESERVED_SLUG_RE.test(x))).toBe(false)
    // a new slug: no "--" and no trailing "-" (they would make database names ambiguous)
    expect(["ab", "ab-cd", "a1-b2-c3", "x".repeat(24)].every((x) => SLUG_RE.test(x))).toBe(true)
    expect(["a", "ab--cd", "ab-", "1ab", "Ab", "x".repeat(25)].some((x) => SLUG_RE.test(x))).toBe(false)
    expect(SOURCE_NAME_RE.test("hanbit_2026")).toBe(true)
    expect(["a__b", "_ab", "ab_", "Ab", "a-b", ""].some((x) => SOURCE_NAME_RE.test(x))).toBe(false)
  })
})

describe("API base", () => {
  it("sends project-scoped calls to /api/projects/<slug> and keeps installation-wide ones", async () => {
    const { calls } = mockFetch({
      "GET /sources": { sources: [] }, "GET /status": STATUS,
      "GET /playground/suggestions": { revision: 1, lang: "en", chat: { examples: [], placeholder: "" } },
      "GET /projects": { projects: [MAIN], default: "main" },
    })
    setCurrentProject("contracts")
    await api.sources()
    await api.status()
    await api.playground.suggestions("en").catch(() => undefined)
    await api.projects.list()
    expect(calls.map((c) => c.url)).toEqual([
      "/api/projects/contracts/sources", "/api/status", "/api/projects/contracts/playground/suggestions?lang=en", "/api/projects",
    ])
    expect(api.runEventsUrl("run-1")).toBe("/api/projects/contracts/runs/run-1/events")
    expect(api.exportZipUrl("r0003")).toBe("/api/projects/contracts/exports/r0003.zip")
    setCurrentProject(null)
    expect(api.runEventsUrl("run-1")).toBe("/api/runs/run-1/events")
  })

  it("keys project queries by the project slug", () => {
    setCurrentProject("a")
    expect(keys.sources).toEqual(["p", "a", "sources"])
    expect(keys.concept("c1")).toEqual(["p", "a", "concept", "c1"])
    setCurrentProject("b")
    expect(keys.sources).toEqual(["p", "b", "sources"])
    expect(keys.status).toEqual(["status"])
    expect(keys.projects).toEqual(["projects"])
  })

  it("says in the UI language that an archived project is read-only", () => {
    const err = new ApiError("project 'old' is archived: unarchive it to change it", 409, "project_archived")
    expect(errorMessage(err)).toMatch(/archived \(read-only\)/)
  })
})

describe("a gateway that serves only the routes from before projects", () => {
  const refused = () => new Response("Forbidden", { status: 403, headers: { "content-type": "text/plain" } })

  it("falls back to one implicit default project on the /api/... aliases", async () => {
    const { calls } = mockFetch({ "GET /projects": refused, "GET /sources": { sources: [] } })
    const list = await api.projects.list()
    expect(list.implicit).toBe(true)
    expect(list.projects.map((p) => p.slug)).toEqual([list.default])
    setCurrentProject(list.default)
    await api.sources()
    expect(calls.map((c) => c.url)).toEqual(["/api/projects", "/api/sources"])
    expect(api.runEventsUrl("run-1")).toBe("/api/runs/run-1/events")
    expect(api.exportZipUrl("r0003")).toBe("/api/exports/r0003.zip")
  })

  it("opens the pages of the implicit project (404 too), its calls on the aliases", async () => {
    const notFound = () => new Response("Not Found", { status: 404 })
    const { calls } = mockFetch(routes([], { "GET /projects": notFound }))
    renderApp("/sources")
    await waitFor(() => expect(where()).toBe("/p/default/sources"))
    await waitFor(() => expect(calls.some((c) => c.url === "/api/sources")).toBe(true))
    expect(calls.filter((c) => c.url.startsWith("/api/projects/"))).toEqual([])
  })

  it("keeps the real project list (and its canonical routes) when the service answers", async () => {
    mockFetch({ "GET /projects": { projects: [MAIN], default: "main" }, "GET /sources": { sources: [] } })
    setImplicitProject("default")
    expect((await api.projects.list()).implicit).toBeUndefined()
    setCurrentProject("default")
    expect(api.runEventsUrl("run-1")).toBe("/api/projects/default/runs/run-1/events")
  })
})

describe("routing", () => {
  it("sends an old /ui/<page> URL to the default project, keeping the query and hash", async () => {
    mockFetch(routes([MAIN, OLD]))
    renderApp("/sources?lang=ko#top")
    await waitFor(() => expect(where()).toBe("/p/main/sources?lang=ko#top"))
  })

  it("opens the default project's home for /ui/ and maps /runs to the sources page", async () => {
    mockFetch(routes([MAIN, OLD]))
    const first = renderApp("/")
    await waitFor(() => expect(where()).toBe("/p/main"))
    first.unmount()
    renderApp("/runs?run=r1")
    await waitFor(() => expect(where()).toBe("/p/main/sources"))
  })

  it("redirects an unknown project to the default project with a notice", async () => {
    mockFetch(routes([MAIN, OLD]))
    renderApp("/p/ghost/review")
    await waitFor(() => expect(where()).toBe("/p/main/review"))
    expect(await screen.findByText(/There is no project "ghost"/)).toBeInTheDocument()
  })

  it.each(["/p/main/status", "/p/main/graph"])("serves %s as a page of its own", async (path) => {
    mockFetch(routes([MAIN, OLD]))
    renderApp(path)
    await waitFor(() => expect(document.querySelector("main")).not.toBeNull())
    expect(where()).toBe(path)
  })

  it("keeps the Governance entry current on the status page, with its crumb", async () => {
    mockFetch(routes([MAIN, OLD]))
    renderApp("/p/main/status")
    await waitFor(() => expect(document.querySelector("[data-sidebar=group] [data-nav=governance]")).toHaveAttribute("aria-current", "page"))
    expect(document.querySelectorAll("[data-sidebar=group] [aria-current=page]")).toHaveLength(1)
    expect(document.getElementById("crumb-parent")).toHaveTextContent("Governance")
  })

  it.each([
    ["/p/main/build", "/p/main/sources"],
    ["/p/main/exports", "/p/main/ontology?view=exports"], ["/p/main/verify", "/p/main/playground"],
  ])("sends the removed page %s to %s", async (from, to) => {
    mockFetch(routes([MAIN, OLD]))
    renderApp(from)
    await waitFor(() => expect(where()).toBe(to))
  })

  it.each(["/p/main/objects", "/p/main/objects/customer/1", "/p/main/logic"])(
    "shows the missing-page state for the removed page %s", async (path) => {
      mockFetch(routes([MAIN, OLD]))
      renderApp(path)
      expect(await screen.findByText("Page not found")).toBeInTheDocument()
      expect(where()).toBe(path)
    })

  it("links the tabs under the current project and names it in the header", async () => {
    mockFetch(routes([MAIN, OLD]))
    renderApp("/p/main/sources")
    await waitFor(() => expect(document.querySelector("[data-nav=sources]")).toHaveAttribute("href", "/p/main/sources"))
    expect(document.querySelector("[data-nav=overview]")).toHaveAttribute("href", "/p/main")
    expect(document.querySelector("[data-nav=governance]")).toHaveAttribute("href", "/p/main/governance")
    expect(document.getElementById("project-switcher-name")).toHaveTextContent("Main ontology")
    expect(document.querySelector("#surface-switcher [data-surface=authority]")).toHaveAttribute("href", "/p/main/authority")
  })
})

describe("project switcher", () => {
  it("lists the projects (archived ones apart) and opens the same page in another", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes([MAIN, OLD, SIDE]))
    renderApp("/p/main/sources")
    await waitFor(() => expect(document.getElementById("project-switcher-name")).toHaveTextContent("Main ontology"))
    await waitFor(() => expect(calls.some((c) => c.path === "/sources" && c.project === "main")).toBe(true))
    await user.click(document.getElementById("project-switcher")!)
    const menu = await screen.findByRole("menu")
    const items = within(menu).getAllByRole("menuitem").map((i) => i.getAttribute("data-project") ?? i.id)
    expect(items).toEqual(["main", "side", "old", "project-menu-new", "project-menu-all"])
    expect(within(menu).getByText("Archived", { selector: "[data-slot=dropdown-menu-label]" })).toBeInTheDocument()
    await user.click(within(menu).getByText("Side project"))
    await waitFor(() => expect(where()).toBe("/p/side/sources"))
    // a new query key: the other project's sources are fetched from its own base
    await waitFor(() => expect(calls.some((c) => c.path === "/sources" && c.project === "side")).toBe(true))
    expect(getCurrentProject()).toBe("side")
  })

  it("creates a project from the dialog and opens it", async () => {
    const user = userEvent.setup()
    const list = [MAIN, OLD]
    const { calls } = mockFetch(routes(list, {
      "POST /projects": (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init!.body))
        const created = project(body.slug, { name: body.name, description: body.description })
        list.push(created)
        return new Response(JSON.stringify(created), { status: 201, headers: { "content-type": "application/json" } })
      },
    }))
    renderApp("/p/main/sources")
    await user.click(await screen.findByRole("button", { name: /Project: Main ontology/ }))
    await user.click(await screen.findByRole("menuitem", { name: /New project/ }))
    const dialog = await screen.findByRole("dialog")
    await user.type(within(dialog).getByLabelText("Name"), "Contracts")
    expect(within(dialog).getByLabelText("Slug")).toHaveValue("contracts")
    // the slug is checked as it is typed
    await user.clear(within(dialog).getByLabelText("Slug"))
    await user.type(within(dialog).getByLabelText("Slug"), "Main")
    expect(within(dialog).getByText(/already has this slug/)).toBeInTheDocument()
    await user.clear(within(dialog).getByLabelText("Slug"))
    await user.type(within(dialog).getByLabelText("Slug"), "9x")
    expect(within(dialog).getByText(/a lowercase letter first/)).toBeInTheDocument()
    for (const bad of ["con--tracts", "contracts-"]) {
      await user.clear(within(dialog).getByLabelText("Slug"))
      await user.type(within(dialog).getByLabelText("Slug"), bad)
      expect(within(dialog).getByText(/no "--"/)).toBeInTheDocument()
    }
    await user.clear(within(dialog).getByLabelText("Slug"))
    await user.type(within(dialog).getByLabelText("Slug"), "contracts")
    await user.type(within(dialog).getByLabelText(/Description/), "Supplier contracts")
    await user.click(within(dialog).getByRole("button", { name: "Create project" }))
    await waitFor(() => expect(where()).toBe("/p/contracts"))
    const post = calls.find((c) => c.method === "POST" && c.path === "/projects")!
    expect(JSON.parse(String(post.init!.body))).toEqual({ name: "Contracts", slug: "contracts", description: "Supplier contracts" })
    // the empty project's home is the first-run checklist, asked of its own base
    await waitFor(() => expect(calls.some((c) => c.path === "/ontology" && c.project === "contracts")).toBe(true))
  })
})

describe("archived project", () => {
  it("shows the read-only banner and disables writes, but keeps pages readable", async () => {
    mockFetch(routes([MAIN, OLD], { "GET /sources": { sources: [SOURCE] } }))
    renderApp("/p/old/sources")
    expect(await screen.findByText("Old contracts is archived.")).toBeInTheDocument()
    expect(await screen.findByRole("button", { name: /Add source/ })).toBeDisabled()
    await waitFor(() => expect(document.querySelector("[data-delete=hanbit]")).toBeDisabled())
  })

  it("disables the build buttons of an archived project", async () => {
    mockFetch(routes([MAIN, OLD], { "GET /sources": { sources: [SOURCE] } }))
    renderApp("/p/old/build")
    await screen.findByText("Old contracts is archived.")
    await waitFor(() => expect(document.getElementById("btn-build")).toBeDisabled())
  })

  it("has no banner in an active project", async () => {
    mockFetch(routes([MAIN, OLD], { "GET /sources": { sources: [SOURCE] } }))
    renderApp("/p/main/build")
    await waitFor(() => expect(document.getElementById("btn-build")).toBeInTheDocument())
    expect(document.getElementById("archived-banner")).toBeNull()
  })
})

async function openMore(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(await screen.findByRole("button", { name: `More actions for ${name}` }))
  return screen.findByRole("menu")
}
async function pick(user: ReturnType<typeof userEvent.setup>, project: string, item: string) {
  await openMore(user, project)
  await user.click(await screen.findByRole("menuitem", { name: item }))
}

describe("projects page", () => {
  it("lists every project with its revision, sources and state", async () => {
    const user = userEvent.setup()
    mockFetch(routes([MAIN, OLD, SIDE]))
    renderApp("/projects")
    const row = await screen.findByText("Main ontology", { selector: "a" })
    const main = row.closest<HTMLElement>("[data-project-row]")!
    expect(within(main).getByText("r3")).toBeInTheDocument()
    expect(within(main).getByText("Default")).toBeInTheDocument()
    expect(within(main).getByRole("link", { name: "Open Main ontology" })).toHaveAttribute("href", "/p/main")
    const old = document.querySelector<HTMLElement>("[data-project-row=old]")!
    expect(within(old).getByText("Archived", { selector: "[data-badge]" })).toBeInTheDocument()
    expect(screen.getByRole("heading", { level: 1, name: "Projects" })).toBeInTheDocument()
    await openMore(user, "Old contracts")
    expect(screen.getByRole("menuitem", { name: "Unarchive" })).not.toHaveAttribute("data-disabled")
  })

  it("shows the whole description and the revision date, neither cut to one line", async () => {
    const long = "Supplier contracts, purchase orders and the amendments of every region, kept for the legal team's review."
    mockFetch(routes([{ ...MAIN, description: long }, SIDE]))
    renderApp("/projects")
    const main = (await screen.findByText("Main ontology", { selector: "a" })).closest<HTMLElement>("[data-project-row]")!
    const description = within(main).getByText(long)
    expect(description.className).not.toMatch(/line-clamp|truncate/)
    const revision = main.querySelector<HTMLElement>("[data-project-revision]")!
    expect(within(revision).getByText("r3")).toBeInTheDocument()
    const date = revision.querySelector("time")!
    expect(date).toHaveAttribute("datetime", "2026-11-20T10:00:00Z")
    expect(date.textContent).not.toBe("")
    // the revision cell wraps instead of truncating its two lines
    expect(revision.parentElement!.className).toContain("break-words")
    expect(revision.parentElement!.className).not.toContain("truncate")
  })

  it("keeps Open and Edit visible and puts Archive and Delete in the More menu", async () => {
    mockFetch(routes([MAIN, OLD, SIDE]))
    renderApp("/projects")
    const side = (await screen.findByText("Side project", { selector: "a" })).closest<HTMLElement>("[data-project-row]")!
    expect(within(side).getByRole("link", { name: "Open Side project" })).toBeInTheDocument()
    expect(within(side).getByRole("button", { name: "Edit Side project" })).toBeInTheDocument()
    expect(within(side).getByRole("button", { name: "More actions for Side project" })).toHaveAttribute("data-project-actions", "side")
    expect(screen.queryByRole("button", { name: /^(Archive|Unarchive|Delete) / })).toBeNull()
  })

  it("disables Archive for the default project and says why", async () => {
    const user = userEvent.setup()
    mockFetch(routes([MAIN, SIDE]))
    renderApp("/projects")
    const menu = await openMore(user, "Main ontology")
    const item = within(menu).getByRole("menuitem", { name: /Archive/ })
    expect(item).toHaveAttribute("data-disabled")
    expect(item).toHaveAttribute("aria-disabled", "true")
    expect(within(item).getByText("The default project cannot be archived")).toBeInTheDocument()
  })

  it("returns focus to the More trigger when the archive dialog is dismissed", async () => {
    const user = userEvent.setup()
    mockFetch(routes([MAIN, SIDE]))
    renderApp("/projects")
    await pick(user, "Side project", "Archive")
    await screen.findByRole("alertdialog")
    await user.keyboard("{Escape}")
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
    await waitFor(() => expect(document.activeElement).toBe(document.querySelector("[data-project-actions=side]")))
  })

  it("renames a project's slug and opens it at the new address", async () => {
    const user = userEvent.setup()
    const list = [MAIN, SIDE]
    const { calls } = mockFetch(routes(list, {
      "PATCH /projects/side": (_url: string, init?: RequestInit) => {
        const body = JSON.parse(String(init!.body))
        list[1] = { ...SIDE, ...body }
        return list[1]
      },
    }))
    renderApp("/projects")
    await user.click(await screen.findByRole("button", { name: "Edit Side project" }))
    const dialog = await screen.findByRole("dialog")
    await user.clear(within(dialog).getByLabelText("Slug"))
    await user.type(within(dialog).getByLabelText("Slug"), "side-two")
    await user.click(within(dialog).getByRole("button", { name: "Save" }))
    await waitFor(() => expect(where()).toBe("/p/side-two"))
    const patch = calls.find((c) => c.method === "PATCH")!
    expect(JSON.parse(String(patch.init!.body))).toEqual({ slug: "side-two" })
  })

  it("explains a refused rename (a run is active)", async () => {
    const user = userEvent.setup()
    mockFetch(routes([MAIN, SIDE], {
      "PATCH /projects/side": () => new Response(JSON.stringify({ error: "run_active", detail: "busy" }),
                                                  { status: 409, headers: { "content-type": "application/json" } }),
    }))
    renderApp("/projects")
    await user.click(await screen.findByRole("button", { name: "Edit Side project" }))
    const dialog = await screen.findByRole("dialog")
    await user.type(within(dialog).getByLabelText("Slug"), "x")
    await user.click(within(dialog).getByRole("button", { name: "Save" }))
    expect(await screen.findByText(/A run of this project is active/)).toBeInTheDocument()
    expect(where()).toBe("/projects")
  })

  it("archives a project after confirming", async () => {
    const user = userEvent.setup()
    const list = [MAIN, SIDE]
    const { calls } = mockFetch(routes(list, {
      "POST /projects/side/archive": () => { list[1] = { ...SIDE, archived: true }; return list[1] },
    }))
    renderApp("/projects")
    await pick(user, "Side project", "Archive")
    const confirm = await screen.findByRole("alertdialog")
    expect(within(confirm).getByText(/becomes read-only/)).toBeInTheDocument()
    await user.click(within(confirm).getByRole("button", { name: "Archive" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/projects/side/archive")).toBe(true))
    await waitFor(() => expect(document.body.style.pointerEvents).not.toBe("none"))
    await openMore(user, "Side project")
    expect(await screen.findByRole("menuitem", { name: "Unarchive" })).toBeInTheDocument()
  })
})

describe("deleting a project", () => {
  const ADMIN_ME = {
    auth: "accounts", authenticated: true, actor: "a@example.com", via: "session",
    user: { id: "u1", email: "a@example.com", name: "A", is_admin: true, created_at: "2026-11-01T00:00:00Z",
            disabled_at: null, last_login_at: null, has_password: true, active: true },
    is_admin: true, memberships: [], permissions: {},
    installation_permissions: ["project.create", "settings.manage", "users.manage", "audit.read_all", "project.delete"],
    magic_link_enabled: false, session_expires_at: "2026-11-25T00:00:00Z",
  }
  const USER_ME = {
    ...ADMIN_ME, is_admin: false, user: { ...ADMIN_ME.user, is_admin: false },
    memberships: [{ project_id: "id-old", slug: "old", name: "Old", archived: true, role: "owner",
                    permissions: ["project.read", "project.manage"] }],
    permissions: { main: ["project.read"], old: ["project.read", "project.manage"] }, installation_permissions: [],
  }
  const slugField = () => document.getElementById("delete-project-confirm") as HTMLInputElement
  const confirmBtn = () => document.getElementById("btn-confirm-delete") as HTMLButtonElement

  it("shows Delete in the menu of archived cards only, for administrators", async () => {
    const user = userEvent.setup()
    mockFetch(routes([MAIN, OLD, SIDE], { "GET /auth/me": ADMIN_ME }))
    renderApp("/projects")
    await openMore(user, "Old contracts")
    expect(await screen.findByRole("menuitem", { name: "Delete" })).toHaveAttribute("data-action", "delete")
    await user.keyboard("{Escape}")
    await openMore(user, "Side project")
    expect(screen.getByRole("menuitem", { name: "Archive" })).toBeInTheDocument()
    expect(screen.queryByRole("menuitem", { name: "Delete" })).toBeNull()
    await user.keyboard("{Escape}")
    await openMore(user, "Main ontology")
    expect(screen.queryByRole("menuitem", { name: "Delete" })).toBeNull()
  })

  it("is hidden from non-admins in accounts mode", async () => {
    const user = userEvent.setup()
    mockFetch(routes([MAIN, OLD], { "GET /auth/me": USER_ME }))
    renderApp("/projects")
    await openMore(user, "Old contracts")
    expect(screen.getByRole("menuitem", { name: "Unarchive" })).toBeInTheDocument()
    expect(screen.queryByRole("menuitem", { name: "Delete" })).toBeNull()
  })

  it("gives a user who can neither manage nor delete no More menu", async () => {
    mockFetch(routes([MAIN, OLD], { "GET /auth/me": USER_ME }))
    renderApp("/projects")
    await screen.findByRole("button", { name: "More actions for Old contracts" })
    // main: the user is only a reader there
    expect(screen.queryByRole("button", { name: "More actions for Main ontology" })).toBeNull()
  })

  it("returns focus to the More trigger when the delete dialog is dismissed", async () => {
    const user = userEvent.setup()
    mockFetch(routes([MAIN, OLD]))
    renderApp("/projects")
    await pick(user, "Old contracts", "Delete")
    await screen.findByRole("alertdialog")
    await user.keyboard("{Escape}")
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
    await waitFor(() => expect(document.activeElement).toBe(document.querySelector("[data-project-actions=old]")))
  })

  it("enables the confirm button only when the slug is typed exactly", async () => {
    const user = userEvent.setup()
    mockFetch(routes([MAIN, OLD]))
    renderApp("/projects")
    await pick(user, "Old contracts", "Delete")
    const dialog = await screen.findByRole("alertdialog")
    expect(within(dialog).getByText("Delete Old contracts permanently?")).toBeInTheDocument()
    expect(confirmBtn()).toBeDisabled()
    await user.type(within(dialog).getByLabelText("Type old to confirm"), "ol")
    expect(confirmBtn()).toBeDisabled()
    await user.type(slugField(), "d ")
    expect(confirmBtn()).toBeDisabled()
    await user.clear(slugField())
    await user.type(slugField(), "OLD")
    expect(confirmBtn()).toBeDisabled()
    await user.clear(slugField())
    await user.type(slugField(), "old")
    expect(confirmBtn()).toBeEnabled()
  })

  it("deletes the project, reports the counts and drops the card", async () => {
    const user = userEvent.setup()
    let list = [MAIN, OLD]
    const { calls } = mockFetch(routes([], {
      "GET /projects": () => ({ projects: list, default: "main" }),
      "DELETE /projects/old": () => { list = [MAIN]; return { slug: "old", sources: 2, revisions: 5 } },
    }))
    renderApp("/projects")
    await pick(user, "Old contracts", "Delete")
    await screen.findByRole("alertdialog")
    await user.type(slugField(), "old")
    await user.click(confirmBtn())
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/projects/old")).toBe(true))
    expect(await screen.findByText("Deleted Old contracts")).toBeInTheDocument()
    expect(screen.getByText("2 sources and 5 revisions removed")).toBeInTheDocument()
    await waitFor(() => expect(document.querySelector("[data-project-row=old]")).toBeNull())
    expect(document.querySelector("[data-project-row=main]")).not.toBeNull()
  })

  it("keeps the card and shows the error when removal fails", async () => {
    const user = userEvent.setup()
    const fetched = mockFetch(routes([MAIN, OLD], {
      "DELETE /projects/old": () => new Response(JSON.stringify({ error: "remove_failed", detail: "hanbit failed" }),
                                                  { status: 409, headers: { "content-type": "application/json" } }),
    }))
    renderApp("/projects")
    await pick(user, "Old contracts", "Delete")
    await screen.findByRole("alertdialog")
    await user.type(slugField(), "old")
    const listCalls = () => fetched.calls.filter((c) => c.method === "GET" && c.path === "/projects").length
    const before = listCalls()
    await user.click(confirmBtn())
    expect(await screen.findByText("Could not delete the project")).toBeInTheDocument()
    expect(screen.getByText(/Some sources could not be removed/)).toBeInTheDocument()
    expect(document.querySelector("[data-project-row=old]")).not.toBeNull()
    // a partial remove_failed changes source counts: the list is refetched
    await waitFor(() => expect(listCalls()).toBeGreaterThan(before))
  })
})

describe("what deleting a project affects", () => {
  const slugField = () => document.getElementById("delete-project-confirm") as HTMLInputElement
  const confirmBtn = () => document.getElementById("btn-confirm-delete") as HTMLButtonElement
  const daysAgo = (n: number) => new Date(Date.now() - n * 86400_000).toISOString()
  const IMPACT = {
    tokens: {
      active: [
        { id: "tok_a", name: "claude-desktop", scopes: ["read", "propose"], last_used_at: daysAgo(2),
          expires_at: null, calls_30d: 41 },
        { id: "tok_b", name: "nightly-sync", scopes: ["read"], last_used_at: null, expires_at: null, calls_30d: 0 },
      ],
      inactive: 3,
    },
    sources: {
      files: [{ name: "sheets", database: "ontology_src_sheets" }],
      database: [{ name: "crm", locator: "postgresql://reader:***@db.example.com:5432/crm" }],
      documents: 2,
    },
    counts: { revisions: 5, exported_revisions: 2, review_decisions: 0, playground_conversations: 7,
              eval_items: 0, agent_proposals: 0, members: 0 },
  }
  const EMPTY = {
    tokens: { active: [], inactive: 0 },
    sources: { files: [], database: [], documents: 0 },
    counts: { revisions: 0, exported_revisions: 0, review_decisions: 0, playground_conversations: 0,
              eval_items: 0, agent_proposals: 0, members: 0 },
  }

  async function openDialog() {
    const user = userEvent.setup()
    renderApp("/projects")
    await pick(user, "Old contracts", "Delete")
    return { user, dialog: await screen.findByRole("alertdialog") }
  }

  it("fetches the impact only once the dialog opens", async () => {
    const { calls } = mockFetch(routes([MAIN, OLD], { "GET /delete-impact": EMPTY }))
    renderApp("/projects")
    const user = userEvent.setup()
    await openMore(user, "Old contracts")
    const button = await screen.findByRole("menuitem", { name: "Delete" })
    expect(calls.some((c) => c.path === "/delete-impact")).toBe(false)
    await user.click(button)
    await waitFor(() => expect(calls.some((c) => c.path === "/delete-impact" && c.project === "old")).toBe(true))
    expect(calls.find((c) => c.path === "/delete-impact")!.url).toBe("/api/projects/old/delete-impact")
  })

  it("warns about the agent tokens and external databases that stop working", async () => {
    mockFetch(routes([MAIN, OLD], { "GET /delete-impact": IMPACT }))
    const { dialog } = await openDialog()
    const external = await within(dialog).findByText("External connections")
    const section = external.closest("[data-impact=external]") as HTMLElement
    expect(section).not.toBeNull()
    expect(within(section).getByText("2 agent tokens will stop working immediately")).toBeInTheDocument()
    const busy = section.querySelector("[data-token=tok_a]") as HTMLElement
    expect(within(busy).getByText("claude-desktop")).toBeInTheDocument()
    expect(busy.textContent).toContain("Last used 2 days ago")
    expect(busy.textContent).toContain("41 calls in 30 days")
    expect((section.querySelector("[data-token=tok_b]") as HTMLElement).textContent).toContain("Never used")
    expect(within(section).getByText(
      "1 external database connection is disconnected; the database is kept")).toBeInTheDocument()
    expect(within(section).getByText("postgresql://reader:***@db.example.com:5432/crm")).toBeInTheDocument()
    expect(within(dialog).queryByText("No connected agents or external databases")).toBeNull()
    expect(within(dialog).getByText("This can't be undone. The audit log keeps a record of the deletion."))
      .toBeInTheDocument()
  })

  it("lists what else goes, without the zero counts", async () => {
    mockFetch(routes([MAIN, OLD], { "GET /delete-impact": IMPACT }))
    const { dialog } = await openDialog()
    const line = (await within(dialog).findByText("Also deleted")).closest("[data-impact=deleted]") as HTMLElement
    const text = line.textContent ?? ""
    expect(text).toContain("4 sources (1 file source with its database, 2 document sources)")
    expect(text).toContain("5 revisions (2 exported)")
    expect(text).toContain("7 playground conversations")
    expect(text).toContain("3 revoked or expired tokens")
    expect(text).not.toMatch(/review decision|evaluation question|agent proposal|member/)
  })

  it("says so when nothing outside is connected", async () => {
    mockFetch(routes([MAIN, OLD], { "GET /delete-impact": EMPTY }))
    const { dialog } = await openDialog()
    expect(await within(dialog).findByText("No connected agents or external databases")).toBeInTheDocument()
    expect(dialog.querySelector("[data-impact=external]")).toBeNull()
    expect(dialog.querySelector("[data-impact=deleted]")).toBeNull()
  })

  it("still deletes when the impact cannot be loaded", async () => {
    const { calls } = mockFetch(routes([MAIN, OLD], {
      "GET /delete-impact": () => new Response(JSON.stringify({ error: "boom", detail: "x" }),
                                               { status: 500, headers: { "content-type": "application/json" } }),
      "DELETE /projects/old": { slug: "old", sources: 0, revisions: 0 },
    }))
    const { user, dialog } = await openDialog()
    expect(await within(dialog).findByText("Couldn't load what will be affected")).toBeInTheDocument()
    await user.type(slugField(), "old")
    expect(confirmBtn()).toBeEnabled()
    await user.click(confirmBtn())
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/projects/old")).toBe(true))
  })
})

describe("command menu", () => {
  it("offers to switch to the other projects", async () => {
    const user = userEvent.setup()
    mockFetch(routes([MAIN, OLD, SIDE]))
    renderApp("/p/main/ontology")
    await screen.findByRole("link", { name: "Sources" })
    await act(async () => { await user.keyboard("{Meta>}k{/Meta}") })
    const dialog = await screen.findByRole("dialog")
    await user.click(await within(dialog).findByText("Switch to Side project"))
    await waitFor(() => expect(where()).toBe("/p/side/ontology"))
  })
})

describe("connect page in a project", () => {
  it("names the project the tokens read and suggests one MCP server per project", async () => {
    const tools = {
      tools: [], protocol: "2025-06-18", mcp_path: "/mcp", rest_base: "/agent/v1", rate_per_min: 120,
      max_body_bytes: 1048576,
    }
    const { calls } = mockFetch(routes([MAIN, OLD, SIDE], {
      "GET /agent/tools": tools, "GET /agent/tokens": { tokens: [] },
      "GET /agent/usage": { days: 30, total: 0, ok: 0, by_tool: [], by_day: [], by_token: [] },
    }))
    renderApp("/p/side/connect")
    expect(await screen.findByText("Tokens created here work only in the “Side project” project.")).toBeInTheDocument()
    await waitFor(() => expect(document.getElementById("howto-claudeCode")).toHaveTextContent(
      "claude mcp add --transport http ontology-side"))
    // the agent endpoint stays /mcp (the token picks the project)
    expect(document.getElementById("howto-claudeCode")).toHaveTextContent("/mcp --header")
    expect(calls.find((c) => c.path === "/agent/tokens")!.url).toBe("/api/projects/side/agent/tokens")
  })
})
