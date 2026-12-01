import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { ChipLink, CitedText } from "@/components/playground/shared"
import { setLang } from "@/i18n/core"
import { api, parseSse, type SseEvent } from "@/lib/api"
import { shapeOf, sqlAnswerKind, tabulate, toCsv } from "@/lib/playground"
import { turnsOf } from "@/lib/playground-turns"
import PlaygroundPage from "@/pages/playground"
import { AuthContext, type Me } from "@/lib/auth"
import { mockFetch, renderPage } from "@/test/utils"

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
const INDEX = { workspace: "default", scope: ["hanbit", "hanbit-docs"], warnings: [], revision: 2,
                index: null, stale: true }
const CHIP = { type: "term", id: "term-t-c", label: "Contracts", link: "/concepts?concept=abc",
               graph_link: "/graph?focus=term-t-c" }
const EVIDENCE_CHIP = { type: "evidence", id: "ev-1", label: "계약관리규정 p. 2", link: "/concepts?concept=abc",
                        graph_link: "/graph?focus=concept-abc" }

function sse(events: [string, unknown][]) {
  const text = events.map(([e, d]) => `event: ${e}\r\ndata: ${JSON.stringify(d)}\r\n\r\n`).join("")
  return new Response(text, { headers: { "content-type": "text/event-stream" } })
}

