/* Explore view of the graph page: the neighbourhood of one center node, its URL state, the
   legend filter and the node search. Pure (no Cytoscape import), so the tests and the page
   share it; the canvas (components/graph/explore-canvas.tsx) only draws what this returns. */

import { sealState, type SealState } from "@/lib/verified-seal"
import type { GraphEdgeJson, GraphJson, GraphNodeJson, MindGroup } from "@/lib/api"
import type { GNode } from "@/lib/graph-data"
import { t } from "@/i18n"

/* --- views and relation chips ------------------------------------------------------------ */

/** The page's views. */
export type GraphView = "explore" | "mindmap" | "3d"
export const GRAPH_VIEWS: readonly GraphView[] = ["explore", "mindmap", "3d"]
const isView = (v: string | null): v is GraphView => GRAPH_VIEWS.includes(v as GraphView)

/** The mind map's groupings; the first is the default. */
export const MIND_GROUPS: readonly MindGroup[] = ["source", "term", "isa"]
const isGroup = (v: string | null): v is MindGroup => MIND_GROUPS.includes(v as MindGroup)

/** One chip per kind of link. */
export type RelKind = "document" | "related" | "isa" | "fk" | "same" | "evidence"
export const REL_KINDS: readonly RelKind[] = ["document", "related", "isa", "fk", "same", "evidence"]
/** On by default: everything but the evidence links to source documents. */
export const DEFAULT_RELS: readonly RelKind[] = REL_KINDS.filter((r) => r !== "evidence")

export const relLabel = (r: RelKind) => t(`graph.rel.${r}`)

export function relKind(e: GraphEdgeJson): RelKind {
  if (e.type === "evidence") return "evidence"
  if (e.type === "semantic_fk") return "fk"
  if (e.type === "aligned_same" || e.relation === "same") return "same"
  if (e.type === "subclass_of" || e.relation === "broader" || e.relation === "narrower") return "isa"
  if (e.type === "related" || e.relation === "related") return "related"
  return "document"
}

/** A hierarchy only (broader/narrower) reads best top-down; anything else force-directed. */
export function layoutFor(rels: ReadonlySet<RelKind>): "dagre" | "fcose" {
  return rels.size > 0 && [...rels].every((r) => r === "isa") ? "dagre" : "fcose"
}

/* --- framing the scene in the canvas ----------------------------------------------------- */

export interface XY { x: number; y: number }
export interface Frame { positions: Map<string, XY>; zoom: number; pan: XY }
/** room a node's label takes beyond its position, in model units (labels wrap at 140px) */
export const FRAME_MARGIN = { x: 80, top: 22, bottom: 34 }

/** Arrange laid-out positions so every node and label is inside a *w* x *h* canvas.
    With *stretch*, a force-directed scene (roughly round) is reshaped around its center
    node towards the canvas's proportions first, so a tall or wide canvas is used instead of
    shrinking everything; a hierarchy keeps its shape. The zoom never exceeds *maxZoom*
    (a small scene is not blown up) and never drops under *minZoom*. */
export function frameScene(
  positions: ReadonlyMap<string, XY>, centerId: string, box: { w: number; h: number },
  opts: { stretch: boolean; maxZoom: number; minZoom: number; padding?: number },
): Frame {
  const pad = opts.padding ?? 16
  const w = Math.max(1, box.w - 2 * pad), h = Math.max(1, box.h - 2 * pad)
  const out = new Map<string, XY>([...positions].map(([id, p]) => [id, { x: p.x, y: p.y }]))
  if (out.size === 0) return { positions: out, zoom: opts.maxZoom, pan: { x: box.w / 2, y: box.h / 2 } }
  const bounds = () => {
    let x1 = Infinity, x2 = -Infinity, y1 = Infinity, y2 = -Infinity
    for (const p of out.values()) { x1 = Math.min(x1, p.x); x2 = Math.max(x2, p.x); y1 = Math.min(y1, p.y); y2 = Math.max(y2, p.y) }
    return { x1, x2, y1, y2 }
  }
  const b = bounds()
  const bw = b.x2 - b.x1, bh = b.y2 - b.y1
  if (opts.stretch && bw > 1 && bh > 1) {
    // the proportions the node positions may take once the label margins are set aside
    const z = Math.min(opts.maxZoom, w / (bw + 2 * FRAME_MARGIN.x), h / (bh + FRAME_MARGIN.top + FRAME_MARGIN.bottom))
    const freeW = Math.max(1, w / z - 2 * FRAME_MARGIN.x), freeH = Math.max(1, h / z - FRAME_MARGIN.top - FRAME_MARGIN.bottom)
    // squeezing an axis much further would push neighbours onto each other
    const s = Math.min(1.5, Math.max(0.72, Math.sqrt((freeW / freeH) / (bw / bh))))
    const c = out.get(centerId) ?? { x: (b.x1 + b.x2) / 2, y: (b.y1 + b.y2) / 2 }
    for (const p of out.values()) { p.x = c.x + (p.x - c.x) * s; p.y = c.y + (p.y - c.y) / s }
  }
  const f = bounds()
  const fx1 = f.x1 - FRAME_MARGIN.x, fx2 = f.x2 + FRAME_MARGIN.x, fy1 = f.y1 - FRAME_MARGIN.top, fy2 = f.y2 + FRAME_MARGIN.bottom
  const zoom = Math.max(opts.minZoom, Math.min(opts.maxZoom, w / (fx2 - fx1), h / (fy2 - fy1)))
  return { positions: out, zoom, pan: { x: box.w / 2 - zoom * (fx1 + fx2) / 2, y: box.h / 2 - zoom * (fy1 + fy2) / 2 } }
}

