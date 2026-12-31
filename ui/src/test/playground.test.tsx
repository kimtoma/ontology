import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { ChipLink, CitedText } from "@/components/playground/shared"
import { api, parseSse, type SseEvent } from "@/lib/api"
import { turnsOf } from "@/lib/playground-turns"
import { Toaster } from "sonner"
import PlaygroundPage from "@/pages/playground"
import { AuthContext, type Me } from "@/lib/auth"
import { mockFetch, renderPage, renderRouted } from "@/test/utils"

const SOURCES = {
  sources: [
    { name: "hanbit", kind: "files", locator: "/s", database: "ontology_src_hanbit", built: true,
      uploaded: false, created_at: "", last_run: null, active_run: null },
    { name: "hanbit-docs", kind: "documents", locator: "/d", database: null, built: false,
      uploaded: false, created_at: "", last_run: null, active_run: null, documents: 5, concepts: 85 },
  ],
}
const STATUS = {
  status: "ok", version: "0.1.0", kordoc_available: true, service_url: "", checks: {}, doctor: "",
  providers: { chat_provider: "ollama", chat_model: "openai/qwen3:8b", embed_provider: "ollama",
               embed_model: "bge-m3", openai_base_url: "" },
}
const ONTOLOGY = { revision: 2, created_at: "", run_id: "b", workspace: "default", base_iri: "",
                   sources: [], counts: {}, alignment: {} }
const CHIP = { type: "term", id: "term-t-c", label: "Contracts", link: "/concepts?concept=abc",
               graph_link: "/graph?focus=term-t-c" }
const EVIDENCE_CHIP = { type: "evidence", id: "ev-1", label: "계약관리규정 p. 2", link: "/concepts?concept=abc",
                        graph_link: "/graph?focus=concept-abc" }

function sse(events: [string, unknown][]) {
  const text = events.map(([e, d]) => `event: ${e}\r\ndata: ${JSON.stringify(d)}\r\n\r\n`).join("")
  return new Response(text, { headers: { "content-type": "text/event-stream" } })
}

