import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { setLang } from "@/i18n/core"
import { en } from "@/i18n/en"
import { ko } from "@/i18n/ko"
import type { Decision, ReviewItem } from "@/lib/api"
import OntologyPage from "@/pages/ontology"
import ReviewPage from "@/pages/review"
import { mockFetch, renderPage } from "@/test/utils"

const NOW = "2026-12-02T09:00:00Z"
// text an agent controls: it must reach the screen as text, never as markup
const EVIL = '<img src=x onerror="window.__pwned=1">'

const proposal = (over: Partial<ReviewItem["proposal"]> = {}, extra: Partial<ReviewItem> = {}): ReviewItem => ({
  id: "ag:prop_1", category: "agent",
  concept: { id: "t-customer", node: "term-t-customer", name: "Customer", kind: "term", source: "", definition: "" },
  term: { id: "t-customer", node: "term-t-customer", name: "Customer" },
  relation: null, confidence: null, rationale: "", suggested_action: "accept",
  evidence: [{ quote: "청구서를 발행하고 수납을 확인한다", document: "청구규정", path: "docs/청구.md", page: null, verified: true }],
  proposal: { id: "prop_1", kind: "synonym", value: "Client", token: { id: "tok_a", name: "triage-bot" },
              revision: 3, created_at: NOW, requested_for: "", stale: false, ...over },
  decision: null, ...extra,
})

const COUNTS = (agent: number) => ({
  proposals: 0, axioms: 0, unaligned: 0, aliases: 0, objects: 0, logic: 0, stale_sources: 0, definitions: 0, folds: 0,
  agent, total: agent,
})
const listing = (items: ReviewItem[]) => ({
  revision: 3, counts: COUNTS(items.length), unapplied: 0, status: "pending", category: "agent", page: 1, size: 20,
  total: items.length, pages: 1, items,
})
const DECISION = (decision: "accept" | "reject"): Decision => ({
  id: null as never, kind: "agent", subject_key: "prop_1", decision, relation: null, payload: { category: "agent" },
  note: "", decided_by: "local", decided_at: NOW, applied_revision: null,
})

function routes(items: ReviewItem[], over: Record<string, unknown> = {}) {
  return {
    "GET /review": listing(items),
    "GET /review/pending-count": { pending: items.length, counts: COUNTS(items.length), unapplied: 0, approvals: 0 },
    ...over,
  }
}

afterEach(() => { setLang("en"); delete (window as unknown as { __pwned?: number }).__pwned })