/** Starting positions for a new scene: the center in the middle, its neighbours evenly on a
    ring around it, and every further node just outside the node it was reached from. The
    force-directed layout then only refines this; started from random or spectral positions
    it sometimes left a hub-and-spokes scene collapsed onto one line. *reached* lists each
    node after the one it was reached from (breadth-first from the center, which has none). */
export function ringSeed(reached: readonly { id: string; from?: string }[], ring = 170): Map<string, XY> {
  const out = new Map<string, XY>(), angle = new Map<string, number>(), depth = new Map<string, number>()
  const first = reached.filter((n) => n.from === undefined || !reached.some((m) => m.id === n.from))
  const kids = new Map<string, string[]>()
  for (const n of reached) if (!first.includes(n)) kids.set(n.from!, [...(kids.get(n.from!) ?? []), n.id])
  const [center, ...loose] = first
  if (!center) return out
  out.set(center.id, { x: 0, y: 0 }); depth.set(center.id, 0)
  const place = (id: string, a: number, d: number) => {
    angle.set(id, a); depth.set(id, d); out.set(id, { x: Math.cos(a) * ring * d, y: Math.sin(a) * ring * d })
  }
  // the first ring, with anything unreachable sharing it
  const ring1 = [...(kids.get(center.id) ?? []), ...loose.map((n) => n.id)]
  ring1.forEach((id, i) => place(id, (2 * Math.PI * i) / ring1.length - Math.PI / 2, 1))
  for (const n of reached) {
    const mine = kids.get(n.id)
    if (!mine || n.id === center.id || !angle.has(n.id)) continue
    const a = angle.get(n.id)!, d = depth.get(n.id)!, spread = Math.min(Math.PI / 2, (2 * Math.PI) / Math.max(ring1.length, 1))
    mine.forEach((id, i) => place(id, a + (mine.length === 1 ? 0 : (i / (mine.length - 1) - 0.5) * spread), d + 1))
  }
  return out
}

/* --- neighbourhood ----------------------------------------------------------------------- */

export interface Adj { other: string; rel: RelKind; edge: GraphEdgeJson }
/** Links per node. *degree*: concept links in the whole graph, when the server sent only a
    part of it (a neighbourhood): neighbours are ranked as the whole graph would rank them. */
export type Adjacency = Map<string, Adj[]> & { degree?: Map<string, number> }

/** Links per node, both directions; links to a node the server did not send are dropped. */
export function adjacency(g: GraphJson): Adjacency {
  const ids = new Set(g.nodes.map((n) => n.id))
  const out: Adjacency = new Map()
  if (g.nodes.some((n) => typeof n.degree === "number")) {
    out.degree = new Map(g.nodes.map((n) => [n.id, n.degree ?? 0]))
  }
  const push = (id: string, a: Adj) => {
    const list = out.get(id)
    if (list) list.push(a)
    else out.set(id, [a])
  }
  for (const e of g.edges) {
    if (!ids.has(e.source) || !ids.has(e.target) || e.source === e.target) continue
    const rel = relKind(e)
    push(e.source, { other: e.target, rel, edge: e })
    push(e.target, { other: e.source, rel, edge: e })
  }
  return out
}

/** Concept links of a node (evidence links to source documents do not count). */
export function conceptDegree(adj: Adjacency, id: string): number {
  const known = adj.degree?.get(id)
  if (known !== undefined) return known
  return (adj.get(id) ?? []).filter((a) => a.rel !== "evidence").length
}

/** Where Explore starts without ?focus: the most connected Term, else the most connected node. */
export function pickCenter(g: GraphJson, adj: Adjacency): string | null {
  const best = (nodes: GraphNodeJson[]) => nodes
    .map((n) => ({ id: n.id, d: conceptDegree(adj, n.id) }))
    .sort((a, b) => b.d - a.d || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))[0]?.id ?? null
  return best(g.nodes.filter((n) => n.kind === "term" && n.type !== "document"))
    ?? best(g.nodes.filter((n) => n.type !== "document"))
    ?? best(g.nodes)
}

