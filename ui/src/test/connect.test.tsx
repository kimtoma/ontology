import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { Toaster } from "sonner"

import { NAV } from "@/components/nav"
import { setLang, t } from "@/i18n/core"
import type { AgentToken } from "@/lib/api"
import { endpoints, snippet, TOKEN_PLACEHOLDER } from "@/lib/connect"
import ConnectPage from "@/pages/connect"
import { mockFetch, renderPage } from "@/test/utils"

const RAW = "aok_test_once_1234567890abcdef"
const ROTATED = "aok_test_rotated_0987654321fedcba"

const record = (over: Partial<AgentToken> = {}): AgentToken => ({
  id: "tok_aaaaaaaaaaaa", name: "claude-code", status: "active", revision_pin: null,
  expires_at: "2027-02-22T00:00:00+00:00", created_at: "2026-11-24T00:00:00+00:00",
  last_used_at: "2026-11-24T03:00:00+00:00", revoked_at: null, ...over,
})

const TOOLS = {
  protocol: "2025-06-18", mcp_path: "/mcp", rest_base: "/agent/v1", rate_per_min: 120, max_body_bytes: 1048576,
}

const USAGE = {
  days: 30, total: 12, ok: 11,
  by_tool: [{ tool: "search_concepts", calls: 9, ok: 9, avg_ms: 41 }, { tool: "get_concept", calls: 3, ok: 2, avg_ms: 80 }],
  by_day: [{ day: "2026-11-23", calls: 5 }, { day: "2026-11-24", calls: 7 }],
  by_token: [{ token_id: "tok_aaaaaaaaaaaa", name: "claude-code", calls: 12, ok: 11,
               by_surface: { mcp: 10, rest: 2 }, last_call_at: "2026-11-24T03:00:00+00:00" }],
}

const REVISIONS = {
  revisions: [
    { revision: 3, created_at: "2026-11-20T00:00:00+00:00", run_id: "r3", run_kind: "build", counts: {}, sources: [] },
    { revision: 2, created_at: "2026-11-10T00:00:00+00:00", run_id: "r2", run_kind: "build", counts: {}, sources: [] },
  ],
}

function routes(tokens: AgentToken[] = [record()], extra: Record<string, unknown> = {}) {
  return {
    "GET /agent/tools": TOOLS,
    "GET /agent/tokens": () => ({ tokens }),
    "GET /agent/usage": USAGE,
    "GET /ontology/revisions": REVISIONS,
    ...extra,
  }
}

const bodyOf = (init?: RequestInit) => JSON.parse(String(init?.body ?? "{}"))
const origin = window.location.origin

describe("connect helpers", () => {
  it("builds the endpoints and snippets from the origin and the token", () => {
    const ep = endpoints("http://127.0.0.1:7800/", TOOLS)
    expect(ep).toEqual({ mcp: "http://127.0.0.1:7800/mcp", rest: "http://127.0.0.1:7800/agent/v1",
                         openapi: "http://127.0.0.1:7800/agent/v1/openapi.json", server: "ontology" })
    expect(snippet("claudeCode", ep, RAW)).toBe(
      `claude mcp add --transport http ontology http://127.0.0.1:7800/mcp --header "Authorization: Bearer ${RAW}"`)
    expect(JSON.parse(snippet("desktop", ep, RAW))).toEqual({
      mcpServers: { ontology: { type: "http", url: "http://127.0.0.1:7800/mcp",
                                    headers: { Authorization: `Bearer ${RAW}` } } },
    })
    const curl = snippet("curl", ep, TOKEN_PLACEHOLDER, "q1")
    expect(curl).toContain(`curl -H "Authorization: Bearer <TOKEN>" "http://127.0.0.1:7800/agent/v1/concepts?q=q1&limit=5"`)
    expect(curl).not.toContain("sparql")
    // the remote onto CLI: the token comes from the environment, then a claim is verified
    expect(snippet("cli", ep, RAW, "q1")).toBe(
      `onto login --server http://127.0.0.1:7800 --token-stdin\nonto whoami\nonto verify "q1" --json`)
    // the raw token never reaches a command line: the CLI asks for it at a hidden prompt
    expect(snippet("cli", ep, RAW, "q1")).not.toContain(RAW)
    // one MCP server per project: ontology-<slug>
    const scoped = endpoints("http://127.0.0.1:7800", TOOLS, "contracts")
    expect(scoped.mcp).toBe("http://127.0.0.1:7800/mcp")
    expect(snippet("claudeCode", scoped, RAW)).toContain("--transport http ontology-contracts http://127.0.0.1:7800/mcp")
    expect(Object.keys(JSON.parse(snippet("desktop", scoped, RAW)).mcpServers)).toEqual(["ontology-contracts"])
    expect(snippet("cli", scoped, RAW)).toContain("onto login --server http://127.0.0.1:7800 --project contracts")
  })
})

