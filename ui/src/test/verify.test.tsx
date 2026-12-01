import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { Route, Routes } from "react-router"

import { NAV } from "@/components/nav"
import { TrustBadge } from "@/components/trust-badge"
import { setLang } from "@/i18n/core"
import type { VerifyResult } from "@/lib/api"
import { explanationParts, fingerprint, HISTORY_KEY, highlight, pushHistory, readHistory } from "@/lib/verify"
import ConnectPage from "@/pages/connect"
import { OverviewDashboard } from "@/pages/overview"
import VerifyPage from "@/pages/verify"
import { mockFetch, renderPage } from "@/test/utils"

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } })

const SHA = "ab12cd34ef56" + "0".repeat(52)
const SUMMARY = {
  revision: 3, created_at: "2026-12-01T00:00:00Z", run_id: "r3", workspace: "ws", base_iri: "https://x/", sources: [],
  counts: { classes: 22, object_properties: 9, evidence: 41, documents: 15 }, alignment: {},
}

const result = (over: Partial<VerifyResult> = {}): VerifyResult => ({
  verdict: "supported",
  explanation: "계약금액이 3억원 이상이면 대표이사가 승인합니다.",
  citations: [{
    id: "E1", concept: "승인권자", quote: "3억원 이상의 계약은 대표이사가 승인한다.", document: "계약관리규정.hwp",
    sha256: SHA, page: 4, verified: true, status: "model_verified",
  }],
  concepts: [{ id: "concept-approver", label: "승인권자", status: "model_verified" }],
  basis: { revision: 3, revision_created_at: "2026-12-01T00:00:00Z", stale_sources: [], stale: false },
  model_called: true,
  ...over,
})

const routes = (verify: unknown, extra: Record<string, unknown> = {}) => ({
  "GET /sources": { sources: [] },
  "GET /ontology": SUMMARY,
  "POST /verify": verify,
  ...extra,
})

const CLAIM = "계약금액이 3억원 이상인 계약은 대표이사가 승인한다."

async function ask(text = CLAIM) {
  const user = userEvent.setup()
  const input = await screen.findByRole("textbox", { name: "A sentence to check" })
  await user.type(input, text)
  await user.click(screen.getByRole("button", { name: "Check" }))
  return user
}

