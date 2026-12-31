import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"
import { Toaster } from "sonner"

import { setLang } from "@/i18n/core"
import type { Decision, Project, ReviewItem } from "@/lib/api"
import { AuthContext, type Me } from "@/lib/auth"
import { ProjectContext } from "@/lib/project"
import AuthorityPage from "@/pages/authority"
import { mockFetch, renderPage, renderRouted } from "@/test/utils"

const NOW = "2026-12-02T09:00:00Z"

const relation: ReviewItem = {
  id: "ax:c1", category: "axioms",
  concept: { id: "c1", node: "concept-c1", name: "Contract ID", kind: "attribute", source: "docs", definition: "" },
  term: { id: "t1", node: "term-t1", name: "Contract" }, relation: "related", confidence: 0.93,
  rationale: "an identifier of the Contract table", suggested_action: "accept", evidence: [], decision: null,
}
const proposal: ReviewItem = {
  id: "ag:prop_1", category: "agent",
  concept: { id: "t-customer", node: "term-t-customer", name: "Customer", kind: "term", source: "", definition: "" },
  term: { id: "t-customer", node: "term-t-customer", name: "Customer" },
  relation: null, confidence: null, rationale: "", suggested_action: "accept", evidence: [],
  proposal: { id: "prop_1", kind: "synonym", value: "Client", token: { id: "tok_a", name: "triage-bot" },
              revision: 3, created_at: NOW, requested_for: "", stale: false },
  decision: null,
}
const COUNTS = { proposals: 0, axioms: 1, unaligned: 0, aliases: 0, stale_sources: 0, definitions: 0, folds: 0, agent: 1, feedback: 0, total: 2 }
const listing = (items: ReviewItem[]) => ({
  revision: 3, counts: COUNTS, unapplied: 0, status: "pending", category: null, page: 1, size: 8,
  total: items.length, pages: 1, items,
})
const DECISION = (decision: "accept" | "reject"): Decision => ({
  id: 1, kind: "agent", subject_key: "prop_1", decision, relation: null, payload: {}, note: "",
  decided_by: "local", decided_at: NOW, applied_revision: null,
})
const SUMMARY = {
  revision: 3, created_at: NOW, run_id: "r3", workspace: "ws", base_iri: "https://x/", sources: [],
  counts: { classes: 22 }, alignment: {},
}

function feedRoutes(over: Record<string, unknown> = {}) {
  return {
    "GET /ontology": SUMMARY,
    // the agent category is asked for by itself; the general listing has the build's items first
    "GET /review": (url: string) => listing(url.includes("category=agent") ? [proposal] : [relation, proposal]),
    "GET /review/pending-count": { pending: 2, counts: COUNTS, unapplied: 0 },
    ...over,
  }
}

const PROJECT = (extra: Partial<Project> = {}, permissions?: string[]) =>
  ({ id: "id-main", slug: "main", name: "Main", description: "", archived: false, default: true,
     latest_revision: 7, permissions, role: "owner", ...extra }) as unknown as Project

const ME = (permissions: string[]): Me => ({
  auth: "accounts", authenticated: true, actor: "b@example.com", via: "session",
  user: { id: "u2", email: "b@example.com", name: "B", is_admin: false, created_at: "", disabled_at: null,
          last_login_at: null, has_password: true, active: true },
  is_admin: false, memberships: [], permissions: { main: permissions }, installation_permissions: [],
  magic_link_enabled: false, session_expires_at: null,
})

function In({ project, me, children }: { project: Project; me?: Me; children: ReactNode }) {
  const body = (
    <ProjectContext.Provider value={{ slug: "main", project, archived: false }}>{children}<Toaster /></ProjectContext.Provider>
  )
  return me ? <AuthContext.Provider value={me}>{body}</AuthContext.Provider> : body
}

afterEach(() => setLang("en"))

