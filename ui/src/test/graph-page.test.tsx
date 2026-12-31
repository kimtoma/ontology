import { act, cleanup, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import type { ExploreCanvasProps } from "@/components/graph/explore-canvas"
import type { MindmapCanvasProps } from "@/components/graph/mindmap-canvas"
import type { GraphJson, MindTreeNode } from "@/lib/api"
import { relKind } from "@/lib/graph-explore"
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

// the Mind map canvas as plain buttons: a branch toggles, a concept selects, "+N" reveals
vi.mock("@/components/graph/mindmap-canvas", () => ({
  default: (p: MindmapCanvasProps) => (
    <div data-testid="mindmap" data-scene={p.sceneKey}>
      {p.elements.map((e) => {
        if (e.group !== "nodes") return null
        const d = e.data as { id: string; name: string; label: string; ref?: string; more?: boolean; of?: string; selected?: boolean }
        return (
          <button key={d.id} type="button" data-mm={d.id} data-ref={d.ref} data-classes={e.classes}
                  data-selected={d.selected ? "1" : undefined}
                  onClick={() => (d.more ? p.onMore(d.of!) : d.ref ? p.onSelect(d.ref, d.id) : p.onToggle(d.id))}>
            {d.label}
          </button>
        )
      })}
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
  // a wide desktop: the controls column starts open (below 1520 px it starts folded)
  setViewport(1600)
})
afterEach(() => { vi.restoreAllMocks(); setViewport(1024) })
const setViewport = (width: number) => Object.defineProperty(window, "innerWidth", { configurable: true, writable: true, value: width })

/** `/ontology/graph/neighborhood` over *whole*: what the server does, in a few lines. */
function hoodRoute(whole: GraphJson) {
  return (url: string) => {
    const p = new URL(url, "http://x").searchParams
    const id = p.get("id")!
    if (!whole.nodes.some((n) => n.id === id)) {
      return new Response(JSON.stringify({ error: "unknown_node", detail: "no" }), { status: 404, headers: { "content-type": "application/json" } })
    }
    const rels = new Set((p.get("rel") ?? "").split(",").filter(Boolean))
    const edges = whole.edges.filter((e) => rels.has(relKind(e)))
    const hops = new Map([[id, 0]])
    for (let d = 1; d <= Number(p.get("depth")); d++) {
      for (const e of edges) {
        for (const [a, b] of [[e.source, e.target], [e.target, e.source]]) {
          if (hops.get(a) === d - 1 && !hops.has(b)) hops.set(b, d)
        }
      }
    }
    const degree = (n: string) => whole.edges.filter((e) => e.type !== "evidence" && (e.source === n || e.target === n)).length
    return {
      ...whole, center: id, depth: Number(p.get("depth")), rels: [...rels], limit: 1500, truncated: false,
      nodes: whole.nodes.filter((n) => hops.has(n.id)).map((n) => ({ ...n, degree: degree(n.id) })),
      edges: edges.filter((e) => hops.has(e.source) && hops.has(e.target)),
    }
  }
}

async function renderGraph(path = "/graph", graph: unknown = GRAPH, routes: Record<string, unknown> = {}) {
  const { default: GraphPage } = await import("@/pages/graph")
  const mock = mockFetch({ "GET /ontology/graph": graph, ...routes })
  router = renderRouted(<GraphPage />, path).router
  return mock
}
const explorer = () => screen.findByTestId("explore")
const nodesShown = (el: HTMLElement) => [...el.querySelectorAll("[data-node]")].map((b) => b.getAttribute("data-node")).sort()
let router: ReturnType<typeof renderRouted>["router"]
const search = () => new URLSearchParams(router.state.location.search)

describe("Explore detail card on a truncated graph", () => {
  const TRUNC = { ...RICH, truncated: true }

  it("holds a same-size placeholder, then shows the connections once, from the node's own neighbourhood", async () => {
    const { calls } = await renderGraph("/graph", TRUNC, { "GET /ontology/graph/neighborhood": hoodRoute(RICH as GraphJson) })
    const detail = await screen.findByText("Contract", { selector: "h2" })
    const card = detail.closest("#graph-detail")!
    const groups = () => [...card.querySelectorAll("[data-section^=neighbours-]")].map((e) => e.getAttribute("data-section"))
    await waitFor(() => expect(groups()).toContain("neighbours-document"))
    expect(card.querySelector("[data-neighbours-loading]")).toBeNull()
    // the card asks for the selected node's depth-1 neighbourhood, whatever the scene's depth is
    const asks = calls.filter((c) => c.path === "/ontology/graph/neighborhood")
      .map((c) => new URL(c.url, "http://x").searchParams)
    expect(asks.some((p) => p.get("id") === "t1" && p.get("depth") === "1")).toBe(true)
    const before = groups()
    // the scene changes (a deeper neighbourhood arrives): the card's groups are not rebuilt
    await router.navigate("/graph?depth=2", { replace: true })
    await screen.findByTestId("explore")
    await waitFor(() => expect(calls.some((c) => new URL(c.url, "http://x").searchParams.get("depth") === "2")).toBe(true))
    expect(groups()).toEqual(before)
    expect(card.querySelector("[data-neighbours-loading]")).toBeNull()
  })
})

describe("Explore detail card waits for both answers", () => {
  it("renders the concept detail and the connections together, never one above the other late", async () => {
    let release!: () => void
    const held = new Promise<void>((r) => { release = r })
    // concept ids start with term-/concept-: only those have a concept detail to wait for
    const WHOLE = {
      ...GRAPH, truncated: true,
      nodes: [{ ...GRAPH.nodes[0], id: "term-a" }, { ...GRAPH.nodes[1], id: "term-b" }],
      edges: [{ ...GRAPH.edges[0], source: "term-a", target: "term-b" }],
    }
    const { fn } = await renderGraph("/graph", WHOLE, {
      "GET /ontology/graph/neighborhood": hoodRoute({ ...WHOLE, truncated: false } as GraphJson),
      "GET /ontology/concepts/term-a": { id: "term-a", name: "Contract", kind: "term", origin: "aligned", status: "accepted",
        definition: "d", definitions: ["The agreement."], description: "", synonyms: [], tables: [], attributes: [],
        merged_concepts: [], folded_into: null, alignments: [], relations: [], evidence: [], evidence_count: 0,
        source: "hanbit", decisions: [], rejected_aliases: [] },
    })
    const inner = fn.getMockImplementation()!
    fn.mockImplementation(async (input, init) => {
      if (String(input).includes("/ontology/concepts/term-a")) await held
      return inner(input, init)
    })
    const card = (await screen.findByText("Contract", { selector: "h2" })).closest("#graph-detail")!
    // the connections have long since answered, but nothing below the header is shown yet
    await new Promise((r) => setTimeout(r, 100))
    expect(card.querySelector("[data-detail-loading]")).not.toBeNull()
    expect(card.querySelector("[data-section^=neighbours-]")).toBeNull()
    expect(card.querySelector("[data-section=definition]")).toBeNull()
    expect(card.querySelector("[data-section=source]")).toBeNull()
    release()
    await waitFor(() => expect(card.querySelector("[data-detail-loading]")).toBeNull())
    expect(card.querySelector("[data-section=definition]")).not.toBeNull()
    expect(card.querySelector("[data-section=source]")).not.toBeNull()
    expect(card.querySelector("[data-section^=neighbours-]")).not.toBeNull()
  })
})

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
    await renderGraph("/graph?focus=t2", RICH)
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
    await renderGraph("/graph?focus=t9", { ...RICH, nodes: RICH.nodes.slice(0, 2), edges: RICH.edges.slice(0, 1) })
    expect(await screen.findByText(/“t9” is not in the graph/)).toBeInTheDocument()
    expect(await explorer()).toHaveAttribute("data-center", "t1")
  })
})