const byCodePoint = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0)

export const MAX_DEPTH = 3
/** Neighbours shown per expanded node before a "+N more" node. */
export const MORE_CAP = 25
export const clampDepth = (d: number) => Math.min(MAX_DEPTH, Math.max(1, Math.round(d) || 1))

export interface MoreNode { id: string; of: string; hidden: number }
export interface Neighbourhood {
  /** node id -> hops from the center (0 = the center) */
  depth: Map<string, number>
  /** enabled links between kept nodes */
  edges: GraphEdgeJson[]
  more: MoreNode[]
}

export interface ExploreOptions {
  center: string
  depth: number
  rels: ReadonlySet<RelKind>
  /** nodes whose "+N more" was opened: all their neighbours are shown */
  revealed?: ReadonlySet<string>
  cap?: number
}

/** Breadth-first neighbourhood of the center over the enabled relations. Each node adds at
    most *cap* new neighbours (best connected first); the rest are counted on a "+N more". */
export function explore(g: GraphJson, adj: Adjacency, opts: ExploreOptions): Neighbourhood {
  const depth = new Map<string, number>()
  const more: MoreNode[] = []
  if (!g.nodes.some((n) => n.id === opts.center)) return { depth, edges: [], more }
  const cap = opts.cap ?? MORE_CAP
  const maxDepth = clampDepth(opts.depth)
  const label = new Map(g.nodes.map((n) => [n.id, n.label]))
  depth.set(opts.center, 0)
  let frontier = [opts.center]
  for (let d = 1; d <= maxDepth && frontier.length; d++) {
    const next: string[] = []
    for (const id of frontier) {
      const fresh = [...new Set((adj.get(id) ?? []).filter((a) => opts.rels.has(a.rel)).map((a) => a.other))]
        .filter((o) => !depth.has(o))
        // ties by name in code-point order, never the browser's locale: the same link must
        // show the same nodes everywhere
        .sort((a, b) => conceptDegree(adj, b) - conceptDegree(adj, a) || byCodePoint(label.get(a) ?? a, label.get(b) ?? b))
      const limit = opts.revealed?.has(id) ? Infinity : cap
      fresh.slice(0, limit).forEach((o) => { depth.set(o, d); next.push(o) })
      if (fresh.length > limit) more.push({ id: `more:${id}`, of: id, hidden: fresh.length - limit })
    }
    frontier = next
  }
  const edges = g.edges.filter((e) => e.source !== e.target && depth.has(e.source) && depth.has(e.target)
    && opts.rels.has(relKind(e)))
  return { depth, edges, more }
}

/* --- canvas elements --------------------------------------------------------------------- */

/** Nodes this far from the center or closer keep their label; deeper ones show it on hover
    or selection. */
export const LABEL_DEPTH = 2

export interface ExploreNodeData {
  id: string
  /** drawn label ("" = hidden until hover/selection) */
  label: string
  name: string
  color: string
  size: number
  depth: number
  center?: boolean
  ring?: boolean
  more?: boolean
  of?: string
  /** a person confirmed it (yes) or the confirmation needs another look (stale) */
  verified?: SealState
}
export interface ExploreEdgeData {
  id: string
  source: string
  target: string
  rel: RelKind | "more"
  /** drawn label: the relation chip name, never for document relations or evidence */
  label: string
  /** the API label, shown when an end is selected */
  title: string
  arrow?: boolean
}
export type ExploreElement = { group: "nodes"; data: ExploreNodeData } | { group: "edges"; data: ExploreEdgeData }

const nodeSize = (degree: number) => Math.round(16 + Math.min(24, Math.sqrt(degree) * 5))

/** Cytoscape element definitions of a neighbourhood. *nodes* gives the colours (buildGraph). */
export function exploreElements(nh: Neighbourhood, nodes: Map<string, GNode>, adj: Adjacency): ExploreElement[] {
  const out: ExploreElement[] = []
  for (const [id, d] of nh.depth) {
    const n = nodes.get(id)
    if (!n) continue
    out.push({ group: "nodes", data: {
      id, name: n.label, label: d <= LABEL_DEPTH ? n.label : "", color: n.color,
      size: d === 0 ? nodeSize(conceptDegree(adj, id)) + 8 : nodeSize(conceptDegree(adj, id)), depth: d,
      ...(d === 0 ? { center: true } : {}), ...(n.ring ? { ring: true } : {}),
      ...(sealState(n.human_verified) ? { verified: sealState(n.human_verified) } : {}),
    } })
  }
  for (const m of nh.more) {
    const label = t("graph.explore.more", { n: m.hidden })
    out.push({ group: "nodes", data: { id: m.id, name: label, label, color: "", size: 20, depth: (nh.depth.get(m.of) ?? 0) + 1, more: true, of: m.of } })
    out.push({ group: "edges", data: { id: `${m.id}:edge`, source: m.of, target: m.id, rel: "more", label: "", title: "" } })
  }
  for (const e of nh.edges) {
    const rel = relKind(e)
    out.push({ group: "edges", data: {
      id: e.id, source: e.source, target: e.target, rel,
      label: rel === "document" || rel === "evidence" ? "" : relLabel(rel),
      title: e.title || e.label || "", ...(rel === "isa" && e.type === "subclass_of" ? { arrow: true } : {}),
    } })
  }
  return out
}