describe("Connect page", () => {
  it("shows the endpoints from the page's origin, tokens and usage", async () => {
    mockFetch(routes([record({ created_by: "kim@example.com" }), record({ id: "tok_bbbbbbbbbbbb", name: "old-script", status: "revoked",
                                          revision_pin: 2, expires_at: null, last_used_at: null })]))
    renderPage(<ConnectPage />)
    expect(await screen.findByText(`${origin}/mcp`)).toBeInTheDocument()
    expect(screen.getByText(`${origin}/agent/v1`)).toBeInTheDocument()
    expect(screen.getByText(`${origin}/agent/v1/openapi.json`)).toBeInTheDocument()
    expect(screen.getByText("Up to 120 requests a minute per token.")).toBeInTheDocument()

    const active = await screen.findByText("claude-code", { selector: "[data-token-name]" })
    const row = active.closest("tr")!
    expect(within(row).getByText("Follows the latest")).toBeInTheDocument()
    expect(within(row).getByText("12", { selector: "[data-calls]" })).toBeInTheDocument()
    const revoked = document.querySelector("[data-token=tok_bbbbbbbbbbbb]") as HTMLElement
    expect(within(revoked).getByText("Pinned to revision 2")).toBeInTheDocument()
    expect(within(revoked).getAllByText("Revoked").length).toBeGreaterThan(0)
    expect(within(revoked).queryByRole("button", { name: /Rotate/ })).toBeNull()

    // the how-to tabs carry the placeholder, never a real token
    expect(document.querySelector("#howto-claudeCode")?.textContent).toContain("Bearer <TOKEN>")

    // an older service lists no tools: no catalogue; the skill export is gone from the page
    expect(document.querySelector("[data-tool]")).toBeNull()
    // every token is a row of one table: its id links to its audit trail, with who created it
    expect(screen.getByRole("table", { name: "Tokens" })).toContainElement(row)
    const id = within(row).getByRole("link", { name: "tok_aaaaaaaaaaaa" })
    expect(id.getAttribute("href")).toBe("/governance?tab=audit&user=agent%3Atok_aaaaaaaaaaaa")
    expect(row.querySelector("[data-created-by]")?.textContent).toBe("kim@example.com")
    expect(revoked.querySelector("[data-created-by]")?.textContent).toBe("–")
    // usage by surface (MCP vs REST) and the calls that failed
    expect(row.querySelector("[data-surface]")?.textContent).toBe("MCP 10 · REST 2")
    expect(document.querySelector("#usage-surface")?.textContent).toBe("10 / 2")
    expect(document.querySelector("#usage-errors")?.textContent).toBe("1")
    expect(document.querySelector("#connect-skill")).toBeNull()
    expect(document.querySelector("#usage-total")?.textContent).toBe("12")
    expect(document.querySelector("#usage-ok")?.textContent).toBe("11")
    expect(document.querySelector("[data-usage-tool=get_concept]")).not.toBeNull()
  })

  it("downloads the latest revision's export as one zip", async () => {
    mockFetch(routes([], {
      "GET /ontology": { revision: 3, created_at: "2026-11-20T00:00:00+00:00", counts: {} },
      "GET /exports": { exports: [{ revision: 3, dir: "r0003", created_at: "2026-11-20T00:00:00+00:00", files: [], dirs: [] }] },
    }))
    renderPage(<ConnectPage />)
    const link = await screen.findByRole("link", { name: "Download latest revision" })
    expect(link.getAttribute("href")).toBe("/api/exports/r0003.zip")
    expect(link.hasAttribute("download")).toBe(true)
  })

  it("starts an export first when the latest revision has none", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes([], {
      "GET /ontology": { revision: 3, created_at: "2026-11-20T00:00:00+00:00", counts: {} },
      "GET /exports": { exports: [{ revision: 2, dir: "r0002", created_at: "2026-11-10T00:00:00+00:00", files: [], dirs: [] }] },
      "POST /runs": { run_id: "run-1" },
      "GET /runs": { runs: [] },
    }))
    renderPage(<ConnectPage />)
    const button = await screen.findByRole("button", { name: "Download latest revision" })
    await waitFor(() => expect(button).toBeEnabled())
    await user.click(button)
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/runs")).toBe(true))
    expect(bodyOf(calls.find((c) => c.method === "POST" && c.path === "/runs")!.init)).toEqual({ kind: "export" })
    expect(await screen.findByRole("button", { name: "Preparing…" })).toBeDisabled()
  })

  it("stops waiting when the export fails, and the button starts another one", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes([], {
      "GET /ontology": { revision: 3, created_at: "2026-11-20T00:00:00+00:00", counts: {} },
      "GET /exports": { exports: [] },
      "POST /runs": { run_id: "run-1" },
      "GET /runs": { runs: [{ id: "run-1", kind: "export", status: "failed", error: "disk full" }] },
    }))
    renderPage(<ConnectPage />)
    const button = await screen.findByRole("button", { name: "Download latest revision" })
    await waitFor(() => expect(button).toBeEnabled())
    await user.click(button)
    // the failure is said once, and the card is a plain button again (no spinner, no polling)
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/runs")).toBe(true))
    await waitFor(() => expect(calls.some((c) => c.method === "GET" && c.path === "/runs")).toBe(true))
    await waitFor(() => expect(screen.getByRole("button", { name: "Download latest revision" })).toBeEnabled())
    const polled = calls.filter((c) => c.path === "/runs" && c.method === "GET").length
    await new Promise((r) => setTimeout(r, 2300))
    expect(calls.filter((c) => c.path === "/runs" && c.method === "GET").length).toBe(polled)
    expect(screen.queryByRole("button", { name: "Preparing…" })).toBeNull()
  })

  it("keeps the create dialog open while the token is being created", async () => {
    const user = userEvent.setup()
    let release!: () => void
    const gate = new Promise<void>((r) => { release = r })
    const { fn } = mockFetch(routes([]))
    const plain = fn.getMockImplementation()!
    fn.mockImplementation(async (url: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method !== "POST" || !String(url).endsWith("/agent/tokens")) return plain(url, init)
      await gate
      return new Response(JSON.stringify({ token: RAW, record: record({ name: "slow" }), note: "" }),
                          { headers: { "content-type": "application/json" } })
    })
    renderPage(<ConnectPage />)
    await user.click(await screen.findByRole("button", { name: "Create token" }))
    const dialog = await screen.findByRole("dialog", { name: "Create a token" })
    await user.type(within(dialog).getByLabelText("Name"), "slow")
    await user.click(within(dialog).getByRole("button", { name: "Create token" }))
    // Cancel, Escape and the close button cannot drop a request whose answer is the only showing
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled())
    await user.keyboard("{Escape}")
    const close = within(dialog).queryByRole("button", { name: "Close" })
    if (close) await user.click(close)
    expect(screen.getByRole("dialog", { name: "Create a token" })).toBeInTheDocument()
    release()
    const once = await screen.findByRole("dialog", { name: "Token for “slow”" })
    expect(within(once).getByText(RAW)).toBeInTheDocument()
  })

  it("offers to create the first token when there is none", async () => {
    mockFetch(routes([]))
    renderPage(<ConnectPage />)
    expect(await screen.findByText("No tokens yet")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Create token" })).toBeInTheDocument()
  })

  it("creates a token, shows it once with filled-in snippets, and forgets it after closing", async () => {
    const user = userEvent.setup()
    const tokens: AgentToken[] = []
    const { calls } = mockFetch(routes(tokens, {
      "POST /agent/tokens": (_u: string, init?: RequestInit) => {
        const body = bodyOf(init)
        const rec = record({ name: body.name, revision_pin: body.revision_pin, last_used_at: null })
        tokens.push(rec)
        return { token: RAW, record: rec, note: "This token is shown only once: copy it now." }
      },
    }))
    renderPage(<ConnectPage />)
    await user.click(await screen.findByRole("button", { name: "Create token" }))
    const dialog = await screen.findByRole("dialog", { name: "Create a token" })
    await user.type(within(dialog).getByLabelText("Name"), "cursor")
    await user.click(within(dialog).getByRole("combobox", { name: "Revision" }))
    await user.click(await screen.findByRole("option", { name: /Revision 3/ }))
    await user.click(within(dialog).getByRole("combobox", { name: "Expires" }))
    await user.click(await screen.findByRole("option", { name: "Never" }))
    await user.click(within(dialog).getByRole("button", { name: "Create token" }))

    const once = await screen.findByRole("dialog", { name: "Token for “cursor”" })
    const post = calls.find((c) => c.method === "POST" && c.path === "/agent/tokens")!
    expect(bodyOf(post.init)).toEqual({ name: "cursor", revision_pin: 3, expires_days: null, scopes: ["read"] })
    expect(within(once).getByText(RAW)).toBeInTheDocument()
    expect(within(once).getByText(/will not be shown again/)).toBeInTheDocument()
    expect(once.querySelector("#once-claudeCode")?.textContent).toBe(
      `claude mcp add --transport http ontology ${origin}/mcp --header "Authorization: Bearer ${RAW}"`)
    await user.click(within(once).getByRole("tab", { name: "Claude Desktop / Cursor" }))
    expect(once.querySelector("#once-desktop")?.textContent).toContain(`"Authorization": "Bearer ${RAW}"`)
    await user.click(within(once).getByRole("tab", { name: "REST (curl)" }))
    expect(once.querySelector("#once-curl")?.textContent).toContain(`Bearer ${RAW}`)

    await user.click(within(once).getByRole("button", { name: "Copy Token" }))
    expect(await navigator.clipboard.readText()).toBe(RAW)

    await user.click(within(once).getByRole("button", { name: "Done" }))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    expect(await screen.findByText("cursor", { selector: "[data-token] span" })).toBeInTheDocument()
    expect(document.body.textContent).not.toContain(RAW)
  })

  it("rotates after a confirmation and shows the new token once", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes([record()], {
      "POST /agent/tokens/tok_aaaaaaaaaaaa/rotate": { token: ROTATED, record: record(), note: "once" },
    }))
    renderPage(<ConnectPage />)
    await user.click(await screen.findByRole("button", { name: "Rotate token claude-code" }))
    const confirm = await screen.findByRole("alertdialog", { name: "Rotate “claude-code”?" })
    expect(within(confirm).getByText(/old one stops working immediately/)).toBeInTheDocument()
    expect(calls.some((c) => c.path.endsWith("/rotate"))).toBe(false)
    await user.click(within(confirm).getByRole("button", { name: "Rotate token" }))
    const once = await screen.findByRole("dialog", { name: "New token for “claude-code”" })
    expect(within(once).getByText(ROTATED)).toBeInTheDocument()
    expect(once.querySelector("#once-claudeCode")?.textContent).toContain(`Bearer ${ROTATED}`)
    expect(calls.filter((c) => c.method === "POST" && c.path === "/agent/tokens/tok_aaaaaaaaaaaa/rotate")).toHaveLength(1)
  })

  it("revokes after a confirmation", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes([record()], {
      "DELETE /agent/tokens/tok_aaaaaaaaaaaa": record({ status: "revoked", revoked_at: "2026-11-24T04:00:00+00:00" }),
    }))
    renderPage(<><ConnectPage /><Toaster /></>)
    await user.click(await screen.findByRole("button", { name: "Revoke token claude-code" }))
    const confirm = await screen.findByRole("alertdialog", { name: "Revoke “claude-code”?" })
    await user.click(within(confirm).getByRole("button", { name: "Revoke token" }))
    expect(await screen.findByText("Token “claude-code” revoked")).toBeInTheDocument()
    expect(calls.filter((c) => c.method === "DELETE" && c.path === "/agent/tokens/tok_aaaaaaaaaaaa")).toHaveLength(1)
  })

  it("reads in Korean", async () => {
    const user = userEvent.setup()
    setLang("ko", false)
    mockFetch(routes([record({ revision_pin: 3 })]))
    renderPage(<ConnectPage />)
    // the page is titled like its menu entry
    expect(await screen.findByRole("heading", { name: t("nav.connect") })).toBeInTheDocument()
    expect(t("connect.title")).toBe(t("nav.connect"))
    expect(await screen.findByText("리비전 3 고정")).toBeInTheDocument()
    await user.click(screen.getByRole("tab", { name: "REST (curl)" }))
    expect(document.querySelector("#howto-curl")?.textContent).toContain("/agent/v1/concepts?q=계약&limit=5")
  })
})