describe("Explore over a truncated graph", () => {
  // the server sent t1 and t2 only (cap 2); the whole graph is RICH
  const routes = { "GET /ontology/graph/neighborhood": hoodRoute(RICH as GraphJson) }

  it("draws the exact neighbourhood from the server, nodes the graph left out included", async () => {
    const mock = await renderGraph("/graph", GRAPH, routes)
    const canvas = await explorer()
    await waitFor(() => expect(nodesShown(canvas)).toEqual(["c1", "t1", "t2"]))
    expect(mock.calls.find((c) => c.path === "/ontology/graph/neighborhood")!.url)
      .toBe("/api/ontology/graph/neighborhood?id=t1&depth=1&rel=document%2Crelated%2Cisa%2Cfk%2Csame")
    await waitFor(() => expect(window.__ontologyGraphStats).toMatchObject({ view: "explore", exact: true, nodes: 3 }))
    // c1 is not in the truncated graph: its card and its own neighbourhood still work
    const user = userEvent.setup()
    await user.click(within(canvas).getByText("Payment"))
    expect((await screen.findByText("Payment", { selector: "h2" })).closest("#graph-detail")).toHaveAttribute("data-node", "c1")
    await user.click(screen.getByRole("button", { name: "Explore from here" }))
    await waitFor(() => expect(canvas).toHaveAttribute("data-center", "c1"))
    await waitFor(() => expect(nodesShown(canvas)).toEqual(["c1", "c2", "t1"]))
  })

  it("follows a neighbour in the detail card even when the truncated graph left it out", async () => {
    await renderGraph("/graph", GRAPH, routes)
    const canvas = await explorer()
    await waitFor(() => expect(nodesShown(canvas)).toEqual(["c1", "t1", "t2"]))
    const user = userEvent.setup()
    await user.click(within(canvas).getByText("Payment"))
    const detail = (await screen.findByText("Payment", { selector: "h2" })).closest<HTMLElement>("#graph-detail")!
    // Invoice (c2) is a neighbour of Payment that neither the graph nor the scene holds
    await user.click(await within(detail).findByRole("button", { name: /Invoice/ }))
    await waitFor(() => expect(canvas).toHaveAttribute("data-center", "c2"))
  })

  it("opens a ?focus node the truncated graph left out", async () => {
    await renderGraph("/graph?focus=c2", GRAPH, routes)
    const canvas = await explorer()
    await waitFor(() => expect(canvas).toHaveAttribute("data-center", "c2"))
    await waitFor(() => expect(nodesShown(canvas)).toEqual(["c1", "c2"]))
  })

  it("falls back to the start for a ?focus the server does not know", async () => {
    await renderGraph("/graph?focus=t9", GRAPH, routes)
    expect(await screen.findByText(/“t9” is not in the graph/)).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId("explore")).toHaveAttribute("data-center", "t1"))
  })
})

