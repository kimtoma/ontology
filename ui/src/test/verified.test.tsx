/* Human confirmations in the UI: the badge and its second line, the evidence strip and the two
   evidence groups of an answer, answer feedback, the feedback review card, the contribution
   panel and expert designation in Members. */

import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it, vi } from "vitest"

import { ConfirmControl } from "@/components/confirm-control"
import { ContributionPanel } from "@/components/contribution-panel"
import { EvidenceStrip } from "@/components/evidence-basis"
import { MemberExpertise } from "@/components/member-expertise"
import { ChatAnswer } from "@/components/playground/answers"
import { ReviewCard } from "@/components/review-card"
import { TrustBadge } from "@/components/trust-badge"
import { VerifiedBadge, VerifiedLine } from "@/components/verified-badge"
import type { Contributors, ElementChip, HumanVerified, ReviewItem } from "@/lib/api"
import { mockFetch, renderPage } from "@/test/utils"

afterEach(() => { vi.unstubAllGlobals() })

const mark = (over: Partial<HumanVerified> = {}): HumanVerified => ({
  by: "u_haneul", by_name: "김하늘", at: "2026-12-31T03:00:00+00:00", expert: false, stale: false,
  origin: "explicit", ...over,
})
const chip = (id: string, label: string, verified?: HumanVerified | null): ElementChip => ({
  type: "concept", id, label, link: `/ontology?concept=${id}`, graph_link: `/graph?focus=${id}`, human_verified: verified,
})
const STATS: Contributors = {
  threshold: 20, total: 33, week: 5, accounts: true, can_manage: true,
  people: [
    { actor: "u_haneul", email: "haneul@example.com", name: "김하늘", total: 21, last_at: "2026-12-31T03:00:00+00:00", kinds: { concept: 21 },
      areas: [{ area: "contracts", count: 21, eligible: true, expert: true }], expert: true, overturned: 4 },
    { actor: "u_doyun", email: "doyun@example.com", name: "이도윤", total: 12, last_at: "2026-12-30T03:00:00+00:00", kinds: { concept: 12 },
      areas: [{ area: "customers", count: 12, eligible: false, expert: false },
              { area: "billing", count: 20, eligible: true, expert: false }], expert: false, overturned: 0 },
  ],
  areas: [
    { area: "contracts", confirmed: 21, experts: ["u_haneul"], people: [{ actor: "u_haneul", name: "김하늘", count: 21 }],
      subjects: 25, verified: 20, stale: 1 },
    { area: "customers", confirmed: 12, experts: [], people: [{ actor: "u_doyun", name: "이도윤", count: 12 }],
      subjects: 48, verified: 12, stale: 0 },
  ],
}