describe("playground helpers", () => {
  it("parses SSE across chunk boundaries", () => {
    const got: SseEvent[] = []
    let tail = parseSse('event: delta\ndata: {"text":"안', (e) => got.push(e))
    expect(got).toEqual([])
    tail = parseSse(tail + '녕"}\n\nevent: done\r\ndata: {}\r\n\r\n: ping\n\n', (e) => got.push(e))
    expect(got).toEqual([{ event: "delta", data: { text: "안녕" } }, { event: "done", data: {} }])
    expect(tail).toBe("")
  })

  it("renders citation tokens as chips, text escaped", () => {
    renderPage(<CitedText text={'계약은 <b>약정</b> [E1]. 모름 [E1, E9]'} citations={{ E1: CHIP }} />)
    // outside the playground (no concept opener) a chip links to the Ontology page; inline it
    // is only the citation number, named by what it cites
    const chips = screen.getAllByRole("link", { name: "Term: Contracts" })
    expect(chips[0]).toHaveAttribute("href", "/ontology?concept=term-t-c")
    expect(chips[0]).toHaveTextContent(/^1$/)
    expect(screen.getByText(/<b>약정<\/b>/)).toBeInTheDocument()
    expect(screen.getByText("[E9]")).toBeInTheDocument()
  })

  it("keeps markup in an answer as text", () => {
    const { container } = renderPage(
      <CitedText text={'<script>window.pwned = 1</script><img src=x onerror="window.pwned=1"> [E1]'}
                 citations={{ E1: CHIP }} />)
    expect(container.querySelector("script, img")).toBeNull()
    expect(screen.getByText(/<script>window.pwned = 1<\/script>/)).toBeInTheDocument()
  })

  it("lays an answer out by its content: paragraphs, a list and bold, never HTML", () => {
    const { container } = renderPage(
      <CitedText text={"**가격 평가 점수**의 정의입니다.\n\n- 10점 만점 [E1]\n- 하한율 아래는 `탈락`\n\n끝 <i>x</i>"}
                 citations={{ E1: CHIP }} />)
    expect(container.querySelector("strong")).toHaveTextContent("가격 평가 점수")
    const items = within(screen.getByRole("list")).getAllByRole("listitem")
    expect(items.map((li) => li.textContent)).toEqual([expect.stringContaining("10점 만점"), "하한율 아래는 탈락"])
    expect(within(items[0]).getAllByRole("link", { name: /Contracts/ }).length).toBeGreaterThan(0)
    expect(container.querySelector("code")).toHaveTextContent("탈락")
    expect(container).not.toHaveTextContent("**")
    expect(container.querySelector("i")).toBeNull()
    expect(screen.getByText(/끝 <i>x<\/i>/)).toBeInTheDocument()
  })

  it("a chip links to the concept page and offers no graph link", () => {
    renderPage(<ChipLink chip={CHIP} refName="E1" />)
    expect(screen.getAllByRole("link")).toHaveLength(1)
    expect(screen.getAllByRole("link")[0]).toHaveAttribute("href", "/ontology?concept=term-t-c")
    expect(screen.getAllByRole("link")[0]).toHaveTextContent("E1Contracts")
  })

  it("rebuilds the turns of a stored conversation, each question with its answer", () => {
    const message = (id: number, role: "user" | "assistant", content: string) =>
      ({ id, role, content, incomplete: false, created_at: "",
         citations: (role === "assistant" ? { E1: CHIP } : {}) as Record<string, typeof CHIP> })
    const turns = turnsOf([
      message(1, "user", "계약이란?"), message(2, "assistant", "약정입니다 [E1]."),
      message(3, "user", "또 다른 질문"),
    ])
    expect(turns.map((x) => [x.question, x.pending])).toEqual([["계약이란?", false], ["또 다른 질문", false]])
    expect(turns[0].chat).toMatchObject({ content: "약정입니다 [E1].", citations: { E1: CHIP } })
    expect(turns[0].answerId).toBe(2)
    expect(turns[1].chat).toBeUndefined()
  })

  it("streams a POST SSE endpoint and raises ApiError before the stream", async () => {
    let busy = false
    mockFetch({
      "POST /playground/chat": () => busy
        ? new Response(JSON.stringify({ error: "playground_busy", detail: "busy" }),
                       { status: 409, headers: { "content-type": "application/json" } })
        : sse([["delta", { text: "a" }], ["done", {}]]),
    })
    const got: string[] = []
    await api.playground.chat({ question: "q" }, (e) => got.push(e.event))
    expect(got).toEqual(["delta", "done"])
    busy = true
    const err = await api.playground.chat({ question: "q" }, () => {}).catch((e) => e)
    expect(err).toMatchObject({ status: 409, code: "playground_busy", message: "busy" })
  })

  it("treats a stream that ends without done/error as truncated, never as success", async () => {
    mockFetch({ "POST /playground/chat": () => sse([["delta", { text: "부분" }]]) })
    const got: string[] = []
    const err = await api.playground.chat({ question: "q" }, (e) => got.push(e.event))
      .catch((e) => e)
    expect(got).toEqual(["delta", "stream_truncated"])
    expect(err).toMatchObject({ status: 502, code: "stream_truncated" })
  })

  it("accepts an error event as a terminal event", async () => {
    mockFetch({ "POST /playground/chat": () => sse([["error", { error: "x", detail: "d" }]]) })
    const got: string[] = []
    await api.playground.chat({ question: "q" }, (e) => got.push(e.event))
    expect(got).toEqual(["error"])
  })
})

const TIPS = {
  revision: 2, lang: "en",
  chat: { examples: ["How is 낙찰 하한율 defined?", "What attributes does bid_project have?"],
          placeholder: "Ask about this ontology, e.g. How is 낙찰 하한율 defined?" },
}

