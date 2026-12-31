import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { Route, Routes } from "react-router"
import { Toaster } from "sonner"

import { AppShell } from "@/components/app-shell"
import { CommandMenu } from "@/components/command-menu"
import { hubPath, isCurrent, NAV } from "@/components/nav"
import { setLang } from "@/i18n/core"
import { en } from "@/i18n/en"
import { koOps } from "@/i18n/ko.ops"
import type { Project, ReviewItem, Run } from "@/lib/api"
import { AuthContext, type Me } from "@/lib/auth"
import { ago, freshnessText, opsNotices } from "@/lib/ops"
import { ProjectContext } from "@/lib/project"
import OntologyPage from "@/pages/ontology"
import IndexPage from "@/pages/overview"
import ReviewPage from "@/pages/review"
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

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } })

const STATUS = {
  status: "ok", version: "0.2.0", kordoc_available: true, formats: FORMATS, service_url: "http://127.0.0.1:7880",
  providers: { chat_provider: "claude", chat_model: "m", embed_provider: "ollama", embed_model: "bge-m3", openai_base_url: "",
               chat: { name: "claude", model: "m", available: true, logged_in: true, detail: "", remedy: "", last_test: null } },
  checks: { backend: { status: "ok" }, postgres: { status: "ok" } }, doctor: "", upload_max_mb: 200,
}
const NOW = "2026-10-29T12:00:00Z"
const SUMMARY = {
  revision: 3, created_at: NOW, run_id: "r3", workspace: "ws", base_iri: "https://x/", sources: [],
  counts: { classes: 22, object_properties: 9, evidence: 41, documents: 2 }, alignment: {},
}
const DIFF = {
  from: 2, to: 3,
  classes: { added: [{ id: "concept-a", name: "신규", kind: "term" }], removed: [{ id: "concept-b", name: "계약금액", kind: "attribute" }],
             changed: [{ id: "term-c", name: "Contract", fields: ["definitions"] }], totals: { added: 1, removed: 1, changed: 1 } },
  axioms: { added: [], removed: [], changed: [], totals: { added: 0, removed: 0, changed: 0 } },
  merges: { added: [{ concept: "concept-b", concept_name: "계약금액", term: "term-c", term_name: "Contract" }], removed: [],
            totals: { added: 1, removed: 0 } },
  sources: { added: [], removed: [] }, counts_delta: { classes: -1 },
}
const COUNTS = (axioms: number) => ({ proposals: 0, axioms, unaligned: 1, aliases: 0, stale_sources: 1, definitions: 0, folds: 3, agent: 0, feedback: 0, total: axioms + 2 })
const item = (n: number): ReviewItem => ({
  id: `ax:c${n}`, category: "axioms",
  concept: { id: `c${n}`, node: `concept-c${n}`, name: `계약ID${n}`, kind: "attribute", source: "quick-docs", definition: "계약 식별자." },
  term: { id: "t1", node: "term-t1", name: "Contract" }, relation: "related", confidence: 0.93,
  rationale: "an identifier of the Contract table", suggested_action: "accept",
  evidence: [{ quote: "계약ID는 연도와 일련번호로", document: "계약관리규정", page: 2 }], decision: null,
})
const LISTING = (items: ReviewItem[], counts = COUNTS(items.length)) => ({
  revision: 3, counts, unapplied: 0, status: "pending", category: "axioms", page: 1, size: 20, total: items.length,
  pages: 1, items,
})
const FRESH = { sources: [
  { name: "quick", kind: "files", state: "fresh", stale: false, reasons: [], last_built_at: NOW },
  { name: "quick-docs", kind: "documents", state: "stale", stale: true, last_built_at: NOW,
    reasons: [{ kind: "files_added", count: 3, examples: [] }, { kind: "files_changed", count: 1, examples: [] }] },
], stale: 1, age_s: 0, cache_s: 60 }
const DECISION = (n: number, relation = "related") => ({
  id: n, kind: "alignment", subject_key: `c${n}`, decision: "accept", relation, payload: {}, note: "",
  decided_by: "local", decided_at: NOW, applied_revision: null,
})

function dashboardRoutes(over: Record<string, unknown> = {}) {
  return {
    "GET /status": STATUS, "GET /ontology": SUMMARY, "GET /ontology/diff": DIFF,
    "GET /ontology/revisions": { revisions: [{ revision: 3, run_kind: "apply", created_at: NOW, run_id: "r3", counts: {}, sources: [] }] },
    "GET /review": LISTING([item(1), item(2)]),
    "GET /review/pending-count": { pending: 4, counts: COUNTS(2), unapplied: 2 },
    "GET /sources/freshness": FRESH,
    "GET /runs": { runs: [{ id: "r3", kind: "apply", status: "succeeded", started_at: NOW, finished_at: NOW, error: null,
                            params: { applied_revision: 3 }, managed: true, steps: [], progress: {}, source: null }] },
    "GET /exports": { exports: [{ revision: 2, dir: "r0002", created_at: NOW, files: [], dirs: [] }] },
    "GET /sources": { sources: [] }, "GET /samples": [],
    "GET /contributors": { threshold: 20, total: 0, week: 0, people: [], areas: [], accounts: false, can_manage: false },
    ...over,
  }
}