describe("the confirmed badge", () => {
  it("shows nothing when nobody confirmed, and the three states otherwise", () => {
    const { container } = renderPage(
      <div>
        <VerifiedBadge mark={null} />
        <VerifiedBadge mark={mark()} />
        <VerifiedBadge mark={mark({ expert: true })} />
        <VerifiedBadge mark={mark({ stale: true })} />
      </div>,
    )
    const states = [...container.querySelectorAll("[data-verified]")].map((e) => e.getAttribute("data-verified"))
    expect(states).toEqual(["yes", "expert", "stale"])
    expect(screen.getByRole("img", { name: "Confirmed by a person: 김하늘" })).toBeInTheDocument()
    expect(screen.getByRole("img", { name: "Needs another look: 김하늘" })).toBeInTheDocument()
    // blue is the confirmed seal; a stale one has no blue
    expect(container.querySelector("[data-verified=yes] path")).toHaveClass("fill-blue-700")
    expect(container.querySelector("[data-verified=stale] .fill-blue-700")).toBeNull()
  })

  it("names who confirmed, says Expert in words, and names nobody with accounts off", () => {
    const { container } = renderPage(
      <div>
        <div id="a"><VerifiedLine mark={mark({ expert: true })} /></div>
        <div id="b"><VerifiedLine mark={mark({ by: null, by_name: null })} /></div>
        <div id="c"><VerifiedLine mark={mark({ stale: true })} /></div>
        <div id="d"><VerifiedLine mark={mark()} plain /></div>
      </div>,
    )
    const a = container.querySelector("#a") as HTMLElement
    expect(within(a).getByRole("button", { name: "김하늘" })).toBeInTheDocument()
    expect(within(a).getByText("Expert")).toHaveAttribute("data-expert")
    expect(a).toHaveTextContent("Confirmed:")
    expect(a).toHaveTextContent("12/31")
    const b = container.querySelector("#b") as HTMLElement
    expect(b).toHaveTextContent("Confirmed by a person")
    expect(within(b).queryByRole("button")).toBeNull()
    expect(container.querySelector("#c")).toHaveTextContent("Needs another look")
    // inside a list row (itself a button) the name is text
    expect(within(container.querySelector("#d") as HTMLElement).queryByRole("button")).toBeNull()
  })

  it("keeps blue for the badge: the table tier is gray", () => {
    const { container } = renderPage(<TrustBadge status="table" variant="dot" />)
    const dot = container.querySelector("[data-trust=table] span[aria-hidden]")
    expect(dot).toHaveClass("bg-gray-700")
    expect(container.innerHTML).not.toContain("blue")
  })

  it("offers Confirm to a reviewer and posts it", async () => {
    const { calls } = mockFetch({ "POST /ontology/confirmations": { human_verified: mark() } })
    renderPage(<ConfirmControl kind="term" id="term-t1" mark={null} />)
    expect(screen.getByText("No one has confirmed this yet.")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }))
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/ontology/confirmations")).toBe(true))
    expect(JSON.parse(String(calls[0].init!.body))).toEqual({ kind: "term", id: "term-t1" })
  })

  it("has no button for a decision made in Review, and Confirm again when stale", () => {
    mockFetch({})
    const { container } = renderPage(
      <div>
        <div id="a"><ConfirmControl kind="concept" id="concept-a" mark={mark({ origin: "decision" })} /></div>
        <div id="b"><ConfirmControl kind="concept" id="concept-b" mark={mark({ stale: true })} /></div>
        <div id="c"><ConfirmControl kind="concept" id="concept-c" mark={mark()} /></div>
        <div id="d"><ConfirmControl kind="concept" id="concept-d" mark={null} readOnly /></div>
      </div>,
    )
    const of = (id: string) => within(container.querySelector(id) as HTMLElement)
    expect(of("#a").queryByRole("button", { name: /Take back|Confirm/ })).toBeNull()
    expect(of("#a").getByText(/undo the decision in Review/)).toBeInTheDocument()
    expect(of("#b").getByRole("button", { name: "Confirm again" })).toBeInTheDocument()
    expect(of("#c").getByRole("button", { name: "Take back" })).toBeInTheDocument()
    expect(of("#d").queryByRole("button", { name: "Confirm" })).toBeNull()
  })
})