/* source grouping of RICH: hanbit > term > (Contract, Customer); docs > entity > (Invoice, 30 leaves),
   process > Payment */
const leafOf = (id: string, label: string, extra: Partial<MindTreeNode> = {}): MindTreeNode => ({
  id: `x>${id}`, ref: id, label, count: 0, type: "class", kind: "entity", origin: "document", source: "docs", ...extra,
})
const MANY = Array.from({ length: 30 }, (_, i) => leafOf(`m${i}`, `Many ${i}`))
const SOURCE_TREE: MindTreeNode = {
  id: "root", label: "toy", group: "root", count: 34, children: [
    { id: "s:hanbit", label: "hanbit", group: "source", key: "hanbit", count: 2, children: [
      { id: "s:hanbit>k:term", label: "term", group: "kind", key: "term", count: 2, children: [
        leafOf("t1", "Contract", { kind: "term", origin: "aligned", source: "hanbit" }),
        leafOf("t2", "Customer", { kind: "term", origin: "structured", source: "hanbit" }),
      ] },
    ] },
    { id: "s:docs", label: "docs", group: "source", key: "docs", count: 32, children: [
      { id: "s:docs>k:entity", label: "entity", group: "kind", key: "entity", count: 31, children: [leafOf("c2", "Invoice"), ...MANY] },
      { id: "s:docs>k:process", label: "process", group: "kind", key: "process", count: 1, children: [
        leafOf("c1", "Payment", { kind: "process" }),
      ] },
    ] },
  ],
}
const TERM_TREE: MindTreeNode = {
  id: "root", label: "toy", group: "root", count: 3, children: [
    { ...leafOf("t1", "Contract", { kind: "term", origin: "aligned", source: "hanbit" }), id: "t:t1", count: 2, children: [
      { ...leafOf("c1", "Payment", { kind: "process", rel: "document" }), id: "t:t1>c1", count: 1, children: [
        leafOf("d1", "terms.pdf", { type: "document", kind: "document" }),
      ] },
    ] },
    { id: "t:~unlinked", label: "", group: "unlinked", count: 1, children: [leafOf("c2", "Invoice")] },
  ],
}

