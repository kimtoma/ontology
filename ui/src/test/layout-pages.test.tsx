/// <reference types="node" />
import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { readFileSync } from "node:fs"
import path from "node:path"
import { Route, Routes } from "react-router"

import { ConceptSheet } from "@/components/concept-sheet"
import { HistorySkeleton } from "@/components/playground/history"
import { ShellLoading } from "@/components/shell-loading"
import ConnectPage from "@/pages/connect"
import EvaluationPage from "@/pages/evaluation"
import HomePage from "@/pages/home"
import OntologyPage from "@/pages/ontology"
import IndexPage from "@/pages/overview"
import PlaygroundPage from "@/pages/playground"
import FORMATS from "@/test/fixtures/formats.json"
import { mockFetch, renderPage } from "@/test/utils"

class FakeEventSource {
  static CLOSED = 2
  readyState = 0
  onopen = null
  onerror = null
  addEventListener() {}
  close() {}
}
beforeEach(() => vi.stubGlobal("EventSource", FakeEventSource))

const src = (rel: string) => readFileSync(path.resolve(import.meta.dirname, "..", rel), "utf8")
const never = () => new Promise<Response>(() => {})

/** fetch where every request not in *answers* (a path prefix) stays pending forever */
function stubPending(answers: Record<string, unknown> = {}) {
  const { fn } = mockFetch(answers)
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input).replace(/^\/api(\/projects\/[^/]+)?/, "").split("?")[0]
    return `GET ${path}` in answers ? fn(input, init) : never()
  })
}

const STATUS = {
  status: "ok", version: "0.2.0", kordoc_available: true, formats: FORMATS, service_url: "http://127.0.0.1:7880",
  providers: { chat_provider: "claude", chat_model: "m", embed_provider: "ollama", embed_model: "bge-m3",
               chat: { name: "claude", model: "m", available: true, logged_in: true, detail: "", remedy: "", last_test: null } },
  checks: { backend: { status: "ok" }, postgres: { status: "ok" } }, doctor: "", upload_max_mb: 200,
}
const ONTOLOGY = { revision: 2, created_at: "", run_id: "b", workspace: "default", base_iri: "", sources: [],
                   counts: {}, alignment: {} }

