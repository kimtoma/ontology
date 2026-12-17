import type { GraphEdgeJson, GraphJson, GraphNodeJson } from "@/lib/api"
import {
  adjacency, conceptDegree, DEFAULT_RELS, dimmedIds, FRAME_MARGIN, frameScene, GRAPH_VIEWS, explore, exploreElements, layoutFor, MORE_CAP, pickCenter, ringSeed,
  readGraphUrl, relKind, searchNodes, toggleKey, writeGraphUrl,
} from "@/lib/graph-explore"
import { buildGraph } from "@/lib/graph-data"

const node = (id: string, extra: Partial<GraphNodeJson> = {}): GraphNodeJson => ({
  id, label: id.toUpperCase(), type: "class", source: "docs", kind: "entity", origin: "document",
  layer: "documents", ...extra,
})
const edge = (id: string, source: string, target: string, type: string, extra: Partial<GraphEdgeJson> = {}): GraphEdgeJson => ({
  id, source, target, type, label: type, layer: "documents", ...extra,
})

/*  t1 (Term, aligned) -fk- t2 (Term)
    t1 -same- f1        c1 -document- t1      c1 -subclass_of(isa)- c2
    c1 -evidence- d1    c3 -related- t1 */
const G: GraphJson = {
  layer: "all", warnings: [], structured_sources: ["hanbit"], documents_sources: ["docs"],
  counts: { nodes: 8, edges: 7 },
  nodes: [
    node("t1", { kind: "term", origin: "aligned", layer: "structured", synonyms: ["계약", "Agreement"] }),
    node("t2", { kind: "term", origin: "structured", layer: "structured", label: "Customer" }),
    node("f1", { type: "concept", layer: "aligned" }),
    node("c1", { label: "Contract renewal" }),
    node("c2"),
    node("c3"),
    node("d1", { type: "document", kind: "document", layer: "evidence" }),
  ],
  edges: [
    edge("fk", "t1", "t2", "semantic_fk", { layer: "structured", title: "t1 refers to t2" }),
    edge("same", "f1", "t1", "aligned_same", { layer: "aligned", relation: "same" }),
    edge("doc", "c1", "t1", "document", { label: "renews" }),
    edge("sub", "c2", "c1", "subclass_of"),
    edge("brd", "c3", "t1", "subclass_of", { layer: "aligned", relation: "broader" }),
    edge("rel", "c3", "t2", "related", { layer: "aligned", relation: "related" }),
    edge("ev", "c1", "d1", "evidence", { layer: "evidence" }),
    edge("dangling", "c1", "nope", "document"),
  ],
}

describe("relKind", () => {
  it("maps every API edge to one relation chip", () => {
    const by = Object.fromEntries(G.edges.map((e) => [e.id, relKind(e)]))
    expect(by).toMatchObject({ fk: "fk", same: "same", doc: "document", sub: "isa", brd: "isa", rel: "related", ev: "evidence" })
    expect(DEFAULT_RELS).not.toContain("evidence")
  })
})

