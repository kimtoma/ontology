import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { useState } from "react"

import { ConceptSheet } from "@/components/concept-sheet"
import { RunSheet } from "@/components/run-sheet"
import { parseConceptName } from "@/lib/api"
import { mockFetch, renderPage } from "@/test/utils"

const RUN = {
  id: "r1", kind: "build", source: null, status: "running", started_at: null, finished_at: null,
  error: null, params: {}, managed: false, steps: [], progress: {},
}
const CONCEPT = {
  id: "term-c", name: "Contract", kind: "term", origin: "structured", source: "hanbit", definition: "",
  synonyms: [], merged_concepts: [], folded_into: null, enriched_by: "", evidence_count: 0,
  alignment: { counts: {}, best: null }, revision: 2, description: "", attributes: [], relations: [],
  alignments: [], evidence: [], definitions: [], tables: [], individual_type: null,
}

class FakeEventSource {
  static CLOSED = 2
  readyState = 0
  onopen = null
  onerror = null
  addEventListener() {}
  close() {}
}

/** A button that opens *sheet* with an id, the way the pages do (state, not SheetTrigger). */
function Opener({ sheet }: { sheet: (id: string | null, close: () => void) => React.ReactNode }) {
  const [id, setId] = useState<string | null>(null)
  return (
    <>
      <button type="button" onClick={() => setId("x")}>Open</button>
      {sheet(id, () => setId(null))}
    </>
  )
}

async function expectFocusInsideThenBack(user: ReturnType<typeof userEvent.setup>) {
  const opener = screen.getByRole("button", { name: "Open" })
  await user.click(opener)
  const dialog = await screen.findByRole("dialog")
  await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true))
  // the first Tab stays inside the sheet
  await user.tab()
  expect(dialog.contains(document.activeElement)).toBe(true)
  await user.keyboard("{Escape}")
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
  await waitFor(() => expect(opener).toHaveFocus())
}

describe("sheets take the focus", () => {
  it("run sheet", async () => {
    vi.stubGlobal("EventSource", FakeEventSource)
    mockFetch({ "GET /runs/x": { ...RUN, id: "x" } })
    const user = userEvent.setup()
    renderPage(<Opener sheet={(id, close) => <RunSheet runId={id} onClose={close} />} />)
    await expectFocusInsideThenBack(user)
  })

  it("concept sheet", async () => {
    mockFetch({ "GET /ontology/concepts/x": { ...CONCEPT, id: "x" } })
    const user = userEvent.setup()
    renderPage(<Opener sheet={(id, close) => <ConceptSheet conceptId={id} onClose={close} />} />)
    await expectFocusInsideThenBack(user)
  })
})

describe("concept sheet hygiene", () => {
  it("parses internal table suffixes into crisp titles and monospace tags", () => {
    expect(parseConceptName("Contract (ontology_src_guide__quick.public.contracts)")).toEqual({
      title: "Contract", tableTag: "public.contracts",
    })
    expect(parseConceptName("Annual Recurring Revenue (ARR)")).toEqual({
      title: "Annual Recurring Revenue (ARR)", tableTag: null,
    })
  })

  it("separates LITERAL document attributes from SQL columns and notes placeholder base URI", async () => {
    mockFetch({
      "GET /ontology": {
        revision: 2, created_at: "2026-12-01T00:00:00Z", run_id: "r2", workspace: "ws",
        base_iri: "http://example.com/ontology#", sources: [], counts: {}, alignment: {},
      },
      "GET /ontology/concepts/term-c": {
        ...CONCEPT,
        name: "Contract (ontology_src_guide__quick.public.contracts)",
        tables: ["ontology_src_guide__quick.public.contracts"],
        attributes: [
          { id: "a1", label: "Amount", column: "amount", datatype: "numeric", range: "xsd:decimal", source: "quick", description: "" },
          { id: "a2", label: "Payment terms", column: "LITERAL", datatype: "LITERAL", range: "LITERAL", source: "docs", description: "" },
          { id: "a3", label: "Renewal window", column: "", datatype: "", range: "LITERAL", source: "docs", description: "" },
        ],
      },
    })
    renderPage(<ConceptSheet conceptId="term-c" onClose={() => {}} />)
    const dialog = await screen.findByRole("dialog")
    await within(dialog).findByText("Amount")

    // Heading cleaned + monospace table tag shown
    expect(within(dialog).getByRole("heading", { name: /Contract/ })).toHaveTextContent("Contract")
    expect(dialog.querySelector("[data-concept-table]")).toHaveTextContent("public.contracts")

    // Real SQL column rendered in table; LITERAL rows never appear in table
    const table = within(dialog).getByRole("table")
    expect(within(table).getByText("amount")).toBeInTheDocument()
    expect(within(table).queryByText("LITERAL")).toBeNull()
    expect(within(table).queryByText("Payment terms")).toBeNull()

    // Document-extracted attributes rendered cleanly in their own quiet list
    const docList = within(dialog).getByTestId("doc-attributes-list")
    expect(within(docList).getByText("Payment terms")).toBeInTheDocument()
    expect(within(docList).getByText("Renewal window")).toBeInTheDocument()
    expect(docList.textContent).not.toContain("LITERAL")

    // CURIE pill, copy button and placeholder base URI note
    expect(dialog.querySelector("[data-concept-curie]")).toHaveTextContent("onto:term-c")
    expect(dialog.querySelector("#concept-copy-uri")).not.toBeNull()
    expect(await within(dialog).findByText(/http:\/\/example\.com\/ontology#/)).toBeInTheDocument()
  })
})