describe("Authority · decision feed", () => {
  it("is the default view, lists agent proposals first and says which revision is live", async () => {
    mockFetch(feedRoutes())
    renderPage(<AuthorityPage />, "/authority?tab=nonsense")
    expect(document.getElementById("authority")).toHaveAttribute("data-tab", "feed")
    expect(screen.getByRole("heading", { level: 1, name: "Decisions waiting for you" })).toBeInTheDocument()
    const rows = await screen.findAllByRole("listitem")
    expect(rows.map((r) => r.getAttribute("data-feed-item"))).toEqual(["ag:prop_1", "ax:c1"])
    expect(rows[0]).toHaveTextContent("from triage-bot")
    expect(rows[0]).toHaveTextContent("“Client” as a synonym of Customer")
    expect(rows[1]).toHaveTextContent("confidence 0.93")
    expect(await screen.findByText("Live revision r3")).toBeInTheDocument()
    expect(document.querySelector("[data-pending-total]")).toHaveAttribute("data-pending-total", "2")
  })

  it("accepts and rejects from the feed with the calls the Review page makes, and undoes", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(feedRoutes({
      "POST /review/ag:prop_1/decision": () => ({ item: { ...proposal, decision: DECISION("accept") }, decision: DECISION("accept") }),
      "POST /review/ax:c1/decision": () => ({ item: { ...relation, decision: DECISION("reject") }, decision: DECISION("reject") }),
      "DELETE /review/ag:prop_1/decision": { removed: "ag:prop_1" },
    }))
    renderPage(<AuthorityPage />, "/authority?tab=feed")
    const agentRow = (await screen.findByText("Customer")).closest<HTMLElement>("[data-feed-item]")!
    await user.click(within(agentRow).getByRole("button", { name: "Accept" }))
    await waitFor(() => expect(agentRow).toHaveAttribute("data-decided", "accept"))
    const accept = calls.find((c) => c.method === "POST" && c.path === "/review/ag:prop_1/decision")!
    expect(JSON.parse(String(accept.init?.body))).toEqual({ decision: "accept" })
    expect(document.getElementById("authority-live")).toHaveTextContent("Accepted Customer")

    const relRow = screen.getByText("Contract ID").closest<HTMLElement>("[data-feed-item]")!
    await user.click(within(relRow).getByRole("button", { name: "Reject" }))
    await waitFor(() => expect(relRow).toHaveAttribute("data-decided", "reject"))
    const reject = calls.find((c) => c.method === "POST" && c.path === "/review/ax:c1/decision")!
    expect(JSON.parse(String(reject.init?.body))).toEqual({ decision: "reject" })

    await user.click(within(agentRow).getByRole("button", { name: "Undo" }))
    await waitFor(() => expect(agentRow).not.toHaveAttribute("data-decided"))
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/review/ag:prop_1/decision")).toBe(true)
  })

  it("publishes the candidate after a confirmation while publish approval is on", async () => {
    const user = userEvent.setup()
    const state = {
      approval: true, published_revision: 5, latest_revision: 7,
      candidate: { revision: 7, created_by: "a@example.com", created_at: NOW, base_revision: 5 },
      creators: [{ revision: 7, name: "a@example.com" }], can_publish: true, publish_refusal: null,
      can_enable: false, enable_refusal: "already_on", can_disable: true, disable_refusal: null, restorable: [],
      evaluation: { no_items: true, candidate: null, published: null }, warnings: [],
    }
    const { calls } = mockFetch(feedRoutes({
      "GET /ontology/publish": state,
      "POST /ontology/publish": { published_revision: 7 },
    }))
    renderPage(<In project={PROJECT({ publish_approval: true, published_revision: 5 })}><AuthorityPage /></In>, "/authority")
    const release = await screen.findByRole("region", { name: "Release" })
    expect(await within(release).findByText("Candidate r7")).toBeInTheDocument()
    expect(release).toHaveTextContent("made by a@example.com")
    await user.click(within(release).getByRole("button", { name: "Publish r7" }))
    expect(calls.some((c) => c.method === "POST")).toBe(false)
    const dialog = await screen.findByRole("alertdialog")
    await user.click(within(dialog).getByRole("button", { name: "Publish r7" }))
    expect(await screen.findByText("Published r7")).toBeInTheDocument()
    const post = calls.find((c) => c.method === "POST" && c.path === "/ontology/publish")!
    expect(JSON.parse(String(post.init?.body))).toEqual({ expected_published: 5, expected_candidate: 7 })
  })

  it("shows the decisions read-only to a role that may not decide", async () => {
    mockFetch(feedRoutes())
    renderPage(<In project={PROJECT({}, ["project.read"])} me={ME(["project.read"])}><AuthorityPage /></In>, "/authority")
    const row = (await screen.findByText("Customer")).closest<HTMLElement>("[data-feed-item]")!
    expect(within(row).getByRole("button", { name: "Accept" })).toBeDisabled()
    expect(within(row).getByRole("button", { name: "Reject" })).toBeDisabled()
    expect(screen.getByRole("note")).toHaveAttribute("data-permission", "review.decide")
  })

  it("says so when nothing waits", async () => {
    const none = { ...COUNTS, axioms: 0, agent: 0, total: 0 }
    mockFetch(feedRoutes({
      "GET /review": { ...listing([]), counts: none },
      "GET /review/pending-count": { pending: 0, counts: none, unapplied: 0 },
    }))
    renderPage(<AuthorityPage />, "/authority")
    expect(await screen.findByText("Nothing is waiting for you")).toBeInTheDocument()
  })
})