describe("Agent proposals tab", () => {
  it("shows the agent, the kind, the value, the quotes with their document and accepts with a keyboard key", async () => {
    const user = userEvent.setup()
    const { calls } = mockFetch(routes([proposal()], {
      "POST /review/ag:prop_1/decision": () => ({ item: { ...proposal(), decision: DECISION("accept") }, decision: DECISION("accept") }),
    }))
    renderPage(<ReviewPage />, "/review?category=agent")
    const card = (await screen.findByText("Customer")).closest<HTMLElement>("[data-review-item]")!
    expect(card).toHaveAttribute("data-category", "agent")
    expect(document.querySelector("[data-tab=agent]")).toHaveTextContent("Agent proposals")
    expect(within(card).getByText("Synonym")).toBeInTheDocument()
    expect(card.querySelector("[data-agent-badge]")).toHaveTextContent("triage-bot")
    expect(within(card).getByText("“Client” as a synonym of Customer")).toBeInTheDocument()
    expect(within(card).getByText("“청구서를 발행하고 수납을 확인한다”")).toBeInTheDocument()
    expect(within(card).getByText("청구규정")).toBeInTheDocument()
    expect(within(card).getByText("r3")).toBeInTheDocument()
    await user.keyboard("a")
    await waitFor(() => expect(card).toHaveAttribute("data-decided", "accept"))
    const post = calls.find((c) => c.method === "POST")!
    expect(post.path).toBe("/review/ag:prop_1/decision")
    expect(JSON.parse(String(post.init?.body))).toEqual({ decision: "accept" })
    expect(within(card).getByText(/applies on the next apply/)).toBeInTheDocument()
  })

  it("rejects with r and a conflict reads Confirm", async () => {
    const user = userEvent.setup()
    const conflict = proposal({ kind: "conflict", value: "The documents call customers clients." })
    const { calls } = mockFetch(routes([conflict], {
      "POST /review/ag:prop_1/decision": () => ({ item: { ...conflict, decision: DECISION("reject") }, decision: DECISION("reject") }),
    }))
    renderPage(<ReviewPage />, "/review?category=agent")
    const card = (await screen.findByText("Customer")).closest<HTMLElement>("[data-review-item]")!
    expect(within(card).getByRole("button", { name: "Confirm" })).toBeInTheDocument()
    expect(within(card).getByText("The documents call customers clients.")).toBeInTheDocument()
    await user.keyboard("r")
    await waitFor(() => expect(card).toHaveAttribute("data-decided", "reject"))
    expect(JSON.parse(String(calls.find((c) => c.method === "POST")!.init?.body))).toEqual({ decision: "reject" })
  })

  it("can only reject a proposal whose concept is gone", async () => {
    mockFetch(routes([proposal({ stale: true })]))
    renderPage(<ReviewPage />, "/review?category=agent")
    const card = (await screen.findByText("Customer")).closest<HTMLElement>("[data-review-item]")!
    expect(within(card).getByRole("button", { name: "Accept" })).toBeDisabled()
    expect(within(card).getByRole("button", { name: "Reject" })).toBeEnabled()
    expect(card.querySelector("[data-stale]")).toBeTruthy()
  })

  it("renders everything an agent wrote as text, never as markup", async () => {
    const evil = proposal({ value: EVIL, token: { id: "tok_x", name: EVIL } }, {
      rationale: EVIL,
      concept: { id: "t-customer", node: "term-t-customer", name: EVIL, kind: "term", source: "", definition: "" },
      term: { id: "t-customer", node: "term-t-customer", name: EVIL },
      evidence: [{ quote: EVIL, document: EVIL, path: EVIL, page: null, verified: true }],
    })
    mockFetch(routes([evil]))
    renderPage(<ReviewPage />, "/review?category=agent")
    const card = (await screen.findByText(/as a synonym of/)).closest<HTMLElement>("[data-review-item]")!
    expect(card.querySelector("img")).toBeNull()
    expect(document.querySelector("img[src='x']")).toBeNull()
    expect(card.textContent).toContain(EVIL)  // visible as literal text
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined()
  })

  it("explains the empty tab in English and Korean", async () => {
    mockFetch(routes([]))
    renderPage(<ReviewPage />, "/review?category=agent")
    expect(await screen.findByText(
      "No proposals from agents yet. Agents with a propose token can suggest synonyms, definitions and conflicts.",
    )).toBeInTheDocument()
    expect(en["review.empty.agent"]).toBeTruthy()
    expect(ko["review.empty.agent"]).toBe("아직 에이전트 제안이 없습니다. 제안 권한이 있는 에이전트가 동의어, 정의, 충돌을 제안할 수 있습니다.")
    expect(ko["review.tab.agent"]).toBe("에이전트 제안")
  })

  it("shows only the counts of open conflicts and pending proposals in the concept sheet", async () => {
    const concept = (extra: Record<string, unknown>) => ({
      id: "term-t1", name: "Contract", kind: "term", origin: "structured", source: "quick", definition: "",
      synonyms: [], merged_concepts: [], folded_into: null, enriched_by: "", evidence_count: 0,
      alignment: { counts: {}, best: null }, revision: 3, description: "", definitions: [], tables: [],
      individual_type: null, attributes: [], relations: [], evidence: [], alignments: [], decisions: [], ...extra,
    })
    const base = {
      "GET /ontology": { revision: 3, created_at: NOW, run_id: "r3", workspace: "ws", base_iri: "https://x/", sources: [], counts: {}, alignment: {} },
      "GET /ontology/revisions": { revisions: [] },
      "GET /ontology/concepts": { revision: 3, total: 0, page: 1, size: 30, pages: 1, items: [] },
    }
    mockFetch({ ...base, "GET /ontology/concepts/term-t1": concept({ open_conflicts: 2, pending_proposals: 1 }) })
    const first = renderPage(<OntologyPage />, "/ontology?concept=term-t1")
    const sheet = await screen.findByRole("dialog")
    const notes = await within(sheet).findByText("2 open conflicts reported by agents")
    expect(notes).toBeInTheDocument()
    expect(within(sheet).getByText("1 agent proposal waiting for review")).toBeInTheDocument()
    expect(within(sheet).getByRole("link", { name: "See agent proposals" })).toHaveAttribute("href", "/review?category=agent")
    first.unmount()
    mockFetch({ ...base, "GET /ontology/concepts/term-t1": concept({ open_conflicts: 0, pending_proposals: 0 }) })
    renderPage(<OntologyPage />, "/ontology?concept=term-t1")
    await screen.findByRole("dialog")
    await waitFor(() => expect(document.querySelector("[data-section=alignments]")).not.toBeNull())
    expect(document.getElementById("agent-notes")).toBeNull()
  })
})