describe("playground page", () => {
  const BASE = {
    "GET /sources": SOURCES,
    "GET /status": STATUS,
    "GET /ontology": ONTOLOGY,
    "GET /playground/suggestions": TIPS,
  }
  const box = () => screen.findByLabelText("Message")
  const send = () => userEvent.click(screen.getByRole("button", { name: "Send" }))
  it("asks in one conversation with one input box under the mode bar", async () => {
    mockFetch(BASE)
    renderPage(<PlaygroundPage />, "/playground")
    expect(await screen.findByText(/ollama · openai\/qwen3:8b/)).toBeInTheDocument()
    // the Workbench modes: Ask is the conversation, the other three are their own panes
    expect(screen.getAllByRole("tab").map((el) => el.textContent)).toEqual(["Ask", "SQL", "SPARQL", "Verify"])
    expect(screen.getByRole("tab", { name: "Ask" })).toHaveAttribute("aria-selected", "true")
    expect(screen.queryByRole("radiogroup")).toBeNull()
    expect(document.getElementById("playground-mode")).toBeNull()
    // the input box stays at the foot of the page: only the thread above it scrolls
    const composer = document.getElementById("playground-composer")!
    const scroll = document.getElementById("playground-scroll")!
    expect(scroll.className).toMatch(/\boverflow-y-auto\b/)
    expect(scroll).not.toContainElement(composer)
    expect(composer.className).toMatch(/\bshrink-0\b/)
    expect(composer).toContainElement(await box())
    // a console: the conversations on the left, the side panel on the right, one bar above
    expect(document.getElementById("history-pane")).toContainElement(screen.getByRole("navigation", { name: "Conversations" }))
    // (the side panel starts closed on a narrow window and opens from the bar)
    expect(document.getElementById("panel-pane")).toBeNull()
    await userEvent.click(screen.getByRole("button", { name: "Show the side panel" }))
    expect(document.getElementById("panel-pane")).toContainElement(document.getElementById("playground-inspector"))
    expect(document.getElementById("inspector-empty")).toHaveTextContent(/opens here beside the conversation/)
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("New conversation")
    expect(screen.queryByRole("tab", { name: "Graph" })).toBeNull()
  })

  it("shows examples and the input hint written from this project's ontology", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "POST /playground/chat": () => sse([["delta", { text: "하한입니다." }], ["done", {}]]),
    })
    renderPage(<PlaygroundPage />, "/playground")
    const example = await screen.findByRole("button", { name: "How is 낙찰 하한율 defined?" })
    expect(await box()).toHaveAttribute("placeholder", TIPS.chat.placeholder)
    // no SQL or SPARQL examples any more
    expect(screen.queryByRole("button", { name: "Properties of bid_project" })).toBeNull()
    expect(calls.find((c) => c.path === "/playground/suggestions")!.url).toMatch(/lang=en/)
    // an example is asked as it is listed
    await userEvent.click(example)
    expect(await screen.findByText("하한입니다.")).toBeInTheDocument()
    expect(document.getElementById("playground-start")).toBeNull()
  })

  it("asks the ontology, renders the cited answer, and a citation opens the concept sheet", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "POST /playground/chat": () => sse([
        ["status", { phase: "index", provider: "ollama", model: "qwen3", scope: [] }],
        ["retrieved", { elements: [{ ref: "E1", score: 0.81, via: "retrieval", ...CHIP }], index: {} }],
        ["delta", { text: "계약은 고객과의 " }], ["delta", { text: "약정입니다 [E1][E2]." }],
        ["citations", { citations: { E1: CHIP, E2: EVIDENCE_CHIP }, unknown: [] }],
        ["done", { conversation_id: "c".repeat(32), message_id: 2 }],
      ]),
      "GET /ontology/concepts/concept-abc": {
        id: "concept-abc", name: "계약", kind: "entity", origin: "document", source: "hanbit-docs",
        definition: "", synonyms: [], merged_concepts: [], folded_into: { id: "term-t-c", name: "Contracts" },
        enriched_by: "", evidence_count: 1, alignment: { counts: {}, best: null }, revision: 2,
        description: "", definitions: [], tables: [], individual_type: null, attributes: [], relations: [],
        alignments: [], evidence: [{ quote: "계약은 승인 후 체결", verified: true, page: 2, document: "규정", path: "" }],
      },
    })
    renderPage(<PlaygroundPage />, "/playground")
    await userEvent.type(await box(), "계약이란?")
    await send()
    const answer = await screen.findByText(/약정입니다/)
    const bubble = answer.closest("[data-role=assistant]") as HTMLElement
    await waitFor(() => expect(within(bubble).getAllByRole("button", { name: /계약관리규정/ }).length).toBeGreaterThan(0))
    // the answer comes first; its evidence follows in the open: nobody confirmed these, so
    // they are the model's, and the strip above the answer says so
    const sources = bubble.querySelector("[data-sources]") as HTMLElement
    expect(sources.querySelector("[data-evidence-group=model]")).toHaveAttribute("data-count", "2")
    expect(sources.querySelector("[data-evidence-group=confirmed]")).toBeNull()
    expect(bubble.querySelector("[data-evidence-basis]")).toHaveAttribute("data-evidence-basis", "model")
    expect(within(bubble).getByText(/model's synthesis/)).toBeInTheDocument()
    // what the search retrieved besides stays folded
    expect((sources.querySelector("[data-retrieved-fold]") as HTMLDetailsElement | null)?.open ?? false).toBe(false)
    const body = JSON.parse(String(calls.find((c) => c.path === "/playground/chat")!.init!.body))
    expect(body).toEqual({ question: "계약이란?", conversation_id: null })
    // a source opens beside the answer, in the side panel: nothing covers the conversation
    await userEvent.click(within(bubble).getAllByRole("button", { name: /계약관리규정/ })[0])
    const panel = document.getElementById("panel-pane")!
    expect(await within(panel).findByText("“계약은 승인 후 체결”")).toBeInTheDocument()
    expect(within(panel).getByText(/Folded into the Term/)).toBeInTheDocument()
    expect(screen.queryByRole("dialog")).toBeNull()
    expect(screen.getByText(/약정입니다/)).toBeVisible()
    expect(calls.some((c) => c.path.startsWith("/ontology/graph"))).toBe(false)
    // the conversation the chat turn started is the current one now
    expect(calls.some((c) => c.path === "/playground/conversations/turns")).toBe(false)
  })

  it("marks a truncated answer as incomplete and shows the error", async () => {
    mockFetch({ ...BASE, "POST /playground/chat": () => sse([["delta", { text: "계약은 고객과" }]]) })
    renderPage(<PlaygroundPage />, "/playground")
    await userEvent.type(await box(), "계약이란?")
    await send()
    expect(await screen.findByText("Incomplete answer")).toBeInTheDocument()
    expect(screen.getByRole("alert")).toHaveTextContent(/ended without a completion marker/)
  })

  const CONV = (over: Record<string, unknown>) => ({
    id: "a".repeat(32), title: "클래스 목록", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
    visibility: "private", owner: "kim@example.com", mine: true, can_write: true, messages: 2, ...over,
  })
  const STORED = [
    { id: 1, role: "user", content: "클래스란?", citations: {}, incomplete: false, created_at: "" },
    { id: 2, role: "assistant", content: "클래스는 개념입니다.", citations: {}, incomplete: false, created_at: "" },
  ]

  it("lists my conversations and the shared ones, and opens a stored one with its answers", async () => {
    const mine = CONV({})
    const theirs = CONV({ id: "b".repeat(32), title: "하한율 질문", owner: "lee@example.com", mine: false, can_write: false,
                          visibility: "project" })
    mockFetch({
      ...BASE,
      "GET /playground/conversations": { conversations: [mine, theirs] },
      [`GET /playground/conversations/${mine.id}`]: { ...mine, messages: STORED },
    })
    renderPage(<PlaygroundPage />, "/playground")
    const history = await screen.findByRole("navigation", { name: "Conversations" })
    expect(within(await within(history).findByRole("region", { name: "Mine" })).getByText("클래스 목록")).toBeInTheDocument()
    const shared = within(history).getByRole("region", { name: "Shared with the project" })
    expect(within(shared).getByText("하한율 질문")).toBeInTheDocument()
    expect(within(shared).getByText(/lee@example.com/)).toBeInTheDocument()
    // every conversation has an options menu; only my own can be renamed, shared or deleted
    await userEvent.click(within(history).getByRole("button", { name: "Options for 하한율 질문" }))
    expect((await screen.findAllByRole("menuitem")).map((m) => m.textContent?.trim())).toEqual(["Copy link"])
    await userEvent.keyboard("{Escape}")
    await userEvent.click(within(history).getByRole("button", { name: "Options for 클래스 목록" }))
    expect((await screen.findAllByRole("menuitem")).map((m) => m.textContent?.trim()))
      .toEqual(["Rename", "Copy link", "Delete"])  // sharing needs accounts
    await userEvent.keyboard("{Escape}")
    await userEvent.click(within(history).getByText("클래스 목록"))
    expect(await screen.findByText("클래스는 개념입니다.")).toBeInTheDocument()
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("클래스 목록")
    expect(document.getElementById("playground-start")).toBeNull()
    expect(await box()).toBeInTheDocument()  // mine: I can continue it
  })

  it("asks before deleting a conversation and shows the question as a block without role names", async () => {
    const mine = CONV({ visibility: "project" })
    const { calls } = mockFetch({
      ...BASE,
      "GET /playground/conversations": { conversations: [mine] },
      [`GET /playground/conversations/${mine.id}`]: { ...mine, messages: STORED },
      [`DELETE /playground/conversations/${mine.id}`]: { deleted: mine.id },
    })
    renderPage(<PlaygroundPage />, `/playground?c=${mine.id}`)
    const question = (await screen.findByText(STORED[0].content, { selector: "p" })).closest("[data-role=user]")!
    // the names are for screen readers only: the shapes tell question and answer apart
    expect(within(question as HTMLElement).getByText("You")).toHaveClass("sr-only")
    expect(question.querySelector("p")).toHaveClass("bg-muted")
    const deleted = () => calls.filter((c) => c.method === "DELETE")
    const openDelete = async () => {
      await userEvent.click(await screen.findByRole("button", { name: "Options for 클래스 목록" }))
      await userEvent.click(await screen.findByRole("menuitem", { name: "Delete" }))
    }
    await openDelete()
    const dialog = await screen.findByRole("alertdialog", { name: "Delete this conversation?" })
    expect(dialog).toHaveTextContent("also for the project members it is shared with")
    expect(deleted()).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }))
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
    expect(deleted()).toHaveLength(0)
    await openDelete()
    await userEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Delete" }))
    await waitFor(() => expect(deleted()).toHaveLength(1))
  })

  it("renames and shares a conversation from its options menu, and resizes the panes", async () => {
    const mine = CONV({})
    const { calls } = mockFetch({
      ...BASE,
      "GET /playground/conversations": { conversations: [mine] },
      [`GET /playground/conversations/${mine.id}`]: { ...mine, messages: STORED },
      [`PATCH /playground/conversations/${mine.id}`]: mine,
    })
    window.localStorage.clear()
    // with accounts on (a signed-in admin), a conversation can be shared from the menu too
    const me = { auth: "accounts", authenticated: true, actor: "kim@example.com", via: "session", is_admin: true,
                 user: { id: "u1", email: "kim@example.com", name: "Kim", is_admin: true }, memberships: [], permissions: {},
                 installation_permissions: [], magic_link_enabled: false, session_expires_at: null } as unknown as Me
    renderPage(<AuthContext.Provider value={me}><PlaygroundPage /></AuthContext.Provider>, `/playground?c=${mine.id}`)
    await userEvent.click(await screen.findByRole("button", { name: "Show the side panel" }))
    // below xl the conversation list gives its room to the side panel; the bar brings it back
    expect(document.getElementById("history-pane")).toBeNull()
    await userEvent.click(screen.getByRole("button", { name: "Show conversations" }))
    const patches = () => calls.filter((c) => c.method === "PATCH").map((c) => JSON.parse(String(c.init?.body)))
    const options = () => userEvent.click(screen.getByRole("button", { name: "Options for 클래스 목록" }))
    await screen.findByRole("button", { name: "Options for 클래스 목록" })
    await options()
    await userEvent.click(await screen.findByRole("menuitem", { name: "Rename" }))
    const input = await screen.findByRole("textbox", { name: "Rename the conversation" })
    await userEvent.clear(input)
    await userEvent.type(input, "클래스 수{Enter}")
    await waitFor(() => expect(patches()).toEqual([{ title: "클래스 수" }]))
    await options()
    await userEvent.click(await screen.findByRole("menuitem", { name: "Share with the project" }))
    await waitFor(() => expect(patches()[1]).toEqual({ visibility: "project" }))
    // one control per pane: the bar's toggles, no second close button inside the panel
    expect(document.getElementById("inspector-close")).toBeNull()
    expect(document.getElementById("panel-toggle")).not.toBeNull()
    // the panes are resized from their edge, with the keyboard too, and the width is kept
    const edge = screen.getByRole("separator", { name: "Resize the side panel" })
    expect(edge).toHaveAttribute("aria-valuenow", "448")
    edge.focus()
    await userEvent.keyboard("{ArrowLeft}{ArrowLeft}")
    expect(edge).toHaveAttribute("aria-valuenow", "480")
    expect(document.getElementById("panel-pane")!.style.getPropertyValue("--pane")).toBe("480px")
    expect(window.localStorage.getItem("ontology.playground.panel")).toBe("480")
    await userEvent.keyboard("{Home}")
    expect(edge).toHaveAttribute("aria-valuenow", "448")
    const list = screen.getByRole("separator", { name: "Resize the conversation list" })
    list.focus()
    await userEvent.keyboard("{ArrowRight}")
    expect(list).toHaveAttribute("aria-valuenow", "272")
    window.localStorage.clear()
  })

  it("opens a conversation somebody shared as read-only", async () => {
    const theirs = CONV({ id: "b".repeat(32), title: "하한율 질문", owner: "lee@example.com", mine: false, can_write: false,
                          visibility: "project" })
    mockFetch({
      ...BASE,
      "GET /playground/conversations": { conversations: [theirs] },
      [`GET /playground/conversations/${theirs.id}`]: { ...theirs, messages: STORED },
    })
    renderPage(<PlaygroundPage />, `/playground?c=${theirs.id}`)
    expect(await screen.findByText("클래스는 개념입니다.")).toBeInTheDocument()
    expect(screen.getByText("lee@example.com shared this conversation: you can read it, not continue it.")).toBeInTheDocument()
    expect(screen.queryByLabelText("Message")).toBeNull()
    expect(screen.getByText("Shared by lee@example.com")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Rename the conversation" })).toBeNull()
    await userEvent.click(screen.getByRole("button", { name: "Start my own" }))
    expect(await box()).toBeInTheDocument()
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("New conversation")
  })

  it("says so when a linked conversation is not shared with me", async () => {
    mockFetch({ ...BASE, "GET /playground/conversations": { conversations: [] } })
    renderPage(<PlaygroundPage />, `/playground?c=${"c".repeat(32)}`)
    expect(await screen.findByRole("alert")).toHaveTextContent(/its owner has not shared it with the project/)
  })

  it("sends to Build when there is no snapshot", async () => {
    mockFetch({ ...BASE, "GET /ontology": () => new Response(
      JSON.stringify({ error: "no_snapshot", detail: "no" }),
      { status: 404, headers: { "content-type": "application/json" } }) })
    renderPage(<PlaygroundPage />, "/playground")
    expect(await screen.findByText("No ontology yet")).toBeInTheDocument()
  })
})