describe("Check a claim", () => {
  it("submits the sentence and shows the verdict, evidence, fingerprint and footer", async () => {
    const m = mockFetch(routes(result()))
    renderPage(<VerifyPage />)
    await ask()
    expect(await screen.findByRole("heading", { name: "Supported by evidence" })).toBeInTheDocument()
    const post = m.calls.find((c) => c.method === "POST" && c.path === "/verify")!
    expect(JSON.parse(String(post.init?.body))).toEqual({ statement: CLAIM })
    expect(screen.getByText("계약금액이 3억원 이상이면 대표이사가 승인합니다.")).toBeInTheDocument()
    const card = document.querySelector("[data-citation=E1]") as HTMLElement
    expect(within(card).getByText(/계약관리규정\.hwp/)).toBeInTheDocument()
    expect(within(card).getByText(/page 4/)).toBeInTheDocument()
    expect(card.querySelector("[data-fingerprint]")).toHaveTextContent("ab12cd34ef")
    expect(card.querySelector("[data-fingerprint]")).not.toHaveTextContent("ab12cd34ef5")
    expect(card.querySelectorAll("mark").length).toBeGreaterThan(0)
    expect(card.querySelector("[data-trust=model_verified]")).toBeInTheDocument()
    expect(within(card).getByRole("link", { name: /승인권자/ })).toHaveAttribute("href", "/ontology?concept=concept-approver")
    expect(document.querySelector("[data-basis]")).toHaveTextContent(
      "Revision r3 · checked against 15 documents · 0 stale sources · A model judged the evidence")
  })

  it("submits with Ctrl+Enter", async () => {
    const m = mockFetch(routes(result()))
    renderPage(<VerifyPage />)
    const input = await screen.findByRole("textbox", { name: "A sentence to check" })
    fireEvent.change(input, { target: { value: CLAIM } })
    fireEvent.keyDown(input, { key: "Enter", ctrlKey: true })
    await screen.findByRole("heading", { name: "Supported by evidence" })
    expect(m.calls.filter((c) => c.method === "POST")).toHaveLength(1)
  })

  it.each([
    ["contradicted", "Contradicted by evidence"],
    ["not_found", "No evidence found"],
    ["stale", "Evidence may be out of date"],
  ] as const)("renders the %s verdict", async (verdict, label) => {
    mockFetch(routes(result({ verdict, citations: [], model_called: false,
                              basis: { revision: 3, stale_sources: ["docs"], stale: true } })))
    renderPage(<VerifyPage />)
    await ask()
    expect(await screen.findByRole("heading", { name: label })).toBeInTheDocument()
    expect(document.querySelector("[data-result]")).toHaveAttribute("data-verdict", verdict)
    expect(screen.getByText("No passage to show.")).toBeInTheDocument()
    expect(document.querySelector("[data-basis]")).toHaveTextContent("1 stale source · Answered without calling a model.")
  })

  it("says so in Korean", async () => {
    setLang("ko", false)
    mockFetch(routes(result({ verdict: "contradicted" })))
    renderPage(<VerifyPage />)
    const user = userEvent.setup()
    await user.type(await screen.findByRole("textbox", { name: "검증할 문장" }), CLAIM)
    await user.click(screen.getByRole("button", { name: "검증" }))
    expect(await screen.findByRole("heading", { name: "근거와 어긋남" })).toBeInTheDocument()
    expect(document.querySelector("[data-basis]")).toHaveTextContent("리비전 r3 · 문서 15개와 대조 · 오래된 소스 0개")
  })

  it("shows the exact agent JSON behind a toggle and copies it", async () => {
    const r = result()
    mockFetch(routes(r))
    renderPage(<VerifyPage />)
    const user = await ask()
    await screen.findByRole("heading", { name: "Supported by evidence" })
    expect(document.querySelector("[data-json]")).toBeNull()
    await user.click(screen.getByRole("button", { name: /What the agent receives/ }))
    expect(document.querySelector("[data-json]")?.textContent).toBe(JSON.stringify(r, null, 2))
    await user.click(screen.getByRole("button", { name: /Copy JSON/ }))
    expect(await navigator.clipboard.readText()).toBe(JSON.stringify(r, null, 2))
  })

  it("steps through the stage labels while the request runs", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let release: (r: Response) => void = () => {}
      const m = mockFetch(routes(result()))
      const original = m.fn.getMockImplementation()!
      m.fn.mockImplementation((input, init) => init?.method === "POST"
        ? new Promise<Response>((res) => { release = res }) : original(input, init))
      renderPage(<VerifyPage />)
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
      await user.type(await screen.findByRole("textbox", { name: "A sentence to check" }), CLAIM)
      await user.click(screen.getByRole("button", { name: "Check" }))
      expect(await screen.findByText("Finding concepts…")).toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(1500)
      expect(await screen.findByText("Reading evidence…")).toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(1500)
      expect(await screen.findByText("Judging…")).toBeInTheDocument()
      release(json(result()))
      expect(await screen.findByRole("heading", { name: "Supported by evidence" })).toBeInTheDocument()
    } finally { vi.useRealTimers() }
  })

  it("keeps the last 8 checks in localStorage and runs one again", async () => {
    const m = mockFetch(routes(result()))
    renderPage(<VerifyPage />)
    const user = userEvent.setup()
    const input = await screen.findByRole("textbox", { name: "A sentence to check" })
    for (let i = 1; i <= 9; i++) {
      await user.clear(input)
      await user.type(input, `claim ${i}`)
      await user.click(screen.getByRole("button", { name: "Check" }))
      await waitFor(() => expect(m.calls.filter((c) => c.method === "POST")).toHaveLength(i))
      await screen.findByText("claim " + i, { selector: "[data-history-item] span" })
    }
    const items = document.querySelectorAll("[data-history-item]")
    expect(items).toHaveLength(8)
    expect(items[0]).toHaveTextContent("claim 9")
    expect(readHistory().map((e) => e.text)).toEqual(Array.from({ length: 8 }, (_, i) => `claim ${9 - i}`))
    await user.click(screen.getByRole("button", { name: "Check again: claim 5" }))
    await waitFor(() => expect(m.calls.filter((c) => c.method === "POST")).toHaveLength(10))
    expect(document.querySelector("[data-history-item]")).toHaveTextContent("claim 5")
    await user.click(screen.getByRole("button", { name: "Clear" }))
    expect(document.querySelectorAll("[data-history-item]")).toHaveLength(0)
    expect(JSON.parse(localStorage.getItem(HISTORY_KEY)!)).toEqual([])
  })

  it("explains a 429 in plain words", async () => {
    mockFetch(routes(() => json({ error: "rate_limited", detail: "at most 10 claim checks a minute" }, 429, { "retry-after": "30" })))
    renderPage(<VerifyPage />)
    await ask()
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many checks. Wait a minute and try again.")
  })

  it("explains a 429 in Korean", async () => {
    setLang("ko", false)
    mockFetch(routes(() => json({ error: "rate_limited", detail: "x" }, 429)))
    renderPage(<VerifyPage />)
    const user = userEvent.setup()
    await user.type(await screen.findByRole("textbox", { name: "검증할 문장" }), CLAIM)
    await user.click(screen.getByRole("button", { name: "검증" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("검증 요청이 너무 많습니다. 1분 뒤 다시 시도하세요.")
  })

  it("offers the hanbit sentences only when the project has a hanbit source, and a chip runs the check", async () => {
    const hanbit = { sources: [{ name: "hanbit-docs", kind: "documents" }] }
    const m = mockFetch(routes(result(), { "GET /sources": hanbit }))
    renderPage(<VerifyPage />)
    await waitFor(() => expect(document.querySelectorAll("[data-example]")).toHaveLength(5))
    expect([...document.querySelectorAll("[data-example]")].map((c) => c.getAttribute("data-example")).sort())
      .toEqual(["contradicted", "contradicted", "not_found", "supported", "supported"])
    await userEvent.setup().click(document.querySelector("[data-example=supported]")!)
    await screen.findByRole("heading", { name: "Supported by evidence" })
    const body = JSON.parse(String(m.calls.find((c) => c.method === "POST")!.init?.body))
    expect(body.statement).toBe(CLAIM)
  })

  it("shows a hint instead of examples elsewhere", async () => {
    mockFetch(routes(result()))
    renderPage(<VerifyPage />)
    expect(await screen.findByText(/Add your documents and build the ontology/)).toBeInTheDocument()
    expect(document.querySelectorAll("[data-example]")).toHaveLength(0)
  })
})

describe("verify helpers", () => {
  it("emphasises the part of a quote that the sentence also says", () => {
    const segs = highlight("3억원 이상의 계약은 대표이사가 승인한다.", CLAIM)
    expect(segs.filter((s) => s.mark).map((s) => s.text).join("")).toContain("대표이사가 승인")
    expect(segs.map((s) => s.text).join("")).toBe("3억원 이상의 계약은 대표이사가 승인한다.")
    expect(highlight("Payment is due in 30 days", "payment terms").some((s) => s.mark)).toBe(true)
    expect(highlight("zzz", "abc").every((s) => !s.mark)).toBe(true)
  })

  it("shortens a fingerprint to 10 hex characters", () => {
    expect(fingerprint(SHA)).toBe("ab12cd34ef")
    expect(fingerprint(undefined)).toBe("")
  })

  it("ignores a broken history and survives missing storage", () => {
    localStorage.setItem(HISTORY_KEY, "{not json")
    expect(readHistory()).toEqual([])
    localStorage.setItem(HISTORY_KEY, JSON.stringify([{ text: "a", verdict: "nope", at: 1 }]))
    expect(readHistory()).toEqual([])
    const spy = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("denied") })
    expect(pushHistory([], { text: "x", verdict: "supported", at: 1 })).toHaveLength(1)
    spy.mockRestore()
  })
})