describe("Overview (/)", () => {
  it("shows the first-run checklist while there is no snapshot", async () => {
    mockFetch(dashboardRoutes({ "GET /ontology": () => json({ error: "no_snapshot", detail: "none" }, 404) }))
    renderPage(<IndexPage />)
    expect(await screen.findByRole("heading", { name: "Get started", level: 1 })).toBeInTheDocument()
    expect(document.querySelectorAll("#checklist > li[data-step]")).toHaveLength(5)
    expect(document.getElementById("overview")).toBeNull()
  })

  it("shows the dashboard once a snapshot exists", async () => {
    mockFetch(dashboardRoutes())
    renderPage(<IndexPage />)
    await waitFor(() => expect(document.getElementById("index-loading")).toBeNull())  // the dashboard, not its skeleton
    expect(await screen.findByRole("heading", { name: "Overview", level: 1 })).toBeInTheDocument()
    expect(document.getElementById("checklist")).toBeNull()
    // the trust bar stays, the ontology, quality and activity cards are gone
    expect(await screen.findByRole("region", { name: "Trust" })).toBeInTheDocument()
    for (const gone of ["ops-ontology", "ops-delta", "ops-quality", "ops-activity"]) expect(document.getElementById(gone)).toBeNull()
    expect(document.getElementById("btn-check-claim")).toBeNull()
    // needs confirmation: counts and the top items with their actions
    const review = screen.getByRole("region", { name: "Needs your confirmation" })
    expect(await within(review).findByText("계약ID1")).toBeInTheDocument()
    expect(within(review).getAllByRole("button", { name: "Accept" })).toHaveLength(2)
    expect(review.querySelector("[data-category=axioms]")).toHaveAttribute("data-count", "2")
    // freshness in plain words, and the resume build
    const sources = screen.getByRole("region", { name: "Sources" })
    expect(await within(sources).findByText("3 files added, 1 changed")).toBeInTheDocument()
    // the build is the release strip's one action: neither the sources card nor a notice repeats it
    expect(within(sources).queryByRole("button")).toBeNull()
    expect(document.querySelectorAll("[data-notice-action=build]")).toHaveLength(0)
    expect(screen.getAllByRole("button", { name: /build/i })).toHaveLength(1)
    expect(document.getElementById("btn-release")).toHaveAttribute("data-action", "rebuild")
    // notices with the apply banner and the export notice
    expect(await screen.findByText("2 decisions not applied yet")).toBeInTheDocument()
    expect(screen.getByText("The latest export is revision 2, the ontology is at revision 3.")).toBeInTheDocument()
  })

  it("builds only the changed sources with resume", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(dashboardRoutes({ "POST /runs": { run_id: "r4" }, "GET /runs/r4": {
      id: "r4", kind: "build", status: "running", started_at: NOW, finished_at: null, error: null, params: {},
      managed: true, steps: [], progress: {}, source: null } }))
    renderPage(<IndexPage />)
    await waitFor(() => expect(document.getElementById("index-loading")).toBeNull())  // the dashboard, not its skeleton
    await user.click(await screen.findByRole("button", { name: "Rebuild changed" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/runs")).toBe(true))
    const body = JSON.parse(String(calls.find((c) => c.method === "POST" && c.path === "/runs")!.init?.body))
    expect(body).toEqual({ kind: "build", resume: true, sources: ["quick-docs"] })
  })
})

describe("Review page", () => {
  it("accepts with the chosen relation, shows the decision and undoes it", async () => {
    const user = userEvent.setup()
    let pending = 2
    const { calls } = mockFetch(dashboardRoutes({
      "GET /review/pending-count": () => ({ pending, counts: COUNTS(pending), unapplied: 2 - pending }),
      "POST /review/ax:c1/decision": (_u: string, init?: RequestInit) => {
        pending = 1
        const body = JSON.parse(String(init?.body))
        return { item: { ...item(1), decision: DECISION(1, body.relation) }, decision: DECISION(1, body.relation) }
      },
      "DELETE /review/ax:c1/decision": () => { pending = 2; return { removed: "ax:c1" } },
    }))
    renderPage(<><ReviewPage /><Toaster /></>, "/review?category=axioms")
    const card = (await screen.findByText("계약ID1")).closest<HTMLElement>("[data-review-item]")!
    expect(within(card).getByText("“계약ID는 연도와 일련번호로”")).toBeInTheDocument()
    expect(within(card).getByText(/계약관리규정 · p\. 2/)).toBeInTheDocument()
    expect(document.querySelector("[data-tab=axioms] [data-count]")).toHaveAttribute("data-count", "2")
    // choose "broader than", then accept
    await user.click(within(card).getByRole("combobox", { name: "Accept as" }))
    await user.click(await screen.findByRole("option", { name: "broader than" }))
    await user.click(within(card).getByRole("button", { name: "Accept" }))
    await waitFor(() => expect(card).toHaveAttribute("data-decided", "accept"))
    const post = calls.find((c) => c.method === "POST")!
    expect(post.path).toBe("/review/ax:c1/decision")
    expect(JSON.parse(String(post.init?.body))).toEqual({ decision: "accept", relation: "broader" })
    expect(within(card).getByText(/Accepted · broader than/)).toBeInTheDocument()
    expect(document.getElementById("review-live")).toHaveTextContent("Accepted 계약ID1")
    // the tab count follows the pending count
    await waitFor(() => expect(document.querySelector("[data-tab=axioms] [data-count]")).toHaveAttribute("data-count", "1"))
    expect(await screen.findByText("1 decision not applied yet")).toBeInTheDocument()
    await user.click(within(card).getByRole("button", { name: "Undo" }))
    await waitFor(() => expect(card).not.toHaveAttribute("data-decided"))
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/review/ax:c1/decision")).toBe(true)
    await waitFor(() => expect(document.querySelector("[data-tab=axioms] [data-count]")).toHaveAttribute("data-count", "2"))
  })

  it("stays on the category after its last item is decided, so the decision can be undone", async () => {
    const user = userEvent.setup()
    let pending = 1
    mockFetch(dashboardRoutes({
      "GET /review": (url: string) => LISTING(url.includes("category=axioms") ? [item(1)] : []),
      "GET /review/pending-count": () => ({ pending, counts: COUNTS(pending), unapplied: 1 - pending }),
      "POST /review/ax:c1/decision": () => {
        pending = 0
        return { item: { ...item(1), decision: DECISION(1) }, decision: DECISION(1) }
      },
    }))
    // no category in the URL: Relations is opened because it has something waiting
    renderPage(<><ReviewPage /><Toaster /></>, "/review")
    const card = (await screen.findByText("계약ID1")).closest<HTMLElement>("[data-review-item]")!
    await user.click(within(card).getByRole("button", { name: "Accept" }))
    await waitFor(() => expect(card).toHaveAttribute("data-decided", "accept"))
    await waitFor(() => expect(document.querySelector("[data-tab=axioms] [data-count]")).toHaveAttribute("data-count", "0"))
    // nothing waits there any more, yet the page did not move on: the card and its Undo stay
    expect(screen.getByRole("tab", { name: /Relations/ })).toHaveAttribute("aria-selected", "true")
    expect(within(card).getByRole("button", { name: "Undo" })).toBeInTheDocument()
  })

  it("keeps every category reachable when looking at decided items", async () => {
    mockFetch(dashboardRoutes({ "GET /review/pending-count": { pending: 3, counts: COUNTS(1), unapplied: 0 } }))
    renderPage(<ReviewPage />, "/review?category=axioms&status=decided")
    await waitFor(() => expect(screen.getAllByRole("tab").map((x) => x.getAttribute("data-tab")))
      .toEqual(expect.arrayContaining(["proposals", "aliases", "definitions"])))
  })

  it("moves with j/k and rejects with r", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(dashboardRoutes({
      "POST /review/ax:c2/decision": () => ({ item: item(2), decision: { ...DECISION(2), decision: "reject", relation: "none" } }),
    }))
    renderPage(<ReviewPage />, "/review?category=axioms")
    await screen.findByText("계약ID2")
    await user.keyboard("j")
    expect(document.querySelector("[data-review-item='ax:c2']")).toHaveAttribute("aria-current", "true")
    await user.keyboard("r")
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true))
    const post = calls.find((c) => c.method === "POST")!
    expect(post.path).toBe("/review/ax:c2/decision")
    expect(JSON.parse(String(post.init?.body))).toEqual({ decision: "reject" })
    await waitFor(() => expect(document.getElementById("review-live")).toHaveTextContent("Rejected 계약ID2"))
  })

  it("keeps the a/r shortcuts off for a role that may not decide", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(dashboardRoutes({}))
    const me = {
      auth: "accounts", authenticated: true, actor: "v@example.com", via: "session",
      user: { id: "u9", email: "v@example.com", name: "V", is_admin: false, created_at: "", disabled_at: null,
              last_login_at: null, has_password: true, active: true },
      is_admin: false, memberships: [], permissions: { main: ["project.read"] }, installation_permissions: [],
      magic_link_enabled: false, session_expires_at: null,
    } as unknown as Me
    const project = { id: "p1", slug: "main", name: "Main", permissions: ["project.read"], role: "viewer" } as unknown as Project
    renderPage(
      <AuthContext.Provider value={me}>
        <ProjectContext.Provider value={{ slug: "main", project, archived: false }}><ReviewPage /></ProjectContext.Provider>
      </AuthContext.Provider>, "/review?category=axioms")
    await screen.findByText("계약ID2")
    expect(screen.getByText("Keys: j/k move")).toBeInTheDocument()
    await user.keyboard("j")
    expect(document.querySelector("[data-review-item='ax:c2']")).toHaveAttribute("aria-current", "true")
    await user.keyboard("a")
    await user.keyboard("r")
    await new Promise((r) => setTimeout(r, 50))
    expect(calls.some((c) => c.method === "POST")).toBe(false)
  })

  it("applies the decisions and follows the run to the new revision", async () => {
    const user = userEvent.setup()
    let polls = 0
    const { calls } = mockFetch(dashboardRoutes({
      "GET /review/pending-count": { pending: 1, counts: COUNTS(1), unapplied: 1 },
      "POST /runs": { run_id: "ap1" },
      "GET /runs/ap1": () => {
        polls += 1
        const done = polls > 1
        return { id: "ap1", kind: "apply", status: done ? "succeeded" : "running", started_at: NOW,
                 finished_at: done ? NOW : null, error: null, params: done ? { applied_revision: 4 } : {},
                 managed: true, progress: {}, source: null,
                 steps: [{ name: "decisions", status: "succeeded", started_at: NOW, finished_at: NOW, detail: {} },
                         { name: "merge", status: done ? "succeeded" : "running", started_at: NOW, finished_at: null, detail: {} }] }
      },
    }))
    renderPage(<><ReviewPage /><Toaster /></>, "/review?category=axioms")
    const banner = await screen.findByRole("region", { name: "Apply decisions" })
    expect(banner).toHaveTextContent("No model calls, about a minute")
    await user.click(within(banner).getByRole("button", { name: "Apply" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/runs")).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.path === "/runs" && c.method === "POST")!.init?.body))).toEqual({ kind: "apply" })
    expect(await screen.findByText("Revision 4 written", {}, { timeout: 4000 })).toBeInTheDocument()
  })

  it("keeps the open category's tab even when it is empty, and every tab when nothing waits", async () => {
    const none = { proposals: 0, axioms: 0, unaligned: 0, aliases: 0, stale_sources: 0, definitions: 0, folds: 0, agent: 0, feedback: 0, total: 0 }
    mockFetch(dashboardRoutes({
      "GET /review": LISTING([], COUNTS(1)),
      "GET /review/pending-count": { pending: 3, counts: COUNTS(1), unapplied: 0 },
    }))
    const first = renderPage(<ReviewPage />, "/review?category=aliases")
    await waitFor(() => expect(screen.getAllByRole("tab").map((x) => x.getAttribute("data-tab"))).toEqual(
      ["axioms", "unaligned", "aliases", "stale_sources", "folds"]))
    expect(screen.getByRole("tab", { name: /Synonyms/ })).toHaveAttribute("aria-selected", "true")
    first.unmount()
    mockFetch(dashboardRoutes({
      "GET /review": LISTING([], none),
      "GET /review/pending-count": { pending: 0, counts: none, unapplied: 0 },
    }))
    renderPage(<ReviewPage />, "/review")
    await screen.findByText("Nothing to review")
    expect(screen.getAllByRole("tab")).toHaveLength(9)
  })

  it("accepts the high-confidence items of the page after a confirmation, and only those", async () => {
    const user = userEvent.setup()
    const low: ReviewItem = { ...item(2), confidence: 0.5 }
    const { calls } = mockFetch(dashboardRoutes({
      "GET /review": LISTING([item(1), low]),
      "POST /review/ax:c1/decision": () => ({ item: { ...item(1), decision: DECISION(1) }, decision: DECISION(1) }),
    }))
    renderPage(<><ReviewPage /><Toaster /></>, "/review?category=axioms")
    const button = await screen.findByRole("button", { name: /Accept high-confidence \(≥ 0\.90\)/ })
    expect(button).toHaveAttribute("data-count", "1")
    await user.click(button)
    // nothing is decided before the confirmation
    expect(calls.some((c) => c.method === "POST")).toBe(false)
    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent("Accept high-confidence items (1)?")
    await user.click(within(dialog).getByRole("button", { name: "Accept 1" }))
    expect(await screen.findByText("Accepted: 1")).toBeInTheDocument()
    const posts = calls.filter((c) => c.method === "POST")
    expect(posts.map((c) => c.path)).toEqual(["/review/ax:c1/decision"])
    expect(JSON.parse(String(posts[0].init?.body))).toEqual({ decision: "accept", relation: "related" })
    await waitFor(() => expect(document.querySelector("[data-review-item='ax:c1']")).toHaveAttribute("data-decided", "accept"))
    expect(document.querySelector("[data-review-item='ax:c2']")).not.toHaveAttribute("data-decided")
    // nothing confident is left on the page: the action is gone
    expect(screen.queryByRole("button", { name: /Accept high-confidence/ })).toBeNull()
  })

  it("lists automatic merges in a sixth tab and says when there was nothing to apply", async () => {
    const user = userEvent.setup()
    const fold: ReviewItem = { ...item(9), id: "fold:c9", category: "folds", relation: "same" }
    let polls = 0
    mockFetch(dashboardRoutes({
      "GET /review": (url: string) => (url.includes("category=folds") ? LISTING([fold]) : LISTING([item(1)])),
      "GET /review/pending-count": { pending: 3, counts: COUNTS(1), unapplied: 1 },
      "POST /runs": { run_id: "ap2" },
      "GET /runs/ap2": () => {
        polls += 1
        return { id: "ap2", kind: "apply", status: "succeeded", started_at: NOW, finished_at: NOW, error: null,
                 params: { applied_revision: 3 }, managed: true, progress: {}, source: null,
                 steps: [{ name: "decisions", status: "succeeded", started_at: NOW, finished_at: NOW, detail: {} },
                         { name: "merge", status: "skipped", started_at: null, finished_at: null, detail: {} },
                         { name: "snapshot", status: "skipped", started_at: null, finished_at: null, detail: {} }] }
      },
    }))
    renderPage(<><ReviewPage /><Toaster /></>, "/review")
    // categories with nothing waiting step aside once the counts are known (the open one stays)
    await waitFor(() => expect(screen.getAllByRole("tab").map((x) => x.getAttribute("data-tab"))).toEqual(
      ["axioms", "unaligned", "stale_sources", "folds"]))
    await waitFor(() => expect(screen.getByRole("tab", { name: /Merged/ })).toHaveTextContent("3"))
    // no category in the URL: the first waiting one with items, never the merges
    expect(screen.getByRole("tab", { name: /Relations/ })).toHaveAttribute("aria-selected", "true")
    await user.click(screen.getByRole("tab", { name: /Merged/ }))
    expect(await screen.findByText("계약ID9")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Apply" }))
    expect(await screen.findByText("Nothing to apply: revision 3 is current", {}, { timeout: 4000 })).toBeInTheDocument()
    expect(polls).toBeGreaterThan(0)
  })

  it("drafts, edits and saves the definition of a concept that has none", async () => {
    const user = userEvent.setup()
    const df: ReviewItem = {
      id: "df:c9", category: "definitions",
      concept: { id: "c9", node: "concept-c9", name: "실주", kind: "entity", source: "docs", definition: "Glossary term 실주." },
      term: null, relation: null, confidence: null, rationale: "", suggested_action: "accept", evidence: [], decision: null,
    }
    const saved = { ...DECISION(9), kind: "definition", relation: null, payload: { text: "입찰에 참여했지만 낙찰받지 못한 것." } }
    const { calls } = mockFetch(dashboardRoutes({
      "GET /review": { ...LISTING([df]), category: "definitions" },
      "POST /review/df:c9/draft": { item: "df:c9", text: "입찰에 참여했지만 낙찰받지 못함.", grounded: false, provider: "claude", model: "sonnet" },
      "POST /review/df:c9/decision": () => ({ item: { ...df, decision: saved }, decision: saved }),
    }))
    renderPage(<ReviewPage />, "/review?category=definitions")
    const box = await screen.findByRole("textbox", { name: "Definition of 실주" })
    const card = box.closest<HTMLElement>("[data-review-item]")!
    const save = within(card).getByRole("button", { name: "Save definition" })
    expect(save).toBeDisabled()
    await user.click(within(card).getByRole("button", { name: "Draft with the model" }))
    await waitFor(() => expect(box).toHaveValue("입찰에 참여했지만 낙찰받지 못함."))
    expect(card.querySelector("[data-ungrounded]")).not.toBeNull()
    expect(within(card).getByText(/Drafted by sonnet/)).toBeInTheDocument()
    await user.clear(box)
    await user.type(box, "입찰에 참여했지만 낙찰받지 못한 것.")
    await user.click(save)
    await waitFor(() => expect(card).toHaveAttribute("data-decided", "accept"))
    const body = JSON.parse(String(calls.find((c) => c.method === "POST" && c.url.includes("/decision"))!.init?.body))
    expect(body).toEqual({ decision: "accept", text: "입찰에 참여했지만 낙찰받지 못한 것.", drafted: true })
    expect(card.querySelector("[data-saved-definition]")).toHaveTextContent("입찰에 참여했지만 낙찰받지 못한 것.")
    expect(within(card).queryByRole("textbox")).toBeNull()
  })

  it("shows the empty state with the last-checked time", async () => {
    mockFetch(dashboardRoutes({
      "GET /review": LISTING([], { proposals: 0, axioms: 0, unaligned: 0, aliases: 0, stale_sources: 0, definitions: 0, folds: 0, agent: 0, feedback: 0, total: 0 }),
      "GET /review/pending-count": { pending: 0, counts: { proposals: 0, axioms: 0, unaligned: 0, aliases: 0, stale_sources: 0, folds: 0, total: 0 }, unapplied: 0 },
    }))
    renderPage(<ReviewPage />, "/review")
    expect(await screen.findByText("Nothing to review")).toBeInTheDocument()
    expect(screen.getByText(/^Last checked /)).toBeInTheDocument()
    expect(document.getElementById("apply-banner")).toBeNull()
  })
})

describe("Overview: release readiness, trust links, review pills", () => {
  const TRUST = { total: 22, by_status: { confirmed: 2, table: 9, model_verified: 8, model_unverified: 3 } }
  const SNAPSHOT = { ...SUMMARY, sources: [{ name: "quick", kind: "structured" }, { name: "quick-docs", kind: "documents" }] }
  const ready = async () => {
    await waitFor(() => expect(document.getElementById("index-loading")).toBeNull())
    return screen.findByRole("region", { name: "Release readiness" })
  }

  it("shows the revision, counts and freshness, and rebuilds the changed sources in one click", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(dashboardRoutes({ "GET /ontology": SNAPSHOT, "POST /runs": { run_id: "r4" }, "GET /runs/r4": {
      id: "r4", kind: "build", status: "running", started_at: NOW, finished_at: null, error: null, params: {},
      managed: true, steps: [], progress: {}, source: null } }))
    renderPage(<IndexPage />)
    const strip = await ready()
    expect(strip).toHaveAttribute("data-state", "stale")
    expect(within(strip).getByText("r3")).toBeInTheDocument()
    expect(within(strip).getByText("22 concepts")).toBeInTheDocument()
    expect(within(strip).getByText("2 sources")).toBeInTheDocument()
    expect(within(strip).getByText("1 source changed")).toBeInTheDocument()
    expect(within(strip).getByRole("link", { name: "Ontology" })).toHaveAttribute("href", "/ontology")
    await user.click(within(strip).getByRole("button", { name: "Rebuild changed" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/runs")).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.method === "POST" && c.path === "/runs")!.init?.body)))
      .toEqual({ kind: "build", resume: true, sources: ["quick-docs"] })
  })

  it("offers a full build when every source is up to date", async () => {
    const user = userEvent.setup()
    const fresh = { ...FRESH, stale: 0, sources: [FRESH.sources[0]] }
    const { calls } = mockFetch(dashboardRoutes({ "GET /sources/freshness": fresh, "POST /runs": { run_id: "r4" } }))
    renderPage(<IndexPage />)
    const strip = await ready()
    expect(strip).toHaveAttribute("data-state", "ready")
    expect(within(strip).getByText("Up to date")).toBeInTheDocument()
    await user.click(within(strip).getByRole("button", { name: "Build ontology" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/runs")).toBe(true))
    expect(JSON.parse(String(calls.find((c) => c.method === "POST" && c.path === "/runs")!.init?.body))).toEqual({ kind: "build" })
  })

  it("points at the live run while one is active", async () => {
    const running = { id: "r9", kind: "build", status: "running", started_at: NOW, finished_at: null, error: null,
                      params: {}, managed: true, steps: [], progress: {}, source: null }
    mockFetch(dashboardRoutes({ "GET /runs": { runs: [running] }, "GET /runs/r9": running }))
    renderPage(<IndexPage />)
    const strip = await ready()
    expect(strip).toHaveAttribute("data-state", "running")
    expect(within(strip).getByText("Build running")).toBeInTheDocument()
    expect(within(strip).getByRole("button", { name: "View live run" })).toBeEnabled()
    expect(within(strip).queryByRole("button", { name: "Rebuild changed" })).toBeNull()
  })

  it("links each trust legend row to the catalog filtered by that status", async () => {
    mockFetch(dashboardRoutes({ "GET /ontology/trust": TRUST }))
    renderPage(<IndexPage />)
    await ready()
    await waitFor(() => expect(document.querySelectorAll("#ops-trust-legend a")).toHaveLength(4))
    expect([...document.querySelectorAll("#ops-trust-legend a")].map((a) => a.getAttribute("href"))).toEqual([
      "/ontology?status=confirmed", "/ontology?status=table", "/ontology?status=model_verified",
      "/ontology?status=model_unverified"])
    expect(screen.getByRole("link", { name: "Filter ontology by Model, unverified: 3" })).toBeInTheDocument()
  })

  it("hides the empty review categories next to the ones that wait, and shows all when none does", async () => {
    mockFetch(dashboardRoutes())
    const { unmount } = renderPage(<IndexPage />)
    await ready()
    await waitFor(() => expect(document.querySelector("#ops-review-counts [data-category]")).not.toBeNull())
    const shown = () => [...document.querySelectorAll("#ops-review-counts [data-category]")]
    expect(shown().every((el) => el.getAttribute("data-count") !== "0")).toBe(true)
    expect(document.querySelector("#ops-review-counts [data-category=proposals]")).toBeNull()
    expect(document.querySelector("#ops-review-counts [data-category=axioms]")).toHaveAttribute("data-count", "2")
    unmount()
    const none = { proposals: 0, axioms: 0, unaligned: 0, aliases: 0, stale_sources: 0, definitions: 0, folds: 0, agent: 0, feedback: 0, total: 0 }
    mockFetch(dashboardRoutes({ "GET /review": LISTING([], none), "GET /review/pending-count": { pending: 0, counts: none, unapplied: 0 } }))
    renderPage(<IndexPage />)
    await ready()
    await waitFor(() => expect(document.querySelector("#ops-review-counts [data-category=proposals]")).toHaveAttribute("data-count", "0"))
    expect(shown().length).toBeGreaterThan(3)
  })
})

describe("Overview fixes", () => {
  it("puts the notices first and acts on the top items in place", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(dashboardRoutes({
      "POST /review/ax:c1/decision": () => ({ item: { ...item(1), decision: DECISION(1) }, decision: DECISION(1) }),
    }))
    renderPage(<IndexPage />)
    await waitFor(() => expect(document.getElementById("index-loading")).toBeNull())  // the dashboard, not its skeleton
    const review = await screen.findByRole("region", { name: "Needs your confirmation" })
    const ids = [...document.querySelectorAll("#overview > [id^=ops-]")].map((e) => e.id)
    expect(ids).toEqual(["ops-notices", "ops-trust", "ops-contrib", "ops-review", "ops-sources"])
    const card = (await within(review).findByText("계약ID1")).closest<HTMLElement>("[data-review-item]")!
    expect(within(card).getByRole("button", { name: "Accept" })).toHaveAttribute("title", "Accept as “related to”")
    await user.click(within(card).getByRole("button", { name: "Accept" }))
    await waitFor(() => expect(card).toHaveAttribute("data-decided", "accept"))
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body))).toEqual({ decision: "accept", relation: "related" })
  })

  it("says when another run blocks the apply", async () => {
    const user = userEvent.setup()
    mockFetch(dashboardRoutes({
      "POST /runs": () => json({ error: "busy", detail: "a build is running" }, 409),
    }))
    renderPage(<><IndexPage /><Toaster /></>)
    await user.click(await screen.findByRole("button", { name: "Apply" }))
    expect(await screen.findByText("Another run is active: try again when it ends.")).toBeInTheDocument()
  })

  it("says nothing about age when every source is confirmed unchanged", () => {
    const now = new Date(NOW).getTime() + 30 * 86_400_000
    const run: Run = { id: "b", kind: "build", status: "succeeded", started_at: NOW, finished_at: NOW, error: null,
                       params: {}, managed: true, steps: [], progress: {}, source: null }
    const fresh = [{ name: "quick", kind: "files", state: "fresh", stale: false, reasons: [], last_built_at: NOW },
                   { name: "docs", kind: "documents", state: "fresh", stale: false, reasons: [], last_built_at: NOW }]
    expect(opsNotices({ runs: [run], freshness: fresh, now })).toEqual([])
    expect(opsNotices({ runs: [run], freshness: [], now })).toEqual([])
    expect(ago(NOW, new Date(NOW).getTime() + 86_400_000)).toBe("1 day ago")
  })

  it("warns about an old read only where the check cannot vouch for the data", () => {
    const day = 86_400_000
    const now = new Date(NOW).getTime() + 9 * day
    const older = new Date(new Date(NOW).getTime() - 3 * day).toISOString()
    const db = { name: "crm", kind: "database", state: "fresh", stale: false, reasons: [], last_built_at: NOW }
    const files = { name: "quick", kind: "files", state: "fresh", stale: false, reasons: [], last_built_at: older }
    const [n] = opsNotices({ freshness: [files, db], now })
    // the age is the named source's own read time (the one its row shows), not the last run's
    expect(n).toMatchObject({ id: "old-read", tone: "info",
      text: "crm was last read 9 days ago. A database source is checked by its schema only, so its rows may have changed since." })
    expect(n.action).toBeUndefined()
    const unknown = { name: "nas", kind: "documents", state: "unknown", stale: null, reasons: [], error: "OSError", last_built_at: older }
    expect(opsNotices({ freshness: [db, unknown], now })[0].text)
      .toBe("nas was last read 12 days ago. It could not be checked for changes just now.")
    // younger than a week: nothing
    expect(opsNotices({ freshness: [db], now: new Date(NOW).getTime() + 6 * day })).toEqual([])
    // a database whose schema did change is the stale notice's business
    expect(opsNotices({ freshness: [{ ...db, state: "stale", stale: true, reasons: [{ kind: "schema_changed", count: 0, examples: [] }] }], now })
      .map((x) => x.id)).toEqual(["stale"])
  })
})

describe("Revision changes, paging, labels", () => {
  it("lists merges taken apart and names the change kind for readers", async () => {
    const split = { ...DIFF,
      merges: { added: [], removed: [{ concept: "concept-b", concept_name: "계약", term: "term-c", term_name: "Contract" }],
                totals: { added: 0, removed: 1 } },
      axioms: { added: [], removed: [{ subject: "concept-b", kind: "related", object: "term-c", source: "alignment",
                                       subject_name: "계약", object_name: "Contract" }], changed: [],
                totals: { added: 0, removed: 1, changed: 0 } } }
    mockFetch({ "GET /ontology": SUMMARY, "GET /ontology/revisions": { revisions: [] }, "GET /ontology/diff": split })
    renderPage(<OntologyPage />, "/ontology?changed=1")
    await waitFor(() => expect(document.querySelector("[data-changes=splits]")).not.toBeNull())
    const group = document.querySelector<HTMLElement>("[data-changes=splits]")!
    expect(group).toHaveTextContent("Split")
    expect(group).toHaveTextContent("계약taken apart from Contract")
    expect(document.querySelector("[data-changes=axioms] li")).toHaveTextContent("removed:")
  })

  it("clamps a page past the end to the last page without an empty state in between", async () => {
    const seen: string[] = []
    const observer = new MutationObserver(() => {
      if (document.body.textContent?.includes("Nothing to review")) seen.push("empty")
    })
    observer.observe(document.body, { childList: true, subtree: true, characterData: true })
    const { calls } = mockFetch(dashboardRoutes({
      "GET /review": (url: string) => (url.includes("page=9") ? { ...LISTING([]), page: 9, pages: 3, total: 41 }
        : { ...LISTING([item(41)]), page: 3, pages: 3, total: 41 }),
    }))
    renderPage(<ReviewPage />, "/review?category=axioms&page=9")
    expect(await screen.findByText("계약ID41")).toBeInTheDocument()
    observer.disconnect()
    expect(calls.filter((c) => c.path === "/review").length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText("Page 3 of 3")).toBeInTheDocument()
    expect(seen).toEqual([])
  })

  it("clamps a page past the end to page 1 when there is one page", async () => {
    const { calls } = mockFetch(dashboardRoutes({
      "GET /review": (url: string) => (url.includes("page=9") ? { ...LISTING([]), page: 9, pages: 1 } : LISTING([item(1)])),
    }))
    renderPage(<ReviewPage />, "/review?category=axioms&page=9")
    expect(await screen.findByText("계약ID1")).toBeInTheDocument()
    expect(calls.filter((c) => c.path === "/review").length).toBeGreaterThanOrEqual(2)
    expect(screen.queryByText("Nothing to review")).toBeNull()
  })

  it("names an unaligned concept's action Keep separate (독립 유지)", async () => {
    const un: ReviewItem = { ...item(5), id: "un:c5", category: "unaligned", relation: null, term: null, suggested_action: "acknowledge" }
    mockFetch(dashboardRoutes({ "GET /review": LISTING([un]) }))
    setLang("ko", false)
    renderPage(<ReviewPage />, "/review?category=unaligned")
    expect(await screen.findByRole("button", { name: "독립 유지" })).toBeInTheDocument()
  })

  it("calls the unaligned decision Keep separate everywhere, with no Acknowledge key or text", async () => {
    const kept = { ...DECISION(5), kind: "concept", decision: "acknowledge", relation: null }
    const un: ReviewItem = { ...item(5), id: "un:c5", category: "unaligned", relation: null, term: null,
                             suggested_action: "acknowledge", decision: kept as never }
    mockFetch(dashboardRoutes({ "GET /review": LISTING([un]) }))
    renderPage(<ReviewPage />, "/review?category=unaligned&status=decided")
    const badge = await waitFor(() => {
      const el = document.querySelector<HTMLElement>("[data-decision=acknowledge]")
      expect(el).not.toBeNull()
      return el!
    })
    expect(badge).toHaveTextContent("Kept separate")
    expect(document.getElementById("review-help")).toHaveTextContent("Keep separate")
    expect(Object.keys(en).filter((k) => k.includes("acknowledge"))).toEqual([])
    expect(Object.values(en).filter((v) => /acknowledg/i.test(v))).toEqual([])
  })

  it("puts no Korean particle right after a number or a name in the ops strings", () => {
    const particle = /\}[”"]?(?:\(으\))?(?:은|는|이|가|을|를|에서|에|의|로|으로|와|과|도|만)(?=$|[\s.,:;)(·])/
    expect(Object.entries(koOps).filter(([, v]) => particle.test(v)).map(([k]) => k)).toEqual([])
  })

  it("reads applied decisions in Korean without particles after numbers", async () => {
    setLang("ko", false)
    const applied = { ...DECISION(1), applied_revision: 3 }
    mockFetch(dashboardRoutes({ "GET /review": LISTING([{ ...item(1), decision: applied as never }]) }))
    renderPage(<IndexPage />)
    await waitFor(() => expect(document.querySelector("#ops-review-top [data-decision=accept]")).toHaveTextContent("리비전 3 적용"))
  })

  it("names the changed fields of a class in words", async () => {
    const diff = { ...DIFF, classes: { ...DIFF.classes, changed: [{ id: "term-c", name: "Contract", fields: ["definitions", "synonyms", "odd"] }] } }
    mockFetch({ "GET /ontology": SUMMARY, "GET /ontology/revisions": { revisions: [] }, "GET /ontology/diff": diff })
    const { unmount } = renderPage(<OntologyPage />, "/ontology?changed=1")
    await waitFor(() => expect(document.querySelector("[data-changes=changed]")).toHaveTextContent("changed: definitions, synonyms, odd"))
    unmount()
    setLang("ko", false)
    renderPage(<OntologyPage />, "/ontology?changed=1")
    await waitFor(() => expect(document.querySelector("[data-changes=changed]")).toHaveTextContent("바뀐 항목: 정의, 동의어, odd"))
  })

  it("keeps the age out of the notices when the sources are confirmed unchanged, and says what each time measures", async () => {
    const old = new Date(Date.now() - 9 * 86_400_000).toISOString()
    const fresh = { ...FRESH, stale: 0, sources: [
      { name: "quick", kind: "files", state: "fresh", stale: false, reasons: [], last_built_at: old },
      { name: "quick-docs", kind: "documents", state: "fresh", stale: false, reasons: [], last_built_at: old }] }
    mockFetch(dashboardRoutes({
      "GET /sources/freshness": fresh,
      "GET /runs": { runs: [{ id: "b1", kind: "build", status: "succeeded", started_at: old, finished_at: old, error: null,
                              params: {}, managed: true, steps: [], progress: {}, source: null }] },
    }))
    renderPage(<IndexPage />)
    const list = await waitFor(() => {
      const el = document.getElementById("ops-freshness")
      expect(el).not.toBeNull()
      return el!
    })
    await waitFor(() => expect(list).toHaveTextContent("last read 9 days ago"))
    expect(list).not.toHaveTextContent("last built")
    expect(document.querySelector("[data-notice=old-read]")).toBeNull()
    expect(document.getElementById("btn-release")).not.toBeNull()
  })

  it("shows the old-read notice for a database source without a button", async () => {
    const old = new Date(Date.now() - 9 * 86_400_000).toISOString()
    mockFetch(dashboardRoutes({
      "GET /sources/freshness": { ...FRESH, stale: 0, sources: [
        { name: "crm", kind: "database", state: "fresh", stale: false, reasons: [], last_built_at: old }] },
    }))
    renderPage(<IndexPage />)
    const row = await waitFor(() => {
      const el = document.querySelector<HTMLElement>("[data-notice=old-read]")
      expect(el).not.toBeNull()
      return el!
    })
    expect(row).toHaveTextContent(/crm was last read \d+ days ago\. A database source is checked by its schema only/)
    expect(within(row).queryByRole("button")).toBeNull()
  })

  it("offers the setup guide in the command menu", async () => {
    const user = userEvent.setup()
    renderPage(<CommandMenu />)
    await user.keyboard("{Control>}k{/Control}")
    expect(await screen.findByText("Setup guide (first-run checklist)")).toBeInTheDocument()
  })
})

describe("Command menu", () => {
  it("says it is searching while the concept matches are on their way", async () => {
    const user = userEvent.setup()
    const { fn } = mockFetch(dashboardRoutes())
    const plain = fn.getMockImplementation()!
    fn.mockImplementation((url: RequestInfo | URL, init?: RequestInit) =>
      String(url).includes("/ontology/concepts") ? new Promise<Response>(() => {}) : plain(url, init))
    renderPage(<CommandMenu />)
    await user.keyboard("{Control>}k{/Control}")
    await user.type(await screen.findByRole("combobox"), "contract")
    expect(await screen.findByText("Searching concepts…", {}, { timeout: 3000 })).toHaveAttribute("role", "status")
    // the catalogue search stays on offer meanwhile
    expect(screen.getByText(/contract/, { selector: "[cmdk-item] span" })).toBeInTheDocument()
  })
})

describe("Navigation", () => {
  it("opens the Governance sections inside the hub, so its tabs stay in view", () => {
    expect(["/members", "/audit", "/settings", "/status", "/setup"].map(hubPath)).toEqual([
      "/governance?tab=members", "/governance?tab=audit", "/governance?tab=settings",
      "/governance?tab=status", "/governance?tab=setup"])
    expect(hubPath("/graph")).toBe("/graph")
  })

  it("has exactly eight tabs: Overview, Sources, Ontology, Review, Workbench, Evaluation, Agents, Governance", () => {
    expect(NAV.map((n) => [n.id, n.path])).toEqual([
      ["overview", "/"], ["sources", "/sources"], ["ontology", "/ontology"], ["review", "/review"],
      ["playground", "/playground"], ["eval", "/eval"], ["connect", "/connect"], ["governance", "/governance"],
    ])
    expect(NAV.map((n) => n.label)).toEqual(["Overview", "Sources", "Ontology", "Review", "Workbench", "Evaluation", "Agents", "Governance"])
    setLang("ko", false)
    expect(NAV.map((n) => n.label)).toEqual(["개요", "소스", "온톨로지", "검토", "워크벤치", "평가", "에이전트", "거버넌스"])
    // the graph is a view of the ontology; members, audit, settings, status and setup sit under Governance
    expect(isCurrent(NAV[2], "/graph")).toBe(true)
    for (const path of ["/members", "/audit", "/settings", "/status", "/setup"]) expect(isCurrent(NAV[7], path)).toBe(true)
  })

  it("renders those eight entries in the left sidebar", async () => {
    mockFetch(dashboardRoutes())
    renderPage(<Routes><Route element={<AppShell />}><Route index element={<p>x</p>} /></Route></Routes>)
    await screen.findByText("4", { selector: "#review-badge" })
    const nav = [...document.querySelectorAll("[data-nav]")].map((e) => e.getAttribute("data-nav"))
    expect(nav).toEqual(["overview", "sources", "ontology", "review", "playground", "eval", "connect", "governance"])
    expect(document.querySelectorAll("[data-sidebar=group] [data-nav]")).toHaveLength(8)
    expect(document.getElementById("app-tabs")).toBeNull()
    expect(document.querySelector("[data-sidebar=group] [data-nav=overview]")).toHaveAttribute("aria-current", "page")
  })

  it("badges Review with the pending count", async () => {
    mockFetch(dashboardRoutes())
    renderPage(<Routes><Route element={<AppShell />}><Route index element={<p>x</p>} /></Route></Routes>)
    const badge = await screen.findByText("4", { selector: "#review-badge" })
    expect(badge).toHaveAttribute("data-count", "4")
    expect(screen.getByRole("link", { name: /Review\s*\(4 to review\)/ })).toHaveAttribute("href", "/review")
    expect(document.querySelector("a[data-nav=home]")).toBeNull()
  })
})

describe("Ontology page: revisions and changes", () => {
  const REVISIONS = { revisions: [
    { revision: 3, run_kind: "apply", created_at: NOW, run_id: "r3", counts: {}, sources: [] },
    { revision: 2, run_kind: "build", created_at: NOW, run_id: "r2", counts: {}, sources: [] },
  ] }

  it("lists what changed in the latest revision", async () => {
    const { calls } = mockFetch({ "GET /ontology": SUMMARY, "GET /ontology/revisions": REVISIONS, "GET /ontology/diff": DIFF })
    renderPage(<OntologyPage />, "/ontology?changed=1")
    const changes = await screen.findByText("Changes from revision 2 to 3")
    expect(changes).toBeInTheDocument()
    expect(document.querySelector("[data-changes=added] [data-concept=concept-a]")).toHaveTextContent("신규")
    expect(document.querySelector("[data-changes=changed]")).toHaveTextContent("changed: definitions")
    expect(document.querySelector("[data-changes=removed]")).toHaveTextContent("계약금액")
    expect(document.querySelector("[data-changes=merges]")).toHaveTextContent("Same as → Contract")
    expect(document.querySelector("#ontology-views [data-view=changes]")).toHaveAttribute("aria-current", "page")
    expect(calls.some((c) => c.path === "/ontology/concepts")).toBe(false)
  })

  it("switches views in an underline strip that shares the revision selector, Graph being a link", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "GET /ontology": SUMMARY, "GET /ontology/revisions": REVISIONS, "GET /ontology/diff": DIFF,
      "GET /ontology/concepts": { revision: 3, total: 0, page: 1, size: 30, pages: 1, items: [] },
      "GET /ontology/quality": { revision: 3, concepts: 0, checks: [] }, "GET /exports": { exports: [] },
    })
    renderPage(<OntologyPage />, "/ontology")
    const strip = await screen.findByRole("navigation", { name: "Ontology views" })
    expect([...strip.querySelectorAll("[data-view]")].map((el) => el.textContent))
      .toEqual(["Catalog", "Graph", "Changes", "Quality", "Exports"])
    expect(strip.querySelector("[data-view=catalog]")).toHaveAttribute("aria-current", "page")
    expect(strip.querySelector("a[data-view=graph]")).toHaveAttribute("href", "/graph")
    expect(document.getElementById("revision-bar")).toContainElement(document.getElementById("revision-select"))
    await user.click(within(strip).getByRole("button", { name: "Changes" }))
    await screen.findByText("Changes from revision 2 to 3")
    expect(document.getElementById("concept-search")).toBeNull()
    await user.click(within(strip).getByRole("button", { name: "Quality" }))
    await waitFor(() => expect(document.getElementById("ontology-quality")).not.toBeNull())
    await user.click(within(strip).getByRole("button", { name: "Exports" }))
    expect(await screen.findByText("No exports yet")).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/exports")).toBe(true)
    await user.click(within(strip).getByRole("button", { name: "Catalog" }))
    await waitFor(() => expect(document.getElementById("concept-search")).not.toBeNull())
  })

  it("compares any earlier revision with the shown one (From / To)", async () => {
    const { calls } = mockFetch({ "GET /ontology": SUMMARY, "GET /ontology/revisions": REVISIONS, "GET /ontology/diff": DIFF })
    const { unmount } = renderPage(<OntologyPage />, "/ontology?view=changes&from=2")
    await screen.findByText("Changes from revision 2 to 3")
    const diff = calls.find((c) => c.path === "/ontology/diff")!
    const sp = new URL(diff.url, "http://x").searchParams
    expect([sp.get("from"), sp.get("to")]).toEqual(["2", "3"])
    expect(screen.getByRole("combobox", { name: "From" })).toHaveTextContent("r2")
    expect(screen.getByRole("combobox", { name: "To" })).toHaveTextContent("r3 (latest)")
    unmount()
    // without ?from the previous revision is compared, and the same revision twice is refused
    renderPage(<OntologyPage />, "/ontology?view=changes")
    expect(await screen.findByRole("combobox", { name: "From" })).toHaveTextContent("Previous revision")
  })

  it("refuses to compare a revision with itself", async () => {
    const { calls } = mockFetch({ "GET /ontology": SUMMARY, "GET /ontology/revisions": REVISIONS, "GET /ontology/diff": DIFF })
    renderPage(<OntologyPage />, "/ontology?view=changes&from=3")
    expect(await screen.findByText("Select two different revisions to compare changes.")).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/ontology/diff")).toBe(false)
  })

  it("filters the catalog by source and trust status through the URL and clears them", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch({
      "GET /ontology": { ...SUMMARY, sources: [{ name: "quick", kind: "structured" }, { name: "quick-docs", kind: "documents" }] },
      "GET /ontology/revisions": REVISIONS,
      "GET /ontology/concepts": { revision: 3, total: 1, page: 1, size: 30, pages: 1, items: [{
        id: "term-c", name: "Contract (ontology_src_guide__quick.public.contracts)", kind: "term", origin: "structured",
        source: "quick", definition: "", synonyms: [], merged_concepts: [], folded_into: null, enriched_by: "",
        evidence_count: 0, alignment: { counts: {}, best: null }, status: "table" }] },
    })
    renderPage(<OntologyPage />, "/ontology?source=quick&status=table")
    const row = await waitFor(() => {
      const el = document.querySelector<HTMLElement>("[data-concept=term-c]")
      expect(el).not.toBeNull()
      return el!
    })
    // the heading is the name; the table it comes from is a quiet mono tag
    expect(row.querySelector("[data-concept-title]")).toHaveTextContent(/^Contract$/)
    expect(row.querySelector("[data-table-tag]")).toHaveTextContent("public.contracts")
    const first = new URL(calls.find((c) => c.path === "/ontology/concepts")!.url, "http://x").searchParams
    expect([first.get("source"), first.get("status")]).toEqual(["quick", "table"])
    expect(screen.getByRole("combobox", { name: "Source" })).toHaveTextContent("quick")
    expect(screen.getByRole("combobox", { name: "Trust status" })).toHaveTextContent("From a table")
    expect(document.getElementById("concept-summary")).toHaveTextContent("1 concept · quick · From a table")
    await user.click(screen.getByRole("button", { name: "Clear filters" }))
    await waitFor(() => {
      const last = new URL(calls.filter((c) => c.path === "/ontology/concepts").at(-1)!.url, "http://x").searchParams
      expect([last.get("source"), last.get("status")]).toEqual([null, null])
    })
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull()
  })

  it("shows the base URI with a copy button and names the default namespace", async () => {
    mockFetch({
      "GET /ontology": { ...SUMMARY, base_iri: "http://example.com/ontology#" }, "GET /ontology/revisions": REVISIONS,
      "GET /ontology/concepts": { revision: 3, total: 0, page: 1, size: 30, pages: 1, items: [] },
    })
    renderPage(<OntologyPage />, "/ontology")
    const uri = await waitFor(() => {
      const el = document.getElementById("ontology-base-uri")
      expect(el).not.toBeNull()
      return el!
    })
    expect(uri).toHaveTextContent("http://example.com/ontology#")
    expect(within(uri).getByRole("button", { name: "Copy base URI" })).toBeInTheDocument()
    expect(uri.querySelector("[data-default-namespace]")).toHaveTextContent("Default namespace")
  })

  it("scores the four quality checks and opens a failing concept", async () => {
    const user = userEvent.setup()
    const check = (id: string, passed: number, total: number, items: object[] = []) =>
      ({ id, passed, total, share: total ? passed / total : null, missing: total - passed, items })
    const { calls } = mockFetch({
      "GET /ontology": SUMMARY, "GET /ontology/revisions": REVISIONS,
      "GET /ontology/quality": { revision: 3, concepts: 20, checks: [
        check("connected", 20, 20),
        check("defined", 15, 20, [{ id: "concept-d", label: "Order (public.orders)", kind: "entity", source: "quick" }]),
        check("evidenced", 9, 12, [{ id: "concept-e", label: "위약금", kind: "term", source: "quick-docs" }]),
        check("grounded", 0, 0),
      ] },
      "GET /ontology/concepts/concept-e": {
        id: "concept-e", name: "위약금", kind: "term", origin: "document", source: "quick-docs", definition: "정의",
        synonyms: [], merged_concepts: [], folded_into: null, enriched_by: "", evidence_count: 0,
        alignment: { counts: {}, best: null }, revision: 3, description: "", definitions: ["정의"], tables: [],
        individual_type: null, attributes: [], relations: [], evidence: [], alignments: [],
      },
    })
    renderPage(<OntologyPage />, "/ontology?view=quality")
    await screen.findByText("20 concepts checked in revision 3")
    // why this number can be lower than the catalog's: merged document concepts count with their Term
    expect(document.getElementById("quality-summary-note")).toHaveTextContent("checked as part of that Term")
    const cards = [...document.querySelectorAll<HTMLElement>("#ontology-quality [data-check]")].slice(0, 4)
    expect(cards.map((c) => c.dataset.check)).toEqual(["connected", "defined", "evidenced", "grounded"])
    expect(cards[0]).toHaveTextContent("Connected100%20 of 20 passed")
    expect(cards[1]).toHaveTextContent("75%")
    expect(cards[1]).toHaveTextContent("5 need attention")
    expect(cards[3]).toHaveTextContent("–")
    // each tile says in sight (not in a tooltip) what it measures; a low "Grounded" is not a failure
    for (const c of cards) expect(c.querySelector("[data-check-desc]")?.textContent?.length).toBeGreaterThan(20)
    expect(cards[2].querySelector("[data-check-desc]")).toHaveTextContent("Document concepts only")
    expect(cards[3].querySelector("[data-check-desc]")).toHaveTextContent(
      "Concepts that exist only in documents stay unlinked, so a low share is expected")
    expect(cards[3]).not.toHaveAttribute("title")
    // the first failing check is listed; picking another lists its concepts
    expect(document.getElementById("quality-failing")).toHaveAttribute("data-check", "defined")
    expect(document.querySelector("#quality-failing [data-concept=concept-d]")).toHaveTextContent("Orderpublic.orders")
    expect(screen.getByText("Showing the first 1 of 5.")).toBeInTheDocument()
    await user.click(cards[2])
    expect(document.getElementById("quality-failing")).toHaveAttribute("data-check", "evidenced")
    await user.click(document.querySelector<HTMLElement>("#quality-failing [data-concept=concept-e]")!)
    expect(await screen.findByRole("dialog")).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/ontology/concepts/concept-e")).toBe(true)
    expect(calls.some((c) => c.path === "/ontology/concepts")).toBe(false)
  })

  it("browses an export's files in a preview well and offers the zip", async () => {
    const user = userEvent.setup()
    const text = (body: string) => () => new Response(body, { headers: { "content-type": "text/plain" } })
    const { calls } = mockFetch({
      "GET /ontology": SUMMARY, "GET /ontology/revisions": REVISIONS,
      "GET /exports": { exports: [
        { revision: 3, dir: "r0003", created_at: NOW, dirs: [{ name: "okf", files: ["catalog.html"], bytes: 20 }],
          files: [{ name: "manifest.json", bytes: 10 }, { name: "ontology.ttl", bytes: 30 }, { name: "okf/catalog.html", bytes: 20 },
                  { name: "bundle.bin", bytes: 5 }] },
        { revision: 2, dir: "r0002", created_at: NOW, dirs: [], files: [{ name: "ontology.ttl", bytes: 30 }] },
      ] },
      "GET /exports/r0003/ontology.ttl": text("@prefix onto: <https://x/> ."),
      "GET /exports/r0003/okf/catalog.html": text("<html>catalog</html>"),
      "POST /runs": { run_id: "e1" },
      "GET /runs/e1": { id: "e1", kind: "export", status: "running", started_at: NOW, finished_at: null, error: null,
                        params: {}, managed: true, steps: [], progress: {}, source: null },
    })
    renderPage(<OntologyPage />, "/ontology?view=exports")
    // the export of the shown revision opens on its Turtle file
    await waitFor(() => expect(document.getElementById("export-content")).toHaveTextContent("@prefix onto: <https://x/> ."))
    expect(document.getElementById("ontology-exports")).toHaveAttribute("data-dir", "r0003")
    expect(calls.find((c) => c.path === "/exports/r0003/ontology.ttl")!.url).toContain("inline=true")
    expect(document.getElementById("btn-export-zip")).toHaveAttribute("href", "/api/exports/r0003.zip")
    expect(document.getElementById("btn-export-file")).toHaveAttribute("href", "/api/exports/r0003/ontology.ttl")
    expect(screen.getByRole("button", { name: "Copy" })).toBeEnabled()
    await user.click(document.querySelector<HTMLElement>("[data-file='okf/catalog.html']")!)
    await waitFor(() => expect(document.getElementById("export-content")).toHaveTextContent("<html>catalog</html>"))
    // a binary file is a download, not a preview
    await user.click(document.querySelector<HTMLElement>("[data-file='bundle.bin']")!)
    expect(await screen.findByText("No inline preview for this file type. Download the file instead.")).toBeInTheDocument()
    expect(calls.some((c) => c.path === "/exports/r0003/bundle.bin")).toBe(false)
    await user.click(screen.getByRole("button", { name: "Export revision" }))
    await waitFor(() => expect(screen.getByRole("button", { name: "Exporting…" })).toBeDisabled())
    const post = calls.find((c) => c.method === "POST" && c.path === "/runs")!
    expect(JSON.parse(String(post.init!.body))).toEqual({ kind: "export", revision: 3 })
  })

  it("shows a person's decision in the concept sheet", async () => {
    mockFetch({
      "GET /ontology": SUMMARY, "GET /ontology/revisions": REVISIONS,
      "GET /ontology/concepts": { revision: 3, total: 0, page: 1, size: 30, pages: 1, items: [] },
      "GET /ontology/concepts/concept-c1": {
        id: "concept-c1", name: "계약ID", kind: "attribute", origin: "document", source: "quick-docs", definition: "정의",
        synonyms: [], merged_concepts: [], folded_into: null, enriched_by: "", evidence_count: 1,
        alignment: { counts: {}, best: null }, revision: 3, description: "", definitions: ["정의"], tables: [],
        individual_type: null, attributes: [], relations: [], evidence: [],
        alignments: [{ relation: "related", with: "term-t1", label: "Contract", confidence: 0.93, accepted: true }],
        decisions: [{ kind: "alignment", decision: "accept", relation: "related", alias: null,
                      term: { id: "t1", name: "Contract" }, note: "", decided_by: "kim@example.com",
                      decided_at: NOW, applied_revision: 3, item_id: "ax:c1" }],
      },
    })
    renderPage(<OntologyPage />, "/ontology?concept=concept-c1")
    const sheet = await screen.findByRole("dialog")
    const decisions = await within(sheet).findByText("Accepted by a person")
    expect(decisions).toBeInTheDocument()
    expect(within(sheet).getByText(/kim@example.com/)).toHaveTextContent("applied in r3")
    expect(within(sheet).getByRole("link", { name: "Open in Review" })).toHaveAttribute("href", "/review?category=axioms&status=decided")
  })
})