describe("the evidence of an answer", () => {
  it("is blue only when every piece is confirmed", () => {
    const { container } = renderPage(
      <div>
        <EvidenceStrip total={3} confirmed={3} />
        <EvidenceStrip total={5} confirmed={3} />
        <EvidenceStrip total={2} confirmed={0} />
        <EvidenceStrip total={0} confirmed={0} />
      </div>,
    )
    const strips = [...container.querySelectorAll("[data-evidence-basis]")]
    expect(strips.map((s) => s.getAttribute("data-evidence-basis"))).toEqual(["confirmed", "mixed", "model"])
    expect(strips[0]).toHaveTextContent("Based on confirmed evidence")
    expect(strips[0]).toHaveTextContent("All 3 pieces of evidence confirmed")
    expect(strips[1]).toHaveTextContent("Includes model inference")
    expect(strips[1]).toHaveTextContent("3 of 5 pieces of evidence confirmed")
    expect(strips[2]).toHaveTextContent("No confirmed evidence")
    expect(strips[1].querySelector(".text-blue-900")).toBeNull()
  })

  it("keeps the blue strip for answers that rest on the evidence", () => {
    mockFetch({})
    const { container } = renderPage(
      <div>
        <EvidenceStrip total={2} confirmed={2} stance="declined" />
        <EvidenceStrip total={2} confirmed={2} stance="against" />
        <EvidenceStrip total={2} confirmed={2} stance="unsupported" />
        <EvidenceStrip total={3} confirmed={1} stance="against" />
      </div>,
    )
    const strips = [...container.querySelectorAll("[data-evidence-basis]")]
    expect(strips.map((s) => s.getAttribute("data-evidence-basis"))).toEqual(["declined", "against", "unsupported", "mixed"])
    expect(strips[0]).toHaveTextContent("The answer says the evidence does not cover this")
    expect(strips[1]).toHaveTextContent("Checked against confirmed evidence")
    expect(strips[2]).toHaveTextContent("The evidence does not back this")
    expect(strips[3]).toHaveTextContent("Includes model inference")
    // the count still describes the evidence; only the blue claim is withheld
    expect(strips[0]).toHaveTextContent("All 2 pieces of evidence confirmed")
    for (const s of strips) expect(s.querySelector(".text-blue-900")).toBeNull()
  })

  it("does not call an answer that declines 'based on confirmed evidence'", () => {
    mockFetch({})
    const citations = { E1: chip("concept-a", "자동 연장", mark()) }
    const { container, unmount } = renderPage(
      <ChatAnswer state={{ content: "근거가 없습니다 [E1]", citations, noBasis: true }} pending={false} question="?" />,
    )
    expect(container.querySelector("[data-evidence-basis]")).toHaveAttribute("data-evidence-basis", "declined")
    expect(screen.queryByText("Based on confirmed evidence")).toBeNull()
    unmount()
    const rests = renderPage(<ChatAnswer state={{ content: "30일입니다 [E1]", citations }} pending={false} question="?" />)
    expect(rests.container.querySelector("[data-evidence-basis]")).toHaveAttribute("data-evidence-basis", "confirmed")
  })

  it("says so when only part of the answer has no evidence", () => {
    mockFetch({})
    const citations = { E1: chip("concept-a", "승인 제한", mark()) }
    const { container } = renderPage(
      <ChatAnswer state={{ content: "승인할 수 없습니다 [E1]. 승인권자는 근거가 없습니다.", citations, partialBasis: true }} pending={false} question="?" />,
    )
    const strip = container.querySelector("[data-evidence-basis]")!
    expect(strip).toHaveAttribute("data-evidence-basis", "partial")
    expect(strip).toHaveTextContent("Part of the answer has no evidence")
    expect(strip.querySelector(".text-blue-900")).toBeNull()
  })

  it("splits the citations: confirmed first, then the model's, and never marks the answer text", () => {
    mockFetch({})
    const citations = {
      E1: chip("concept-a", "자동 연장"),
      E2: chip("concept-b", "갱신 통보", mark({ expert: true })),
      E3: chip("concept-c", "해지 사유", mark({ stale: true })),
    }
    const { container } = renderPage(
      <ChatAnswer state={{ content: "30일 전에 통보합니다 [E2][E1][E3]", citations }} pending={false} question="며칠 전?" />,
    )
    expect(container.querySelector("[data-evidence-basis]")).toHaveAttribute("data-evidence-basis", "mixed")
    expect(screen.getByText("1 of 3 pieces of evidence confirmed")).toBeInTheDocument()
    expect(container.querySelector("[data-synthesis-note]")).toHaveTextContent("The answer text is the model's synthesis")
    const groups = [...container.querySelectorAll("[data-evidence-group]")]
    expect(groups.map((g) => [g.getAttribute("data-evidence-group"), g.getAttribute("data-count")]))
      .toEqual([["confirmed", "1"], ["model", "2"]])
    expect(groups[0]).toHaveTextContent("갱신 통보")
    // who confirmed is said once for the group, not after every chip
    const who = groups[0].querySelector("[data-confirmers]") as HTMLElement
    expect(who).toHaveTextContent("Confirmed:김하늘1")
    expect(within(who).getByText("Expert")).toBeInTheDocument()
    expect(groups[0].querySelectorAll("li [data-verified]")).toHaveLength(0)
    // a confirmation that needs another look counts as the model's evidence
    expect(groups[1]).toHaveTextContent("해지 사유")
    expect(groups[1].querySelector("[data-verified=stale]")).not.toBeNull()
  })

  it("sends a wrong answer to review with the evidence the reader picked", async () => {
    const { calls } = mockFetch({
      "POST /playground/feedback": { id: "fb_1", verdict: "wrong", status: "pending", review_item: "fb:fb_1" },
    })
    const citations = { E1: chip("concept-a", "자동 연장"), E2: chip("concept-b", "갱신 통보", mark()) }
    renderPage(<ChatAnswer state={{ content: "답 [E1][E2]", citations }} pending={false} question="질문"
                           conversationId="c1" answerId={7} />)
    expect(screen.getByText("Was this answer right?")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Wrong" }))
    const picker = screen.getByRole("group", { name: "Which evidence is wrong?" })
    expect(within(picker).getAllByRole("checkbox")).toHaveLength(3)
    expect(within(picker).getByText("The evidence is right, but the answer is wrong")).toBeInTheDocument()
    expect(within(picker).getByText(/this asks for another look/)).toBeInTheDocument()
    const sendButton = within(picker).getByRole("button", { name: "Send to review" })
    expect(sendButton).toBeDisabled()
    await userEvent.click(within(picker).getByRole("checkbox", { name: /갱신 통보/ }))
    await userEvent.click(sendButton)
    await screen.findByText(/Sent to review/)
    const body = JSON.parse(String(calls.find((c) => c.path === "/playground/feedback")!.init!.body))
    // the request names the stored answer and the cited element: no text of its own
    expect(body).toEqual({ verdict: "wrong", conversation_id: "c1", message_id: "7", note: "", evidence: [{ id: "concept-b" }] })
    expect(picker).toHaveTextContent("Reviewers of this project will read your question and this answer.")
    expect(screen.getByRole("link", { name: "Open in Review" })).toBeInTheDocument()
  })

  it("keeps a right answer as a signal only", async () => {
    const { calls } = mockFetch({
      "POST /playground/feedback": { id: "fb_2", verdict: "right", status: "noted", review_item: null },
    })
    renderPage(<ChatAnswer state={{ content: "답 [E1]", citations: { E1: chip("concept-a", "자동 연장") } }}
                           pending={false} question="질문" conversationId="c1" answerId={7} />)
    await userEvent.click(screen.getByRole("button", { name: "Right" }))
    await screen.findByText("Noted. Thank you.")
    expect(JSON.parse(String(calls[0].init!.body))).toMatchObject({ verdict: "right", evidence: [] })
    expect(screen.queryByRole("link", { name: "Open in Review" })).toBeNull()
  })

  it("asks for no verdict on an answer that was not stored", () => {
    mockFetch({})
    renderPage(<ChatAnswer state={{ content: "답 [E1]", citations: { E1: chip("concept-a", "자동 연장") } }}
                           pending={false} question="질문" />)
    expect(screen.queryByText("Was this answer right?")).toBeNull()
  })

  it("shows a refusal of \"Right\" too, outside the picker", async () => {
    mockFetch({
      "POST /playground/feedback": () => new Response(JSON.stringify({ error: "rate_limited", detail: "x" }), { status: 429, headers: { "content-type": "application/json" } }),
    })
    renderPage(<ChatAnswer state={{ content: "답 [E1]", citations: { E1: chip("concept-a", "자동 연장") } }}
                           pending={false} question="질문" conversationId="c1" answerId={7} />)
    await userEvent.click(screen.getByRole("button", { name: "Right" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many verdicts in the last hour")
  })

  it("folds a long group behind \"and N more\" and names each confirmer once", async () => {
    mockFetch({})
    const citations: Record<string, ElementChip> = {}
    for (let i = 1; i <= 9; i++) citations[`E${i}`] = chip(`concept-${i}`, `개념 ${i}`, mark())
    for (let i = 10; i <= 12; i++) citations[`E${i}`] = chip(`concept-${i}`, `개념 ${i}`, mark({ by: "u_doyun", by_name: "이도윤" }))
    const { container } = renderPage(<ChatAnswer state={{ content: "답", citations }} pending={false} question="질문" />)
    const group = container.querySelector("[data-evidence-group=confirmed]") as HTMLElement
    expect(group.querySelector("[data-confirmers]")).toHaveTextContent("Confirmed:김하늘9·이도윤3")
    expect(group.querySelectorAll("[data-citation]")).toHaveLength(6)
    await userEvent.click(within(group).getByRole("button", { name: "and 6 more" }))
    expect(group.querySelectorAll("[data-citation]")).toHaveLength(12)
    expect(within(group).getByRole("button", { name: "Show fewer" })).toHaveAttribute("aria-expanded", "true")
  })
})

describe("an answer-feedback review item", () => {
  const item: ReviewItem = {
    id: "fb:fb_1", category: "feedback", concept: null, term: null, relation: null, confidence: null,
    rationale: "기한이 다릅니다", suggested_action: "acknowledge", decision: null,
    feedback: {
      id: "fb_1", question: "며칠 전에 통보하나요?", answer: "60일 전입니다 [E1]", created_by: "이도윤",
      created_at: "2026-12-31T00:00:00+00:00", revision: 3, reconfirm: true,
      picks: [{ id: "concept-b", label: "갱신 통보", quote: "", confirmed: true }],
    },
  }

  it("shows who sent it and what they picked, with the three outcomes", async () => {
    mockFetch({})
    const onDecide = vi.fn()
    renderPage(<ul><ReviewCard item={item} onDecide={onDecide} onUndo={vi.fn()} /></ul>)
    expect(screen.getByText(/이도윤 marked this answer wrong/)).toBeInTheDocument()
    expect(screen.getByText("며칠 전에 통보하나요?")).toBeInTheDocument()
    expect(screen.getByText("갱신 통보")).toBeInTheDocument()
    expect(screen.getByText(/Please look at it again/)).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Edit evidence" })).toHaveAttribute("href", expect.stringContaining("concept=concept-b"))
    await userEvent.click(screen.getByRole("button", { name: "Evidence is right (confirm)" }))
    expect(onDecide).toHaveBeenLastCalledWith({ item, decision: "reject" })
    await userEvent.click(screen.getByRole("button", { name: "Reject evidence" }))
    expect(onDecide).toHaveBeenLastCalledWith({ item, decision: "accept" })
  })

  it("says so when the reader picked no evidence", () => {
    mockFetch({})
    const bare = { ...item, feedback: { ...item.feedback!, picks: [], reconfirm: false, created_by: "" } }
    renderPage(<ul><ReviewCard item={bare} onDecide={vi.fn()} onUndo={vi.fn()} /></ul>)
    expect(screen.getByText("A reader marked this answer wrong", { exact: false })).toBeInTheDocument()
    expect(screen.getByText(/the evidence is right and the answer is wrong/)).toBeInTheDocument()
    expect(screen.queryByRole("link", { name: "Edit evidence" })).toBeNull()
  })
})

describe("an answer-feedback item somebody else sent", () => {
  it("says the text is for reviewers and the sender", () => {
    mockFetch({})
    const item: ReviewItem = {
      id: "fb:fb_9", category: "feedback", concept: null, term: null, relation: null, confidence: null,
      rationale: "", suggested_action: "acknowledge", decision: null,
      feedback: { id: "fb_9", question: "", answer: "", created_by: "", redacted: true, mine: false,
                  created_at: "2026-12-31T00:00:00+00:00", revision: 3, reconfirm: false, picks: [] },
    }
    renderPage(<ul><ReviewCard item={item} onDecide={vi.fn()} onUndo={vi.fn()} /></ul>)
    expect(screen.getByText("The question and the answer are shown to reviewers and to the person who sent this.")).toBeInTheDocument()
  })
})

describe("the trust level next to a confirmation", () => {
  it("gives way to a standing confirmation, except for a table", () => {
    mockFetch({})
    const { container } = renderPage(
      <>
        <div id="a"><TrustBadge status="model_unverified" mark={mark()} /></div>
        <div id="b"><TrustBadge status="model_verified" mark={mark()} /></div>
        <div id="c"><TrustBadge status="model_unverified" mark={mark({ stale: true })} /></div>
        <div id="d"><TrustBadge status="table" mark={mark()} /></div>
        <div id="e"><TrustBadge status="confirmed" mark={mark()} /></div>
        <div id="f"><TrustBadge status="confirmed" /></div>
      </>,
    )
    const shown = (id: string) => container.querySelector(`#${id} [data-trust]`)?.getAttribute("data-trust") ?? null
    expect([shown("a"), shown("b")]).toEqual([null, null])
    // the model level comes back while the confirmation needs another look
    expect(shown("c")).toBe("model_unverified")
    expect(shown("d")).toBe("table")
    // the review level and the check would say the same thing twice
    expect([shown("e"), shown("f")]).toEqual([null, "confirmed"])
  })
})

describe("contributors", () => {
  it("lists areas with who covers them; a name opens the person's card", async () => {
    mockFetch({ "GET /contributors": STATS })
    renderPage(<ContributionPanel />)
    const table = await screen.findByRole("table")
    const rows = within(table).getAllByRole("row").slice(1)
    expect(rows).toHaveLength(2)
    expect(rows[0]).toHaveTextContent("contracts")
    expect(rows[0]).toHaveTextContent("80% · 20/25")
    expect(within(rows[0]).getByText("Expert")).toBeInTheDocument()
    expect(rows[1]).toHaveTextContent("25% · 12/48")
    expect(within(rows[1]).getByText("No expert")).toBeInTheDocument()
    expect(within(rows[1]).getByRole("link", { name: "Designate in Members" })).toHaveAttribute("href", expect.stringContaining("tab=members"))
    expect(screen.getByText(/This week: 5 confirmations · 2 people in all/)).toBeInTheDocument()
    // no leaderboard: the rows are areas
    expect(within(table).getAllByRole("rowheader").map((h) => h.textContent)).toEqual(["contracts", "customers"])
    await userEvent.click(within(rows[0]).getByRole("button", { name: "김하늘" }))
    const card = await waitFor(() => document.querySelector("[data-contributor-card]") as HTMLElement)
    expect(card).toHaveTextContent("21")
    expect(card).toHaveTextContent("Standing confirmations")
    expect(card).toHaveTextContent("Owners only")
    expect(card).toHaveTextContent("Expert: contracts")
  })

  it("hides the owner's action and figure from other members", async () => {
    const seen: Contributors = {
      ...STATS, can_manage: false,
      people: STATS.people.map((p) => { const { overturned: _o, ...rest } = p; return rest }),
    }
    mockFetch({ "GET /contributors": seen })
    renderPage(<ContributionPanel />)
    const table = await screen.findByRole("table")
    expect(within(table).getByText("No expert")).toBeInTheDocument()
    expect(within(table).queryByRole("link", { name: "Designate in Members" })).toBeNull()
    await userEvent.click(within(table).getByRole("button", { name: "이도윤" }))
    const card = await waitFor(() => document.querySelector("[data-contributor-card]") as HTMLElement)
    expect(card).toHaveTextContent("12 / 20")
    expect(card).not.toHaveTextContent("Owners only")
  })

  it("shows totals without names with accounts off, and one line when nothing is confirmed", async () => {
    mockFetch({ "GET /contributors": { ...STATS, accounts: false, can_manage: false, people: [],
                                       areas: STATS.areas.map((a) => ({ ...a, experts: [], people: [] })) } })
    const first = renderPage(<ContributionPanel />)
    const table = await screen.findByRole("table")
    expect(table).toHaveTextContent("80% · 20/25")
    expect(within(table).queryByRole("button")).toBeNull()
    expect(within(table).queryByText("No expert")).toBeNull()
    expect(screen.getByText("This week: 5 confirmations")).toBeInTheDocument()
    first.unmount()
    mockFetch({ "GET /contributors": { threshold: 20, total: 0, week: 0, people: [], accounts: true, can_manage: true,
                                       areas: [{ area: "docs", confirmed: 0, experts: [], people: [], subjects: 9, verified: 0, stale: 0 }] } })
    renderPage(<ContributionPanel />)
    expect(await screen.findByText("No one has confirmed anything yet.")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Open Review" })).toBeInTheDocument()
    expect(screen.queryByRole("table")).toBeNull()
  })

  it("lets an owner designate an eligible member, and says what is missing otherwise", async () => {
    const after: Contributors = {
      ...STATS,
      people: STATS.people.map((p) => (p.actor === "u_doyun"
        ? { ...p, expert: true, areas: p.areas.map((a) => (a.area === "billing" ? { ...a, expert: true } : a)) } : p)),
    }
    const { calls } = mockFetch({ "PUT /contributors/experts": after })
    const { container } = renderPage(
      <div>
        <div id="doyun"><MemberExpertise email="Doyun@example.com" data={STATS} /></div>
        <div id="haneul"><MemberExpertise email="haneul@example.com" data={STATS} /></div>
        <div id="nobody"><MemberExpertise email="new@example.com" data={STATS} /></div>
      </div>,
    )
    const doyun = within(container.querySelector("#doyun") as HTMLElement)
    const [customers, billing] = doyun.getAllByRole("listitem")
    expect(within(customers).getByRole("button", { name: "Designate expert" })).toBeDisabled()
    expect(customers).toHaveTextContent("customers 12 / 20")
    const designate = within(billing).getByRole("button", { name: "Designate expert" })
    expect(designate).toBeEnabled()
    expect(within(container.querySelector("#haneul") as HTMLElement).getByRole("button", { name: "Remove designation" })).toBeInTheDocument()
    expect(container.querySelector("#haneul")).toHaveTextContent("4 taken back")
    expect(container.querySelector("#nobody")).toHaveTextContent("None yet")
    await userEvent.click(designate)
    await waitFor(() => expect(calls.some((c) => c.path === "/contributors/experts")).toBe(true))
    expect(JSON.parse(String(calls[0].init!.body))).toEqual({ area: "billing", actor: "u_doyun", expert: true })
  })
})