describe("TrustBadge", () => {
  it.each([
    ["confirmed", "Confirmed by a person", "사람이 확정"],
    ["table", "From a table", "표 데이터"],
    ["model_verified", "Model, quotes verified", "모델 추출·인용 확인"],
    ["model_unverified", "Model, unverified", "모델 추출·미확인"],
  ] as const)("labels %s in both languages", (status, en, ko) => {
    const { unmount } = renderPage(<TrustBadge status={status} />)
    expect(screen.getByText(en)).toHaveAttribute("class", expect.any(String))
    expect(document.querySelector(`[data-trust=${status}]`)).toHaveAttribute("data-variant", "chip")
    unmount()
    setLang("ko", false)
    renderPage(<TrustBadge status={status} />)
    expect(screen.getByText(ko)).toBeInTheDocument()
  })

  it("has a compact dot variant, a tooltip on focus and renders nothing for an unknown status", async () => {
    const { container, rerender } = renderPage(<TrustBadge status="confirmed" variant="dot" />)
    expect(document.querySelector("[data-trust=confirmed]")).toHaveAttribute("data-variant", "dot")
    await userEvent.setup().tab()
    expect(await screen.findByRole("tooltip")).toHaveTextContent("A person accepted this concept in review")
    rerender(<TrustBadge status={undefined} />)
    expect(container.querySelector("[data-trust]")).toBeNull()
  })
})

