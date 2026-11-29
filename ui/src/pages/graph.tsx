/* Graph: the unified ontology in two views (lazy-loaded from App; each canvas is lazy too).
   - Explore (default): one center node and its neighbourhood to depth 1-3, drawn with
     Cytoscape.js (components/graph/explore-canvas.tsx, logic in lib/graph-explore.ts).
   - 3D map: the whole graph as a 3D force-directed WebGL graph (2D canvas fallback, or forced
     with ?renderer=2d; three.js lives in its own chunk).
   Phase B adds a Mind map view between the two.
   URL: ?view=explore|3d&focus=<id>&depth=1..3&rel=a,b&f=<legend key> (Explore), and
   ?layer=all|structured|documents|aligned&evidence=1&renderer=2d (3D map). */

import { useQuery } from "@tanstack/react-query"
import {
  ArrowLeft, ArrowRight, Expand, Hammer, House, LocateFixed, Network, RotateCw, Search, Shrink,
  SlidersHorizontal, X,
} from "lucide-react"
import { useTheme } from "next-themes"
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useSearchParams } from "react-router"

import { ProjectLink as Link } from "@/components/project-link"

import type { ExploreHandle } from "@/components/graph/explore-canvas"
import { GraphDetail, type NeighbourGroup } from "@/components/graph/graph-detail"
import type { GraphHandle } from "@/components/graph/types"
import { EmptyState, ErrorState } from "@/components/empty-state"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList,
} from "@/components/ui/command"
import { Label } from "@/components/ui/label"
import { ScrollArea } from "@/components/ui/scroll-area"
import {
  Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle,
} from "@/components/ui/sheet"
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import { keys, retryServerErrors } from "@/hooks/queries"
import { useIsMobile } from "@/hooks/use-mobile"
import { api, isNoSnapshot, type GraphLayer } from "@/lib/api"
import {
  buildGraph, type ColorMode, type GNode, isLayerView, LAYER_VIEWS, type LayerView, layersFor,
  graphColors, type LegendItem, neighbours, ORIGIN_LABELS, originGroup, reuseNodes,
  originCounts,
} from "@/lib/graph-data"
import {
  adjacency, conceptDegree, dimmedIds, explore, exploreElements, GRAPH_VIEWS, type GraphUrlState,
  type GraphView, layoutFor, MAX_DEPTH, pickCenter, readGraphUrl, REL_KINDS, type RelKind, relLabel,
  searchNodes, toggleKey, writeGraphUrl,
} from "@/lib/graph-explore"
import { t, tn, useT } from "@/i18n"
import { cn } from "@/lib/utils"
import { hasWebGL } from "@/lib/webgl"

const Graph3D = lazy(() => import("@/components/graph/graph-3d"))
const Graph2D = lazy(() => import("@/components/graph/graph-2d"))
const ExploreCanvas = lazy(() => import("@/components/graph/explore-canvas"))

const ALL_LAYERS: GraphLayer[] = ["structured", "documents", "aligned", "evidence"]

declare global {
  interface Window {
    /** what the canvas shows (read by the Playwright test) */
    __ontologyGraphStats?: {
      view: GraphView; nodes: number; links: number; renderer: "explore" | "3d" | "2d"; layers: string[]
      origins: Record<string, number>; rings: number
      /** Explore only */
      center?: string; depth?: number; rels?: RelKind[]; more?: number
      /** nodes drawn dimmed by the legend filter */
      dimmed: number
    }
  }
}

function useSize<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  const [size, setSize] = useState({ width: 0, height: 0 })
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const update = () => setSize({ width: el.clientWidth, height: el.clientHeight })
    update()
    const ro = new ResizeObserver(update)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  return [ref, size] as const
}

const legendKey = (mode: ColorMode) => (n: GNode) =>
  mode === "origin" ? n.originGroup : mode === "type" ? n.group : n.source || "-"

/** Legend = filter: each entry toggles its kind between drawn and dimmed. */
function Legend({ items, dimmed, onToggle, compact }: {
  items: LegendItem[]; dimmed: ReadonlySet<string>; onToggle: (key: string) => void; compact?: boolean
}) {
  return (
    <div className="grid gap-1.5">
      <ul id="graph-legend" aria-label={t("graph.legend")} className="flex flex-wrap gap-1">
        {items.map((i) => {
          const on = !dimmed.has(i.key)
          return (
            <li key={i.key}>
              <button type="button" data-legend={i.key} aria-pressed={on} onClick={() => onToggle(i.key)}
                      title={t("graph.legend.toggle", { label: i.label })}
                      className={cn("inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs outline-none",
                                    "focus-visible:focus-ring hover:bg-accent",
                                    !on && "border-transparent bg-gray-100 text-muted-foreground line-through")}>
                <span className="size-2.5 shrink-0 rounded-full" aria-hidden
                      style={{ background: i.color, opacity: on ? 1 : 0.35,
                               boxShadow: i.key === "aligned" ? `0 0 0 2px var(--ds-background-100), 0 0 0 3.5px var(--ds-amber-800)` : undefined }} />
                <span>{i.label}</span>
                <span className="text-muted-foreground tabular-nums">{i.count}</span>
              </button>
            </li>
          )
        })}
      </ul>
      {!compact && <p className="text-xs text-muted-foreground">{t("graph.legend.dimHint")}</p>}
    </div>
  )
}