describe("Authority · personal agents", () => {
  const TOKENS = { tokens: [
    { id: "tok_live", name: "my-claude", status: "active", revision_pin: null, expires_at: null, created_at: NOW,
      last_used_at: null, revoked_at: null, scopes: ["read", "propose"] },
    { id: "tok_old", name: "old", status: "revoked", revision_pin: null, expires_at: null, created_at: NOW,
      last_used_at: null, revoked_at: NOW, scopes: ["read"] },
  ] }
  const USAGE = { days: 30, total: 40, ok: 30, by_tool: [], by_day: [],
                  by_token: [{ token_id: "tok_live", name: "my-claude", calls: 40, ok: 30, by_surface: { mcp: 40, rest: 0 }, last_call_at: NOW }] }
  const TOOLS = { protocol: "2025-06-18", mcp_path: "/mcp", rest_base: "/agent/v1", rate_per_min: 60, max_body_bytes: 1 }
  const routes = { "GET /agent/tools": TOOLS, "GET /agent/tokens": TOKENS, "GET /agent/usage": USAGE }

  it("opens from ?tab=agents with a pairing setting per client and the active tokens", async () => {
    const user = userEvent.setup()
    mockFetch(routes)
    renderPage(<AuthorityPage />, "/authority?tab=agents")
    expect(document.getElementById("authority")).toHaveAttribute("data-tab", "agents")
    expect(screen.getByRole("heading", { level: 1, name: "Bring your own agent" })).toBeInTheDocument()
    expect(screen.getAllByRole("tab").map((x) => x.textContent)).toEqual(
      ["Claude Code", "Codex", "Cursor", "Antigravity", "onto CLI"])
    const origin = window.location.origin
    expect(document.querySelector("[data-pairing=claudeCode]")).toHaveTextContent(
      `claude mcp add --transport http ontology ${origin}/mcp --header "Authorization: Bearer <TOKEN>"`)
    await user.click(screen.getByRole("tab", { name: "Codex" }))
    expect(document.querySelector("[data-pairing=codex]")).toHaveTextContent(`url = "${origin}/mcp"`)
    await user.click(screen.getByRole("tab", { name: "onto CLI" }))
    const cli = document.querySelector("[data-pairing=cli]")!
    expect(cli).toHaveTextContent(`onto login --server ${origin} --token-stdin`)
    expect(cli).toHaveTextContent('onto verify "<claim>" --json')
    // only the active token, with its usage
    const list = await screen.findByRole("list")
    expect(within(list).getAllByRole("listitem").map((x) => x.getAttribute("data-token"))).toEqual(["tok_live"])
    expect(list).toHaveTextContent("my-claude")
    expect(list).toHaveTextContent("Propose")
    expect(list).toHaveTextContent("never used")
    const usage = document.getElementById("authority-usage")!
    await waitFor(() => expect(usage).toHaveTextContent("75%"))
    expect(usage).toHaveTextContent("Calls40")
    expect(screen.getByRole("link", { name: "Manage tokens" })).toHaveAttribute("href", "/connect")
  })

  it("does not ask for tokens a role may not see", async () => {
    const { calls } = mockFetch(routes)
    renderPage(<In project={PROJECT({}, ["project.read"])} me={ME(["project.read"])}><AuthorityPage /></In>, "/authority?tab=agents")
    expect(await screen.findByRole("note")).toHaveAttribute("id", "authority-agents-denied")
    expect(document.querySelector("[data-pairing=claudeCode]")).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/agent/tokens" || c.path === "/agent/usage")).toBe(false)
  })
})

