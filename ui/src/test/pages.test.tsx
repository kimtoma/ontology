import { act, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { Toaster } from "sonner"

import OntologyPage from "@/pages/ontology"
import SourcesPage from "@/pages/sources"
import StatusPage from "@/pages/status"
import FORMATS from "@/test/fixtures/formats.json"
import { mockFetch, renderPage, renderRouted } from "@/test/utils"

const SOURCES = {
  sources: [
    { name: "hanbit", kind: "files", locator: "/data/structured", database: "ontology_src_hanbit",
      built: true, uploaded: false, created_at: "2026-10-27T20:29:21Z",
      last_run: { id: "r1", kind: "build", status: "succeeded", finished_at: "2026-10-27T20:30:00Z" },
      active_run: null },
    { name: "hanbit-docs", kind: "documents", locator: "/data/docs", database: null, built: false,
      uploaded: false, created_at: "2026-10-27T18:14:36Z", last_run: null, active_run: null,
      documents: 5, concepts: 85 },
  ],
}

const STATUS = {
  status: "ok", version: "0.1.0", kordoc_available: false, service_url: "http://127.0.0.1:7810",
  providers: { chat_provider: "ollama", chat_model: "openai/qwen3:8b", embed_provider: "ollama",
               embed_model: "bge-m3", openai_base_url: "" },
  checks: { backend: { status: "ok", detail: "http://127.0.0.1:3111" },
            postgres: { status: "error", detail: "OperationalError", remedy: "docker compose up -d" } },
  doctor: "uv run onto doctor", upload_max_mb: 1, formats: FORMATS, ocr_ready: false,
  vision_model: null,
}

const ONTOLOGY = {
  revision: 2, created_at: "2026-10-28T11:11:30+00:00", run_id: "b", workspace: "default",
  base_iri: "http://example.com/ontology#",
  sources: [{ name: "hanbit", kind: "structured" }, { name: "hanbit-docs", kind: "documents" }],
  counts: { classes_structured: 3, classes_document: 58, individuals: 24, object_properties: 69,
            merged_concepts: 3, evidence: 304 },
  alignment: { same: 3 },
}

const ITEM = (id: string, origin: string, extra: object = {}) => ({
  id, name: id === "term-c" ? "Contracts" : "계약상태", kind: id.startsWith("term") ? "term" : "entity",
  origin, source: id.startsWith("term") ? "hanbit" : "hanbit-docs", definition: "정의", synonyms: ["계약"],
  merged_concepts: [], folded_into: null, enriched_by: "", evidence_count: 2,
  alignment: { counts: {}, best: null }, ...extra,
})

const no_snapshot = () => new Response(JSON.stringify({ error: "no_snapshot", detail: "no ontology yet" }),
                                       { status: 404, headers: { "content-type": "application/json" } })

describe("Sources page: runs and changed sources", () => {
  const RUN = (id: string, over: object = {}) => ({
    id, kind: "build", source: null, status: "succeeded", started_at: "2026-10-27T20:29:00Z",
    finished_at: "2026-10-27T20:30:05Z", error: null, params: {}, managed: true, steps: [], progress: {}, ...over,
  })
  class FakeEventSource {
    static CLOSED = 2
    readyState = 0
    onopen = null
    onerror = null
    addEventListener() {}
    close() {}
  }
  beforeEach(() => vi.stubGlobal("EventSource", FakeEventSource))

  it("has Sources and Runs sub-tabs; a run row opens its run sheet", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "GET /sources": SOURCES, "GET /runs": { runs: [RUN("r1"), RUN("x9", { kind: "export", status: "failed" })] },
      "GET /runs/x9": RUN("x9", { kind: "export", status: "failed" }),
    })
    renderPage(<SourcesPage />, "/sources")
    const tabs = await screen.findAllByRole("tab")
    expect(tabs.map((el) => el.textContent)).toEqual(["Sources", "Runs"])
    expect(tabs[0]).toHaveAttribute("aria-selected", "true")
    await user.click(tabs[1])
    const table = await waitFor(() => {
      const el = document.getElementById("runs-table")
      expect(el).not.toBeNull()
      return el!
    })
    expect(document.getElementById("sources-table")).toBeNull()
    expect(calls.some((c) => c.url.includes("/runs?limit=30"))).toBe(true)
    expect([...table.querySelectorAll("tr[data-run]")].map((r) => r.getAttribute("data-run"))).toEqual(["r1", "x9"])
    expect(within(table.querySelector("[data-run=r1]") as HTMLElement).getByText("1m 05s")).toBeInTheDocument()
    await user.click(within(table).getByRole("button", { name: "Open run x9" }))
    await waitFor(() => expect(calls.some((c) => c.path === "/runs/x9")).toBe(true))
    expect(await screen.findByRole("dialog")).toBeInTheDocument()
  })

  it("opens the Runs tab from ?tab=runs and says when there are none", async () => {
    mockFetch({ "GET /sources": SOURCES, "GET /runs": { runs: [] } })
    renderPage(<SourcesPage />, "/sources?tab=runs")
    expect(await screen.findByText("No runs yet")).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "Runs" })).toHaveAttribute("aria-selected", "true")
  })

  it("opens the run sheet from a source's last run", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({ "GET /sources": SOURCES, "GET /runs/r1": RUN("r1") })
    renderPage(<SourcesPage />, "/sources")
    await user.click(await screen.findByRole("button", { name: "Inspect run r1" }))
    await waitFor(() => expect(calls.some((c) => c.path === "/runs/r1")).toBe(true))
    // the click was the run's, not the row's: the run sheet, not the source panel
    expect(await screen.findByRole("dialog")).toBeInTheDocument()
    expect(document.getElementById("source-details")).toBeNull()
  })

  it("offers Build changed (resume) when only some sources changed", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "GET /sources": SOURCES, "POST /runs": { run_id: "r9" }, "GET /runs/r9": RUN("r9", { status: "running", finished_at: null }),
      "GET /sources/freshness": { stale: 1, age_s: 0, cache_s: 60, sources: [
        { name: "hanbit", kind: "files", state: "fresh", stale: false, reasons: [] },
        { name: "hanbit-docs", kind: "documents", state: "stale", stale: true, reasons: [] }] },
    })
    renderPage(<SourcesPage />, "/sources")
    await user.click(await screen.findByRole("button", { name: "Build changed" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body)))
      .toEqual({ kind: "build", resume: true, sources: ["hanbit-docs"] })
  })
})