/* --- legend filter and search ------------------------------------------------------------ */

export function toggleKey<T>(set: ReadonlySet<T>, key: T): Set<T> {
  const next = new Set(set)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  return next
}

/** Ids of the nodes whose legend key is filtered: drawn dimmed, never removed. */
export function dimmedIds<N extends { id: string }>(nodes: Iterable<N>, keyOf: (n: N) => string,
                                                   dimmed: ReadonlySet<string>): Set<string> {
  const out = new Set<string>()
  if (!dimmed.size) return out
  for (const n of nodes) if (dimmed.has(keyOf(n))) out.add(n.id)
  return out
}

/** Nodes whose name or a synonym matches: exact, then prefix, then substring; ties by links
    then name. */
export function searchNodes(nodes: GraphNodeJson[], query: string, adj: Adjacency, limit = 50): GraphNodeJson[] {
  const q = query.trim().toLowerCase()
  if (!q) return []
  const scored: { n: GraphNodeJson; score: number }[] = []
  for (const n of nodes) {
    const names = [n.label, ...(n.synonyms ?? [])].map((s) => String(s).toLowerCase())
    const score = names.some((s) => s === q) ? 3 : names.some((s) => s.startsWith(q)) ? 2
      : names.some((s) => s.includes(q)) ? 1 : 0
    if (score) scored.push({ n, score })
  }
  return scored
    .sort((a, b) => b.score - a.score || conceptDegree(adj, b.n.id) - conceptDegree(adj, a.n.id)
      || a.n.label.localeCompare(b.n.label))
    .slice(0, limit).map((x) => x.n)
}

/* --- URL state --------------------------------------------------------------------------- */

export interface GraphUrlState {
  view: GraphView
  /** Explore's center (and the node selected on arrival) */
  focus: string | null
  depth: number
  rels: Set<RelKind>
  /** legend keys drawn dimmed */
  dimmed: Set<string>
  /** the mind map's grouping */
  group: MindGroup
}

const defaultRels = (params: URLSearchParams): Set<RelKind> =>
  new Set(params.get("evidence") === "1" ? REL_KINDS : DEFAULT_RELS)
/** Links made for the 3D graph (?layer=, ?renderer=2d) without a ?view keep opening it. */
const legacy3d = (params: URLSearchParams) => params.has("layer") || params.has("renderer")

/** ?view=explore|mindmap|3d&focus=&depth=1..3&rel=a,b&f=key&f=key&group=source|term|isa
    (+ the 3D view's ?layer, ?evidence, ?renderer). */
export function readGraphUrl(params: URLSearchParams): GraphUrlState {
  const v = params.get("view")
  const rel = params.get("rel")
  return {
    view: isView(v) ? v : !v && legacy3d(params) ? "3d" : "explore",
    focus: params.get("focus") || null,
    depth: clampDepth(Number(params.get("depth") ?? 1)),
    rels: rel === null ? defaultRels(params)
      : new Set(rel.split(",").filter((r): r is RelKind => REL_KINDS.includes(r as RelKind))),
    dimmed: new Set(params.getAll("f").filter(Boolean)),
    group: isGroup(params.get("group")) ? params.get("group") as MindGroup : MIND_GROUPS[0],
  }
}

const sameSet = <T>(a: ReadonlySet<T>, b: ReadonlySet<T>) => a.size === b.size && [...a].every((x) => b.has(x))

/** *prev* with the graph state written over it; defaults are left out, other params kept. */
export function writeGraphUrl(state: GraphUrlState, prev: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(prev)
  if (state.view !== "explore" || legacy3d(next)) next.set("view", state.view)
  else next.delete("view")
  if (state.focus) next.set("focus", state.focus)
  else next.delete("focus")
  const depth = clampDepth(state.depth)
  if (depth !== 1) next.set("depth", String(depth))
  else next.delete("depth")
  if (sameSet(state.rels, defaultRels(next))) next.delete("rel")
  else next.set("rel", REL_KINDS.filter((r) => state.rels.has(r)).join(","))
  next.delete("f")
  for (const k of state.dimmed) next.append("f", k)
  if (state.group !== MIND_GROUPS[0]) next.set("group", state.group)
  else next.delete("group")
  return next
}
