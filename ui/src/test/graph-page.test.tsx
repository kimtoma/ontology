import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import type { ExploreCanvasProps } from "@/components/graph/explore-canvas"
import { mockFetch, renderRouted } from "@/test/utils"

const webgl = vi.hoisted(() => ({ value: false }))
vi.mock("@/lib/webgl", () => ({ hasWebGL: () => webgl.value }))
vi.mock("@/components/graph/graph-2d", () => ({
  default: (p: { nodes: unknown[]; links: unknown[] }) =>
    <div data-testid="canvas-2d">{p.nodes.length}/{p.links.length}</div>,
}))
vi.mock("@/components/graph/graph-3d", () => ({
  default: (p: { nodes: unknown[] }) => <div data-testid="canvas-3d">{p.nodes.length}</div>,
}))
// the Explore canvas as plain buttons: click selects, double-click explores, "+N" reveals
vi.mock("@/components/graph/explore-canvas", () => ({
  default: (p: ExploreCanvasProps) => (
    <div data-testid="explore" data-center={p.centerId} data-selected={p.selectedId ?? ""}
         data-dimmed={[...p.dimmed].sort().join(",")} data-layout={p.layout}>
      {p.elements.map((e) => (e.group === "nodes" ? (
        <button key={e.data.id} type="button" data-node={e.data.id}
                onClick={() => (e.data.more ? p.onMore(e.data.of!) : p.onSelect(e.data.id))}
                onDoubleClick={() => p.onExplore(e.data.id)}>
          {e.data.name}
        </button>
      ) : null))}
    </div>
  ),
}))

const GRAPH = {
  layer: "all", warnings: [], structured_sources: ["hanbit"], documents_sources: ["docs"],
  counts: { nodes: 2, edges: 1, total_nodes: 5 }, truncated: true, max_nodes: 2,
  nodes: [
    { id: "t1", label: "Contract", type: "class", source: "hanbit", kind: "term", origin: "aligned", layer: "structured" },
    { id: "t2", label: "Customer", type: "class", source: "hanbit", kind: "term", origin: "structured", layer: "structured" },
  ],
  edges: [{ id: "fk", source: "t1", target: "t2", type: "semantic_fk", label: "fk", layer: "structured" }],
}

/* t1 Contract (aligned Term) -fk- t2 Customer; c1 Payment -document- t1; c2 Invoice -isa- c1;
   c1 -evidence- d1 (a source document) */
const RICH = {
  ...GRAPH, truncated: false, counts: { nodes: 5, edges: 4, total_nodes: 5 },
  nodes: [
    ...GRAPH.nodes,
    { id: "c1", label: "Payment", type: "class", source: "docs", kind: "process", origin: "document", layer: "documents", synonyms: ["결제"] },
    { id: "c2", label: "Invoice", type: "class", source: "docs", kind: "entity", origin: "document", layer: "documents" },
    { id: "d1", label: "terms.pdf", type: "document", source: "docs", kind: "document", origin: "document", layer: "evidence" },
  ],
  edges: [
    ...GRAPH.edges,
    { id: "pays", source: "c1", target: "t1", type: "document", label: "pays", layer: "documents" },
    { id: "sub", source: "c2", target: "c1", type: "subclass_of", label: "subClassOf", layer: "documents" },
    { id: "ev", source: "c1", target: "d1", type: "evidence", label: "evidence", layer: "evidence" },
  ],
}

beforeEach(() => {
  // the page sizes the canvas from its box; jsdom has no layout
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(800)
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(600)
})
afterEach(() => vi.restoreAllMocks())

async function renderGraph(path = "/graph", graph: unknown = GRAPH) {
  const { default: GraphPage } = await import("@/pages/graph")
  const mock = mockFetch({ "GET /ontology/graph": graph })
  router = renderRouted(<GraphPage />, path).router
  return mock
}
const explorer = () => screen.findByTestId("explore")
const nodesShown = (el: HTMLElement) => [...el.querySelectorAll("[data-node]")].map((b) => b.getAttribute("data-node")).sort()
let router: ReturnType<typeof renderRouted>["router"]
const search = () => new URLSearchParams(router.state.location.search)