describe("Sources page", () => {
  it("lists both kinds with a kind badge and state", async () => {
    mockFetch({ "GET /sources": SOURCES })
    renderPage(<SourcesPage />)
    const table = await screen.findByRole("table")
    expect(within(table).getByText("hanbit")).toBeInTheDocument()
    expect(within(table).getByText("ontology_src_hanbit")).toBeInTheDocument()
    expect(table.querySelector("[data-source=hanbit] [data-kind=structured]")).not.toBeNull()
    expect(table.querySelector("[data-source=hanbit-docs] [data-kind=documents]")).not.toBeNull()
    expect(within(table).getAllByText("5 documents · 85 concepts").length).toBeGreaterThan(0)
  })

  it("shows when each source's data was last read, the time the Overview shows too", async () => {
    const read = new Date(Date.now() - 9 * 86_400_000).toISOString()
    mockFetch({ "GET /sources": SOURCES, "GET /sources/freshness": { stale: 0, age_s: 0, cache_s: 60, sources: [
      { name: "hanbit", kind: "files", state: "fresh", stale: false, reasons: [], last_built_at: read }] } })
    renderPage(<SourcesPage />)
    const table = await screen.findByRole("table")
    await waitFor(() => expect(table.querySelector("[data-source=hanbit] [data-read]")).toHaveTextContent("last read 9 days ago"))
    expect(table.querySelector("[data-source=hanbit-docs] [data-read]")).toBeNull()
  })

  it("shows the empty state with the next action", async () => {
    mockFetch({ "GET /sources": { sources: [] } })
    renderPage(<SourcesPage />)
    expect(await screen.findByText("No sources yet")).toBeInTheDocument()
  })

  it("deletes with drop_db only when the switch is on", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "GET /sources": SOURCES,
      "DELETE /sources/hanbit": { removed: "hanbit", messages: [] },
    })
    renderPage(<><SourcesPage /><Toaster /></>)
    await user.click(await screen.findByRole("button", { name: "Delete hanbit" }))
    await user.click(await screen.findByRole("switch"))
    await user.click(screen.getByRole("button", { name: "Delete" }))
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true))
    const del = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === "DELETE")
    expect(String(del?.[0])).toBe("/api/sources/hanbit?drop_db=true")
  })

  it("picks the kind in the add dialog, with the kordoc hint for documents", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "GET /sources": SOURCES,
      "GET /status": STATUS,
      "POST /sources": (_u: string, init?: RequestInit) => ({ ...SOURCES.sources[1], ...JSON.parse(String(init?.body)) }),
    })
    renderPage(<><SourcesPage /><Toaster /></>)
    await user.click(await screen.findByRole("button", { name: "Add source" }))
    await screen.findByText(/up to 1 MB per upload/)
    expect(screen.getByRole("tab", { name: /DB URL/ })).toBeInTheDocument()
    await user.click(screen.getByRole("tab", { name: /Documents/ }))
    expect(screen.queryByRole("tab", { name: /DB URL/ })).toBeNull()
    expect(screen.getByText(/These need kordoc/)).toBeInTheDocument()
    expect(screen.getByText(/Images need kordoc and its OCR models/)).toBeInTheDocument()
    await user.click(screen.getByRole("tab", { name: "Folder" }))
    await user.type(screen.getByLabelText("Name"), "docs-2")
    await user.type(screen.getByLabelText("Folder on the server"), "/data/docs")
    await user.click(screen.getByRole("button", { name: "Add" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true))
    const post = calls.find((c) => c.method === "POST")!
    expect(JSON.parse(String(post.init?.body))).toEqual(
      { name: "docs-2", kind: "documents", locator: "/data/docs", recursive: false })
  })

  it("refuses a structured source name the server would refuse, before sending it", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({ "GET /sources": SOURCES, "GET /status": STATUS })
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("button", { name: "Add source" }))
    await user.click(await screen.findByRole("tab", { name: "Folder" }))
    await user.type(screen.getByLabelText("Folder on the server"), "/data/structured")
    for (const bad of ["a__b", "_ab", "ab_"]) {
      await user.clear(screen.getByLabelText("Name"))
      await user.type(screen.getByLabelText("Name"), bad)
      expect(screen.getByLabelText("Name")).toHaveAttribute("aria-invalid", "true")
      expect(screen.getByText(/no "__", and no "_" at the start or end/)).toBeInTheDocument()
      await user.click(screen.getByRole("button", { name: "Add" }))
    }
    expect(calls.some((c) => c.method === "POST")).toBe(false)
    await user.clear(screen.getByLabelText("Name"))
    await user.type(screen.getByLabelText("Name"), "a_b")
    expect(screen.getByLabelText("Name")).not.toHaveAttribute("aria-invalid", "true")
  })

  it("clears the add form on Cancel", async () => {
    const user = userEvent.setup()
    mockFetch({ "GET /sources": SOURCES, "GET /status": STATUS })
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("button", { name: "Add source" }))
    await user.click(await screen.findByRole("tab", { name: /Documents/ }))
    await user.type(screen.getByLabelText("Name"), "draft")
    await user.click(screen.getByRole("button", { name: "Cancel" }))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    await user.click(screen.getByRole("button", { name: "Add source" }))
    expect(await screen.findByLabelText("Name")).toHaveValue("")
    expect(screen.getByRole("tab", { name: /Structured/ })).toHaveAttribute("aria-selected", "true")
  })

  it("refuses an upload over the limit before sending it", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({ "GET /sources": SOURCES, "GET /status": STATUS })
    renderPage(<SourcesPage />)
    await user.click(await screen.findByRole("button", { name: "Add source" }))
    expect(await screen.findByText(/up to 1 MB per upload/)).toBeInTheDocument()
    await user.type(screen.getByLabelText("Name"), "big")
    const big = new File([new Uint8Array(2 * 1024 * 1024)], "big.csv", { type: "text/csv" })
    await user.upload(screen.getByLabelText("Files"), big)
    expect(screen.getByText(/2.0 MB total/)).toHaveClass("text-destructive")
    expect(screen.getByRole("button", { name: "Add" })).toBeDisabled()
    expect(calls.some((c) => c.method === "POST")).toBe(false)
  })
})