describe("Mind map view", () => {
  const routes = {
    "GET /ontology/graph/tree": (url: string) => ({
      group: new URL(url, "http://x").searchParams.get("group"), revision: 3,
      tree: new URL(url, "http://x").searchParams.get("group") === "term" ? TERM_TREE : SOURCE_TREE,
    }),
  }
  const mindmap = () => screen.findByTestId("mindmap")
  const shown = (el: HTMLElement) => [...el.querySelectorAll("[data-mm]")].map((b) => b.getAttribute("data-mm"))

  it("opens two levels of the source grouping, with counts, and the tree beside it", async () => {
    const mock = await renderGraph("/graph?view=mindmap", RICH, routes)
    const map = await mindmap()
    expect(shown(map)).toEqual(["root", "s:hanbit", "s:hanbit>k:term", "s:docs", "s:docs>k:entity", "s:docs>k:process"])
    expect(within(map).getByText("Term · 2 ▸")).toHaveAttribute("data-classes", expect.stringContaining("closed"))
    expect(screen.getByRole("radio", { name: "Mind map" })).toHaveAttribute("aria-checked", "true")
    expect(mock.calls.some((c) => c.url === "/api/ontology/graph/tree?group=source")).toBe(true)
    const tree = document.getElementById("graph-tree")!
    expect(within(tree).getByText("hanbit")).toBeInTheDocument()
    await waitFor(() => expect(window.__ontologyGraphStats).toMatchObject({ view: "mindmap", renderer: "mindmap", group: "source", nodes: 6 }))
  })

  it("opens and closes branches from the canvas and the tree alike, and expands or collapses all", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph?view=mindmap", RICH, routes)
    const map = await mindmap()
    await user.click(within(map).getByText("Term · 2 ▸"))
    expect(shown(map)).toContain("x>t1")
    const toggle = document.querySelector("[data-tree-toggle='s:hanbit>k:term']")!
    expect(toggle).toHaveAttribute("aria-expanded", "true")
    await user.click(toggle)  // the tree closes it on the map too
    expect(shown(map)).not.toContain("x>t1")
    await user.click(screen.getByRole("button", { name: "Expand all" }))
    // the 31 entities show 25 and a +6 more row
    expect(shown(map).filter((id) => id?.startsWith("x>m"))).toHaveLength(24)
    await user.click(within(map).getByText("+6 more"))
    expect(shown(map).filter((id) => id?.startsWith("x>m"))).toHaveLength(30)
    await user.click(screen.getByRole("button", { name: "Collapse all" }))
    expect(shown(map)).toEqual(["root", "s:hanbit", "s:docs"])
  })

  it("opens the card of a concept, which explores from it", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph?view=mindmap", RICH, routes)
    const map = await mindmap()
    await user.click(within(map).getByText("Process · 1 ▸"))
    await user.click(within(map).getByText("Payment"))
    expect((await screen.findByText("Payment", { selector: "h2" })).closest("#graph-detail")).toHaveAttribute("data-node", "c1")
    expect(within(map).getByText("Payment")).toHaveAttribute("data-selected", "1")
    await user.click(screen.getByRole("button", { name: "Explore from here" }))
    expect(await explorer()).toHaveAttribute("data-center", "c1")
    expect(search().get("view")).toBeNull()
    expect(search().get("focus")).toBe("c1")
  })

  it("reveals and selects a search pick, behind a +N more row if need be", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph?view=mindmap", { ...RICH, nodes: [...RICH.nodes, { id: "m29", label: "Many 29", type: "class", source: "docs", kind: "entity", origin: "document", layer: "documents" }] }, routes)
    const map = await mindmap()
    await user.click(screen.getByRole("button", { name: /Find node/ }))
    await user.type(screen.getByPlaceholderText("Node name or synonym…"), "Many 29")
    await user.click(await screen.findByRole("option", { name: /Many 29/ }))
    await waitFor(() => expect(shown(map)).toContain("x>m29"))
    expect(within(map).getByText("Many 29")).toHaveAttribute("data-selected", "1")
    expect(await screen.findByText("Many 29", { selector: "h2" })).toBeInTheDocument()
  })

  it("filters the tree, and a pick opens its branch on the map", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph?view=mindmap", RICH, routes)
    const map = await mindmap()
    await user.type(screen.getByRole("textbox", { name: "Filter the tree" }), "invoice")
    expect(screen.getByText("1 match")).toBeInTheDocument()
    await user.click(within(document.getElementById("graph-tree")!).getByText("Invoice"))
    expect(shown(map)).toContain("x>c2")
    expect(await screen.findByText("Invoice", { selector: "h2" })).toBeInTheDocument()
  })

  it("switches the grouping through the URL and dims legend kinds", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph?view=mindmap&f=document", RICH, routes)
    await mindmap()
    await user.click(screen.getByRole("radio", { name: /Term → linked concepts/ }))
    await waitFor(() => expect(search().get("group")).toBe("term"))
    await waitFor(() => expect(shown(screen.getByTestId("mindmap"))).toContain("t:t1"))
    const map = screen.getByTestId("mindmap")
    expect(map).toHaveAttribute("data-scene", "term|3")
    expect(within(map).getByText("Concepts linked to no Term · 1")).toBeInTheDocument()
    // Payment and Invoice are document concepts: dimmed by ?f=document
    expect(within(map).getByText("Payment · 1 ▸")).toHaveAttribute("data-classes", expect.stringContaining("dim"))
    expect(within(map).getByText("Contract · 2")).not.toHaveAttribute("data-classes", expect.stringContaining("dim"))
    await waitFor(() => expect(window.__ontologyGraphStats).toMatchObject({ group: "term", dimmed: 2 }))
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
    await renderGraph("/graph?view=3d&focus=t2", GRAPH, { "GET /ontology/graph/neighborhood": hoodRoute(GRAPH as GraphJson) })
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

describe("toolbar stability across views", () => {
  it("has the same find button, view switch and controls panel in every view", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph", RICH)
    await explorer()
    const shape = () => {
      const find = screen.getByRole("button", { name: /Find node/ })
      const views = document.getElementById("graph-views")!
      return {
        findLabel: find.textContent,
        findClass: find.className,
        viewsClass: views.className,
        viewButtons: [...views.querySelectorAll("button")].map((b) => b.className.replace(/bg-background text-foreground shadow-border-small|text-muted-foreground hover:text-foreground/, "")),
        toolbar: find.parentElement!.className,
        column: find.closest("[class*=w-\\[18]")?.className,
      }
    }
    const explore = shape()
    expect(explore.findLabel).toContain("Find node")
    for (const view of ["Mind map", "3D map"]) {
      await user.click(screen.getByRole("radio", { name: view }))
      await waitFor(() => expect(screen.getByRole("radio", { name: view })).toBeChecked())
      // the panel (or its skeleton while the view's data loads) is in the same column
      expect(document.querySelector("#graph-panel, #graph-panel-loading")).not.toBeNull()
      expect(shape()).toEqual(explore)
    }
  })
})