function ColourBy({ mode, setMode }: { mode: ColorMode; setMode: (m: ColorMode) => void }) {
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-1 text-xs font-medium text-muted-foreground">{t("graph.colourBy")}</legend>
      <div className="inline-flex rounded-md border p-0.5" role="radiogroup" aria-label={t("graph.colourBy")}>
        {(["origin", "type", "source"] as const).map((m) => (
          <button key={m} type="button" role="radio" aria-checked={mode === m}
                  data-color-mode={m} onClick={() => setMode(m)} className={segment(mode === m)}>
            {t(`graph.colour.${m}`)}
          </button>
        ))}
      </div>
    </fieldset>
  )
}

const segment = (on: boolean) => cn(
  "flex-1 rounded px-2 py-1 text-xs outline-none focus-visible:focus-ring",
  on ? "bg-primary text-primary-foreground" : "hover:bg-accent")

function LinkKey() {
  return (
    <ul className="grid gap-1 text-xs text-muted-foreground" aria-label={t("graph.linkLegend")}>
      <li className="flex items-center gap-2"><span className="w-5 border-t border-current" aria-hidden />{t("graph.link.relation")}</li>
      <li className="flex items-center gap-2"><span className="w-5 border-t border-current" aria-hidden />▸ subClassOf</li>
      <li className="flex items-center gap-2"><span className="w-5 border-t-2 border-dashed border-green-700" aria-hidden />{t("graph.link.same")}</li>
      <li className="flex items-center gap-2"><span className="w-5 border-t-2 border-dashed border-teal-700" aria-hidden />{t("graph.link.broader")}</li>
      <li className="flex items-center gap-2"><span className="w-5 border-t-2 border-dashed border-purple-700" aria-hidden />{t("graph.link.related")}</li>
      <li className="flex items-center gap-2"><span className="w-5 border-t border-amber-900" aria-hidden />{t("graph.link.evidence")}</li>
    </ul>
  )
}

/** the line each relation chip stands for */
const REL_SWATCH: Record<RelKind, string> = {
  document: "border-t-2 border-gray-500", related: "border-t-2 border-dashed border-purple-700",
  isa: "border-t-2 border-teal-700", fk: "border-t-2 border-gray-700",
  same: "border-t-2 border-dashed border-green-700", evidence: "border-t-2 border-dotted border-amber-900",
}

function RelationChips({ rels, setRels }: { rels: ReadonlySet<RelKind>; setRels: (r: Set<RelKind>) => void }) {
  return (
    <fieldset className="grid gap-1.5">
      <legend className="mb-1 text-xs font-medium text-muted-foreground">{t("graph.rels")}</legend>
      <div className="flex flex-wrap gap-1" id="graph-rels">
        {REL_KINDS.map((r) => {
          const on = rels.has(r)
          return (
            <button key={r} type="button" data-rel={r} aria-pressed={on} onClick={() => setRels(toggleKey(rels, r))}
                    className={cn("inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-xs outline-none",
                                  "focus-visible:focus-ring hover:bg-accent",
                                  !on && "border-transparent bg-gray-100 text-muted-foreground line-through")}>
              <span className={cn("w-3", REL_SWATCH[r], !on && "opacity-40")} aria-hidden />
              {relLabel(r)}
            </button>
          )
        })}
      </div>
    </fieldset>
  )
}

function DepthPicker({ depth, setDepth }: { depth: number; setDepth: (d: number) => void }) {
  return (
    <fieldset className="grid gap-1.5">
      <legend className="mb-1 text-xs font-medium text-muted-foreground">{t("graph.explore.depth")}</legend>
      <div className="inline-flex w-full rounded-md border p-0.5" role="radiogroup" aria-label={t("graph.explore.depth")} id="graph-depth">
        {Array.from({ length: MAX_DEPTH }, (_, i) => i + 1).map((d) => (
          <button key={d} type="button" role="radio" aria-checked={depth === d} data-depth={d}
                  onClick={() => setDepth(d)} className={cn(segment(depth === d), "tabular-nums")}>
            {d}
          </button>
        ))}
      </div>
    </fieldset>
  )
}

interface Trail { ids: string[]; pos: number }

function ExploreNav({ trail, label, onGo, onStartOver }: {
  trail: Trail; label: (id: string) => string; onGo: (pos: number) => void; onStartOver: () => void
}) {
  // the last few visited nodes; the rest stays reachable with Back
  const from = Math.max(0, trail.ids.length - 5)
  return (
    <div className="grid gap-2">
      <div className="flex items-center gap-1">
        <Button variant="outline" size="icon-sm" disabled={trail.pos <= 0} onClick={() => onGo(trail.pos - 1)}
                aria-label={t("graph.explore.back")} title={t("graph.explore.back")} id="graph-back">
          <ArrowLeft aria-hidden />
        </Button>
        <Button variant="outline" size="icon-sm" disabled={trail.pos >= trail.ids.length - 1} onClick={() => onGo(trail.pos + 1)}
                aria-label={t("graph.explore.forward")} title={t("graph.explore.forward")} id="graph-forward">
          <ArrowRight aria-hidden />
        </Button>
        <Button variant="outline" size="sm" onClick={onStartOver} id="graph-start-over" className="ml-auto">
          <House aria-hidden /> {t("graph.explore.startOver")}
        </Button>
      </div>
      {trail.ids.length > 1 && (
        <nav aria-label={t("graph.explore.trail")}>
          <ol className="flex flex-wrap items-center gap-x-0.5 gap-y-1 text-xs text-muted-foreground" id="graph-trail">
            {from > 0 && <li aria-hidden>…</li>}
            {trail.ids.slice(from).map((id, k) => {
              const i = from + k
              return (
                <li key={`${i}-${id}`} className="flex min-w-0 items-center gap-0.5">
                  {k > 0 && <span aria-hidden>›</span>}
                  <button type="button" onClick={() => onGo(i)} aria-current={i === trail.pos ? "step" : undefined}
                          className={cn("max-w-[9rem] truncate rounded px-1 py-0.5 outline-none hover:bg-accent hover:text-foreground focus-visible:focus-ring",
                                        i === trail.pos && "font-semibold text-foreground")}>
                    {label(id)}
                  </button>
                </li>
              )
            })}
          </ol>
        </nav>
      )}
    </div>
  )
}