describe("playground helpers", () => {
  it("classifies an SQL answer like the server does", () => {
    expect(sqlAnswerKind("unconstructable", "", [])).toBe("unconstructable")
    expect(sqlAnswerKind(undefined, "", ["react_sql_agent", "unconstructable_sql_response"])).toBe("unconstructable")
    expect(sqlAnswerKind(undefined, "SELECT 1", ["react_sql_agent"])).toBe("sql")
    expect(sqlAnswerKind(undefined, "", ["react_sql_agent"])).toBe("information")
  })

  it("parses SSE across chunk boundaries", () => {
    const got: SseEvent[] = []
    let tail = parseSse('event: delta\ndata: {"text":"안', (e) => got.push(e))
    expect(got).toEqual([])
    tail = parseSse(tail + '녕"}\n\nevent: done\r\ndata: {}\r\n\r\n: ping\n\n', (e) => got.push(e))
    expect(got).toEqual([{ event: "delta", data: { text: "안녕" } }, { event: "done", data: {} }])
    expect(tail).toBe("")
  })

  it("tabulates upstream results of any shape and writes CSV", () => {
    expect(tabulate([[3]], ["count"])).toEqual({ columns: ["count"], rows: [[3]] })
    expect(tabulate('[{"a": 1, "b": "x"}]')).toEqual({ columns: ["a", "b"], rows: [[1, "x"]] })
    expect(tabulate("not json")).toBeNull()
    expect(tabulate([], ["a"])).toEqual({ columns: ["a"], rows: [] })
    expect(toCsv(["a", "b"], [["x,y", 'q"'], [null, { k: 1 }]])).toBe('a,b\r\n"x,y","q"""\r\n,"{""k"":1}"')
  })

  it("tabulates upstream's executed-SQL envelope: a list of JSON-records strings", () => {
    // sql_execution stores QueryResponse.result (list[str], one JSON blob of records);
    // sql_columns are semantic-layer column ids, never result headers
    const ID = "5a33d98c-4b46-406c-9111-effd0b1eeb2a"
    const one = { columns: ["customer_count"], rows: [[40]] }
    expect(tabulate(['[{"customer_count":40}]'])).toEqual(one)
    expect(tabulate(['[{"customer_count":40}]'], [ID])).toEqual(one)
    expect(tabulate('["[{\\"customer_count\\":40}]"]')).toEqual(one)
    expect(tabulate(['[{"a":1}]', '[{"a":2,"b":"x"}]'])).toEqual({ columns: ["a", "b"], rows: [[1, undefined], [2, "x"]] })
    expect(tabulate([{ n: 1 }, { n: 2 }], [ID])).toEqual({ columns: ["n"], rows: [[1], [2]] })
    expect(tabulate(["[]"])).toEqual({ columns: [], rows: [] })
    expect(tabulate([[1, 2]], [ID])).toEqual({ columns: ["col1", "col2"], rows: [[1, 2]] })
    expect(tabulate(["plain text"])).toEqual({ columns: ["value"], rows: [["plain text"]] })
    const t = tabulate(['[{"customer_count":40}]'], [ID])!
    expect(toCsv(t.columns, t.rows)).toBe("customer_count\r\n40")
  })

  it("neutralizes spreadsheet formulas in CSV cells and headers, keeps numbers", () => {
    expect(toCsv(["label"], [["=1+1"]])).toBe("label\r\n'=1+1")
    expect(toCsv(["=HYPERLINK(\"x\")", "b"], [["+cmd", "-2+3"], ["@SUM(A1)", "\tx"]]))
      .toBe('"\'=HYPERLINK(""x"")",b\r\n\'+cmd,\'-2+3\r\n\'@SUM(A1),\'\tx')
    expect(toCsv(["v"], [["\r=1"]])).toBe('v\r\n"\'\r=1"')
    expect(toCsv(["n", "s", "t"], [[-5, "-12.5", "+3"], [1.5e3, "계약 = 약정", "a=b"]]))
      .toBe("n,s,t\r\n-5,-12.5,+3\r\n1500,계약 = 약정,a=b")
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

  it("a full chip links to the graph page too, unless the element is not a graph node", () => {
    const { unmount } = renderPage(<ChipLink chip={CHIP} refName="E1" />)
    expect(screen.getAllByRole("link")[0]).toHaveAttribute("href", "/ontology?concept=term-t-c")
    expect(screen.getAllByRole("link")[0]).toHaveTextContent("E1Contracts")
    expect(screen.getByRole("link", { name: "Show Contracts in the graph" })).toHaveAttribute("href", "/graph?focus=term-t-c")
    unmount()
    renderPage(<ChipLink chip={{ ...CHIP, graph_link: "" }} refName="E1" />)
    expect(screen.queryByRole("link", { name: "Show Contracts in the graph" })).toBeNull()
  })

  it("rebuilds the turns of a stored conversation, each with the answer of its mode", () => {
    const message = (id: number, role: "user" | "assistant", mode: "chat" | "sql" | "sparql", content: string, payload = {}) =>
      ({ id, role, mode, content, payload, incomplete: false, created_at: "",
         citations: (role === "assistant" && mode === "chat" ? { E1: CHIP } : {}) as Record<string, typeof CHIP> })
    const turns = turnsOf([
      message(1, "user", "chat", "계약이란?"), message(2, "assistant", "chat", "약정입니다 [E1]."),
      message(3, "user", "sql", "몇 건?"),
      message(4, "assistant", "sql", "40건", { sql: "SELECT 1", kind: "sql", answer: { response: "40", sql_response_from_db: [{ n: 40 }] } }),
      message(5, "user", "sparql", "ASK {}"), message(6, "assistant", "sparql", "", { type: "ASK", boolean: true, columns: [], rows: [] }),
    ])
    expect(turns.map((x) => [x.question, x.mode, x.pending])).toEqual([
      ["계약이란?", "chat", false], ["몇 건?", "sql", false], ["ASK {}", "sparql", false]])
    expect(turns[0].chat).toMatchObject({ content: "약정입니다 [E1].", citations: { E1: CHIP } })
    expect(turns[1].sql).toMatchObject({ sql: "SELECT 1", answer: { response: "40" }, steps: [] })
    expect(turns[2].sparql).toMatchObject({ type: "ASK", boolean: true })
  })

  it("streams a POST SSE endpoint and raises ApiError before the stream", async () => {
    mockFetch({
      "POST /playground/chat": () => sse([["delta", { text: "a" }], ["done", {}]]),
      "POST /playground/sql": () => new Response(JSON.stringify({ error: "playground_busy", detail: "busy" }),
                                                 { status: 409, headers: { "content-type": "application/json" } }),
    })
    const got: string[] = []
    await api.playground.chat({ question: "q" }, (e) => got.push(e.event))
    expect(got).toEqual(["delta", "done"])
    const err = await api.playground.sql({ question: "q" }, () => {}).catch((e) => e)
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
  sql: { available: true, sources: ["hanbit"], examples: ["How many rows of 계약 are there?"],
         placeholder: "Ask about the data, e.g. How many rows of 계약 are there?" },
  sparql: { examples: [
    { id: "project-properties", title: "Properties of bid_project", description: "Every property of bid_project",
      query: "SELECT ?p WHERE { ?p rdfs:domain ?c }" },
    { id: "classes", title: "Classes", description: "All classes", query: "SELECT ?c WHERE { ?c a owl:Class }" }] },
  graph: { center: "concept-hub" },
}

describe("result shapes", () => {
  it("picks a figure, bars or a table from the result's shape", () => {
    expect(shapeOf(["n"], [[40]])).toBe("figure")
    expect(shapeOf(["kind", "n"], [["entity", 3], ["metric", "17"]])).toBe("bars")
    expect(shapeOf(["year", "n"], [[2024, 3], [2025, 4]])).toBe("table")  // two number columns
    expect(shapeOf(["kind", "n"], [["entity", -1], ["metric", 2]])).toBe("table")
    expect(shapeOf(["kind", "n"], [["entity", 3]])).toBe("table")
    expect(shapeOf(["a", "b", "c"], [[1, 2, 3], [4, 5, 6]])).toBe("table")
    expect(shapeOf(["n"], [])).toBe("table")
  })
})

describe("playground page", () => {
  const BASE = {
    "GET /sources": SOURCES,
    "GET /status": STATUS,
    "GET /ontology": ONTOLOGY,
    "GET /playground/index": INDEX,
    "GET /playground/suggestions": TIPS,
  }
  const routeTo = (mode: string, reason: string) => ({ mode, reason, sql_available: true })
  const box = () => screen.findByLabelText("Message")
  const send = () => userEvent.click(screen.getByRole("button", { name: "Send" }))
  const byId = (id: string) => waitFor(() => {
    const el = document.getElementById(id)
    expect(el).not.toBeNull()
    return el as HTMLElement
  })

  it("is one conversation with one input box and a mode switch, no tabs", async () => {
    const { calls } = mockFetch(BASE)
    renderPage(<PlaygroundPage />, "/playground")
    expect(await screen.findByText(/ollama · openai\/qwen3:8b/)).toBeInTheDocument()
    expect(screen.queryAllByRole("tab")).toEqual([])
    const modes = within(await screen.findByRole("radiogroup", { name: "How to ask" })).getAllByRole("radio")
    expect(modes.map((m) => m.textContent?.trim())).toEqual(["Auto", "Chat", "SQL", "SPARQL"])
    expect(modes[0]).toBeChecked()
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
    // the graph tab needs no pick: it starts on the project's most connected class
    await userEvent.click(screen.getByRole("tab", { name: "Graph" }))
    await waitFor(() => expect(calls.some((c) => c.path === "/ontology/graph/neighborhood" && /id=concept-hub/.test(c.url))).toBe(true))
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("New conversation")
    // the three ways of asking are explained before the first question
    const about = document.getElementById("playground-modes")!
    expect(within(about).getByText(/from the tables themselves/)).toBeInTheDocument()
    expect(within(about).getByText(/over the ontology graph/)).toBeInTheDocument()
  })

  it("shows examples and the input hint written from this project's ontology", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "POST /playground/chat": () => sse([["delta", { text: "하한입니다." }], ["done", {}]]),
    })
    renderPage(<PlaygroundPage />, "/playground")
    const example = await screen.findByRole("button", { name: "How is 낙찰 하한율 defined?" })
    expect(await box()).toHaveAttribute("placeholder", TIPS.chat.placeholder)
    expect(screen.getByRole("button", { name: "How many rows of 계약 are there?" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Properties of bid_project" })).toBeInTheDocument()
    expect(calls.find((c) => c.path === "/playground/suggestions")!.url).toMatch(/lang=en/)
    // an example is asked the way it was listed, without the router
    await userEvent.click(example)
    expect(await screen.findByText("하한입니다.")).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/playground/route")).toBe(false)
    expect(document.getElementById("playground-start")).toBeNull()
  })

  it("asks the ontology, renders the cited answer, and a citation opens the concept sheet", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "POST /playground/route": routeTo("chat", "ontology_question"),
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
    expect(await screen.findByText(/Scope: revision 2 · hanbit \+ hanbit-docs/)).toBeInTheDocument()
    await userEvent.type(await box(), "계약이란?")
    await send()
    const answer = await screen.findByText(/약정입니다/)
    const bubble = answer.closest("[data-role=assistant]") as HTMLElement
    await waitFor(() => expect(within(bubble).getAllByRole("button", { name: /계약관리규정/ }).length).toBeGreaterThan(0))
    // routed by the service, and the turn says how and why
    expect(JSON.parse(String(calls.find((c) => c.path === "/playground/route")!.init!.body))).toEqual({ text: "계약이란?" })
    expect(within(bubble).getByText("Chat")).toBeInTheDocument()
    expect(within(bubble).getByText(/answered from the ontology/)).toBeInTheDocument()
    // the answer comes first: its sources are folded under it
    const sources = bubble.querySelector("[data-sources]") as HTMLDetailsElement
    expect(sources.open).toBe(false)
    expect(within(sources).getByText("2 sources")).toBeInTheDocument()
    const body = JSON.parse(String(calls.find((c) => c.path === "/playground/chat")!.init!.body))
    expect(body).toEqual({ question: "계약이란?", conversation_id: null })
    // a source opens beside the answer, in the side panel: nothing covers the conversation
    await userEvent.click(within(bubble).getAllByRole("button", { name: /계약관리규정/ })[0])
    const panel = document.getElementById("panel-pane")!
    expect(await within(panel).findByText("“계약은 승인 후 체결”")).toBeInTheDocument()
    expect(within(panel).getByText(/Folded into the Term/)).toBeInTheDocument()
    expect(screen.queryByRole("dialog")).toBeNull()
    expect(screen.getByText(/약정입니다/)).toBeVisible()
    // the same concept in the graph: the other tab of the panel asks for its neighbourhood
    await userEvent.click(within(panel).getByRole("tab", { name: "Graph" }))
    await waitFor(() => expect(calls.some((c) => c.path === "/ontology/graph/neighborhood" && /id=concept-abc/.test(c.url))).toBe(true))
    // the conversation the chat turn started is the current one now
    expect(calls.some((c) => c.path === "/playground/conversations/turns")).toBe(false)
  })

  it("marks a truncated answer as incomplete and shows the error", async () => {
    mockFetch({ ...BASE, "POST /playground/route": routeTo("chat", "ontology_question"),
                "POST /playground/chat": () => sse([["delta", { text: "계약은 고객과" }]]) })
    renderPage(<PlaygroundPage />, "/playground")
    await userEvent.type(await box(), "계약이란?")
    await send()
    expect(await screen.findByText("Incomplete answer")).toBeInTheDocument()
    expect(screen.getByRole("alert")).toHaveTextContent(/ended without a completion marker/)
  })

  it("runs a pasted SPARQL query as written and draws a label/number result as bars", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "POST /playground/route": routeTo("sparql", "sparql_query"),
      "POST /playground/sparql": { type: "SELECT", columns: ["kind", "n"], rows: [["entity", 141], ["metric", 17]],
                                   total: 2, truncated: false, triples: 10, revision: 2, ttl: "ontology.ttl" },
    })
    renderPage(<PlaygroundPage />, "/playground")
    const query = "SELECT ?kind (COUNT(?c) AS ?n) WHERE { ?c a owl:Class } GROUP BY ?kind"
    await userEvent.click(await box())
    await userEvent.paste(query)
    await send()
    const result = await byId("sparql-result")
    expect(result.querySelector("[data-shape=bars]")).not.toBeNull()
    expect(within(result).getByText("141")).toBeInTheDocument()
    expect(screen.getByText(/a SPARQL query, run as written/)).toBeInTheDocument()
    expect(screen.getByText(/ontology.ttl/)).toBeInTheDocument()
    const body = JSON.parse(String(calls.find((c) => c.path === "/playground/sparql")!.init!.body))
    expect(body).toEqual({ query, limit: 500 })
    // the query and its result are kept in the conversation
    const kept = await waitFor(() => {
      const call = calls.find((c) => c.path === "/playground/conversations/turns")
      expect(call).toBeDefined()
      return JSON.parse(String(call!.init!.body))
    })
    expect(kept).toMatchObject({ conversation_id: null, mode: "sparql", question: query,
                                 payload: { columns: ["kind", "n"], rows: [["entity", 141], ["metric", 17]] } })
    // the same rows as a table, one click away
    await userEvent.click(within(result).getByRole("button", { name: "Table" }))
    expect(within(result).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["kind", "n"])
  })

  it("in the SPARQL mode an example fills the box and ⌘/Ctrl+Enter runs it, without the router", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "POST /playground/sparql": { type: "SELECT", columns: ["c"], rows: [["onto:term-1"], ["onto:term-2"]],
                                   total: 2, truncated: false, triples: 10, revision: 2, ttl: "ontology.ttl" },
    })
    renderPage(<PlaygroundPage />, "/playground?tab=sparql")
    expect(await screen.findByRole("radio", { name: /SPARQL/ })).toBeChecked()
    const input = await box()
    await userEvent.type(input, "SELECT ?c WHERE {{ ?c a owl:Class }")
    await userEvent.keyboard("{Enter}")
    expect(calls.some((c) => c.path === "/playground/sparql")).toBe(false)  // Enter breaks the line
    await userEvent.keyboard("{Control>}{Enter}{/Control}")
    expect(await screen.findByText("onto:term-2")).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/playground/route")).toBe(false)
  })

  it("shows a one-value SQL result as a figure, with the localized notice", async () => {
    const { calls } = mockFetch({
      ...BASE,
      "POST /playground/route": routeTo("sql", "data_question"),
      "POST /playground/sql": () => sse([
        ["meta", { target_db: "db1", notices: ["the upstream conversation store (frontend schema) is missing: asking without the earlier turns"],
                   notice_codes: ["conversation_store_missing"], stateless: true }],
        ["result", { type: "result", answer: {
          response: "Counts customers.", sql_code: "SELECT COUNT(*) AS customer_count FROM customers",
          sql_columns: ["5a33d98c-4b46-406c-9111-effd0b1eeb2a"],
          sql_response_from_db: ['[{"customer_count":40}]'] } }],
        ["done", {}],
      ]),
    })
    renderPage(<PlaygroundPage />, "/playground")
    await userEvent.type(await box(), "고객은 몇 명인가요?")
    await send()
    const result = await byId("sql-result")
    expect(result).toHaveAttribute("data-shape", "figure")
    expect(result).toHaveTextContent("customer_count")
    expect(result).toHaveTextContent("40")
    expect(result).not.toHaveTextContent("5a33d98c")
    expect(screen.getByText(/a question about rows or numbers/)).toBeInTheDocument()
    const kept = await waitFor(() => {
      const call = calls.find((c) => c.path === "/playground/conversations/turns")
      expect(call).toBeDefined()
      return JSON.parse(String(call!.init!.body))
    })
    expect(kept).toMatchObject({ mode: "sql", answer: "Counts customers.",
                                 payload: { sql: "SELECT COUNT(*) AS customer_count FROM customers",
                                            answer: { sql_response_from_db: [{ customer_count: 40 }] } } })
    expect(screen.getByText(/conversation history is not stored upstream/)).toBeInTheDocument()
    expect(document.getElementById("sql-code")).toHaveTextContent("SELECT COUNT(*)")
    // the same question can be put to the ontology instead
    await userEvent.click(screen.getByRole("button", { name: "Ask the ontology instead" }))
    await waitFor(() => expect(calls.some((c) => c.path === "/playground/chat")).toBe(true))
  })

  it("renders rows from upstream's envelope as a table with their own headers", async () => {
    mockFetch({
      ...BASE,
      "POST /playground/sql": () => sse([
        ["result", { type: "result", answer: {
          response: "Three customers.", sql_code: "SELECT id, name, tier FROM customers",
          sql_columns: ["5a33d98c"], sql_response_from_db: ['[{"id":1,"name":"가","tier":"A"},{"id":2,"name":"나","tier":"B"}]'] } }],
        ["done", {}],
      ]),
    })
    renderPage(<PlaygroundPage />, "/playground?mode=sql")
    await userEvent.type(await box(), "고객 목록")
    await send()
    const result = await byId("sql-result")
    expect(within(result).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["id", "name", "tier"])
    expect(within(result).getByRole("cell", { name: "나" })).toBeInTheDocument()
  })

  const NO_SQL = { sql_code: "", sql_columns: [], custom_analyses_used: [], sql_response_from_db: null }
  const askSql = async (q: string, send_ = "Send") => {
    renderPage(<PlaygroundPage />, "/playground?tab=sql")
    await userEvent.type(await screen.findByRole("textbox"), q)
    await userEvent.click(screen.getByRole("button", { name: send_ }))
  }

  it("shows an informational answer without SQL sections, with Korean step labels", async () => {
    setLang("ko", false)
    mockFetch({
      ...BASE,
      "POST /playground/sql": () => sse([
        ["step", { type: "step", phase: "start", node: "react_sql_agent", label: "Searching the data and writing SQL" }],
        ["step", { type: "step", phase: "end", node: "react_sql_agent", label: "Searching the data and writing SQL", thought: "Answering an information question." }],
        ["result", { type: "result", answer_kind: "information", answer: { ...NO_SQL, response: "연체는 납기 30일 후입니다." } }],
        ["done", {}],
      ]),
    })
    await askSql("연체 규칙은?", "보내기")
    const card = await byId("sql-answer")
    expect(card).toHaveTextContent("연체는 납기 30일 후입니다.")
    expect(card).toHaveTextContent("SQL 없이 답했습니다(규칙·정의 질문).")
    expect(screen.getByText("데이터를 찾아 SQL 작성 중")).toBeInTheDocument()
    expect(screen.queryByText("Searching the data and writing SQL")).toBeNull()
    expect(document.getElementById("sql-code")).toBeNull()
    expect(document.getElementById("sql-result")).toBeNull()
    // the label of the conversation mode is 대화
    expect(screen.getByRole("radio", { name: "대화" })).toBeInTheDocument()
    expect(screen.queryByText("채팅")).toBeNull()
  })

  it("shows the elapsed time while the long ReAct step runs", async () => {
    let finish: () => void = () => {}
    const enc = new TextEncoder()
    mockFetch({
      ...BASE,
      "POST /playground/sql": () => new Response(new ReadableStream({
        start(ctrl) {
          ctrl.enqueue(enc.encode(`event: step\ndata: ${JSON.stringify({ type: "step", phase: "start", node: "react_sql_agent", label: "x" })}\n\n`))
          finish = () => {
            ctrl.enqueue(enc.encode("event: done\ndata: {}\n\n"))
            ctrl.close()
          }
        },
      }), { headers: { "content-type": "text/event-stream" } }),
    })
    await askSql("q")
    expect(await screen.findByText("Searching the data and writing SQL")).toBeInTheDocument()
    expect(document.getElementById("sql-elapsed")).toHaveTextContent(/^\d+s$/)
    expect(screen.getByText(/searches the catalog, tries queries/)).toBeInTheDocument()
    // while it runs the send button is the stop button
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument()
    finish()
    await waitFor(() => expect(document.getElementById("sql-elapsed")).toBeNull())
  })

  it("explains an unconstructable answer", async () => {
    mockFetch({
      ...BASE,
      "POST /playground/sql": () => sse([
        ["step", { type: "step", phase: "start", node: "unconstructable_sql_response", label: "SQL could not be constructed" }],
        ["step", { type: "step", phase: "end", node: "unconstructable_sql_response" }],
        ["result", { type: "result", answer_kind: "unconstructable", answer: { ...NO_SQL, response: "I couldn't write a query." } }],
        ["done", {}],
      ]),
    })
    await askSql("날씨는?")
    const card = await byId("sql-answer")
    expect(card).toHaveAttribute("data-kind", "unconstructable")
    expect(within(card).getByText("No SQL for this question")).toBeInTheDocument()
    expect(card).toHaveTextContent("I couldn't write a query.")
    expect(card).toHaveTextContent(/name the table or measure/)
    expect(document.getElementById("sql-code")).toBeNull()
  })

  it("shows the Korean translation with the English original collapsed", async () => {
    mockFetch({
      ...BASE,
      "POST /playground/sql": () => sse([
        ["result", { type: "result", answer_kind: "sql", answer: {
          response: "There are 40 customers.", sql_code: "SELECT COUNT(*) AS n FROM customers",
          sql_columns: [], sql_response_from_db: ['[{"n":40}]'] } }],
        ["translation", { type: "translation", phase: "start", target: "ko" }],
        ["translation", { type: "translation", phase: "end", answer: { response_ko: "고객은 40명입니다." } }],
        ["done", {}],
      ]),
    })
    await askSql("고객은 몇 명인가요?")
    const card = await waitFor(() => {
      const el = document.getElementById("sql-answer")
      expect(el).toHaveTextContent("고객은 40명입니다.")
      return el as HTMLElement
    })
    const original = card.querySelector("details") as HTMLDetailsElement
    expect(original).not.toBeNull()
    expect(original.open).toBe(false)
    expect(within(original).getByText("Original (English)")).toBeInTheDocument()
    expect(original).toHaveTextContent("There are 40 customers.")
    expect(card).not.toHaveTextContent("Answered without SQL")
    expect(document.getElementById("sql-code")).toHaveTextContent("SELECT COUNT(*)")
    expect(screen.queryByText("Translating the answer into Korean…")).toBeNull()
  })

  it("keeps the English answer when the translation is skipped", async () => {
    mockFetch({
      ...BASE,
      "POST /playground/sql": () => sse([
        ["result", { type: "result", answer: { ...NO_SQL, response: "Late after 30 days." } }],
        ["translation", { type: "translation", phase: "start", target: "ko" }],
        ["translation", { type: "translation", phase: "end", skipped: true }],
        ["done", {}],
      ]),
    })
    await askSql("연체 규칙은?")
    const card = await waitFor(() => {
      const el = document.getElementById("sql-answer")
      expect(el).toHaveTextContent("Late after 30 days.")
      return el as HTMLElement
    })
    expect(card.querySelector("details")).toBeNull()
    expect(card).toHaveTextContent("Answered without SQL (a rule or definition question).")
  })

  it("turns the SQL mode off when the project has no table source", async () => {
    mockFetch({ ...BASE, "GET /playground/suggestions": {
      ...TIPS, sql: { available: false, sources: [], examples: [], placeholder: "" } } })
    renderPage(<PlaygroundPage />, "/playground")
    await screen.findByRole("button", { name: "How is 낙찰 하한율 defined?" })
    expect(screen.getByRole("radio", { name: /SQL/ })).toBeDisabled()
    expect(screen.getByText("Off here: this project has no built table source.")).toBeInTheDocument()
  })

  const CONV = (over: Record<string, unknown>) => ({
    id: "a".repeat(32), title: "클래스 목록", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
    visibility: "private", owner: "kim@example.com", mine: true, can_write: true, messages: 2, modes: ["sparql"], ...over,
  })
  const STORED = [
    { id: 1, role: "user", mode: "sparql", content: "SELECT ?c WHERE { ?c a owl:Class }", payload: {}, citations: {}, incomplete: false, created_at: "" },
    { id: 2, role: "assistant", mode: "sparql", content: "", citations: {}, incomplete: false, created_at: "",
      payload: { type: "SELECT", columns: ["c"], rows: [["onto:term-1"], ["onto:term-2"]], total: 2, truncated: false,
                 triples: 10, revision: 2, ttl: "ontology.ttl" } },
  ]

  it("lists my conversations and the shared ones, and opens a stored one with its answers", async () => {
    const mine = CONV({})
    const theirs = CONV({ id: "b".repeat(32), title: "하한율 질문", owner: "lee@example.com", mine: false, can_write: false,
                          visibility: "project", modes: ["chat"] })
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
    expect(await screen.findByText("onto:term-2")).toBeInTheDocument()
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("클래스 목록")
    expect(document.getElementById("playground-start")).toBeNull()
    expect(await box()).toBeInTheDocument()  // mine: I can continue it
  })

  it("keeps a stored answer as a check and runs the checks in the side panel", async () => {
    const mine = CONV({})
    const check = { id: "k1", mode: "sparql", question: STORED[0].content, created_by: "kim@example.com", created_at: "", last: null, stale: true }
    const failed = { ...check, stale: false,
                     last: { status: "fail", revision: 3, run_at: "", detail: { reason: "rows", missing_count: 1, added_count: 2 } } }
    let kept = false
    const { calls } = mockFetch({
      ...BASE,
      "GET /playground/conversations": { conversations: [mine] },
      [`GET /playground/conversations/${mine.id}`]: { ...mine, messages: STORED },
      "GET /playground/checks": () => ({ revision: 3, counts: { pass: 0, fail: 0, error: 0, stale: kept ? 1 : 0 }, checks: kept ? [check] : [] }),
      "POST /playground/checks": () => { kept = true; return check },
      "POST /playground/checks/run": { revision: 3, counts: { pass: 0, fail: 1, error: 0, stale: 0 }, checks: [failed] },
    })
    renderPage(<PlaygroundPage />, `/playground?c=${mine.id}&panel=checks`)
    expect(await screen.findByText(/No checks yet/)).toBeInTheDocument()
    await userEvent.click(await screen.findByRole("button", { name: "Keep as a check" }))
    await waitFor(() => expect(JSON.parse(String(calls.find((c) => c.method === "POST" && c.url.endsWith("/playground/checks"))!.init?.body)))
      .toEqual({ conversation_id: mine.id, message_id: 2 }))
    const row = await waitFor(() => {
      const el = document.querySelector<HTMLElement>("[data-check=k1]")
      expect(el).not.toBeNull()
      return el!
    })
    expect(row).toHaveAttribute("data-state", "stale")
    await userEvent.click(screen.getByRole("button", { name: "Run all" }))
    await waitFor(() => expect(row).toHaveAttribute("data-state", "fail"))
    expect(row).toHaveTextContent("Failed · revision 3 · 1 rows missing, 2 new")
    expect(document.getElementById("checks-summary")).toHaveTextContent("0 passed · 1 failed · 0 not run on this revision")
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
    renderPage(<AuthContext.Provider value={me}><PlaygroundPage /></AuthContext.Provider>, `/playground?c=${mine.id}&panel=checks`)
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
    expect(await screen.findByText("onto:term-2")).toBeInTheDocument()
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