describe("controls column, catalog link and the chrome's height", () => {
  it("fills the viewport under the 3.5 rem header", async () => {
    await renderGraph("/graph", RICH)
    await explorer()
    expect(document.getElementById("graph-page")!.className).toContain("h-[calc(100svh-3.5rem)]")
  })

  it("folds the controls into a rail and back, giving the canvas the room", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph", RICH)
    await explorer()
    const page = document.getElementById("graph-page")!
    const column = document.getElementById("graph-controls-column")!
    const canvas = document.getElementById("graph-canvas")!
    expect(page).toHaveAttribute("data-controls", "open")
    expect(document.getElementById("graph-panel")).not.toBeNull()
    expect(canvas.className).toContain("left-[18.5rem]")
    await user.click(screen.getByRole("button", { name: "Hide controls" }))
    expect(page).toHaveAttribute("data-controls", "collapsed")
    expect(document.getElementById("graph-panel")).toBeNull()
    // the view switch stays in the rail, as icon buttons
    const railViews = within(document.getElementById("graph-views")!).getAllByRole("radio")
    expect(railViews.map((r) => r.getAttribute("aria-label"))).toEqual(["Explore", "Mind map", "3D map"])
    expect(railViews[0]).toHaveAttribute("aria-checked", "true")
    expect(column.className).toContain("w-[3.75rem]")
    expect(canvas.className).toContain("left-[3.75rem]")
    // find and the catalog stay one click away in the rail
    expect(screen.getByRole("button", { name: "Find node" })).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Catalog" })).toHaveAttribute("href", "/ontology")
    const show = screen.getByRole("button", { name: "Show controls" })
    expect(show).toHaveAttribute("aria-expanded", "false")
    await user.click(show)
    expect(page).toHaveAttribute("data-controls", "open")
    expect(document.getElementById("graph-panel")).not.toBeNull()
  })

  it("starts folded below 1520 px", async () => {
    setViewport(1100)
    await renderGraph("/graph", RICH)
    await explorer()
    expect(document.getElementById("graph-page")).toHaveAttribute("data-controls", "collapsed")
    expect(document.getElementById("graph-panel")).toBeNull()
    expect(screen.getByRole("button", { name: "Show controls" })).toBeInTheDocument()
  })

  it("switches the view from the folded rail", async () => {
    const user = userEvent.setup()
    setViewport(1100)
    await renderGraph("/graph", RICH)
    await explorer()
    await user.click(within(document.getElementById("graph-views")!).getByRole("radio", { name: "Mind map" }))
    await waitFor(() => expect(document.getElementById("graph-page")).toHaveAttribute("data-view", "mindmap"))
    expect(document.getElementById("graph-page")).toHaveAttribute("data-controls", "collapsed")
    expect(within(document.getElementById("graph-views")!).getByRole("radio", { name: "Mind map" })).toHaveAttribute("aria-checked", "true")
  })

  it("folds and unfolds when the window is resized across 1520 px", async () => {
    const listeners = new Set<(e: { matches: boolean }) => void>()
    vi.spyOn(window, "matchMedia").mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null, addListener() {}, removeListener() {}, dispatchEvent: () => false,
      addEventListener: (_: string, fn: (e: { matches: boolean }) => void) => { if (query === "(min-width: 1520px)") listeners.add(fn) },
      removeEventListener: (_: string, fn: (e: { matches: boolean }) => void) => { listeners.delete(fn) },
    }) as unknown as MediaQueryList)
    await renderGraph("/graph", RICH)
    await explorer()
    const page = document.getElementById("graph-page")!
    expect(page).toHaveAttribute("data-controls", "open")
    expect(listeners.size).toBe(1)
    act(() => listeners.forEach((fn) => fn({ matches: false })))
    expect(page).toHaveAttribute("data-controls", "collapsed")
    act(() => listeners.forEach((fn) => fn({ matches: true })))
    expect(page).toHaveAttribute("data-controls", "open")
  })

  it("links back to the catalog, and to Sources when nothing is built", async () => {
    await renderGraph("/graph", RICH)
    await explorer()
    expect(screen.getByRole("link", { name: "Catalog" })).toHaveAttribute("href", "/ontology")
    cleanup()
    await renderGraph("/graph", () => new Response(JSON.stringify({ error: "no_snapshot", detail: "no ontology yet" }),
                                                   { status: 404, headers: { "content-type": "application/json" } }))
    expect(await screen.findByRole("link", { name: "Go to Sources" })).toHaveAttribute("href", "/sources")
  })
})