describe("Trust card", () => {
  const COUNTS = { total: 3, proposals: 0, axioms: 0, unaligned: 0, aliases: 0, objects: 0, logic: 0, stale_sources: 0, agent: 2,
                   definitions: 0, folds: 0 }
  const base = (extra: Record<string, unknown> = {}) => ({
    "GET /ontology": SUMMARY,
    "GET /ontology/trust": { revision: 3, total: 10, by_status: { confirmed: 2, table: 5, model_verified: 2, model_unverified: 1 } },
    "GET /review/pending-count": { pending: 3, counts: COUNTS, unapplied: 0, approvals: 4 },
    "GET /agent/usage": { days: 7, total: 12, ok: 11, by_tool: [], by_day: [], by_token: [] },
    "GET /sources/freshness": { sources: [], stale: 0, age_s: 0, cache_s: 0 },
    "GET /runs": { runs: [] }, "GET /exports": { exports: [] }, "GET /ontology/revisions": { revisions: [] },
    "GET /ontology/diff": { from: null, to: 3, classes: { added: [], removed: [], changed: [], totals: { added: 0, removed: 0, changed: 0 } },
                            axioms: { added: [], removed: [], changed: [], totals: { added: 0, removed: 0, changed: 0 } }, merges: [] },
    "GET /review": { items: [], total: 0, page: 1, size: 5, pages: 1, counts: COUNTS, unapplied: 0, status: "pending", category: null },
    ...extra,
  })

  it("stacks the concept counts by status and links the waiting work", async () => {
    mockFetch(base())
    renderPage(<OverviewDashboard ontology={SUMMARY as never} />)
    const card = await screen.findByRole("region", { name: "Trust" })
    await waitFor(() => expect(card.querySelector("[data-segment=table]")).toHaveAttribute("data-count", "5"))
    expect([...card.querySelectorAll("[data-segment]")].map((e) => e.getAttribute("data-segment")))
      .toEqual(["confirmed", "table", "model_verified", "model_unverified"])
    expect(card.querySelector("#ops-trust-bar")).toHaveAttribute("aria-label", expect.stringContaining("Confirmed by a person 2"))
    expect(card.querySelector("[data-status=table]")).toHaveTextContent("5")
    await waitFor(() => expect(card.querySelector("[data-stat=proposals]")).toHaveTextContent("2"))
    expect(card.querySelector("[data-stat=approvals]")).toHaveTextContent("4")
    expect(await within(card).findByText("12")).toBeInTheDocument()
    expect(within(card).getByRole("link", { name: /Agent proposals waiting/ })).toHaveAttribute("href", "/review?category=agent")
    expect(within(card).getByRole("link", { name: /Sealed approvals waiting/ })).toHaveAttribute("href", "/review?category=approvals")
    expect(within(card).getByRole("link", { name: /Check a claim/ })).toHaveAttribute("href", "/verify")
  })

  it("hides the agent calls when the caller may not read the usage", async () => {
    mockFetch(base({ "GET /agent/usage": () => json({ error: "forbidden", detail: "no" }, 403) }))
    renderPage(<OverviewDashboard ontology={SUMMARY as never} />)
    const card = await screen.findByRole("region", { name: "Trust" })
    await waitFor(() => expect(card.querySelector("[data-stat=proposals]")).toHaveTextContent("2"))
    expect(card.querySelector("[data-stat=calls]")).toBeNull()
  })
})