describe("Build from the Sources page", () => {
  class FakeEventSource {
    static CLOSED = 2
    readyState = 0
    onopen = null
    onerror = null
    addEventListener() {}
    close() {}
  }

  it("starts a build with the unified body and opens the run sheet", async () => {
    vi.stubGlobal("EventSource", FakeEventSource)
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "GET /sources": SOURCES,
      "POST /runs": { run_id: "20261028T000000Z-abcdef" },
      "GET /runs/20261028T000000Z-abcdef": {
        id: "20261028T000000Z-abcdef", kind: "build", source: null, status: "running", started_at: null,
        finished_at: null, error: null, params: { sources: null }, managed: true, progress: {},
        steps: [{ name: "structured:hanbit:load", status: "succeeded", started_at: null, finished_at: null, detail: {} },
                { name: "align:hanbit-docs", status: "pending", started_at: null, finished_at: null, detail: {} },
                { name: "merge", status: "pending", started_at: null, finished_at: null, detail: {} }],
      },
    })
    renderPage(<SourcesPage />, "/sources")
    // the build sits in the header next to "Add source", not in a sentence under the table
    expect(screen.queryByText(/Next:/)).toBeNull()
    await user.click(await screen.findByRole("button", { name: "Build ontology" }))
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1))
    // the run sheet opens with the steps grouped
    const steps = await screen.findByRole("list", { name: "Steps" })
    expect(steps.querySelector("[data-group='structured:hanbit']")).not.toBeNull()
    expect(within(steps).getByText("Structured · hanbit")).toBeInTheDocument()
    expect(steps.querySelector("[data-group=align]")).not.toBeNull()
    expect(steps.querySelector("[data-group=merge]")).not.toBeNull()
    expect(calls.filter((c) => c.method === "POST").map((c) => JSON.parse(String(c.init?.body))))
      .toEqual([{ kind: "build" }])
  })
})

