/* The engine keeps Term names unique across the whole installation: a second "Contract"
   becomes "Contract (ontology_src_<project>__<source>.public.contracts)". That internal
   database name is never shown; ids and query text keep the stored name. */
import { render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router"
import { afterEach, describe, expect, it, vi } from "vitest"

import { RelationChip } from "@/components/concept-sheet"
import { ChipLink, CitedText } from "@/components/playground/shared"
import { api, cleanDbRefs, cleanTableRef, conceptLabel } from "@/lib/api"

const RAW = "Contract (ontology_src_guide__quick.public.contracts)"
const RAW_DEFAULT = "Contract (ontology_src_quick2.public.contracts)"

function serve(body: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), {
    status: 200, headers: { "content-type": "application/json" },
  })))
}
afterEach(() => vi.unstubAllGlobals())

describe("display helpers", () => {
  it("names a concept without its table qualifier", () => {
    expect(conceptLabel(RAW)).toBe("Contract")
    expect(conceptLabel(RAW_DEFAULT)).toBe("Contract")
    expect(conceptLabel("Annual Recurring Revenue (ARR)")).toBe("Annual Recurring Revenue (ARR)")
    expect(conceptLabel("Customer")).toBe("Customer")
  })

  it("takes the internal database out of a sentence", () => {
    expect(cleanDbRefs(`Contract ID refers to ${RAW}`)).toBe("Contract ID refers to Contract")
    expect(cleanDbRefs(`${RAW} and ${RAW_DEFAULT} differ (see ARR)`)).toBe("Contract and Contract differ (see ARR)")
    expect(cleanDbRefs("rows of ontology_src_guide__quick.public.contracts")).toBe("rows of public.contracts")
    expect(cleanDbRefs("nothing to do (ARR)")).toBe("nothing to do (ARR)")
  })

  it("strips the database of a table in the default project too", () => {
    expect(cleanTableRef("ontology_src_quick.public.contracts")).toBe("public.contracts")
    expect(cleanTableRef("ontology_src_guide__quick.public.contracts")).toBe("public.contracts")
    expect(cleanTableRef("public.contracts")).toBe("public.contracts")
  })

  it("shows the clean name in a relation chip", () => {
    render(<RelationChip relation="same" term={RAW} />)
    expect(screen.getByText(/Contract$/)).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent("ontology_src_")
  })
})

describe("workbench answers", () => {
  const chip = { type: "term", id: "t1", label: RAW, link: "/ontology?concept=term-t1", graph_link: "/graph?focus=term-t1" }

  it("names a cited element and the answer text without the database", () => {
    render(
      <MemoryRouter>
        <CitedText text={`${RAW} has a status [E1].`} citations={{ E1: chip }} />
        <ChipLink chip={chip} refName="E1" />
      </MemoryRouter>,
    )
    expect(document.body).toHaveTextContent("Contract has a status")
    expect(document.body).not.toHaveTextContent("ontology_src_")
    expect(document.body.innerHTML).not.toContain("ontology_src_")
  })
})

describe("responses are tidied where they are read", () => {
  it("graph: node labels, the table tag and link sentences", async () => {
    serve({
      layer: "all", warnings: [], structured_sources: [], documents_sources: [], counts: { nodes: 2, edges: 1 },
      nodes: [
        { id: "term-1", label: RAW, type: "class", source: "quick", kind: "term", origin: "structured", layer: "structured" },
        { id: "doc-1", label: "Rules (a.b)", type: "document", source: "d", kind: "document", origin: "document", layer: "evidence" },
      ],
      edges: [{ id: "e1", source: "term-1", target: "doc-1", type: "semantic_fk", layer: "structured",
                label: `Contract ID refers to ${RAW}`, title: `Contract ID refers to ${RAW}` }],
    })
    const g = await api.graph()
    expect(g.nodes[0]).toMatchObject({ id: "term-1", label: "Contract", table_tag: "public.contracts" })
    expect(g.nodes[1].label).toBe("Rules (a.b)")
    expect(g.edges[0]).toMatchObject({ label: "Contract ID refers to Contract", title: "Contract ID refers to Contract" })
    const nb = await api.graphNeighborhood("term-1", 1, [])
    expect(nb.nodes[0].label).toBe("Contract")
  })

  it("mind map tree: every level", async () => {
    serve({ group: "term", revision: 1, tree: { id: "root", label: "", count: 2, group: "root", children: [
      { id: "a", label: RAW, count: 1, ref: "term-1", type: "class", children: [
        { id: "b", label: "Invoice (ontology_src_guide__quick.public.invoices)", count: 1, ref: "term-2", type: "class" },
      ] },
    ] } })
    const t = await api.graphTree("term")
    expect(t.tree.children![0].label).toBe("Contract")
    expect(t.tree.children![0].children![0].label).toBe("Invoice")
  })

  it("review items: the Term, the candidates and the rationale", async () => {
    const item = {
      id: "al:c1", category: "alignments", relation: "same", confidence: 0.9, suggested_action: "accept", decision: null,
      concept: { id: "c1", node: "concept-c1", name: "계약", kind: "entity", source: "docs", definition: "" },
      term: { id: "t1", node: "term-t1", name: RAW },
      candidates: [{ id: "t1", name: RAW, similarity: 0.9 }],
      rationale: `계약 is the same as ${RAW}.`,
    }
    serve({ items: [item], total: 1, page: 1, size: 20 })
    const page = await api.review()
    expect(page.items[0].term).toEqual({ id: "t1", node: "term-t1", name: "Contract" })
    expect(page.items[0].candidates![0].name).toBe("Contract")
    expect(page.items[0].rationale).toBe("계약 is the same as Contract.")
    serve({ item, decision: { decision: "accept" } })
    expect((await api.decide("al:c1", { decision: "accept" })).item.term!.name).toBe("Contract")
  })

  it("concept detail and list: linked names are clean, the concept keeps its own name for the tag", async () => {
    serve({
      id: "term-1", name: RAW, folded_into: { id: "term-9", name: RAW },
      alignment: { best: { label: RAW, relation: "same", accepted: true } },
      alignments: [{ with: "term-9", label: RAW, relation: "same", accepted: true }],
      relations: [{ other: "term-2", other_label: "Invoice (ontology_src_guide__quick.public.invoices)",
                    label: `Contract ID refers to ${RAW}`, predicate: "refers_to" }],
    })
    const c = await api.concept("term-1")
    expect(c.name).toBe(RAW)
    expect(c.folded_into!.name).toBe("Contract")
    expect(c.alignment.best!.label).toBe("Contract")
    expect(c.alignments[0].label).toBe("Contract")
    expect(c.relations[0]).toMatchObject({ other_label: "Invoice", label: "Contract ID refers to Contract" })
    serve({ items: [{ id: "c1", name: "계약", folded_into: { id: "term-1", name: RAW },
                      alignment: { best: { label: RAW, relation: "same", accepted: true } } }],
            total: 1, page: 1, size: 30 })
    const list = await api.concepts({})
    expect(list.items[0].folded_into!.name).toBe("Contract")
    expect(list.items[0].alignment.best!.label).toBe("Contract")
  })
})