function Controls3D({ view, setView, evidence, setEvidence, ground, setGround }: {
  view: LayerView
  setView: (v: LayerView) => void
  evidence: boolean
  setEvidence: (on: boolean) => void
  /** null = no 3D view (2D fallback): no grid switch */
  ground: boolean | null
  setGround: (on: boolean) => void
}) {
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-1 text-xs font-medium text-muted-foreground">{t("graph.layer")}</legend>
      <div className="grid grid-cols-2 gap-0.5 rounded-md border p-0.5" role="radiogroup" aria-label={t("graph.layer")} id="graph-layers">
        {LAYER_VIEWS.map((l) => (
          <button key={l.key} type="button" role="radio" aria-checked={view === l.key}
                  data-layer={l.key} id={`layer-${l.key}`} onClick={() => setView(l.key)}
                  className={segment(view === l.key)}>
            {l.label}
          </button>
        ))}
      </div>
      <div className="flex items-center justify-between gap-3">
        <Label htmlFor="layer-evidence" className="font-normal">{t("graph.evidenceSwitch")}</Label>
        <Switch id="layer-evidence" data-layer="evidence" checked={evidence} onCheckedChange={setEvidence} />
      </div>
      {ground !== null && (
        <div className="flex items-center justify-between gap-3">
          <Label htmlFor="layer-ground" className="font-normal">{t("graph.ground")}</Label>
          <Switch id="layer-ground" checked={ground} onCheckedChange={setGround} />
        </div>
      )}
    </fieldset>
  )
}

function ViewSwitch({ view, setView }: { view: GraphView; setView: (v: GraphView) => void }) {
  return (
    <div className="inline-flex rounded-md bg-background-200 p-0.5 shadow-border-small" role="radiogroup"
         aria-label={t("graph.views")} id="graph-views">
      {GRAPH_VIEWS.map((v) => (
        <button key={v} type="button" role="radio" aria-checked={view === v} data-view={v} onClick={() => setView(v)}
                className={cn("rounded px-2.5 py-1 text-label-13 outline-none focus-visible:focus-ring",
                              view === v ? "bg-background text-foreground shadow-border-small" : "text-muted-foreground hover:text-foreground")}>
          {t(`graph.views.${v}`)}
        </button>
      ))}
    </div>
  )
}