describe("Ontology page", () => {
  it("shows the snapshot header and the unified list with origin badges", async () => {
    mockFetch({
      "GET /ontology": ONTOLOGY,
      "GET /ontology/concepts": { revision: 2, total: 2, page: 1, size: 30, pages: 1,
        items: [ITEM("term-c", "aligned", { merged_concepts: ["계약"] }), ITEM("concept-x", "document")] },
    })
    renderPage(<OntologyPage />, "/ontology")
    expect(await screen.findByText("Revision 2")).toBeInTheDocument()
    expect(screen.getByText("Workspace default")).toBeInTheDocument()
    // one catalog total with what it is made of: 3 + 58 + 24 + 3
    const total = document.getElementById("ontology-concept-total")!
    expect(total).toHaveAttribute("data-total", "88")
    expect(total).toHaveTextContent(
      "88 concepts in the catalog = 3 Terms + 58 document classes + 24 individuals + 3 document concepts merged into Terms")
    const list = await screen.findByRole("list")
    expect(list.querySelector("[data-concept=term-c][data-origin=aligned]")).not.toBeNull()
    expect(within(list).getByText("Aligned")).toBeInTheDocument()
    expect(within(list).getByText("계약상태")).toBeInTheDocument()
    expect(within(list).getByText("Merged: 계약")).toBeInTheDocument()
  })

  it("says how the revision came to be, not just 'built'", async () => {
    const concepts = { revision: 2, total: 0, page: 1, size: 30, pages: 1, items: [] }
    const header = () => document.getElementById("ontology-created")
    mockFetch({ "GET /ontology": { ...ONTOLOGY, run_kind: "apply" }, "GET /ontology/concepts": concepts })
    const first = renderPage(<OntologyPage />, "/ontology")
    await waitFor(() => expect(header()).toHaveTextContent(/^Created .+ by applying review decisions$/))
    expect(header()).toHaveAttribute("data-run-kind", "apply")
    first.unmount()
    mockFetch({ "GET /ontology": { ...ONTOLOGY, run_kind: "build" }, "GET /ontology/concepts": concepts })
    const second = renderPage(<OntologyPage />, "/ontology")
    await waitFor(() => expect(header()).toHaveTextContent(/^Created .+ by a build$/))
    second.unmount()
    // an older server (no run_kind) or a run that is gone: the date alone
    mockFetch({ "GET /ontology": ONTOLOGY, "GET /ontology/concepts": concepts })
    renderPage(<OntologyPage />, "/ontology")
    await waitFor(() => expect(header()).toHaveTextContent(/^Created /))
    expect(header()).not.toHaveTextContent(" by ")
  })

  it("filters by origin through the URL and follows a ⌘K search", async () => {
    mockFetch({
      "GET /ontology": ONTOLOGY,
      "GET /ontology/concepts": { revision: 2, total: 0, page: 1, size: 30, pages: 1, items: [] },
    })
    const { router } = renderRouted(<OntologyPage />, "/ontology?origin=structured&q=계약")
    const input = await screen.findByRole("searchbox", { name: "Search concepts" })
    expect(input).toHaveValue("계약")
    await screen.findByText("No matching concepts")
    const url = vi.mocked(fetch).mock.calls.map(([u]) => String(u)).find((u) => u.includes("/concepts?"))!
    expect(new URL(url, "http://x").searchParams.get("origin")).toBe("structured")
    await act(() => router.navigate("/ontology?q=고객"))
    await waitFor(() => expect(input).toHaveValue("고객"))
  })

  it("keeps the previous results in place (dimmed, busy, inert) while a new search answers", async () => {
    const page = (items: unknown[]) => ({ revision: 2, total: items.length, page: 1, size: 30, pages: 1, items })
    const { fn } = mockFetch({
      "GET /ontology": ONTOLOGY,
      "GET /ontology/concepts": page([ITEM("old-a", "document"), ITEM("old-b", "document")]),
    })
    const answer: { resolve?: (r: Response) => void } = {}
    const base = fn.getMockImplementation()!
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes("q=") && String(input).includes("/concepts?")
        ? new Promise<Response>((resolve) => { answer.resolve = resolve })
        : base(input, init))
    const { router } = renderRouted(<OntologyPage />, "/ontology")
    await waitFor(() => expect(document.querySelector("[data-concept=old-a]")).not.toBeNull())
    const box = document.getElementById("concept-results")!
    expect(box).toHaveAttribute("aria-busy", "false")

    await act(() => router.navigate("/ontology?q=new"))
    await waitFor(() => expect(box).toHaveAttribute("aria-busy", "true"))
    // same box, previous items still rendered, no skeleton or empty state in between
    expect(document.getElementById("concept-results")).toBe(box)
    expect(box.querySelector("[data-concept=old-a]")).not.toBeNull()
    expect(box.querySelector("[data-concept=old-b]")).not.toBeNull()
    expect(box).toHaveAttribute("inert")
    expect(box.className).toContain("opacity-60")
    expect(document.querySelector("[data-slot=skeleton]")).toBeNull()
    const oldB = box.querySelector("[data-concept=old-b]")!.closest("li")

    await act(async () => {
      answer.resolve!(new Response(JSON.stringify(page([ITEM("new-a", "document"), ITEM("old-b", "document")])),
                                   { headers: { "content-type": "application/json" } }))
    })
    await waitFor(() => expect(box).toHaveAttribute("aria-busy", "false"))
    expect(box.querySelector("[data-concept=new-a]")).not.toBeNull()
    expect(box.querySelector("[data-concept=old-a]")).toBeNull()
    // a concept in both answers is a fresh node, not the old one moved to its new place
    expect(box.querySelector("[data-concept=old-b]")!.closest("li")).not.toBe(oldB)
    expect(box).not.toHaveAttribute("inert")
    expect(box.className).not.toContain("opacity-60")
  })

  it("moves a stale ?page past the end to the last page", async () => {
    mockFetch({
      "GET /ontology": ONTOLOGY,
      "GET /ontology/concepts": (url: string) => {
        const page = Number(new URL(url, "http://x").searchParams.get("page"))
        return { revision: 2, total: 31, page, size: 30, pages: 2,
                 items: page === 2 ? [ITEM("term-c", "aligned")] : [] }
      },
    })
    const { router } = renderRouted(<OntologyPage />, "/ontology?page=5")
    await waitFor(() => expect(router.state.location.search).toBe("?page=2"))
    expect(await screen.findByText("2 / 2")).toBeInTheDocument()
    await waitFor(() => expect(document.querySelector("[data-concept=term-c]")).not.toBeNull())
  })

  it("links to Sources when there is no snapshot yet", async () => {
    mockFetch({ "GET /ontology": no_snapshot, "GET /ontology/concepts": no_snapshot })
    renderPage(<OntologyPage />, "/ontology")
    expect(await screen.findByText("No ontology yet")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: /Go to Sources/ })).toHaveAttribute("href", "/sources")
  })

  it("opens the concept sheet with evidence and relations", async () => {
    mockFetch({
      "GET /ontology": ONTOLOGY,
      "GET /ontology/concepts": { revision: 2, total: 0, page: 1, size: 30, pages: 1, items: [] },
      "GET /ontology/concepts/term-c": {
        ...ITEM("term-c", "aligned", { merged_concepts: ["계약"] }), revision: 2, description: "",
        definitions: ["계약은 승인 후 체결한다."], tables: ["public.contracts"], individual_type: null,
        attributes: [{ id: "a", label: "계약금액", range: "xsd:decimal", source: "structured",
                       column: "계약금액", datatype: "numeric", description: "" }],
        relations: [{ id: "fk", direction: "out", predicate: "semantic_fk", label: "customers",
                      other: "term-d", other_label: "Customers", source: "semantic_fk" }],
        alignments: [{ relation: "same", with: "concept-a", label: "계약", confidence: 0.95, accepted: true }],
        evidence: [{ quote: "계약은 담당자가 작성한다", verified: true, page: 2, document: "계약관리규정", path: "x.md" }],
      },
    })
    renderPage(<OntologyPage />, "/ontology?concept=term-c")
    const sheet = await screen.findByRole("dialog")
    expect(await within(sheet).findByText("“계약은 담당자가 작성한다”")).toBeInTheDocument()
    expect(within(sheet).getByText("public.contracts")).toBeInTheDocument()
    expect(within(sheet).getByText("Same as")).toBeInTheDocument()
    expect(within(sheet).getByRole("link", { name: /Show in graph/ })).toHaveAttribute("href", "/graph?focus=term-c")
  })
})

describe("Status page", () => {
  it("is read-only: checks, providers and the kordoc hint", async () => {
    mockFetch({ "GET /status": STATUS })
    renderPage(<StatusPage />)
    const table = await screen.findByRole("table")
    expect(table.querySelector("[data-check=postgres][data-status=error]")).not.toBeNull()
    expect(within(table).getByText("docker compose up -d")).toBeInTheDocument()
    expect(table.querySelector("[data-check=kordoc][data-status=warn]")).not.toBeNull()
    expect(within(document.getElementById("status-meta")!).getByText("ollama · openai/qwen3:8b")).toBeInTheDocument()
    expect(table.querySelector("[data-check=ocr][data-status=warn]")).not.toBeNull()
    expect(screen.getByText("off (OCR text only)")).toBeInTheDocument()
    expect(document.getElementById("provider-card")).not.toBeNull()
    expect(screen.queryByRole("combobox")).toBeNull()
  })
})