describe("Explore (default view)", () => {
  it("centers on the most connected Term and opens its card", async () => {
    await renderGraph("/graph", RICH)
    const canvas = await explorer()
    expect(canvas).toHaveAttribute("data-center", "t1")
    expect(nodesShown(canvas)).toEqual(["c1", "t1", "t2"])  // depth 1, evidence off
    expect(screen.getByRole("radio", { name: "Explore" })).toHaveAttribute("aria-checked", "true")
    expect((await screen.findByText("Contract", { selector: "h2" })).closest("#graph-detail")).toHaveAttribute("data-node", "t1")
    expect(screen.getByRole("button", { name: "Center of the view" })).toBeDisabled()
    await waitFor(() => expect(window.__ontologyGraphStats).toMatchObject({
      view: "explore", renderer: "explore", nodes: 3, links: 2, center: "t1", depth: 1,
      origins: { aligned: 1, structured: 1, document: 1 }, rings: 1,
    }))
    // the whole graph with the evidence layer, filtered client-side
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toBe("/api/ontology/graph?layer=all&evidence=true")
  })

  it("takes depth and relations from the URL and writes them back", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph?depth=2", RICH)
    const canvas = await explorer()
    expect(nodesShown(canvas)).toEqual(["c1", "c2", "t1", "t2"])
    await user.click(screen.getByRole("radio", { name: "3" }))
    expect(search().get("depth")).toBe("3")
    await user.click(screen.getByRole("button", { name: /Evidence/, pressed: false }))
    await waitFor(() => expect(nodesShown(canvas)).toContain("d1"))
    expect(search().get("rel")).toBe("document,related,isa,fk,same,evidence")
    // only broader/narrower: laid out top-down
    for (const name of ["Document relation", "Related", "Foreign key", "Same", "Evidence"]) {
      await user.click(screen.getByRole("button", { name, pressed: true }))
    }
    expect(canvas).toHaveAttribute("data-layout", "dagre")
    expect(nodesShown(canvas)).toEqual(["t1"])
  })

  it("dims a legend kind (never hides it) and lists it as a removable filter", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph", RICH)
    const canvas = await explorer()
    await user.click(document.querySelector("[data-legend=document]")!)
    expect(canvas).toHaveAttribute("data-dimmed", "c1")
    expect(nodesShown(canvas)).toContain("c1")
    expect(search().getAll("f")).toEqual(["document"])
    await user.click(screen.getByRole("button", { name: "Show Document concept again" }))
    expect(canvas).toHaveAttribute("data-dimmed", "")
    expect(search().has("f")).toBe(false)
  })

  it("recenters from the card, the canvas or a +N node, with back, forward and start over", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph", RICH)
    const canvas = await explorer()
    await user.click(within(canvas).getByText("Payment"))
    expect(await screen.findByText("Payment", { selector: "h2" })).toBeInTheDocument()
    expect(document.querySelector("[data-section=neighbours-document]")).toHaveTextContent("Document relation (1)")
    expect(document.querySelector("[data-section=neighbours-evidence]")).toHaveTextContent("terms.pdf")
    await user.click(screen.getByRole("button", { name: "Explore from here" }))
    await waitFor(() => expect(canvas).toHaveAttribute("data-center", "c1"))
    expect(search().get("focus")).toBe("c1")
    await user.dblClick(within(canvas).getByText("Invoice"))
    await waitFor(() => expect(canvas).toHaveAttribute("data-center", "c2"))
    expect(within(screen.getByRole("navigation", { name: "Visited nodes" })).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["Contract", "Payment", "Invoice"])
    await user.click(screen.getByRole("button", { name: "Back" }))
    await waitFor(() => expect(canvas).toHaveAttribute("data-center", "c1"))
    await user.click(screen.getByRole("button", { name: "Forward" }))
    await waitFor(() => expect(canvas).toHaveAttribute("data-center", "c2"))
    await user.click(screen.getByRole("button", { name: /Start over/ }))
    await waitFor(() => expect(canvas).toHaveAttribute("data-center", "t1"))
  })

  it("caps a node's neighbours at 25 behind a +N more node", async () => {
    const user = userEvent.setup()
    const leaves = Array.from({ length: 28 }, (_, i) => ({
      id: `l${i}`, label: `Leaf ${i}`, type: "class", source: "docs", kind: "entity", origin: "document", layer: "documents",
    }))
    await renderGraph("/graph", {
      ...RICH, nodes: [...GRAPH.nodes, ...leaves],
      edges: leaves.map((l) => ({ id: `e${l.id}`, source: "t1", target: l.id, type: "document", label: "has", layer: "documents" })),
    })
    const canvas = await explorer()
    expect(nodesShown(canvas)).toHaveLength(1 + 25 + 1)
    await user.click(within(canvas).getByText("+3 more"))
    await waitFor(() => expect(nodesShown(canvas)).toHaveLength(29))
  })

  it("searches names and synonyms with a result count and recenters on the pick", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph", RICH)
    const canvas = await explorer()
    await user.click(screen.getByRole("button", { name: /Find node/ }))
    await user.type(screen.getByPlaceholderText("Node name or synonym…"), "결제")
    expect(await screen.findByText("1 result")).toBeInTheDocument()
    await user.click(screen.getByRole("option", { name: /Payment/ }))
    await waitFor(() => expect(canvas).toHaveAttribute("data-center", "c1"))
  })

  it("selects and centers on the ?focus node", async () => {
    await renderGraph("/graph?focus=t2")
    expect(await explorer()).toHaveAttribute("data-center", "t2")
    const detail = await screen.findByText("Customer", { selector: "h2" })
    expect(detail.closest("#graph-detail")).toHaveAttribute("data-node", "t2")
  })

  it("turns the evidence links on for a ?focus source document", async () => {
    await renderGraph("/graph?focus=d1", RICH)
    expect(await screen.findByText(/Turned on evidence links to show “terms.pdf”/)).toBeInTheDocument()
    await waitFor(() => expect(nodesShown(screen.getByTestId("explore"))).toEqual(["c1", "d1"]))
  })

  it("says so when the ?focus node is not in the graph the server sent", async () => {
    await renderGraph("/graph?focus=t9")
    expect(await screen.findByText(/“t9” is not among the 2 best-connected nodes shown/)).toBeInTheDocument()
    expect(await explorer()).toHaveAttribute("data-center", "t1")
  })
})