describe("layout stability: loading frames have the loaded structure", () => {
  it("overview: the same #overview grid and cards while the snapshot loads", () => {
    stubPending()
    renderPage(<IndexPage />)
    const frame = document.getElementById("index-loading")!
    expect([...frame.querySelectorAll("#overview > [id^=ops-]")].map((e) => e.id))
      .toEqual(["ops-notices", "ops-trust", "ops-review", "ops-sources"])
    expect(frame.querySelectorAll("#ops-trust li, #ops-review [data-slot=skeleton]").length).toBeGreaterThan(5)
  })

  it("overview: the notices line holds its box until every input answered", async () => {
    stubPending({
      "GET /ontology": ONTOLOGY, "GET /status": STATUS,
      "GET /runs": { runs: [] }, "GET /exports": { exports: [] },
      "GET /review/pending-count": { pending: 0, counts: {}, unapplied: 0 },
      // freshness never answers: no notice may appear (or vanish) from partial data
    })
    renderPage(<IndexPage />)
    await waitFor(() => expect(document.getElementById("index-loading")).toBeNull())
    const notices = document.getElementById("ops-notices")!
    expect(notices).toHaveAttribute("data-loading")
    expect(notices.querySelector("[data-slot=skeleton]")!.className).toContain("h-5")
    expect(document.getElementById("apply-banner")).toBeNull()
  })

  it("ontology: the summary has a skeleton with six tiles and the revision bar follows it", async () => {
    stubPending({ "GET /ontology/revisions": { revisions: [] } })
    renderPage(<OntologyPage />)
    const summary = await waitFor(() => {
      const el = document.getElementById("ontology-summary")
      expect(el).toHaveAttribute("data-loading")
      return el!
    })
    expect(summary.querySelectorAll("dl > [data-slot=skeleton]")).toHaveLength(6)
    expect(summary.nextElementSibling!.id).toBe("revision-bar")
  })

  it("concept sheet: the badge row of the header is reserved before the concept loads", async () => {
    stubPending()
    renderPage(<ConceptSheet conceptId="concept-1" onClose={() => {}} />)
    const header = await screen.findByRole("dialog")
    const row = header.querySelector("[data-slot=sheet-description]")!
    expect(row.className).toContain("min-h-[22px]")
  })

  it("setup: a same-size card skeleton holds the sample card's place while emptiness is unknown", async () => {
    stubPending({ "GET /status": STATUS })
    renderPage(<HomePage />)
    const card = await waitFor(() => {
      const el = document.getElementById("try-card")
      expect(el).not.toBeNull()
      return el!
    })
    expect(card).toHaveAttribute("data-loading")
    // it sits above the checklist, which is in the DOM from the first render
    expect(card.compareDocumentPosition(document.getElementById("checklist")!) & Node.DOCUMENT_POSITION_FOLLOWING)
      .toBeTruthy()
    expect(document.querySelectorAll("#checklist > li[data-step]")).toHaveLength(5)
    expect(document.getElementById("btn-try-sample")).toBeNull()
  })

  it("setup: the skeleton leaves when the project turns out not to be empty", async () => {
    stubPending({
      "GET /status": STATUS, "GET /sources": { sources: [{ name: "x", kind: "files", path: "p" }] },
      "GET /ontology": ONTOLOGY, "GET /runs": { runs: [] }, "GET /exports": { exports: [] }, "GET /samples": [],
    })
    renderPage(<HomePage />)
    await waitFor(() => expect(document.getElementById("sources-count")).not.toBeNull())
    expect(document.getElementById("try-card")).toBeNull()
  })

  it("connect: tokens and how-to cards are in the page from the first paint, above the download card", () => {
    stubPending()
    renderPage(<ConnectPage />)
    const ids = [...document.querySelectorAll("#connect-endpoints, #connect-tokens, #connect-howto, #connect-download")]
      .map((e) => e.id)
    expect(ids).toEqual(["connect-endpoints", "connect-tokens", "connect-howto", "connect-download"])
    expect(document.getElementById("connect-tokens")).toHaveAttribute("data-loading")
  })

  it("evaluation: the run card and the results frame are the loaded structure while loading", () => {
    stubPending()
    renderPage(<EvaluationPage />)
    const card = document.getElementById("eval-latest")!
    expect(card.querySelector("[data-loading]")).not.toBeNull()
    expect(document.getElementById("eval-results-loading")).not.toBeNull()
    // the card shows no "no runs yet" copy that would be replaced by the numbers
    expect(card).not.toHaveTextContent(/no evaluation runs/i)
    expect(document.getElementById("eval-results-loading")!.querySelectorAll("[data-slot=skeleton]").length)
      .toBeGreaterThan(5)
  })

  it("evaluation: the run button keeps one width", () => {
    stubPending()
    renderPage(<EvaluationPage />)
    expect(document.getElementById("btn-eval-run")!.className).toContain("min-w-36")
  })

  it("playground: the panes and the composer are laid out before the snapshot answers", () => {
    stubPending()
    renderPage(<Routes><Route path="*" element={<PlaygroundPage />} /></Routes>)
    expect(document.getElementById("thread-pane")).not.toBeNull()
    expect(document.getElementById("history-pane")).not.toBeNull()
    expect(document.querySelector("#thread-pane .h-\\[118px\\]")).not.toBeNull()
  })

  it("playground: suggestion chips are a same-structure skeleton, the composer is one fixed line when empty", async () => {
    const user = userEvent.setup()
    const { fn } = mockFetch({
      "GET /ontology": ONTOLOGY, "GET /status": STATUS, "GET /playground/conversations": [],
    })
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).includes("/playground/suggestions") ? never() : fn(input, init))
    renderPage(<PlaygroundPage />)
    const start = await waitFor(() => {
      const el = document.getElementById("playground-start")
      expect(el).not.toBeNull()
      return el!
    })
    expect(start.querySelectorAll("[data-suggest-loading] [data-slot=skeleton]")).toHaveLength(5)
    const input = document.getElementById("chat-input") as HTMLTextAreaElement
    expect(input.className).toContain("h-11")
    await user.type(input, "hi")
    expect(input.className).not.toMatch(/(^|\s)h-11(\s|$)/)
    // the title line box is the rename button's height
    expect(document.querySelector("#playground-bar .h-7")).not.toBeNull()
  })

  it("playground: the history skeleton rows are the loaded row height", () => {
    renderPage(<HistorySkeleton />)
    const rows = document.querySelectorAll("[data-history-loading] .h-\\[52px\\]")
    expect(rows).toHaveLength(2)
  })

  it("the shell loading frame needs no project data", () => {
    renderPage(<ShellLoading id="x" />)
    expect(document.getElementById("x")).toHaveClass("h-svh")
  })
})

describe("layout stability: counters use tabular figures", () => {
  const cases: [string, RegExp][] = [
    ["components/sample-onboarding.tsx", /tabular-nums text-muted-foreground" id="try-elapsed"|text-sm tabular-nums text-muted-foreground" id="try-elapsed"/],
    ["pages/home.tsx", /tabular-nums" id="last-build-elapsed"/],
    ["components/run-sheet.tsx", /tabular-nums" id="live-total"/],
    ["components/run-sheet.tsx", /tabular-nums" role="status" aria-live="polite"/],
    ["pages/settings.tsx", /tabular-nums" role="status" id="settings-restarting"/],
    ["pages/projects.tsx", /truncate text-sm tabular-nums/],
    ["pages/evaluation.tsx", /text-gray-900 tabular-nums">\{t\("eval.progress"/],
    ["pages/evaluation.tsx", /data-filter=\{f\} onClick=\{\(\) => setFilter\(f\)\} className="tabular-nums"/],
    ["pages/connect.tsx", /data-calls className="tabular-nums"/],
    ["components/ui/sidebar.tsx", /tabular-nums select-none/],
  ]
  it.each(cases)("%s", (file, pattern) => {
    expect(src(file)).toMatch(pattern)
  })
})