export default function GraphPage() {
  const t = useT()
  const q = useQuery({ queryKey: keys.graph, queryFn: api.graph, retry: retryServerErrors })
  const { resolvedTheme } = useTheme()
  const dark = resolvedTheme === "dark"
  const theme = dark ? "dark" : "light"
  const isMobile = useIsMobile()
  const [params, setParams] = useSearchParams()
  const url = useMemo(() => readGraphUrl(params), [params])
  const view = url.view
  const setParam = useCallback((patch: Record<string, string | null>) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      for (const [k, v] of Object.entries(patch)) {
        if (v) next.set(k, v)
        else next.delete(k)
      }
      return next
    }, { replace: true })
  }, [setParams])
  const update = useCallback((patch: Partial<GraphUrlState>) => {
    setParams((prev) => writeGraphUrl({ ...readGraphUrl(prev), ...patch }, prev), { replace: true })
  }, [setParams])

  // --- 3D map state ---
  const forced2d = params.get("renderer") === "2d"
  const webgl = useMemo(() => view === "3d" && !forced2d && hasWebGL(), [view, forced2d])
  const layerParam = params.get("layer")
  const layerView: LayerView = isLayerView(layerParam) ? layerParam : "all"
  const evidence = params.get("evidence") === "1"
  const layers = useMemo(() => layersFor(layerView, evidence), [layerView, evidence])
  const [expanded, setExpanded] = useState<string[]>([])
  const [autoRotate, setAutoRotate] = useState(false)
  const [showGround, setShowGround] = useState(true)
  const handle = useRef<GraphHandle>(null)
  const [cache] = useState(() => new Map<string, GNode>())  // node objects kept across rebuilds
  const lastClick = useRef<{ id: string; t: number } | null>(null)

  // --- shared state ---
  const [colorMode, setColorModeState] = useState<ColorMode>("origin")
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [query, setQuery] = useState("")
  const [controlsOpen, setControlsOpen] = useState(false)
  const [fullscreen, setFullscreen] = useState(false)
  const [canvasRef, size] = useSize<HTMLDivElement>()
  const exploreHandle = useRef<ExploreHandle>(null)
  // the legend keys belong to a colour mode: a new mode starts with nothing dimmed
  const setColorMode = (m: ColorMode) => { setColorModeState(m); if (url.dimmed.size) update({ dimmed: new Set() }) }
  const toggleDim = (key: string) => update({ dimmed: toggleKey(url.dimmed, key) })

  const adj = useMemo(() => (q.data ? adjacency(q.data) : new Map()), [q.data])
  const graphIds = useMemo(() => new Set(q.data?.nodes.map((n) => n.id) ?? []), [q.data])
  // every node, coloured (Explore draws from it; the detail and search read it in both views)
  const full = useMemo(() => (q.data ? buildGraph(q.data, { layers: ALL_LAYERS, colorMode, theme }) : null),
                       [q.data, colorMode, theme])
  const fullById = useMemo(() => new Map((full?.nodes ?? []).map((n) => [n.id, n])), [full])

  const built = useMemo(() => {
    if (!q.data || view !== "3d") return null
    const g = buildGraph(q.data, { layers, colorMode, expanded, theme })
    return { ...g, nodes: reuseNodes(cache, g.nodes) }
  }, [q.data, view, layers, colorMode, expanded, cache, theme])
  const nodeById = useMemo(() => new Map((built?.nodes ?? []).map((n) => [n.id, n])), [built])

  // --- Explore: center, trail, neighbourhood ---
  const start = useMemo(() => (q.data ? pickCenter(q.data, adj) : null), [q.data, adj])
  const center = url.focus && graphIds.has(url.focus) ? url.focus : start
  const [trail, setTrail] = useState<Trail>({ ids: [], pos: -1 })
  const [revealed, setRevealed] = useState<Set<string>>(new Set())
  useEffect(() => {  // the trail follows the center (the first one, or one set from outside)
    if (!center) return
    setTrail((tr) => (tr.ids[tr.pos] === center ? tr
      : { ids: [...tr.ids.slice(0, tr.pos + 1), center], pos: tr.pos + 1 }))
    setRevealed(new Set())
  }, [center])
  const recenter = useCallback((id: string) => {
    if (!graphIds.has(id)) return
    setSelectedId(id)
    setRevealed(new Set())
    update({ view: "explore", focus: id })
  }, [graphIds, update])
  const goTrail = (pos: number) => {
    const id = trail.ids[pos]
    if (!id) return
    setTrail((tr) => ({ ...tr, pos }))
    setSelectedId(id)
    update({ focus: id })
  }
  const startOver = () => { if (start) recenter(start) }

  const nh = useMemo(() => (q.data && center && view === "explore"
    ? explore(q.data, adj, { center, depth: url.depth, rels: url.rels, revealed }) : null),
  [q.data, adj, center, view, url.depth, url.rels, revealed])
  const elements = useMemo(() => (nh ? exploreElements(nh, fullById, adj) : []), [nh, fullById, adj])
  const layout = layoutFor(url.rels)
  const exploreDimmed = useMemo(() => dimmedIds((nh ? [...nh.depth.keys()] : []).map((id) => fullById.get(id)!)
    .filter(Boolean), legendKey(colorMode), url.dimmed), [nh, fullById, colorMode, url.dimmed])

  // --- selection ---
  const selected = selectedId ? (view === "3d" ? nodeById.get(selectedId) : fullById.get(selectedId)) ?? null : null
  const dimmed3d = useMemo(() => (built ? dimmedIds(built.nodes, legendKey(colorMode), url.dimmed) : new Set<string>()),
                           [built, colorMode, url.dimmed])
  const active = useMemo(() => {
    if (!built) return null
    const base = selected ? new Set([selected.id, ...neighbours(built.links, selected.id)]) : null
    if (!dimmed3d.size) return base
    return new Set([...(base ?? built.nodes.map((n) => n.id))].filter((id) => !dimmed3d.has(id)))
  }, [selected, built, dimmed3d])
  const neighbourGroups = useMemo((): NeighbourGroup[] => {
    if (!selected) return []
    if (view === "3d") {
      if (!built) return []
      const ns = [...neighbours(built.links, selected.id)].map((id) => nodeById.get(id)!).filter(Boolean)
        .sort((a, b) => b.degree - a.degree)
      return [{ key: "all", title: t("graph.neighbours", { n: ns.length }), nodes: ns }]
    }
    const byRel = new Map<RelKind, Set<string>>()
    for (const a of adj.get(selected.id) ?? []) {
      if (!byRel.has(a.rel)) byRel.set(a.rel, new Set())
      byRel.get(a.rel)!.add(a.other)
    }
    return REL_KINDS.filter((r) => byRel.has(r)).map((r) => {
      const ns = [...byRel.get(r)!].map((id) => fullById.get(id)!).filter(Boolean)
        .sort((a, b) => conceptDegree(adj, b.id) - conceptDegree(adj, a.id))
      return {
        key: r, nodes: ns,
        title: r === "evidence" ? t("graph.connected.evidence", { n: ns.length })
          : t("graph.connected.rel", { rel: relLabel(r), n: ns.length }),
      }
    })
  }, [selected, view, built, nodeById, adj, fullById, t])

  // desktop: the center's card is open on arrival
  const arrived = useRef(false)
  useEffect(() => {
    if (arrived.current || !q.data || !center || view !== "explore") return
    arrived.current = true
    if (url.focus === center || !isMobile) setSelectedId(center)
  }, [q.data, center, view, url.focus, isMobile])

  // --- stats for the Playwright test ---
  useEffect(() => {
    if (view === "explore" && nh) {
      const shown = [...nh.depth.keys()].map((id) => fullById.get(id)!).filter(Boolean)
      window.__ontologyGraphStats = {
        view, renderer: "explore", nodes: nh.depth.size, links: nh.edges.length, layers: [],
        origins: originCounts(shown), rings: shown.filter((n) => n.ring).length,
        center: center ?? undefined, depth: url.depth, rels: REL_KINDS.filter((r) => url.rels.has(r)),
        more: nh.more.length, dimmed: exploreDimmed.size,
      }
    } else if (view === "3d" && built) {
      window.__ontologyGraphStats = {
        view, nodes: built.stats.nodes, links: built.stats.links, renderer: webgl ? "3d" : "2d",
        layers: [...layers], origins: originCounts(built.nodes),
        rings: built.nodes.filter((n) => n.ring).length, dimmed: dimmed3d.size,
      }
    }
  }, [view, nh, built, webgl, layers, fullById, center, url.depth, url.rels, exploreDimmed, dimmed3d])
  useEffect(() => () => { delete window.__ontologyGraphStats }, [])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      if (e.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(target?.tagName ?? "") && !target?.isContentEditable) {
        e.preventDefault()
        setSearchOpen(true)
      } else if (e.key === "Escape" && fullscreen && !searchOpen) {
        setFullscreen(false)
      }
    }
    document.addEventListener("keydown", onKey)
    return () => document.removeEventListener("keydown", onKey)
  }, [fullscreen, searchOpen])

  // fullscreen: the browser's fullscreen on the whole document (so dialogs and sheets, which
  // portal to <body>, stay visible) + the canvas pinned over the app shell
  useEffect(() => {
    const onChange = () => { if (!document.fullscreenElement) setFullscreen(false) }
    document.addEventListener("fullscreenchange", onChange)
    return () => {
      document.removeEventListener("fullscreenchange", onChange)
      // leaving the page (route change) must not leave the browser in fullscreen
      if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {})
    }
  }, [])
  const toggleFullscreen = () => {
    const next = !fullscreen
    setFullscreen(next)
    if (next) document.documentElement.requestFullscreen?.().catch(() => {})
    else if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {})
  }

  // --- 3D map interactions (unchanged behaviour) ---
  const expand = useCallback((id: string) => {
    setExpanded((prev) => (prev.includes(id) ? prev : [...prev, id]))
    setSelectedId(id)
  }, [])
  const onNodeClick3d = useCallback((node: GNode) => {
    const now = Date.now()
    const last = lastClick.current
    lastClick.current = { id: node.id, t: now }
    if (last && last.id === node.id && now - last.t < 350) {
      lastClick.current = null
      expand(node.id)
      return
    }
    setSelectedId(node.id)
  }, [expand])
  const pick3d = (id: string) => {
    // the node may be hidden by the layer / neighbour filters: show it first
    if (!nodeById.has(id)) {
      setExpanded([])
      const n = q.data?.nodes.find((x) => x.id === id)
      if (n) setParam({ layer: null, evidence: n.layer === "evidence" ? "1" : params.get("evidence") })
      setSelectedId(id)
      // the canvas retries until the layout has placed the newly shown node
      window.setTimeout(() => handle.current?.focus(id), 0)
      return
    }
    setSelectedId(id)
    handle.current?.focus(id)
  }

  /** a node picked in the search, the detail's lists or a link */
  const goTo = (id: string) => {
    if (!graphIds.has(id)) return
    if (view === "3d") return pick3d(id)
    if (nh?.depth.has(id)) setSelectedId(id)
    else recenter(id)
  }
  const pickSearch = (id: string) => {
    setSearchOpen(false)
    setQuery("")
    if (view === "3d") pick3d(id)
    else recenter(id)
  }

  // ?focus=<node id> (Ontology "Show in graph", playground chips): why the node is not where
  // the link promised (absent, only in another 3D layer, or a document behind evidence links)
  const focusParam = url.focus
  const focusedParam = useRef<string | null>(null)
  const [focusNote, setFocusNote] = useState<string | null>(null)
  useEffect(() => {
    if (!focusParam || !q.data || focusedParam.current === focusParam) return
    if (view === "3d" && (!built || size.width === 0)) return
    focusedParam.current = focusParam
    const node = q.data.nodes.find((n) => n.id === focusParam)
    if (!node) {
      setFocusNote(q.data.truncated
        ? t("graph.focus.notShown", { id: focusParam, n: q.data.counts.nodes })
        : t("graph.focus.notInGraph", { id: focusParam }))
      return
    }
    if (view === "3d") {
      setFocusNote(nodeById.has(focusParam) ? null : t("graph.focus.switched", { label: node.label }))
      pick3d(focusParam)
    } else if (node.type === "document" && !url.rels.has("evidence")) {
      setFocusNote(t("graph.focus.evidenceOn", { label: node.label }))
      update({ rels: new Set([...url.rels, "evidence"]) })
    } else {
      setFocusNote(null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusParam, q.data, built, size.width, view])

  const setView = (v: GraphView) => {
    setControlsOpen(false)
    // the 3D map opens on the selection; Explore on the 3D selection (or where it was)
    if (v === "explore" && selectedId && graphIds.has(selectedId)) update({ view: v, focus: selectedId })
    else update({ view: v })
    if (v === "3d" && selectedId) window.setTimeout(() => handle.current?.focus(selectedId), 0)
  }

  const Canvas3D = webgl ? Graph3D : Graph2D
  const legend = (view === "3d" ? built?.legend : full?.legend) ?? []
  const legendLabel = (key: string) => legend.find((l) => l.key === key)?.label ?? key
  const ready = view === "3d" ? !!built : !!nh

  const exploreControls = (
    <div className="grid gap-4" id="graph-controls">
      <ExploreNav trail={trail} label={(id) => fullById.get(id)?.label ?? id} onGo={goTrail} onStartOver={startOver} />
      <DepthPicker depth={url.depth} setDepth={(d) => update({ depth: d })} />
      <RelationChips rels={url.rels} setRels={(r) => update({ rels: r })} />
      <ColourBy mode={colorMode} setMode={setColorMode} />
      <Legend items={legend} dimmed={url.dimmed} onToggle={toggleDim} />
    </div>
  )
  const controls3d = (
    <div className="grid gap-4" id="graph-controls">
      <Controls3D view={layerView} setView={(v) => setParam({ layer: v === "all" ? null : v })}
                  evidence={evidence} setEvidence={(on) => setParam({ evidence: on ? "1" : null })}
                  ground={webgl ? showGround : null} setGround={setShowGround} />
      <ColourBy mode={colorMode} setMode={setColorMode} />
      <Legend items={legend} dimmed={url.dimmed} onToggle={toggleDim} />
      <LinkKey />
    </div>
  )
  const controls = view === "3d" ? controls3d : exploreControls

  // the mobile sheet brings its own close button
  const detail = selected && (
    <GraphDetail node={selected} neighbours={neighbourGroups} onSelect={goTo}
                 onExpand={view === "3d" ? expand : undefined} onExplore={recenter}
                 isCenter={view === "explore" && selected.id === center}
                 onClose={isMobile ? undefined : () => setSelectedId(null)} />
  )
  const searchHits = useMemo(() => (q.data ? searchNodes(q.data.nodes, query, adj) : []), [q.data, query, adj])
  const searchList = query.trim() ? searchHits
    : [...(q.data?.nodes ?? [])].sort((a, b) => conceptDegree(adj, b.id) - conceptDegree(adj, a.id)).slice(0, 30)

  const badges = (
    <div className="pointer-events-auto flex flex-wrap items-center gap-1.5" id="graph-badges" aria-live="polite">
      {view === "3d" && built && (
        <Badge variant="secondary" className="font-normal tabular-nums" id="graph-stats">
          {t("graph.stats", { nodes: built.stats.nodes, links: built.stats.links })}
        </Badge>
      )}
      {view === "explore" && nh && (
        <Badge variant="secondary" className="font-normal tabular-nums" id="graph-stats">
          {t("graph.stats", { nodes: nh.depth.size, links: nh.edges.length })}
        </Badge>
      )}
      {view === "3d" && !webgl && built && (
        <Badge variant="outline" className="border-amber-400 bg-amber-100" id="graph-2d-badge">
          {forced2d ? t("graph.view2d") : t("graph.fallback2d")}
        </Badge>
      )}
      {q.data?.truncated && (
        <Badge variant="outline" className="border-amber-400 bg-amber-100 font-normal" id="graph-truncated">
          {t("graph.truncated", { n: q.data.counts.nodes, total: q.data.counts.total_nodes })}
        </Badge>
      )}
      {focusNote && (
        <Badge variant="outline" className="max-w-full gap-1 border-amber-400 bg-amber-100 pr-1 font-normal"
               id="graph-focus-note" role="status">
          <span className="truncate">{focusNote}</span>
          <button type="button" onClick={() => setFocusNote(null)} aria-label={t("graph.dismiss")}
                  className="rounded p-0.5 hover:bg-accent"><X className="size-3" aria-hidden /></button>
        </Badge>
      )}
      {[...url.dimmed].map((key) => (
        <Badge key={key} variant="outline" className="gap-1 pr-1 font-normal" data-filter={key}>
          <span className="text-muted-foreground">{t("graph.filters")}:</span> {legendLabel(key)}
          <button type="button" onClick={() => toggleDim(key)} aria-label={t("graph.filter.remove", { label: legendLabel(key) })}
                  className="rounded p-0.5 hover:bg-accent"><X className="size-3" aria-hidden /></button>
        </Badge>
      ))}
      {view === "3d" && expanded.length > 0 && (
        <Badge variant="outline" className="gap-1 pr-1 font-normal" id="graph-expanded">
          {t("graph.neighboursOnly")} · {expanded.map((id) => cache.get(id)?.label ?? id).join(", ")}
          <button type="button" onClick={() => setExpanded([])} aria-label={t("graph.showAll")}
                  className="rounded p-0.5 hover:bg-accent"><X className="size-3" aria-hidden /></button>
        </Badge>
      )}
      {q.data?.warnings.map((w) => (
        <Badge key={w} variant="outline" className="max-w-xs truncate border-amber-400 font-normal" title={w}>{w}</Badge>
      ))}
    </div>
  )

  const desktopExplore = !isMobile && view === "explore"
  const placeholder = <div className="grid h-full place-items-center"><Skeleton className="size-48 rounded-full" /></div>

  return (
    <div className={cn("relative h-[calc(100svh-3.5rem)] w-full overflow-hidden bg-background",
                       fullscreen && "fixed inset-0 z-40 h-svh")}
         id="graph-page" data-view={view} data-renderer={view === "3d" ? (webgl ? "3d" : "2d") : "explore"}>
      <h1 className="sr-only">{t("graph.title")}</h1>
      {/* Explore keeps its left column off the canvas so a fit never hides nodes under it */}
      <div ref={canvasRef} id="graph-canvas"
           className={cn("absolute inset-0", desktopExplore && ready && "left-[18.5rem]",
                         desktopExplore && ready && selected && "right-[calc(min(24rem,calc(100%-17rem))+0.75rem)]")}>
        {isNoSnapshot(q.error) ? (
          <div className="p-6">
            <EmptyState icon={Hammer} title={t("ontology.empty.title")} hint={t("graph.empty.hint")}
                        action={<Button asChild><Link to="/build"><Hammer aria-hidden /> {t("ontology.goBuild")}</Link></Button>} />
          </div>
        ) : q.error ? (
          <div className="p-6"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
        ) : !q.data ? placeholder : !q.data.nodes.length ? (
          <div className="p-6">
            <EmptyState icon={Network} title={t("graph.emptyGraph.title")}
                        hint={t("graph.emptyGraph.hint")} />
          </div>
        ) : size.width > 0 && (
          <Suspense fallback={placeholder}>
            {view === "3d" && built ? (
              <Canvas3D nodes={built.nodes} links={built.links} width={size.width} height={size.height}
                        dark={dark} selectedId={selectedId} active={active} showGround={showGround}
                        autoRotate={autoRotate} onNodeClick={onNodeClick3d}
                        onBackgroundClick={() => setSelectedId(null)} handleRef={handle} />
            ) : view === "explore" && nh && center ? (
              <ExploreCanvas elements={elements} layout={layout} sceneKey={`${center}|${layout}`} centerId={center}
                             dark={dark} selectedId={selectedId} dimmed={exploreDimmed}
                             label={t("graph.explore.canvas", { label: fullById.get(center)?.label ?? center })}
                             onSelect={setSelectedId} onExplore={recenter}
                             onMore={(of) => setRevealed((r) => new Set([...r, of]))} handleRef={exploreHandle} />
            ) : null}
          </Suspense>
        )}
      </div>

      {/* top bar: search, views, canvas buttons; then the status badges */}
      <div className={cn("pointer-events-none absolute inset-x-0 top-0 flex flex-wrap items-start gap-2 p-3",
                         desktopExplore && "w-[18.5rem] flex-col")}>
        <div className={cn("pointer-events-auto flex flex-wrap items-center gap-1.5 rounded-lg border bg-background/90 p-1 shadow-sm backdrop-blur",
                           desktopExplore && "w-full")}>
          <Button variant="ghost" size="sm" onClick={() => setSearchOpen(true)} id="graph-search-open">
            <Search aria-hidden /> <span className={cn(isMobile && "sr-only")}>{t("graph.find")}</span>
            <kbd className="hidden rounded border px-1 text-[10px] text-muted-foreground sm:inline">/</kbd>
          </Button>
          <ViewSwitch view={view} setView={setView} />
          <span className="flex-1" />
          {isMobile && (
            <Button variant="ghost" size="icon" onClick={() => setControlsOpen(true)} id="graph-controls-open"
                    aria-label={t("graph.viewButton")} title={t("graph.viewButton")}>
              <SlidersHorizontal aria-hidden />
            </Button>
          )}
          {webgl && (
            <Button variant={autoRotate ? "secondary" : "ghost"} size="icon" aria-pressed={autoRotate}
                    onClick={() => setAutoRotate((v) => !v)} aria-label={t("graph.autoRotate")} title={t("graph.autoRotate")} id="graph-rotate">
              <RotateCw aria-hidden />
            </Button>
          )}
          <Button variant="ghost" size="icon"
                  onClick={() => (view === "3d" ? handle.current?.reset() : exploreHandle.current?.fit())}
                  aria-label={view === "3d" ? t("graph.reset") : t("graph.fit")}
                  title={view === "3d" ? t("graph.reset") : t("graph.fit")} id="graph-reset">
            <LocateFixed aria-hidden />
          </Button>
          <Button variant="ghost" size="icon" onClick={toggleFullscreen} aria-pressed={fullscreen}
                  aria-label={fullscreen ? t("graph.exitFullscreen") : t("graph.fullscreen")} title={t("graph.fullscreen")} id="graph-fullscreen">
            {fullscreen ? <Shrink aria-hidden /> : <Expand aria-hidden />}
          </Button>
        </div>
        {!desktopExplore && badges}
        {desktopExplore && ready && (
          <div className="pointer-events-auto max-h-[calc(100svh-10rem)] w-full overflow-y-auto rounded-lg border bg-background/95 p-3 shadow-sm backdrop-blur"
               id="graph-panel">
            {exploreControls}
          </div>
        )}
      </div>
      {desktopExplore && (
        <div className={cn("pointer-events-none absolute top-0 left-[18.5rem] flex flex-wrap items-start gap-2 p-3",
                           selected ? "right-[calc(min(24rem,calc(100%-17rem))+0.75rem)]" : "right-0")}>
          {badges}
        </div>
      )}
      {view === "explore" && nh && !isMobile && (
        <p className="pointer-events-none absolute bottom-3 left-[19.25rem] rounded-md bg-background/85 px-2 py-1 text-xs text-muted-foreground backdrop-blur"
           id="graph-hint">
          {nh.depth.size === 1 ? t("graph.explore.alone") : t("graph.explore.hint", { n: nh.depth.size, depth: url.depth })}
        </p>
      )}

      {/* desktop 3D map: controls panel at the left */}
      {!isMobile && view === "3d" && built && (
        <div className="absolute top-16 left-3 max-h-[calc(100%-5rem)] w-60 overflow-y-auto rounded-lg border bg-background/90 p-3 shadow-sm backdrop-blur">
          {controls}
        </div>
      )}
      {/* desktop: detail panel at the right */}
      {!isMobile && detail && (
        <aside aria-label={t("graph.nodeDetail")}
               className="absolute top-3 right-3 bottom-3 flex w-[min(24rem,calc(100%-17rem))] flex-col rounded-lg border bg-background/95 shadow-sm backdrop-blur">
          <ScrollArea className="min-h-0 flex-1"><div className="p-4">{detail}</div></ScrollArea>
        </aside>
      )}

      {/* mobile: both are bottom sheets */}
      {isMobile && (
        <>
          <Sheet open={controlsOpen} onOpenChange={setControlsOpen}>
            <SheetContent side="bottom" className="max-h-[75svh]">
              <SheetHeader>
                <SheetTitle>{t("graph.sheet.title")}</SheetTitle>
                <SheetDescription>{view === "3d" ? t("graph.sheet.description") : t("graph.explore.sheetDescription")}</SheetDescription>
              </SheetHeader>
              <ScrollArea className="min-h-0 flex-1"><div className="px-4 pb-4">{controls}</div></ScrollArea>
            </SheetContent>
          </Sheet>
          <Sheet open={!!detail} onOpenChange={(o) => { if (!o) setSelectedId(null) }}>
            <SheetContent side="bottom" className="max-h-[70svh] gap-0" focusSelf>
              <SheetHeader className="sr-only">
                <SheetTitle>{selected?.label ?? t("graph.nodeDetail")}</SheetTitle>
                <SheetDescription>{selected ? ORIGIN_LABELS[selected.originGroup] : ""}</SheetDescription>
              </SheetHeader>
              <ScrollArea className="min-h-0 flex-1"><div className="p-4 pr-10">{detail}</div></ScrollArea>
            </SheetContent>
          </Sheet>
          {ready && !selected && (
            <div className="absolute inset-x-0 bottom-0 grid gap-2 p-3">
              {view === "explore" && (
                <div className="flex items-center gap-1 justify-self-start rounded-lg border bg-background/90 p-1 backdrop-blur">
                  <Button variant="ghost" size="icon-sm" disabled={trail.pos <= 0} onClick={() => goTrail(trail.pos - 1)}
                          aria-label={t("graph.explore.back")}><ArrowLeft aria-hidden /></Button>
                  <Button variant="ghost" size="icon-sm" disabled={trail.pos >= trail.ids.length - 1} onClick={() => goTrail(trail.pos + 1)}
                          aria-label={t("graph.explore.forward")}><ArrowRight aria-hidden /></Button>
                  <span className="max-w-[45vw] truncate px-1 text-xs font-medium">{center ? fullById.get(center)?.label : ""}</span>
                  <span className="pr-1 text-xs text-muted-foreground tabular-nums">· {t("graph.explore.depth")} {url.depth}</span>
                </div>
              )}
              <div className="rounded-lg border bg-background/90 px-3 py-2 backdrop-blur">
                <Legend items={legend} dimmed={url.dimmed} onToggle={toggleDim} compact />
              </div>
            </div>
          )}
        </>
      )}

      <CommandDialog open={searchOpen} onOpenChange={(o) => { setSearchOpen(o); if (!o) setQuery("") }}
                     title={t("graph.find")} description={t("graph.search.description")} shouldFilter={false}>
        <CommandInput placeholder={t("graph.search.placeholder")} id="graph-search-input" value={query} onValueChange={setQuery} />
        <CommandList>
          <CommandEmpty>{t("graph.search.empty")}</CommandEmpty>
          {searchList.length > 0 && (
            <CommandGroup heading={query.trim() ? tn("graph.search.results", searchHits.length) : t("graph.search.nodes")}>
              {searchList.map((n) => (
                <CommandItem key={n.id} value={n.id} data-node-id={n.id} onSelect={() => pickSearch(n.id)}>
                  <span className="size-2 shrink-0 rounded-full"
                        style={{ background: fullById.get(n.id)?.color ?? graphColors(theme).origin[originGroup(n)] }} aria-hidden />
                  <span className="truncate">{n.label}</span>
                  <span className="ml-auto shrink-0 text-xs text-muted-foreground">
                    {ORIGIN_LABELS[originGroup(n)] ?? n.kind}
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          )}
        </CommandList>
      </CommandDialog>
    </div>
  )
}