describe("3D map view", () => {
  it("falls back to the 2D canvas with a badge when WebGL is unavailable", async () => {
    webgl.value = false
    await renderGraph("/graph?view=3d")
    expect(await screen.findByTestId("canvas-2d")).toHaveTextContent("2/1")
    expect(screen.getByText("2D fallback")).toBeInTheDocument()
    expect(screen.getByText(/Showing the 2 best-connected of 5 nodes/)).toBeInTheDocument()
    await waitFor(() => expect(window.__ontologyGraphStats).toMatchObject({
      view: "3d", nodes: 2, links: 1, renderer: "2d", layers: ["structured", "documents", "aligned"],
      origins: { aligned: 1, structured: 1 }, rings: 1,
    }))
  })

  it("renders the 3D canvas when WebGL is available", async () => {
    webgl.value = true
    await renderGraph("/graph?view=3d")
    expect(await screen.findByTestId("canvas-3d")).toHaveTextContent("2")
    expect(screen.queryByText("2D fallback")).not.toBeInTheDocument()
    expect(screen.queryByTestId("explore")).not.toBeInTheDocument()
  })

  it("opens for old links (?renderer=2d, ?layer=) and takes the layer from the URL", async () => {
    webgl.value = true
    await renderGraph("/graph?renderer=2d&layer=structured&evidence=1")
    expect(await screen.findByTestId("canvas-2d")).toHaveTextContent("2/1")
    expect(screen.getByText("2D view")).toBeInTheDocument()
    await waitFor(() => expect(window.__ontologyGraphStats?.layers).toEqual(["structured", "evidence"]))
    expect(screen.getByRole("radio", { name: "Structured" })).toHaveAttribute("aria-checked", "true")
    expect(screen.getByRole("radio", { name: "3D map" })).toHaveAttribute("aria-checked", "true")
    // origin colours by default, with a legend entry per origin present
    expect(document.querySelector("[data-legend=aligned]")).not.toBeNull()
    expect(document.querySelector("[data-legend=structured]")).not.toBeNull()
  })

  it("dims legend kinds in 3D too", async () => {
    const user = userEvent.setup()
    webgl.value = false
    await renderGraph("/graph?view=3d")
    await screen.findByTestId("canvas-2d")
    await user.click(document.querySelector("[data-legend=structured]")!)
    await waitFor(() => expect(window.__ontologyGraphStats?.dimmed).toBe(1))
  })

  it("switches to all layers, and says so, when the ?focus node is in another layer", async () => {
    webgl.value = false
    const graph = {
      ...GRAPH, truncated: false, counts: { nodes: 3, edges: 1, total_nodes: 3 },
      nodes: [...GRAPH.nodes, { id: "c1", label: "Payment state", type: "concept", source: "docs",
                                kind: "concept", origin: "document", layer: "documents" }],
    }
    await renderGraph("/graph?view=3d&layer=structured&focus=c1", graph)
    expect(await screen.findByText(/Switched to all layers to show “Payment state”/)).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole("radio", { name: "All" })).toHaveAttribute("aria-checked", "true"))
    expect((await screen.findByText("Payment state", { selector: "h2" })).closest("#graph-detail"))
      .toHaveAttribute("data-node", "c1")
  })

  it("offers Explore from here on a 3D selection", async () => {
    const user = userEvent.setup()
    webgl.value = false
    await renderGraph("/graph?view=3d&focus=t2")
    await screen.findByText("Customer", { selector: "h2" })
    await user.click(screen.getByRole("button", { name: "Explore from here" }))
    expect(await explorer()).toHaveAttribute("data-center", "t2")
    expect(search().get("view")).toBeNull()
  })
})

it("links to Build when there is no snapshot", async () => {
  await renderGraph("/graph", () => new Response(JSON.stringify({ error: "no_snapshot", detail: "no" }),
                                                 { status: 404, headers: { "content-type": "application/json" } }))
  expect(await screen.findByText("No ontology yet")).toBeInTheDocument()
})