describe("explore", () => {
  const adj = adjacency(G)
  const all = new Set(DEFAULT_RELS)

  it("starts at the most connected Term, not counting evidence links", () => {
    expect(pickCenter(G, adj)).toBe("t1")
    expect(pickCenter({ ...G, nodes: G.nodes.filter((n) => n.kind !== "term") }, adj)).toBe("c1")
    expect(pickCenter({ ...G, nodes: [], edges: [] }, adjacency({ ...G, nodes: [], edges: [] }))).toBeNull()
  })

  it("expands breadth-first to the given depth over the enabled relations", () => {
    const one = explore(G, adj, { center: "t1", depth: 1, rels: all })
    expect(Object.fromEntries(one.depth)).toEqual({ t1: 0, t2: 1, f1: 1, c1: 1, c3: 1 })
    // every enabled edge between kept nodes, including the one between two neighbours
    expect(one.edges.map((e) => e.id).sort()).toEqual(["brd", "doc", "fk", "rel", "same"])
    const two = explore(G, adj, { center: "t1", depth: 2, rels: all })
    expect(two.depth.get("c2")).toBe(2)
    expect(two.depth.has("d1")).toBe(false)  // evidence is off by default
    const withEvidence = explore(G, adj, { center: "t1", depth: 2, rels: new Set([...all, "evidence" as const]) })
    expect(withEvidence.depth.get("d1")).toBe(2)
  })

  it("follows only the selected relation types", () => {
    const isa = explore(G, adj, { center: "c1", depth: 3, rels: new Set(["isa" as const]) })
    expect([...isa.depth.keys()].sort()).toEqual(["c1", "c2"])
    expect(isa.edges.map((e) => e.id)).toEqual(["sub"])
  })

  it("clamps the depth to 1-3 and ignores an unknown center", () => {
    expect(explore(G, adj, { center: "t1", depth: 9, rels: all }).depth.get("d1")).toBeUndefined()
    expect(explore(G, adj, { center: "t1", depth: 0, rels: all }).depth.size).toBe(5)
    expect(explore(G, adj, { center: "zzz", depth: 2, rels: all }).depth.size).toBe(0)
  })

  it("caps each node's expansion at 25 with a +N more node, revealed on request", () => {
    const hub = node("hub", { kind: "term" })
    const leaves = Array.from({ length: 30 }, (_, i) => node(`l${String(i).padStart(2, "0")}`))
    const big: GraphJson = {
      ...G, nodes: [hub, ...leaves],
      edges: leaves.map((l, i) => edge(`e${i}`, "hub", l.id, "document")),
    }
    const bigAdj = adjacency(big)
    const capped = explore(big, bigAdj, { center: "hub", depth: 1, rels: all })
    expect(capped.depth.size).toBe(1 + MORE_CAP)
    expect(capped.more).toEqual([{ id: "more:hub", of: "hub", hidden: 5 }])
    // which 25: best connected, then by name in code-point order (not the browser's locale)
    expect(capped.depth.has("l00") && !capped.depth.has("l29")).toBe(true)
    const open = explore(big, bigAdj, { center: "hub", depth: 1, rels: all, revealed: new Set(["hub"]) })
    expect(open.depth.size).toBe(31)
    expect(open.more).toEqual([])
  })

  it("ranks a neighbourhood response by the whole graph's link counts", () => {
    // l29 has few links in this part of the graph but many in the whole one: it comes first
    const hub = node("hub", { kind: "term", degree: 30 })
    const leaves = Array.from({ length: 30 }, (_, i) => node(`l${String(i).padStart(2, "0")}`, { degree: i === 29 ? 99 : 1 }))
    const part: GraphJson = { ...G, nodes: [hub, ...leaves], edges: leaves.map((l, i) => edge(`e${i}`, "hub", l.id, "document")) }
    const partAdj = adjacency(part)
    expect(conceptDegree(partAdj, "l29")).toBe(99)
    const nh = explore(part, partAdj, { center: "hub", depth: 1, rels: all })
    expect(nh.depth.has("l29")).toBe(true)
    expect(nh.depth.has("l28")).toBe(false)
    // a whole-graph response (no degree field) still counts its own links
    expect(adjacency(G).degree).toBeUndefined()
  })
})

describe("exploreElements", () => {
  it("labels nodes to depth 2, marks the center and hides document/evidence edge labels", () => {
    const adj = adjacency(G)
    const nh = explore(G, adj, { center: "c2", depth: 3, rels: new Set([...DEFAULT_RELS, "evidence" as const]) })
    const built = buildGraph(G, { layers: ["structured", "documents", "aligned", "evidence"], colorMode: "origin" })
    const els = exploreElements(nh, new Map(built.nodes.map((n) => [n.id, n])), adj)
    const data = Object.fromEntries(els.map((e) => [e.data.id, e.data as unknown as Record<string, unknown>]))
    expect(data.c2).toMatchObject({ center: true, depth: 0, label: "C2" })
    expect(data.c1.label).toBe("Contract renewal")      // depth 1
    expect(data.t1.label).toBe("T1")                    // depth 2
    expect(data.t2.label).toBe("")                      // depth 3: no label until selected/hovered
    expect(data.t2.name).toBe("Customer")
    expect(data.t1.ring).toBe(true)
    expect(data.sub.label).toBe("Broader / narrower")   // relation chip name
    expect(data.doc.label).toBe("")
    expect(data.ev.label).toBe("")
    expect(data.ev.rel).toBe("evidence")
  })

  it("adds a +N more node linked to its parent", () => {
    const nh = { depth: new Map([["a", 0]]), edges: [], more: [{ id: "more:a", of: "a", hidden: 7 }] }
    const built = buildGraph({ ...G, nodes: [node("a")], edges: [] }, { layers: ["documents"], colorMode: "origin" })
    const els = exploreElements(nh, new Map(built.nodes.map((n) => [n.id, n])), adjacency(G))
    expect(els.find((e) => e.data.id === "more:a")?.data).toMatchObject({ more: true, of: "a", label: "+7 more" })
    expect(els.find((e) => e.group === "edges" && e.data.source === "a" && e.data.target === "more:a")).toBeTruthy()
  })
})