describe("ops helpers", () => {
  it("say what changed in a source in plain words", () => {
    expect(freshnessText(FRESH.sources[1])).toBe("3 files added, 1 changed")
    expect(freshnessText({ name: "d", kind: "documents", state: "stale", stale: true,
                           reasons: [{ kind: "files_changed", count: 2, examples: [] }, { kind: "files_removed", count: 1, examples: [] }] }))
      .toBe("2 files changed, 1 removed")
    expect(freshnessText({ name: "db", kind: "database", state: "stale", stale: true,
                           reasons: [{ kind: "schema_changed", count: 0, examples: [] }] })).toBe("the database schema changed")
    expect(freshnessText({ name: "x", kind: "files", state: "unknown", stale: null, reasons: [], error: "OSError" }))
      .toBe("could not check (OSError)")
    setLang("ko", false)
    expect(freshnessText(FRESH.sources[1])).toBe("파일 3개 추가, 1개 변경")
  })

  it("compute the notices", () => {
    const now = new Date(NOW).getTime() + 8 * 86_400_000
    const old: Run = { id: "b", kind: "build", status: "succeeded", started_at: NOW, finished_at: NOW, error: null,
                  params: {}, managed: true, steps: [], progress: {}, source: null }
    const notices = opsNotices({ ontology: SUMMARY, runs: [old], exports: [], now,
                                 pending: { pending: 0, counts: COUNTS(0), unapplied: 3 }, freshness: FRESH.sources })
    expect(notices.map((n) => n.id)).toEqual(["unapplied", "stale", "export"])
    expect(opsNotices({ ontology: SUMMARY, runs: [], exports: [{ revision: 3, dir: "r0003", created_at: NOW, files: [], dirs: [] }],
                        pending: { pending: 0, counts: COUNTS(0), unapplied: 0 }, freshness: [], now: new Date(NOW).getTime() }))
      .toEqual([])
    expect(opsNotices({ runs: [{ ...old, status: "failed" }] })[0]).toMatchObject({ id: "failed", tone: "error", runId: "b" })
  })

  it("write a relative time", () => {
    const t0 = new Date(NOW).getTime()
    expect(ago(NOW, t0 + 30_000)).toBe("just now")
    expect(ago(NOW, t0 + 5 * 60_000)).toBe("5 min ago")
    expect(ago(NOW, t0 + 3 * 86_400_000)).toBe("3 days ago")
  })
})