describe("workbench modes", () => {
  const BASE = { "GET /sources": SOURCES, "GET /status": STATUS, "GET /ontology": ONTOLOGY,
                 "GET /playground/suggestions": { revision: 2, lang: "en", chat: { examples: [], placeholder: "" } } }
  const VERDICT = {
    revision: 2, verdict: "supported", explanation: "The regulation says so.",
    citations: [{ id: "E1", concept: "c-1", quote: "계약은 서면으로 체결한다", document: "계약관리규정.pdf",
                  sha256: "abcdef0123456789", page: 2, verified: true, status: "model_verified" }],
    concepts: [{ id: "c-1", label: "계약", status: "model_verified" }],
    retrieved: { concepts: 3, relations: 1, evidence: 4 },
    basis: { revision: 2, revision_created_at: "2026-11-20T00:00:00+00:00", stale_sources: [], stale: false },
    model_called: true, prompt_version: "v3",
  }

  it("switches modes from the bar and keeps the mode in the URL", async () => {
    mockFetch({ ...BASE, "GET /playground/sparql/examples": { examples: [] } })
    const { router } = renderRouted(<PlaygroundPage />, "/playground")
    await userEvent.click(await screen.findByRole("tab", { name: "SPARQL" }))
    expect(router.state.location.search).toBe("?mode=sparql")
    expect(screen.getByRole("tab", { name: "SPARQL" })).toHaveAttribute("aria-selected", "true")
    expect(document.getElementById("workbench-sparql")).not.toBeNull()
    expect(document.getElementById("history-toggle")).toBeNull()
    await userEvent.click(screen.getByRole("tab", { name: "Ask" }))
    expect(router.state.location.search).toBe("")
    expect(document.getElementById("history-toggle")).not.toBeNull()
    // full-bleed under the 3.5 rem header
    expect(document.getElementById("playground")!.className).toContain("h-[calc(100svh-3.5rem)]")
  })

  it("SQL: streams the generated query, the answer and the rows", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "POST /playground/sql": () => sse([
        ["meta", { target_db: "ontology_src_hanbit", notices: [], notice_codes: [], stateless: true }],
        ["step", { type: "step", node: "generate_sql", label: "Generating SQL", phase: "start" }],
        ["result", { type: "result", answer_kind: "sql", answer: {
          sql_code: "SELECT count(*) AS n FROM contracts", response: "There are 40 contracts.",
          sql_response_from_db: ['[{"n": 40}]'], sql_columns: ["col_x"] } }],
        ["done", {}],
      ]),
    })
    const { router } = renderRouted(<PlaygroundPage />, "/playground?mode=sql")
    await userEvent.type(await screen.findByLabelText("Question"), "How many contracts?")
    await userEvent.click(screen.getByRole("button", { name: "Run" }))
    await waitFor(() => expect(document.getElementById("sql-generated")).toHaveTextContent("SELECT count(*) AS n FROM contracts"))
    expect(document.getElementById("sql-answer")).toHaveTextContent("There are 40 contracts.")
    const table = within(document.getElementById("sql-result")!)
    expect(table.getByRole("columnheader", { name: "n" })).toBeInTheDocument()
    expect(table.getByRole("cell", { name: "40" })).toBeInTheDocument()
    const sent = JSON.parse(String(calls.find((c) => c.path === "/playground/sql")!.init?.body))
    expect(sent).toEqual({ question: "How many contracts?", source: null })
    expect(new URLSearchParams(router.state.location.search).get("q")).toBe("How many contracts?")
  })

  it("SQL: shows the error of a refused query", async () => {
    mockFetch({ ...BASE, "POST /playground/sql": () => sse([["error", { status: 409, error: "sql_unavailable", detail: "no semantic layer" }]]) })
    renderPage(<PlaygroundPage />, "/playground?mode=sql&q=How%20many%3F")
    expect(await screen.findByLabelText("Question")).toHaveValue("How many?")
    await userEvent.click(screen.getByRole("button", { name: "Run" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("no semantic layer")
  })

  it("SPARQL: fills the query from an example and shows the rows", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "GET /playground/sparql/examples": { examples: [
        { id: "labels", title: "Concept labels", description: "Every label", query: "SELECT ?s ?label WHERE { ?s rdfs:label ?label }" }] },
      "POST /playground/sparql": { type: "SELECT", columns: ["s", "label"], rows: [["ex:c1", "계약"]],
                                   total: 1, truncated: false, revision: 2, ttl: "r0002/ontology.ttl" },
    })
    renderPage(<PlaygroundPage />, "/playground?mode=sparql")
    await userEvent.click(await screen.findByRole("button", { name: "Concept labels" }))
    expect(screen.getByLabelText("Query")).toHaveValue("SELECT ?s ?label WHERE { ?s rdfs:label ?label }")
    await userEvent.click(screen.getByRole("button", { name: "Run" }))
    const table = within(await waitFor(() => {
      const el = document.getElementById("sparql-result")
      expect(el).not.toBeNull()
      return el!
    }))
    expect(table.getByRole("columnheader", { name: "label" })).toBeInTheDocument()
    expect(table.getByRole("cell", { name: "계약" })).toBeInTheDocument()
    expect(JSON.parse(String(calls.find((c) => c.path === "/playground/sparql")!.init?.body)))
      .toEqual({ query: "SELECT ?s ?label WHERE { ?s rdfs:label ?label }" })
    // the example titles are asked for in the page's language
    expect(calls.find((c) => c.path === "/playground/sparql/examples")!.url).toMatch(/[?&]lang=en$/)
  })

  it("SPARQL: a graph result counts its own triples, not the whole ontology's", async () => {
    mockFetch({
      ...BASE,
      "GET /playground/sparql/examples": { examples: [
        { id: "g", title: "A graph", description: "x", query: "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }" }] },
      // `triples` is the size of the ontology graph; `total` the triples this query built
      "POST /playground/sparql": { type: "CONSTRUCT", columns: [], rows: [], turtle: "ex:a ex:b ex:c .", total: 12,
                                   truncated: true, triples: 48213, revision: 2, ttl: "r0002/ontology.ttl" },
    })
    renderPage(<PlaygroundPage />, "/playground?mode=sparql")
    await userEvent.click(await screen.findByRole("button", { name: "A graph" }))
    await userEvent.click(screen.getByRole("button", { name: "Run" }))
    const title = await waitFor(() => {
      const el = document.getElementById("sparql-result-title")
      expect(el).not.toBeNull()
      return el!
    })
    expect(title).toHaveTextContent("12 triples")
    expect(title).toHaveTextContent("showing the first 12")
    expect(title).not.toHaveTextContent("48")
  })

  it("Verify: checks the claim of the link, shows verdict, quotes and basis, and adds it to the evaluation", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "POST /verify": VERDICT,
      "POST /eval/items": { id: "i1", claim: "계약은 서면으로 체결한다", expected: "supported", note: "", created_at: "" },
    })
    renderPage(<PlaygroundPage />, `/playground?mode=verify&q=${encodeURIComponent("계약은 서면으로 체결한다")}`)
    await waitFor(() => expect(document.getElementById("verify-result")?.getAttribute("data-verdict")).toBe("supported"))
    expect(document.getElementById("verify-verdict")).toHaveTextContent("Supported")
    expect(JSON.parse(String(calls.find((c) => c.path === "/verify")!.init?.body))).toEqual({ statement: "계약은 서면으로 체결한다" })
    const quote = document.querySelector("[data-quote=E1]") as HTMLElement
    expect(within(quote).getByText("계약은 서면으로 체결한다")).toBeInTheDocument()
    expect(within(quote).getByText("Found word for word")).toBeInTheDocument()
    expect(within(quote).getByText("p. 2")).toBeInTheDocument()
    const basis = within(document.getElementById("verify-basis")!)
    expect(basis.getByText("r2")).toBeInTheDocument()
    expect(basis.getByText("Up to date")).toBeInTheDocument()
    expect(basis.getByText("3 concepts · 1 relations · 4 evidence")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Add to evaluation" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/eval/items")).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.path === "/eval/items")!.init?.body)))
      .toEqual({ claim: "계약은 서면으로 체결한다", expected: "supported" })
    expect(await screen.findByRole("button", { name: "In evaluation" })).toBeDisabled()
  })

  it("Verify: a claim already in the evaluation set is reported in the page language, not as the raw server text", async () => {
    mockFetch({
      ...BASE,
      "POST /verify": VERDICT,
      "POST /eval/items": () => new Response(
        JSON.stringify({ error: "duplicate_claim", detail: "this claim is already in the set" }),
        { status: 409, headers: { "content-type": "application/json" } },
      ),
    })
    renderPage(<><PlaygroundPage /><Toaster /></>, `/playground?mode=verify&q=${encodeURIComponent("계약은 서면으로 체결한다")}`)
    await waitFor(() => expect(document.getElementById("verify-result")?.getAttribute("data-verdict")).toBe("supported"))
    await userEvent.click(screen.getByRole("button", { name: "Add to evaluation" }))
    expect(await screen.findByText("That claim is already in the set.")).toBeInTheDocument()
    expect(screen.queryByText("this claim is already in the set")).not.toBeInTheDocument()
    expect(await screen.findByRole("button", { name: "In evaluation" })).toBeDisabled()
  })

  it("Verify: a role that may not manage the evaluation set can check a claim but is not offered to keep it", async () => {
    mockFetch({ ...BASE, "POST /verify": VERDICT })
    const me = { auth: "accounts", authenticated: true, actor: "v@example.com", via: "session", is_admin: false,
                 user: { id: "u9", email: "v@example.com", name: "V", is_admin: false }, memberships: [],
                 permissions: {}, installation_permissions: [], magic_link_enabled: false, session_expires_at: null } as unknown as Me
    renderPage(<AuthContext.Provider value={me}><PlaygroundPage /></AuthContext.Provider>,
               `/playground?mode=verify&q=${encodeURIComponent("계약은 서면으로 체결한다")}`)
    await waitFor(() => expect(document.getElementById("verify-result")?.getAttribute("data-verdict")).toBe("supported"))
    expect(screen.queryByRole("button", { name: "Add to evaluation" })).not.toBeInTheDocument()
  })

  it("Ask: warns quietly when the cited concept is model-extracted and unverified", async () => {
    const concept = (status: string) => ({
      id: "abc", name: "Contracts", kind: "term", origin: "documents", status, revision: 2,
      definition: "d", definitions: ["The agreement."], description: "", synonyms: [], tables: [], attributes: [],
      merged_concepts: [], folded_into: null, alignments: [], relations: [], evidence: [], evidence_count: 0,
      source: "hanbit-docs", decisions: [], rejected_aliases: [],
    })
    mockFetch({ ...BASE, "GET /ontology/concepts/abc": concept("model_unverified") })
    renderPage(<PlaygroundPage />, "/playground?concept=abc")
    await waitFor(() => expect(document.getElementById("inspector-unverified")).toHaveTextContent(/quotes are not verified/))
    // the side panel is open, so below xl the conversation list starts collapsed
    expect(document.getElementById("history-pane")).toBeNull()
  })
})