describe("layoutFor", () => {
  it("lays out a pure hierarchy top-down, anything else force-directed", () => {
    expect(layoutFor(new Set(["isa"]))).toBe("dagre")
    expect(layoutFor(new Set(["isa", "fk"]))).toBe("fcose")
    expect(layoutFor(new Set())).toBe("fcose")
  })
})

describe("legend filter", () => {
  it("toggles keys and dims (never drops) the matching nodes", () => {
    const f = toggleKey(new Set<string>(), "document")
    expect([...f]).toEqual(["document"])
    expect([...toggleKey(f, "document")]).toEqual([])
    const nodes = [{ id: "a", k: "document" }, { id: "b", k: "aligned" }]
    expect(dimmedIds(nodes, (n) => n.k, f)).toEqual(new Set(["a"]))
    expect(dimmedIds(nodes, (n) => n.k, new Set())).toEqual(new Set())
  })
})

describe("searchNodes", () => {
  it("ranks exact, then prefix, then substring matches over names and synonyms", () => {
    const adj = adjacency(G)
    expect(searchNodes(G.nodes, "contract", adj).map((n) => n.id)).toEqual(["c1"])
    expect(searchNodes(G.nodes, "계약", adj).map((n) => n.id)).toEqual(["t1"])
    expect(searchNodes(G.nodes, "agree", adj).map((n) => n.id)).toEqual(["t1"])
    // all prefix matches: by degree, then by name
    expect(searchNodes(G.nodes, "c", adj).map((n) => n.id)).toEqual(["c3", "c1", "t2", "c2"])
    expect(searchNodes(G.nodes, "  ", adj)).toEqual([])
  })
})

describe("URL state", () => {
  it("reads defaults and old links", () => {
    expect(readGraphUrl(new URLSearchParams(""))).toEqual({
      view: "explore", focus: null, depth: 1, rels: new Set(DEFAULT_RELS), dimmed: new Set(), group: "source",
    })
    // links made for the 3D graph keep opening it
    expect(readGraphUrl(new URLSearchParams("layer=structured")).view).toBe("3d")
    expect(readGraphUrl(new URLSearchParams("renderer=2d")).view).toBe("3d")
    expect(readGraphUrl(new URLSearchParams("view=explore&renderer=2d")).view).toBe("explore")
    // ?evidence=1 turns the evidence links on
    expect(readGraphUrl(new URLSearchParams("evidence=1")).rels.has("evidence")).toBe(true)
    const odd = readGraphUrl(new URLSearchParams("view=nope&depth=7&rel=fk,bogus"))
    expect(odd).toMatchObject({ view: "explore", depth: 3, rels: new Set(["fk"]) })
  })

  it("round-trips, keeping unrelated params and omitting defaults", () => {
    const state = {
      view: "explore" as const, focus: "term-1", depth: 2, rels: new Set(["isa", "fk"] as const),
      dimmed: new Set(["document", "a,b"]), group: "source" as const,
    }
    const out = writeGraphUrl(state, new URLSearchParams("lang=ko&layer=aligned"))
    expect(out.get("lang")).toBe("ko")
    expect(out.get("layer")).toBe("aligned")
    expect(readGraphUrl(out)).toEqual(state)
    const plain = writeGraphUrl({ view: "explore", focus: null, depth: 1, rels: new Set(DEFAULT_RELS), dimmed: new Set(), group: "source" },
                                new URLSearchParams("view=3d&depth=2&rel=fk&f=x&group=isa"))
    expect(plain.toString()).toBe("")
    const threeD = writeGraphUrl({ ...readGraphUrl(new URLSearchParams("")), view: "3d" }, new URLSearchParams(""))
    expect(threeD.toString()).toBe("view=3d")
  })

  it("reads and writes the mind map view and its grouping", () => {
    const mind = readGraphUrl(new URLSearchParams("view=mindmap&group=term&f=document"))
    expect(mind).toMatchObject({ view: "mindmap", group: "term", dimmed: new Set(["document"]) })
    expect(writeGraphUrl(mind, new URLSearchParams("")).toString()).toBe("view=mindmap&f=document&group=term")
    expect(readGraphUrl(new URLSearchParams("view=mindmap&group=bogus")).group).toBe("source")
    expect(GRAPH_VIEWS).toEqual(["explore", "mindmap", "3d"])
    // the default grouping is left out of the URL
    expect(writeGraphUrl({ ...mind, group: "source" }, new URLSearchParams("group=isa")).get("group")).toBeNull()
  })
})