describe("node detail reads like the concept sheet", () => {
  const NAMED = {
    ...RICH,
    nodes: RICH.nodes.map((n) => (n.id === "t1"
      ? { ...n, label: "Contract (ontology_src_guide__quick.public.contracts)",
          tables: ["ontology_src_guide__quick.public.contracts"] }
      : n.id === "c1" ? { ...n, attributes: ["LITERAL | LITERAL", "LITERAL", "amount"] } : n)),
  }

  it("heads the card with the concept's name and keeps the table as a quiet tag", async () => {
    await renderGraph("/graph?focus=t1", NAMED)
    await explorer()
    const card = await waitFor(() => {
      const el = document.querySelector<HTMLElement>("#graph-detail[data-node=t1]")
      expect(el).not.toBeNull()
      return el!
    })
    expect(card.querySelector("[data-node-title]")).toHaveTextContent(/^Contract$/)
    expect(card.querySelector("[data-table-tag]")).toHaveTextContent("public.contracts")
    await waitFor(() => expect(card.querySelector("[data-section=tables]")).not.toBeNull())
    expect(card.querySelector("[data-section=tables]")).toHaveTextContent("public.contracts")
    expect(card.querySelector("[data-section=tables]")).not.toHaveTextContent("ontology_src_")
  })

  it("leaves LITERAL placeholders out of a node's attributes", async () => {
    const user = userEvent.setup()
    await renderGraph("/graph?focus=t1", NAMED)
    const el = await explorer()
    await user.click(el.querySelector<HTMLElement>("[data-node=c1]")!)
    const card = await waitFor(() => {
      const c = document.querySelector<HTMLElement>("#graph-detail[data-node=c1]")
      expect(c).not.toBeNull()
      return c!
    })
    await waitFor(() => expect(card).toHaveTextContent("amount"))
    expect(card).not.toHaveTextContent("LITERAL")
  })
})