describe("navigation and Connect", () => {
  it("lists Check a claim right after Overview, in both languages", () => {
    expect(NAV.slice(0, 2).map((n) => n.id)).toEqual(["overview", "verify"])
    expect(NAV[1].path).toBe("/verify")
    expect(NAV[1].label).toBe("Check a claim")
    setLang("ko", false)
    expect(NAV[1].label).toBe("주장 검증")
  })

  it("lists the agent tools on the Connect page with a way to try them", async () => {
    mockFetch({ "GET /agent/tools": { tools: [], protocol: "x", mcp_path: "/mcp", rest_base: "/agent/v1" },
                "GET /agent/tokens": { tokens: [] }, "GET /agent/usage": { days: 30, total: 0, ok: 0, by_tool: [], by_day: [], by_token: [] },
                "GET /ontology/revisions": { revisions: [] } })
    renderPage(<Routes><Route path="*" element={<ConnectPage />} /></Routes>)
    const card = await screen.findByText("What agents get back")
    const section = card.closest("#connect-trust") as HTMLElement
    for (const name of ["verify_claim", "propose_claim", "report_conflict"]) {
      expect(section.querySelector(`[data-trust-tool=${name}]`)).toBeInTheDocument()
    }
    expect(within(section).getByRole("link", { name: /Try it/ })).toHaveAttribute("href", "/verify")
  })
})

describe("evidence markers in the explanation", () => {
  const cite = (id: string) => ({
    id, concept: "승인권자", quote: `인용 ${id}`, document: "규정.hwp", sha256: SHA, page: 1, verified: true, status: "model_verified" as const,
  })
  const flat = (parts: ReturnType<typeof explanationParts>) =>
    parts.map((p) => ("cite" in p ? `[${p.n}]` : p.text)).join("")

  it("numbers known ids by card order and strips unknown ones", () => {
    expect(flat(explanationParts("승인합니다 (E9).", ["E1"]))).toBe("승인합니다.")
    expect(flat(explanationParts("Approved (E7) by the CEO, see E3, E7 and E9.", ["E3", "E7"]))).toBe("Approved [2] by the CEO, see [1] [2].")
    expect(flat(explanationParts("No ids here, and NOTE3 stays.", ["E1"]))).toBe("No ids here, and NOTE3 stays.")
  })

  it("renders accessible markers that scroll to and flash the card", async () => {
    setLang("en")
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    mockFetch(routes(result({
      explanation: "Approved by the CEO (E7), not by the board (E9).",
      citations: [cite("E3"), cite("E7")],
    })))
    renderPage(<VerifyPage />)
    const user = await ask()
    const marker = await screen.findByRole("button", { name: "Evidence 2" })
    expect(marker).toHaveTextContent("2")
    expect(document.querySelector("[data-explanation]")).toHaveTextContent("Approved by the CEO 2, not by the board.")
    expect(document.querySelector("[data-explanation]")).not.toHaveTextContent("E9")
    const card = document.querySelector("[data-citation=E7]") as HTMLElement
    expect(card.querySelector("[data-citation-number]")).toHaveTextContent("2")
    await user.click(marker)
    expect(scroll).toHaveBeenCalledWith({ behavior: "smooth", block: "center" })
    expect(card).toHaveAttribute("data-flash")
    expect(card).toHaveFocus()
  })

  it("uses the Korean label", async () => {
    setLang("ko")
    mockFetch(routes(result({ explanation: "승인합니다 (E1).", citations: [cite("E1")] })))
    renderPage(<VerifyPage />)
    const user = userEvent.setup()
    await user.type(await screen.findByRole("textbox"), CLAIM)
    await user.click(screen.getByRole("button", { name: /확인|검증|Check/ }))
    expect(await screen.findByRole("button", { name: "근거 1" })).toBeInTheDocument()
    setLang("en")
  })
})