describe("Authority · claim verification", () => {
  it("checks the claim of ?q= on arrival", async () => {
    const { calls } = mockFetch({
      "POST /verify": {
        revision: 3, verdict: "supported", explanation: "The policy says so.", citations: [], concepts: [],
        retrieved: { concepts: 1, relations: 0, evidence: 1 }, basis: {}, model_called: true, prompt_version: "v1",
      },
    })
    renderPage(<AuthorityPage />, `/authority?tab=verify&q=${encodeURIComponent("Contracts need two approvals")}`)
    expect(document.getElementById("authority")).toHaveAttribute("data-tab", "verify")
    expect(screen.getByRole("heading", { level: 1, name: "Verify a claim" })).toBeInTheDocument()
    await waitFor(() => expect(calls.filter((c) => c.method === "POST" && c.path === "/verify")).toHaveLength(1))
    const post = calls.find((c) => c.path === "/verify")!
    expect(JSON.parse(String(post.init?.body))).toMatchObject({ statement: "Contracts need two approvals" })
    expect(await screen.findByText("The policy says so.")).toBeInTheDocument()
    // still one call: writing the statement back to the URL does not start the card again
    expect(calls.filter((c) => c.path === "/verify")).toHaveLength(1)
  })
  it("comes back to the statement the URL holds, not the one it first arrived with", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "POST /verify": {
        revision: 3, verdict: "supported", explanation: "The policy says so.", citations: [], concepts: [],
        retrieved: { concepts: 1, relations: 0, evidence: 1 }, basis: {}, model_called: true, prompt_version: "v1",
      },
    })
    const statements = () => calls.filter((c) => c.path === "/verify").map((c) => JSON.parse(String(c.init?.body)).statement)
    const { router } = renderRouted(<AuthorityPage />, "/authority?tab=verify&q=first")
    await waitFor(() => expect(statements()).toEqual(["first"]))
    const box = screen.getByRole("textbox")
    await user.clear(box)
    await user.type(box, "second{Enter}")
    await waitFor(() => expect(statements()).toEqual(["first", "second"]))
    await waitFor(() => expect(router.state.location.search).toContain("q=second"))
    // leave the view and return: the card shows and checks what the URL says now
    await router.navigate("/authority?tab=agents&q=second")
    await waitFor(() => expect(document.getElementById("authority")).toHaveAttribute("data-tab", "agents"))
    expect(screen.queryByRole("textbox", { name: /claim/i })).toBeNull()
    await router.navigate("/authority?tab=verify&q=second")
    await waitFor(() => expect(screen.getByRole("textbox")).toHaveValue("second"))
    await waitFor(() => expect(statements().length).toBe(3))
    expect(statements()[2]).toBe("second")
  })
})