describe("frameScene", () => {
  // a round scene: a center and 12 neighbours on a circle of radius 300
  const round = new Map<string, { x: number; y: number }>([["c", { x: 0, y: 0 }]])
  for (let i = 0; i < 12; i++) round.set(`n${i}`, { x: 300 * Math.cos(i * Math.PI / 6), y: 300 * Math.sin(i * Math.PI / 6) })
  const opts = { stretch: true, maxZoom: 1.15, minZoom: 0.15 }
  const inside = (f: ReturnType<typeof frameScene>, box: { w: number; h: number }) => {
    for (const p of f.positions.values()) {
      const x = p.x * f.zoom + f.pan.x, y = p.y * f.zoom + f.pan.y
      expect(x - FRAME_MARGIN.x * f.zoom).toBeGreaterThanOrEqual(0)
      expect(x + FRAME_MARGIN.x * f.zoom).toBeLessThanOrEqual(box.w)
      expect(y - FRAME_MARGIN.top * f.zoom).toBeGreaterThanOrEqual(0)
      expect(y + FRAME_MARGIN.bottom * f.zoom).toBeLessThanOrEqual(box.h)
    }
  }

  it("keeps every node and its label inside a narrow canvas", () => {
    for (const box of [{ w: 370, h: 700 }, { w: 900, h: 380 }, { w: 640, h: 640 }]) inside(frameScene(round, "c", box, opts), box)
  })

  it("reshapes a round scene towards a tall canvas, so it shrinks less than a plain fit", () => {
    const box = { w: 370, h: 700 }
    const stretched = frameScene(round, "c", box, opts)
    const plain = frameScene(round, "c", box, { ...opts, stretch: false })
    expect(stretched.zoom).toBeGreaterThan(plain.zoom)
    const ys = [...stretched.positions.values()].map((p) => p.y), xs = [...stretched.positions.values()].map((p) => p.x)
    expect(Math.max(...ys) - Math.min(...ys)).toBeGreaterThan(Math.max(...xs) - Math.min(...xs))
    // the center stays where the layout put it
    expect(stretched.positions.get("c")).toEqual({ x: 0, y: 0 })
  })

  it("does not blow a small scene up past the maximum zoom, and centers it", () => {
    const two = new Map([["c", { x: 0, y: 0 }], ["n", { x: 60, y: 0 }]])
    const f = frameScene(two, "c", { w: 1000, h: 800 }, opts)
    expect(f.zoom).toBe(1.15)
    inside(f, { w: 1000, h: 800 })
  })

  it("leaves a hierarchy's shape alone", () => {
    const f = frameScene(round, "c", { w: 370, h: 700 }, { ...opts, stretch: false })
    expect(f.positions.get("n3")).toEqual(round.get("n3"))
  })
})

describe("ringSeed", () => {
  it("puts the center in the middle and its neighbours evenly around it, never on one line", () => {
    const reached = [{ id: "c" }, ...Array.from({ length: 8 }, (_, i) => ({ id: `n${i}`, from: "c" })), { id: "m0", from: "n0" }, { id: "m1", from: "n0" }]
    const at = ringSeed(reached)
    expect(at.size).toBe(reached.length)
    expect(at.get("c")).toEqual({ x: 0, y: 0 })
    const xs = [...at.values()].map((p) => p.x), ys = [...at.values()].map((p) => p.y)
    expect(Math.max(...xs) - Math.min(...xs)).toBeGreaterThan(300)
    expect(Math.max(...ys) - Math.min(...ys)).toBeGreaterThan(300)
    // no two nodes start on the same spot
    expect(new Set([...at.values()].map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`)).size).toBe(at.size)
    // a second-step node starts further out than the node it hangs off
    expect(Math.hypot(at.get("m0")!.x, at.get("m0")!.y)).toBeGreaterThan(Math.hypot(at.get("n0")!.x, at.get("n0")!.y))
  })

  it("places a node that nothing leads to on the first ring", () => {
    const at = ringSeed([{ id: "c" }, { id: "a", from: "c" }, { id: "lost", from: "gone" }])
    expect(Math.hypot(at.get("lost")!.x, at.get("lost")!.y)).toBeCloseTo(170)
  })
})