describe("Connect in the navigation", () => {
  it("is the Agents tab, before Governance, in both languages", () => {
    const ids = NAV.map((n) => n.id)
    expect(ids[ids.indexOf("connect") + 1]).toBe("governance")
    expect(NAV.find((n) => n.id === "connect")?.path).toBe("/connect")
    expect(NAV.find((n) => n.id === "connect")?.label).toBe("Agents")
    setLang("ko", false)
    expect(NAV.find((n) => n.id === "connect")?.label).toBe("에이전트")
    expect(NAV.find((n) => n.id === "connect")?.hint).toBe("외부 에이전트가 MCP·REST로 온톨로지를 조회")
  })

  const CATALOG = {
    ...TOOLS, write_tools: ["propose_claim"], scopes: ["read", "propose"],
    tools: [
      { name: "search_concepts", description: "Search the concepts.", scope: "read", rate_weight: 1,
        annotations: { readOnlyHint: true }, inputSchema: { type: "object", properties: {} } },
      { name: "verify_claim", description: "Check a claim.", scope: "read", rate_weight: 5,
        annotations: { readOnlyHint: true }, inputSchema: { type: "object", properties: {} } },
      { name: "sparql_query", description: "Run SPARQL.", scope: "read", rate_weight: 1,
        annotations: { readOnlyHint: true }, inputSchema: { type: "object", properties: {} } },
      { name: "propose_claim", description: "Propose a synonym.", scope: "propose", rate_weight: 1,
        annotations: { readOnlyHint: false }, inputSchema: { type: "object", properties: {} } },
      { name: "future_tool", description: "A tool this UI does not know yet.", scope: "read", rate_weight: 1,
        annotations: { readOnlyHint: true }, inputSchema: { type: "object", properties: {} } },
    ],
  }

  it("lists the MCP tool catalogue with scope, read-only hint and rate cost", async () => {
    mockFetch(routes([], { "GET /agent/tools": CATALOG }))
    renderPage(<ConnectPage />)
    const verify = await waitFor(() => {
      const el = document.querySelector("[data-tool=verify_claim]")
      expect(el).not.toBeNull()
      return el as HTMLElement
    })
    // known tools read in the UI language, an unknown one keeps the server's own text
    expect(verify.querySelector("[data-tool-description]")?.textContent).toMatch(/^Check one statement \(at most 500 characters\)/)
    expect(document.querySelector("[data-tool=future_tool] [data-tool-description]")?.textContent).toBe("A tool this UI does not know yet.")
    expect(verify.querySelector("[data-tool-scope]")?.textContent).toBe("Read")
    expect(verify.querySelector("[data-read-only]")?.textContent).toBe("Read-only")
    expect(verify.querySelector("[data-tool-weight]")?.textContent).toBe("×5")
    const propose = document.querySelector("[data-tool=propose_claim]") as HTMLElement
    expect(propose.dataset.scope).toBe("propose")
    expect(propose.querySelector("[data-read-only]")?.textContent).toBe("Sends a proposal")
    expect(document.querySelectorAll("[data-tool]")).toHaveLength(5)
  })

  it("describes the known tools in Korean and keeps the server's text for an unknown one", async () => {
    setLang("ko", false)
    mockFetch(routes([], { "GET /agent/tools": CATALOG }))
    renderPage(<ConnectPage />)
    const search = await waitFor(() => {
      const el = document.querySelector("[data-tool=search_concepts] [data-tool-description]")
      expect(el).not.toBeNull()
      return el as HTMLElement
    })
    expect(search.textContent).not.toBe("Search the concepts.")
    expect(search.textContent).toBe(t("connect.tool.search_concepts"))
    expect(document.querySelector("[data-tool=future_tool] [data-tool-description]")?.textContent).toBe("A tool this UI does not know yet.")
  })

  it("shows the remote CLI tab with onto login and onto verify", async () => {
    const user = userEvent.setup()
    mockFetch(routes([]))
    renderPage(<ConnectPage />)
    await user.click(await screen.findByRole("tab", { name: "Remote CLI (onto)" }))
    const text = document.querySelector("#howto-cli")?.textContent ?? ""
    expect(text).toContain(`onto login --server ${origin}`)
    expect(text).toContain("--token-stdin")
    expect(text).toContain('onto verify "contract" --json')
  })

  it("runs a tool in the sandbox: a preview through the session, or MCP with a pasted token", async () => {
    const user = userEvent.setup()
    const { calls, fn } = mockFetch(routes([], {
      "GET /agent/tools": CATALOG,
      "GET /ontology/concepts": { items: [{ id: "c1", name: "Contract" }], total: 1, page: 1, size: 5 },
    }))
    renderPage(<ConnectPage />)
    const input = await screen.findByLabelText("Query")
    await user.type(input, "contract")
    await user.click(screen.getByRole("button", { name: "Run" }))
    await waitFor(() => expect(document.querySelector("#sandbox-result")?.getAttribute("data-via")).toBe("console"))
    expect(calls.find((c) => c.path === "/ontology/concepts")?.url).toContain("q=contract")
    expect(document.querySelector("#sandbox-json")?.textContent).toContain('"name": "Contract"')

    // with a token: the JSON-RPC tools/call an agent sends, on the MCP endpoint
    fn.mockImplementationOnce(async (url: RequestInfo | URL, init?: RequestInit) => {
      expect(String(url)).toBe(`${origin}/mcp`)
      expect(new Headers(init?.headers).get("authorization")).toBe(`Bearer ${RAW}`)
      expect(bodyOf(init)).toEqual({ jsonrpc: "2.0", id: 1, method: "tools/call",
                                     params: { name: "search_concepts", arguments: { query: "contract", limit: 5 } } })
      return new Response(JSON.stringify({ jsonrpc: "2.0", id: 1, result: { isError: false, structuredContent: { total: 7 } } }),
                          { headers: { "content-type": "application/json" } })
    })
    await user.type(screen.getByLabelText("Token (optional)"), RAW)
    await user.click(screen.getByRole("button", { name: "Run" }))
    await waitFor(() => expect(document.querySelector("#sandbox-result")?.getAttribute("data-via")).toBe("mcp"))
    expect(document.querySelector("#sandbox-json")?.textContent).toContain('"total": 7')
  })
  it("says so when the MCP endpoint refuses the pasted token", async () => {
    const user = userEvent.setup()
    const { fn } = mockFetch(routes([], { "GET /agent/tools": CATALOG }))
    renderPage(<ConnectPage />)
    await user.type(await screen.findByLabelText("Query"), "contract")
    await user.type(screen.getByLabelText("Token (optional)"), RAW)
    const refuse = (status: number) => fn.mockImplementationOnce(async () =>
      new Response(JSON.stringify({ error: "refused" }), { status, headers: { "content-type": "application/json" } }))
    refuse(401)
    await user.click(screen.getByRole("button", { name: "Run" }))
    await waitFor(() => expect(document.querySelector("#sandbox-error")?.textContent).toContain("401"))
    expect(document.querySelector("#sandbox-result")).toBeNull()
    refuse(429)
    await user.click(screen.getByRole("button", { name: "Run" }))
    await waitFor(() => expect(document.querySelector("#sandbox-error")?.textContent).toContain("429"))
    refuse(503)
    await user.click(screen.getByRole("button", { name: "Run" }))
    await waitFor(() => expect(document.querySelector("#sandbox-error")?.textContent).toContain("503"))
  })
})
