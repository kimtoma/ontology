/* Graph: the unified ontology in three views (lazy-loaded from App; each canvas is lazy too).
   - Explore (default): one center node and its neighbourhood to depth 1-3, drawn with
     Cytoscape.js (components/graph/explore-canvas.tsx, logic in lib/graph-explore.ts). When
     /ontology/graph is truncated, the neighbourhood comes from /ontology/graph/neighborhood.
   - Mind map: the hierarchy of /ontology/graph/tree, left to right with collapsible branches,
     and the same branches as an indented tree (components/graph/mindmap-canvas.tsx, logic in
     lib/graph-mindmap.ts).
   - 3D map: the whole graph as a 3D force-directed WebGL graph (2D canvas fallback, or forced
     with ?renderer=2d; three.js lives in its own chunk).
   URL: ?view=explore|mindmap|3d&focus=<id>&depth=1..3&rel=a,b&f=<legend key> (Explore),
   &group=source|term|isa (Mind map), ?layer=all|structured|documents|aligned&evidence=1&renderer=2d
   (3D map). */

import { useQuery } from "@tanstack/react-query"
import {
  ArrowLeft, ArrowRight, BookOpen, Box, ChevronDown, ChevronRight, ChevronsDownUp, ChevronsUpDown, Expand, Hammer,
  House, ListTree, LocateFixed, Network, PanelLeftClose, PanelLeftOpen, RotateCw, Search, Shrink, SlidersHorizontal, Waypoints, X,
  type LucideIcon,
} from "lucide-react"
import { useTheme } from "next-themes"
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useSearchParams } from "react-router"

import { ProjectLink as Link } from "@/components/project-link"

import type { ExploreHandle } from "@/components/graph/explore-canvas"
import type { MindmapHandle } from "@/components/graph/mindmap-canvas"
import { GraphDetail, type NeighbourGroup } from "@/components/graph/graph-detail"
import type { GraphHandle } from "@/components/graph/types"
import { EmptyState, ErrorState } from "@/components/empty-state"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  CommandDialog, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList,
} from "@/components/ui/command"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { ScrollArea } from "@/components/ui/scroll-area"
import {
  Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle,
} from "@/components/ui/sheet"
import { Skeleton } from "@/components/ui/skeleton"
import { Switch } from "@/components/ui/switch"
import { keys, retryServerErrors } from "@/hooks/queries"
import { useIsMobile } from "@/hooks/use-mobile"
import { api, ApiError, isNoSnapshot, type GraphLayer, type GraphNodeJson, type MindGroup, type MindTreeNode } from "@/lib/api"
import {
  buildGraph, type ColorMode, type GNode, isLayerView, LAYER_VIEWS, type LayerView, layersFor,
  graphColors, type LegendItem, neighbours, nodeGroup, ORIGIN_LABELS, originGroup, reuseNodes,
  originCounts,
} from "@/lib/graph-data"
import {
  adjacency, conceptDegree, dimmedIds, explore, exploreElements, GRAPH_VIEWS, type GraphUrlState,
  type GraphView, layoutFor, MAX_DEPTH, MIND_GROUPS, pickCenter, readGraphUrl, REL_KINDS, type RelKind,
  relLabel, searchNodes, toggleKey, writeGraphUrl,
} from "@/lib/graph-explore"
import {
  branchIds, defaultOpen, filterRows, hasKids, mindElements, mindGroupLabel, type MindRow, pathTo, reveal,
  visibleRows,
} from "@/lib/graph-mindmap"
import { CKIND_LABEL } from "@/lib/labels"
import { t, tn, useT } from "@/i18n"
import { cn } from "@/lib/utils"
import { hasWebGL } from "@/lib/webgl"

const Graph3D = lazy(() => import("@/components/graph/graph-3d"))
const Graph2D = lazy(() => import("@/components/graph/graph-2d"))
const ExploreCanvas = lazy(() => import("@/components/graph/explore-canvas"))
const MindmapCanvas = lazy(() => import("@/components/graph/mindmap-canvas"))

const ALL_LAYERS: GraphLayer[] = ["structured", "documents", "aligned", "evidence"]

declare global {
  interface Window {
    /** what the canvas shows (read by the Playwright test) */
    __ontologyGraphStats?: {
      view: GraphView; nodes: number; links: number; renderer: "explore" | "mindmap" | "3d" | "2d"; layers: string[]
      origins: Record<string, number>; rings: number
      /** Explore only (more: also the mind map's "+N more" rows) */
      center?: string; depth?: number; rels?: RelKind[]; more?: number
      /** Explore: the scene came from /ontology/graph/neighborhood (the whole graph was truncated) */
      exact?: boolean
      /** Mind map only: the grouping, open branches, and the selected concept's tree nodes */
      group?: MindGroup; open?: number; selected?: number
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
      {trail.ids.length > 0 ? (
        <nav aria-label={t("graph.explore.trail")} className="h-6">
          <ol className="flex flex-nowrap items-center gap-x-0.5 overflow-hidden text-xs text-muted-foreground" id="graph-trail">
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
      ) : (
        // no centre yet: the breadcrumb row stays reserved (from the first node on it always shows
        // the current node, so the row is never an empty gap and never appears later)
        <div className="h-6" aria-hidden />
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

const VIEW_ICONS: Record<GraphView, LucideIcon> = { explore: Waypoints, mindmap: ListTree, "3d": Box }

function ViewSwitch({ view, setView, fill, compact }: {
  view: GraphView; setView: (v: GraphView) => void; fill?: boolean; compact?: boolean
}) {
  // the folded rail keeps the switch as three icon buttons, one under the other
  if (compact) {
    return (
      <div className="flex flex-col gap-0.5" role="radiogroup" aria-label={t("graph.views")} id="graph-views">
        {GRAPH_VIEWS.map((v) => {
          const Icon = VIEW_ICONS[v]
          return (
            <Button key={v} variant="ghost" size="icon-sm" role="radio" aria-checked={view === v} data-view={v}
                    onClick={() => setView(v)} aria-label={t(`graph.views.${v}`)} title={t(`graph.views.${v}`)}
                    className={cn(view === v ? "bg-background-200 text-foreground shadow-border-small" : "text-muted-foreground")}>
              <Icon aria-hidden />
            </Button>
          )
        })}
      </div>
    )
  }
  return (
    <div className={cn("inline-flex min-w-0 rounded-md bg-background-200 p-0.5 shadow-border-small", fill && "flex-1")}
         role="radiogroup" aria-label={t("graph.views")} id="graph-views">
      {GRAPH_VIEWS.map((v) => (
        <button key={v} type="button" role="radio" aria-checked={view === v} data-view={v} onClick={() => setView(v)}
                className={cn("rounded px-2 py-1 text-label-13 whitespace-nowrap outline-none focus-visible:focus-ring",
                              fill && "flex-auto",
                              view === v ? "bg-background text-foreground shadow-border-small" : "text-muted-foreground hover:text-foreground")}>
          {t(`graph.views.${v}`)}
        </button>
      ))}
    </div>
  )
}

function MindControls({ group, setGroup, onExpandAll, onCollapseAll }: {
  group: MindGroup; setGroup: (g: MindGroup) => void; onExpandAll: () => void; onCollapseAll: () => void
}) {
  return (
    <div className="grid gap-3">
      <fieldset className="grid gap-1.5">
        <legend className="mb-1 text-xs font-medium text-muted-foreground">{t("graph.mind.group")}</legend>
        <div className="grid gap-0.5 rounded-md border p-0.5" role="radiogroup" aria-label={t("graph.mind.group")} id="graph-mind-groups">
          {MIND_GROUPS.map((g) => (
            <button key={g} type="button" role="radio" aria-checked={group === g} data-group={g}
                    onClick={() => setGroup(g)} className={cn(segment(group === g), "text-left")}>
              {mindGroupLabel(g)}
            </button>
          ))}
        </div>
      </fieldset>
      <div className="flex gap-1.5">
        <Button variant="outline" size="sm" className="flex-1" onClick={onExpandAll} id="graph-expand-all">
          <ChevronsUpDown aria-hidden /> {t("graph.mind.expandAll")}
        </Button>
        <Button variant="outline" size="sm" className="flex-1" onClick={onCollapseAll} id="graph-collapse-all">
          <ChevronsDownUp aria-hidden /> {t("graph.mind.collapseAll")}
        </Button>
      </div>
    </div>
  )
}

/** The mind map's branches as an indented list: same open state, same "+N more" rows. While
    the filter has text it lists the matches under their branches instead. */
function MindTree({ rows, filtered, query, setQuery, matches, selectedRef, label, color, onToggle, onPick, onMore, className }: {
  rows: MindRow[]
  filtered: MindRow[] | null
  query: string
  setQuery: (q: string) => void
  matches: number
  selectedRef: string | null
  label: (n: MindTreeNode) => string
  color: (n: MindTreeNode) => string
  onToggle: (id: string) => void
  /** a concept (or, from the filter, any match) was picked */
  onPick: (n: MindTreeNode, fromFilter: boolean) => void
  onMore: (of: string) => void
  className?: string
}) {
  const list = filtered ?? rows
  return (
    <div className={cn("grid min-h-0 gap-2", className)}>
      <div className="relative">
        <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden />
        <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("graph.mind.search.placeholder")}
               aria-label={t("graph.mind.search")} id="graph-tree-search" className="h-8 pl-7 text-sm" />
      </div>
      {filtered && (
        <p className="text-xs text-muted-foreground" aria-live="polite">
          {matches ? tn("graph.mind.search.matches", matches) : t("graph.mind.search.none")}
        </p>
      )}
      <ul id="graph-tree" aria-label={t("graph.mind.tree")} className="grid min-h-0 content-start overflow-y-auto text-sm">
        {list.map((r) => {
          const n = r.node
          const pad = { paddingLeft: `${r.depth * 12 + 2}px` }
          if (r.more) {
            return (
              <li key={n.id} style={pad}>
                <button type="button" disabled={r.more.final} onClick={() => onMore(r.more!.of)} data-tree-more={r.more.of}
                        className="ml-5 rounded px-1.5 py-0.5 text-xs text-muted-foreground outline-none hover:bg-accent hover:text-foreground focus-visible:focus-ring disabled:hover:bg-transparent">
                  {n.label}
                </button>
              </li>
            )
          }
          const branch = hasKids(n)
          const name = label(n)
          const sel = !!n.ref && n.ref === selectedRef
          return (
            <li key={n.id} style={pad} className="flex min-w-0 items-center">
              {branch && !filtered ? (
                <button type="button" onClick={() => onToggle(n.id)} aria-expanded={r.open}
                        aria-label={t("graph.mind.toggle", { label: name })} data-tree-toggle={n.id}
                        className="grid size-5 shrink-0 place-items-center rounded text-muted-foreground outline-none hover:bg-accent focus-visible:focus-ring">
                  {r.open ? <ChevronDown className="size-3.5" aria-hidden /> : <ChevronRight className="size-3.5" aria-hidden />}
                </button>
              ) : <span className="w-5 shrink-0" aria-hidden />}
              <button type="button" data-tree-id={n.id} data-ref={n.ref} aria-current={sel ? "true" : undefined}
                      onClick={() => (n.ref || filtered ? onPick(n, !!filtered) : onToggle(n.id))}
                      className={cn("flex min-w-0 flex-1 items-center gap-1.5 rounded px-1.5 py-0.5 text-left outline-none",
                                    "hover:bg-accent focus-visible:focus-ring",
                                    sel && "bg-blue-100 font-medium text-blue-900", !n.ref && "font-medium")}>
                {n.ref && <span className="size-2 shrink-0 rounded-full" style={{ background: color(n) }} aria-hidden />}
                <span className="truncate" title={name}>{name}</span>
                {n.rel && <span className="shrink-0 text-[11px] text-muted-foreground">{relLabel(n.rel as RelKind)}</span>}
                {branch && <span className="ml-auto shrink-0 pl-1 text-xs text-muted-foreground tabular-nums">{n.count}</span>}
              </button>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

/** A tree node's fields in the shape the colour and legend helpers read. */
const treeNodeJson = (n: MindTreeNode): GraphNodeJson => ({
  id: n.ref ?? n.id, label: n.label, type: n.type ?? "class", source: n.source ?? "", kind: n.kind ?? "other",
  origin: n.origin ?? "document", layer: n.type === "document" ? "evidence" : "documents",
})

/** A card for a concept the graph response left out (truncated), from its tree fields. */
function leafNode(n: MindTreeNode, color: string): GNode {
  const j = treeNodeJson(n)
  return { ...j, group: nodeGroup(j), originGroup: originGroup(j), color, ring: j.origin === "aligned", degree: 0, val: 1, labelled: true }
}

/** Below this viewport width the desktop controls column starts collapsed. */
const PANEL_OPEN_MIN_WIDTH = 1520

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
  // desktop: the left controls column folds into a narrow rail, and starts folded below 1520 px
  // (1280 px of page next to the 240 px sidebar)
  // so the two side columns never crush the canvas between them
  const [panelCollapsed, setPanelCollapsed] = useState(
    () => typeof window !== "undefined" && window.innerWidth < PANEL_OPEN_MIN_WIDTH)
  // a window resized across the threshold folds or unfolds the column the same way a fresh
  // load at that width would; the toggle still wins until the next crossing
  useEffect(() => {
    const wide = window.matchMedia?.(`(min-width: ${PANEL_OPEN_MIN_WIDTH}px)`)
    if (!wide?.addEventListener) return
    const onChange = (e: MediaQueryListEvent) => setPanelCollapsed(!e.matches)
    wide.addEventListener("change", onChange)
    return () => wide.removeEventListener("change", onChange)
  }, [])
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
  // a truncated graph (over the server's node cap) misses nodes and links: Explore then asks
  // the server for the exact neighbourhood of its center
  const truncated = !!q.data?.truncated
  const start = useMemo(() => (q.data ? pickCenter(q.data, adj) : null), [q.data, adj])
  const [missingFocus, setMissingFocus] = useState<string | null>(null)
  const center = url.focus && url.focus !== missingFocus && (graphIds.has(url.focus) || truncated) ? url.focus : start
  const relList = REL_KINDS.filter((r) => url.rels.has(r))
  const nbQ = useQuery({
    queryKey: keys.graphNeighborhood(center ?? "", url.depth, relList.join(",")),
    queryFn: () => api.graphNeighborhood(center!, url.depth, relList),
    enabled: truncated && view === "explore" && !!center,
    retry: retryServerErrors,
    placeholderData: (prev) => prev,
  })
  // while a new center's neighbourhood loads, the last one stays (the canvas keeps its scene)
  const exploreData = truncated ? nbQ.data ?? null : q.data ?? null
  const exploreAdj = useMemo(() => (!truncated ? adj : exploreData ? adjacency(exploreData) : new Map()),
                                [truncated, adj, exploreData])
  // node colours: the whole graph's where it has the node, else the neighbourhood's own
  const exploreById = useMemo(() => {
    if (!truncated || !exploreData) return fullById
    // the link count of the whole graph, not of this part of it
    const deg = new Map(exploreData.nodes.map((j) => [j.id, j.degree]))
    const byId = new Map(buildGraph(exploreData, { layers: ALL_LAYERS, colorMode, theme }).nodes
      .map((n) => [n.id, { ...n, degree: deg.get(n.id) ?? n.degree }]))
    for (const [id, n] of fullById) byId.set(id, n)
    return byId
  }, [truncated, exploreData, fullById, colorMode, theme])
  // The detail card's "connected" groups come from one source that does not depend on the
  // scene: the selected node's own exact neighbourhood (depth 1, the chosen relations) when the
  // graph is truncated. They used to be read from the scene's neighbourhood (the center's, at
  // the chosen depth): empty until that arrived, and rebuilt without the group when the scene
  // moved to another center, so a section appeared and later vanished.
  const serverNeighbours = truncated && view === "explore" && !!selectedId
  const selQ = useQuery({
    queryKey: keys.graphNeighborhood(selectedId ?? "", 1, relList.join(",")),
    queryFn: () => api.graphNeighborhood(selectedId!, 1, relList),
    enabled: serverNeighbours,
    retry: retryServerErrors,
  })
  const neighboursPending = serverNeighbours && selQ.isPending
  const selAdj = useMemo(() => (selQ.data ? adjacency(selQ.data) : null), [selQ.data])
  const selById = useMemo(() => {
    if (!selQ.data) return null
    const byId = new Map(buildGraph(selQ.data, { layers: ALL_LAYERS, colorMode, theme }).nodes.map((n) => [n.id, n]))
    for (const [id, n] of fullById) byId.set(id, n)
    return byId
  }, [selQ.data, fullById, colorMode, theme])
  const [trail, setTrail] = useState<Trail>({ ids: [], pos: -1 })
  const [revealed, setRevealed] = useState<Set<string>>(new Set())
  useEffect(() => {  // the trail follows the center (the first one, or one set from outside)
    if (!center) return
    setTrail((tr) => (tr.ids[tr.pos] === center ? tr
      : { ids: [...tr.ids.slice(0, tr.pos + 1), center], pos: tr.pos + 1 }))
    setRevealed(new Set())
  }, [center])
  const recenter = useCallback((id: string) => {
    if (!graphIds.has(id) && !truncated) return
    setSelectedId(id)
    setRevealed(new Set())
    update({ view: "explore", focus: id })
  }, [graphIds, truncated, update])
  const goTrail = (pos: number) => {
    const id = trail.ids[pos]
    if (!id) return
    setTrail((tr) => ({ ...tr, pos }))
    setSelectedId(id)
    update({ focus: id })
  }
  const startOver = () => { if (start) recenter(start) }

  const nh = useMemo(() => (exploreData && center && view === "explore"
    ? explore(exploreData, exploreAdj, { center, depth: url.depth, rels: url.rels, revealed }) : null),
  [exploreData, exploreAdj, center, view, url.depth, url.rels, revealed])
  const elements = useMemo(() => (nh ? exploreElements(nh, exploreById, exploreAdj) : []), [nh, exploreById, exploreAdj])
  const layout = layoutFor(url.rels)
  const exploreDimmed = useMemo(() => dimmedIds((nh ? [...nh.depth.keys()] : []).map((id) => exploreById.get(id)!)
    .filter(Boolean), legendKey(colorMode), url.dimmed), [nh, exploreById, colorMode, url.dimmed])

  // --- Mind map: the server's hierarchy, which branches are open ---
  const treeQ = useQuery({
    queryKey: keys.graphTree(url.group), queryFn: () => api.graphTree(url.group),
    enabled: view === "mindmap" && !!q.data, retry: retryServerErrors,
  })
  const tree = treeQ.data?.tree ?? null
  const [mind, setMind] = useState<{ tree: MindTreeNode | null; open: Set<string>; revealed: Set<string> }>(
    () => ({ tree: null, open: new Set(), revealed: new Set() }))
  const mindReady = !!tree && mind.tree === tree
  const [mindAnchor, setMindAnchor] = useState<string | null>(null)
  const [treeQuery, setTreeQuery] = useState("")
  const [treeOpen, setTreeOpen] = useState(false)
  const mindHandle = useRef<MindmapHandle>(null)
  /** the tree node to center once the canvas has laid it out (soft: only if out of view) */
  const mindFocus = useRef<string | null>(null)
  const mindSoft = useRef(false)
  const rows = useMemo(() => (mindReady ? visibleRows(tree!, mind.open, mind.revealed) : []), [mindReady, tree, mind])
  const filtered = useMemo(() => (tree && treeQuery.trim() ? filterRows(tree, treeQuery) : null), [tree, treeQuery])
  const mindLabel = useCallback((n: MindTreeNode): string => {
    switch (n.group) {
      case "root": return n.label || t("graph.title")
      case "source": return n.key || t("graph.mind.noSource")
      case "kind": return CKIND_LABEL[n.key ?? ""] ?? n.key ?? ""
      case "unlinked": return t("graph.mind.unlinked")
      case "flat": return t("graph.mind.flat")
      default: return n.label
    }
  }, [t])
  const mindKey = useCallback((n: MindTreeNode) => {
    const j = treeNodeJson(n)
    return colorMode === "origin" ? originGroup(j) : colorMode === "type" ? nodeGroup(j) : j.source || "-"
  }, [colorMode])
  const mindColor = useCallback((n: MindTreeNode) => {
    const known = n.ref ? fullById.get(n.ref) : undefined
    if (known) return known.color
    const pal = graphColors(theme)
    const j = treeNodeJson(n)
    return colorMode === "origin" ? pal.origin[originGroup(j)]
      : colorMode === "type" ? pal.type[nodeGroup(j)]
        : full?.legend.find((l) => l.key === (j.source || "-"))?.color ?? pal.source[0]
  }, [fullById, theme, colorMode, full])
  const mindDimmed = useMemo(() => new Set(url.dimmed.size
    ? rows.filter((r) => r.node.ref && url.dimmed.has(mindKey(r.node))).map((r) => r.node.id) : []),
  [rows, url.dimmed, mindKey])
  const mindEls = useMemo(() => mindElements(rows, { label: mindLabel, color: mindColor, dimmed: mindDimmed, selectedRef: selectedId }),
                          [rows, mindLabel, mindColor, mindDimmed, selectedId])
  // a new tree (grouping, revision): open two levels, and the branches down to the selection
  useEffect(() => {
    if (!tree || mind.tree === tree) return
    let open = defaultOpen(tree)
    let revealedRows = new Set<string>()
    const want = selectedId ?? url.focus
    const r = want ? reveal(tree, { ref: want }, open, revealedRows) : null
    if (r) { open = r.open; revealedRows = r.revealed; mindFocus.current = r.id }
    setMind({ tree, open, revealed: revealedRows })
    setMindAnchor(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tree])
  useEffect(() => {
    const id = mindFocus.current
    if (!id || view !== "mindmap" || !mindHandle.current) return
    mindFocus.current = null
    mindHandle.current.focus(id, mindSoft.current)
    mindSoft.current = false
  }, [mindEls, view])
  const toggleBranch = useCallback((id: string) => {
    setMindAnchor(id)
    setMind((m) => ({ ...m, open: toggleKey(m.open, id) }))
  }, [])
  const mindMore = useCallback((of: string) => {
    setMindAnchor(of)
    setMind((m) => ({ ...m, revealed: new Set([...m.revealed, of]) }))
  }, [])
  const expandAll = () => {
    if (!tree) return
    setMindAnchor(tree.id)
    setMind((m) => ({ ...m, open: branchIds(tree) }))
  }
  const collapseAll = () => {
    if (!tree) return
    setMindAnchor(tree.id)
    setMind((m) => ({ ...m, open: new Set([tree.id]), revealed: new Set() }))
  }
  /** open the branches down to a concept, select it and center it */
  const revealInMind = (target: { ref?: string; treeId?: string }) => {
    if (!tree || !mindReady) return false
    const r = reveal(tree, target, mind.open, mind.revealed)
    if (!r) return false
    setMind({ tree, open: r.open, revealed: r.revealed })
    setMindAnchor(null)
    mindFocus.current = r.id
    return true
  }
  /** a concept clicked on the canvas or in the tree: its card; a closed branch also opens */
  const selectMind = useCallback((ref: string | null, treeId: string | null) => {
    setSelectedId(ref)
    if (!treeId) return
    // the card narrows the canvas: keep the picked concept in sight
    mindFocus.current = treeId
    mindSoft.current = true
    const row = rows.find((r) => r.node.id === treeId)
    if (row && hasKids(row.node) && !row.open) toggleBranch(treeId)
  }, [rows, toggleBranch])
  const pickTree = (n: MindTreeNode, fromFilter: boolean) => {
    if (fromFilter) {
      revealInMind({ treeId: n.id })
      setTreeQuery("")
    } else {
      mindHandle.current?.focus(n.id)
    }
    if (n.ref) {
      selectMind(n.ref, fromFilter ? null : n.id)
      setTreeOpen(false)
    } else if (!fromFilter) {
      toggleBranch(n.id)
    }
  }
  const setGroup = (g: MindGroup) => { setTreeQuery(""); update({ group: g }) }

  // --- selection ---
  const selectedLeaf = useMemo(() => {
    if (view !== "mindmap" || !selectedId || !tree) return null
    const path = pathTo(tree, (n) => n.ref === selectedId)
    return path ? path[path.length - 1] : null
  }, [view, selectedId, tree])
  const selected: GNode | null = !selectedId ? null
    : view === "3d" ? nodeById.get(selectedId) ?? null
      : view === "explore" ? exploreById.get(selectedId) ?? null
        // the mind map holds the whole ontology: a concept the truncated graph left out still
        // gets a card from its tree fields (the concept detail comes from the API)
        : fullById.get(selectedId) ?? (selectedLeaf ? leafNode(selectedLeaf, mindColor(selectedLeaf)) : null)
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
    const own = view === "explore" && serverNeighbours && selAdj && selById
    const linkAdj = own ? selAdj : view === "explore" ? exploreAdj : adj
    const byId = own ? selById : view === "explore" ? exploreById : fullById
    const byRel = new Map<RelKind, Set<string>>()
    for (const a of linkAdj.get(selected.id) ?? []) {
      if (!byRel.has(a.rel)) byRel.set(a.rel, new Set())
      byRel.get(a.rel)!.add(a.other)
    }
    return REL_KINDS.filter((r) => byRel.has(r)).map((r) => {
      const ns = [...byRel.get(r)!].map((id) => byId.get(id)!).filter(Boolean)
        .sort((a, b) => conceptDegree(linkAdj, b.id) - conceptDegree(linkAdj, a.id))
      return {
        key: r, nodes: ns,
        title: r === "evidence" ? t("graph.connected.evidence", { n: ns.length })
          : t("graph.connected.rel", { rel: relLabel(r), n: ns.length }),
      }
    })
  }, [selected, view, built, nodeById, adj, fullById, exploreAdj, exploreById, serverNeighbours, selAdj, selById, t])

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
      const shown = [...nh.depth.keys()].map((id) => exploreById.get(id)!).filter(Boolean)
      window.__ontologyGraphStats = {
        view, renderer: "explore", nodes: nh.depth.size, links: nh.edges.length, layers: [],
        origins: originCounts(shown), rings: shown.filter((n) => n.ring).length,
        center: center ?? undefined, depth: url.depth, rels: REL_KINDS.filter((r) => url.rels.has(r)),
        more: nh.more.length, dimmed: exploreDimmed.size, exact: truncated,
      }
    } else if (view === "mindmap" && mindReady) {
      window.__ontologyGraphStats = {
        view, renderer: "mindmap", nodes: rows.filter((r) => !r.more).length, links: rows.length - 1, layers: [],
        origins: {}, rings: 0, group: url.group, open: mind.open.size, more: rows.filter((r) => r.more).length,
        dimmed: mindDimmed.size, selected: selectedId ? rows.filter((r) => r.node.ref === selectedId).length : 0,
      }
    } else if (view === "3d" && built) {
      window.__ontologyGraphStats = {
        view, nodes: built.stats.nodes, links: built.stats.links, renderer: webgl ? "3d" : "2d",
        layers: [...layers], origins: originCounts(built.nodes),
        rings: built.nodes.filter((n) => n.ring).length, dimmed: dimmed3d.size,
      }
    }
  }, [view, nh, built, webgl, layers, exploreById, center, url.depth, url.rels, exploreDimmed, dimmed3d, truncated,
      mindReady, rows, url.group, mind.open, mindDimmed, selectedId])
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
    // a truncated graph left concepts out: Explore still opens them (their neighbourhood is asked for)
    if (!graphIds.has(id) && !(truncated && view === "explore")) return
    if (view === "3d") return pick3d(id)
    if (view === "mindmap") { revealInMind({ ref: id }); setSelectedId(id); return }
    if (nh?.depth.has(id)) setSelectedId(id)
    else recenter(id)
  }
  const pickSearch = (id: string) => {
    setSearchOpen(false)
    setQuery("")
    if (view === "3d") pick3d(id)
    else if (view === "mindmap") { revealInMind({ ref: id }); setSelectedId(id) }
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
    if (!node && view === "mindmap") return  // the tree holds the whole ontology
    if (!node && truncated && view === "explore") {
      setFocusNote(null)  // the neighbourhood request finds it (or says it does not exist)
      return
    }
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

  // a ?focus the neighbourhood request does not know: back to the start, and say why
  useEffect(() => {
    const err = nbQ.error
    if (!(err instanceof ApiError) || err.status !== 404 || !center || center === start) return
    setMissingFocus(center)
    setFocusNote(t("graph.focus.notInGraph", { id: center }))
  }, [nbQ.error, center, start, t])

  const setView = (v: GraphView) => {
    setControlsOpen(false)
    setTreeOpen(false)
    if (v === "mindmap" && selectedId) revealInMind({ ref: selectedId })
    // the 3D map opens on the selection; Explore on the 3D selection (or where it was)
    if (v === "explore" && selectedId && (graphIds.has(selectedId) || truncated)) update({ view: v, focus: selectedId })
    else update({ view: v })
    if (v === "3d" && selectedId) window.setTimeout(() => handle.current?.focus(selectedId), 0)
  }

  const Canvas3D = webgl ? Graph3D : Graph2D
  const legend = (view === "3d" ? built?.legend : full?.legend) ?? []
  const legendLabel = (key: string) => legend.find((l) => l.key === key)?.label ?? key
  const ready = view === "3d" ? !!built : view === "mindmap" ? mindReady : !!nh

  const exploreControls = (
    <div className="grid gap-4" id="graph-controls">
      <ColourBy mode={colorMode} setMode={setColorMode} />
      <Legend items={legend} dimmed={url.dimmed} onToggle={toggleDim} />
      <ExploreNav trail={trail} label={(id) => fullById.get(id)?.label ?? id} onGo={goTrail} onStartOver={startOver} />
      <DepthPicker depth={url.depth} setDepth={(d) => update({ depth: d })} />
      <RelationChips rels={url.rels} setRels={(r) => update({ rels: r })} />
    </div>
  )
  const controls3d = (
    <div className="grid gap-4" id="graph-controls">
      <ColourBy mode={colorMode} setMode={setColorMode} />
      <Legend items={legend} dimmed={url.dimmed} onToggle={toggleDim} />
      <Controls3D view={layerView} setView={(v) => setParam({ layer: v === "all" ? null : v })}
                  evidence={evidence} setEvidence={(on) => setParam({ evidence: on ? "1" : null })}
                  ground={webgl ? showGround : null} setGround={setShowGround} />
      <LinkKey />
    </div>
  )
  const mindTree = (className?: string) => (
    <MindTree rows={rows} filtered={filtered?.rows ?? null} query={treeQuery} setQuery={setTreeQuery}
              matches={filtered?.matches ?? 0} selectedRef={selectedId} label={mindLabel} color={mindColor}
              onToggle={toggleBranch} onPick={pickTree} onMore={mindMore} className={className} />
  )
  const mindControls = (
    <div className={cn("grid gap-4", !isMobile && "min-h-0 flex-1 grid-rows-[auto_auto_auto_minmax(0,1fr)]")} id="graph-controls">
      <ColourBy mode={colorMode} setMode={setColorMode} />
      <Legend items={legend} dimmed={url.dimmed} onToggle={toggleDim} />
      <MindControls group={url.group} setGroup={setGroup} onExpandAll={expandAll} onCollapseAll={collapseAll} />
      {!isMobile && mindTree("grid-rows-[auto_auto_minmax(0,1fr)]")}
    </div>
  )
  const controls = view === "3d" ? controls3d : view === "mindmap" ? mindControls : exploreControls

  // the mobile sheet brings its own close button
  const detail = selected && (
    <GraphDetail node={selected} neighbours={neighbourGroups} neighboursPending={neighboursPending} onSelect={goTo}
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
      {view === "mindmap" && mindReady && (
        <Badge variant="secondary" className="font-normal tabular-nums" id="graph-stats">
          {t("graph.stats", { nodes: rows.filter((r) => !r.more).length, links: rows.length - 1 })}
        </Badge>
      )}
      {view === "3d" && !webgl && built && (
        <Badge variant="outline" className="border-amber-400 bg-amber-100" id="graph-2d-badge">
          {forced2d ? t("graph.view2d") : t("graph.fallback2d")}
        </Badge>
      )}
      {q.data?.truncated && view === "3d" && (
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

  // Explore and the mind map keep a left column (controls, tree) beside the canvas
  const desktopPanel = !isMobile && view !== "3d"
  // The toolbar and the controls panel are one left column with one geometry in every view (and
  // the detail column on the right is always there), so switching views moves nothing but the
  // panel's own contents. Only the canvas differs: 3D stays full-bleed under the two columns.
  const column = !isMobile
  // the column folded to a rail: the toggle, find, the view switch (as icons) and the catalog stay
  const rail = column && panelCollapsed
  const leftEdge = rail ? "left-[3.75rem]" : "left-[18.5rem]"
  const hintEdge = rail ? "left-[4.5rem]" : "left-[19.25rem]"
  // Explore / mind map reserve both side columns from the first render: the controls column on
  // the left (a skeleton until the data answers) and the detail column on the right (a hint
  // until a node is selected). The canvas box therefore never changes size when data arrives,
  // a node is selected, or the view switches between the two.
  const placeholder = <div className="grid h-full place-items-center"><Skeleton className="size-48 rounded-full" /></div>

  return (
    <div className={cn("relative h-[calc(100svh-3.5rem)] w-full overflow-hidden bg-background",
                       fullscreen && "fixed inset-0 z-40 h-svh")}
         id="graph-page" data-view={view} data-controls={column ? (rail ? "collapsed" : "open") : undefined} data-renderer={view === "3d" ? (webgl ? "3d" : "2d") : "explore"}>
      <h1 className="sr-only">{t("graph.title")}</h1>
      {/* Explore keeps its left column off the canvas so a fit never hides nodes under it */}
      <div ref={canvasRef} id="graph-canvas"
           className={cn("absolute inset-0", desktopPanel && leftEdge, desktopPanel && "right-[calc(min(24rem,calc(100%-17rem))+0.75rem)]")}>
        {isNoSnapshot(q.error) ? (
          <div className="p-6">
            <EmptyState icon={Hammer} title={t("ontology.empty.title")} hint={t("graph.empty.hint")}
                        action={<Button asChild><Link to="/sources"><Hammer aria-hidden /> {t("ontology.goBuild")}</Link></Button>} />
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
            ) : view === "mindmap" ? (
              treeQ.error ? <div className="p-6"><ErrorState error={treeQ.error} onRetry={() => treeQ.refetch()} /></div>
                : !mindReady ? placeholder
                  : !tree?.children?.length ? (
                    <div className="p-6"><EmptyState icon={Network} title={t("graph.mind.empty")} /></div>
                  ) : (
                    <MindmapCanvas elements={mindEls} sceneKey={`${url.group}|${treeQ.data?.revision ?? ""}`}
                                   anchorId={mindAnchor} dark={dark}
                                   label={t("graph.mind.canvas", { label: mindGroupLabel(url.group) })}
                                   onToggle={toggleBranch} onSelect={selectMind} onMore={mindMore} handleRef={mindHandle} />
                  )
            ) : view === "explore" && truncated && nbQ.error && !exploreData ? (
              <div className="p-6"><ErrorState error={nbQ.error} onRetry={() => nbQ.refetch()} /></div>
            ) : view === "explore" && nh && center ? (
              <ExploreCanvas elements={elements} layout={layout} sceneKey={`${center}|${layout}`} centerId={center}
                             dark={dark} selectedId={selectedId} dimmed={exploreDimmed}
                             label={t("graph.explore.canvas", { label: exploreById.get(center)?.label ?? center })}
                             onSelect={setSelectedId} onExplore={recenter}
                             onMore={(of) => setRevealed((r) => new Set([...r, of]))} handleRef={exploreHandle} />
            ) : null}
          </Suspense>
        )}
      </div>

      {/* top bar: search and views (one row); then the status badges */}
      <div className={cn("pointer-events-none absolute inset-x-0 top-0 flex flex-wrap items-start gap-2 p-3",
                         column && "bottom-0 flex-col flex-nowrap", column && (rail ? "w-[3.75rem]" : "w-[18.5rem]"))}
           id="graph-controls-column">
        <div className={cn("pointer-events-auto flex min-w-0 gap-1 rounded-lg border bg-background/90 p-1 shadow-sm backdrop-blur",
                           column ? "w-full shrink-0 flex-col" : "max-w-full items-center",
                           // the rail is 34 px inside its border: 32 px buttons, centred
                           rail && "items-center p-px")}>
          {/* the same button in every view: on desktop a full-width labelled row above the view
              switch, on a phone (and in the folded rail) an icon */}
          {rail ? (
            <>
              <Button variant="ghost" size="icon-sm" onClick={() => setPanelCollapsed(false)} id="graph-controls-toggle"
                      aria-expanded={false} aria-label={t("graph.controls.show")} title={t("graph.controls.show")}>
                <PanelLeftOpen aria-hidden />
              </Button>
              <Button variant="ghost" size="icon-sm" onClick={() => setSearchOpen(true)} id="graph-search-open"
                      title={`${t("graph.find")} (/)`} aria-label={t("graph.find")}>
                <Search aria-hidden />
              </Button>
              <ViewSwitch view={view} setView={setView} compact />
              <Button variant="ghost" size="icon-sm" asChild>
                <Link to="/ontology" id="graph-catalog-link" aria-label={t("graph.catalog")} title={t("graph.catalog")}>
                  <BookOpen aria-hidden />
                </Link>
              </Button>
            </>
          ) : (
            <>
              <div className={cn(column ? "flex w-full items-center gap-1" : "contents")}>
                <Button variant="ghost" size={column ? "sm" : "icon"} onClick={() => setSearchOpen(true)}
                        id="graph-search-open" title={`${t("graph.find")} (/)`}
                        aria-label={column ? undefined : t("graph.find")} className={cn(column && "min-w-0 flex-1 justify-start")}>
                  <Search aria-hidden />
                  {column && <>{t("graph.find")}<kbd className="ml-auto rounded border px-1 text-[10px] text-muted-foreground">/</kbd></>}
                </Button>
                {column && (
                  <Button variant="ghost" size="icon-sm" onClick={() => setPanelCollapsed(true)} id="graph-controls-toggle"
                          aria-expanded aria-controls="graph-panel" aria-label={t("graph.controls.hide")}
                          title={t("graph.controls.hide")} className="shrink-0">
                    <PanelLeftClose aria-hidden />
                  </Button>
                )}
              </div>
              <ViewSwitch view={view} setView={setView} fill={column} />
              {column && (
                <Button variant="ghost" size="sm" asChild className="w-full justify-start text-gray-900">
                  <Link to="/ontology" id="graph-catalog-link"><BookOpen aria-hidden /> {t("graph.catalog")}</Link>
                </Button>
              )}
            </>
          )}
          {isMobile && <span className="flex-1" />}
          {/* the tree button's slot is kept in the other views (invisible), so the controls button
              beside it stays where it is when the view changes */}
          {isMobile && (
            <Button variant="ghost" size="icon" onClick={() => setTreeOpen(true)} id="graph-tree-open"
                    aria-label={t("graph.mind.treeOpen")} title={t("graph.mind.treeOpen")}
                    className={cn(view !== "mindmap" && "invisible")} aria-hidden={view !== "mindmap" || undefined}
                    disabled={view !== "mindmap"} tabIndex={view !== "mindmap" ? -1 : undefined}>
              <ListTree aria-hidden />
            </Button>
          )}
          {isMobile && (
            <Button variant="ghost" size="icon" onClick={() => setControlsOpen(true)} id="graph-controls-open"
                    aria-label={t("graph.viewButton")} title={t("graph.viewButton")}>
              <SlidersHorizontal aria-hidden />
            </Button>
          )}
        </div>
        {!column && <div className={cn("contents", "[&>#graph-badges]:pr-12")}>{badges}</div>}
        {column && !rail && (ready ? (
          <div className={cn("pointer-events-auto w-full rounded-lg border bg-background/95 p-3 shadow-sm backdrop-blur",
                             view === "mindmap" ? "flex min-h-0 flex-1 flex-col" : "max-h-full min-h-0 overflow-y-auto")}
               id="graph-panel">
            {controls}
          </div>
        ) : (
          <Skeleton className="pointer-events-auto h-64 w-full shrink-0" id="graph-panel-loading" aria-hidden />
        ))}
      </div>
      {column && (
        <div className={cn("pointer-events-none absolute top-0 right-[calc(min(24rem,calc(100%-17rem))+0.75rem)] flex flex-wrap items-start gap-2 p-3", leftEdge)}>
          {badges}
        </div>
      )}
      {/* canvas buttons: a stack at the canvas's corner (beside the card when one is open) */}
      {ready && (
        <div id="graph-canvas-tools"
             className={cn("pointer-events-auto absolute flex flex-col gap-0.5 rounded-lg border bg-background/90 p-0.5 shadow-sm backdrop-blur",
                           isMobile ? "top-[3.75rem] right-3" : "bottom-3",
                           !isMobile && "right-[calc(min(24rem,calc(100%-17rem))+1.5rem)]")}>
          {/* on a phone the stack hangs from the top: keep the rotate slot in the other views
              so the buttons under it do not move when the view changes */}
          {isMobile && !(webgl && view === "3d") && <span className="size-8 shrink-0" aria-hidden />}
          {webgl && view === "3d" && (
            <Button variant={autoRotate ? "secondary" : "ghost"} size="icon-sm" aria-pressed={autoRotate}
                    onClick={() => setAutoRotate((v) => !v)} aria-label={t("graph.autoRotate")} title={t("graph.autoRotate")} id="graph-rotate">
              <RotateCw aria-hidden />
            </Button>
          )}
          <Button variant="ghost" size="icon-sm"
                  onClick={() => (view === "3d" ? handle.current?.reset() : view === "mindmap" ? mindHandle.current?.fit() : exploreHandle.current?.fit())}
                  aria-label={view === "3d" ? t("graph.reset") : t("graph.fit")}
                  title={view === "3d" ? t("graph.reset") : t("graph.fit")} id="graph-reset">
            <LocateFixed aria-hidden />
          </Button>
          <Button variant="ghost" size="icon-sm" onClick={toggleFullscreen} aria-pressed={fullscreen}
                  aria-label={fullscreen ? t("graph.exitFullscreen") : t("graph.fullscreen")} title={t("graph.fullscreen")} id="graph-fullscreen">
            {fullscreen ? <Shrink aria-hidden /> : <Expand aria-hidden />}
          </Button>
        </div>
      )}
      {view === "explore" && nh && !isMobile && (
        <p className={cn("pointer-events-none absolute bottom-3 rounded-md bg-background/85 px-2 py-1 text-xs text-muted-foreground backdrop-blur", hintEdge)}
           id="graph-hint">
          {nh.depth.size === 1 ? t("graph.explore.alone") : t("graph.explore.hint", { n: nh.depth.size, depth: url.depth })}
        </p>
      )}
      {view === "mindmap" && mindReady && !isMobile && (
        <p className={cn("pointer-events-none absolute bottom-3 rounded-md bg-background/85 px-2 py-1 text-xs text-muted-foreground backdrop-blur", hintEdge)}
           id="graph-hint">
          {t("graph.mind.hint", { n: rows.filter((r) => !r.more).length })}
        </p>
      )}

      {/* desktop: detail panel at the right */}
      {!isMobile && (
        <aside aria-label={t("graph.nodeDetail")} id="graph-detail-column"
               className="absolute top-3 right-3 bottom-3 flex w-[min(24rem,calc(100%-17rem))] flex-col rounded-lg border bg-background/95 shadow-sm backdrop-blur">
          {detail
            ? <ScrollArea className="min-h-0 flex-1"><div className="p-4">{detail}</div></ScrollArea>
            : <p className="p-4 text-sm text-muted-foreground text-pretty" id="graph-detail-empty">{t("graph.detail.empty")}</p>}
        </aside>
      )}

      {/* mobile: both are bottom sheets */}
      {isMobile && (
        <>
          <Sheet open={controlsOpen} onOpenChange={setControlsOpen}>
            <SheetContent side="bottom" className="max-h-[75svh]">
              <SheetHeader>
                <SheetTitle>{t("graph.sheet.title")}</SheetTitle>
                <SheetDescription>{view === "3d" ? t("graph.sheet.description") : view === "mindmap" ? t("graph.mind.sheetDescription") : t("graph.explore.sheetDescription")}</SheetDescription>
              </SheetHeader>
              <ScrollArea className="min-h-0 flex-1">
                <div className="grid gap-3 px-4 pb-4">
                  <Button variant="outline" size="sm" asChild className="justify-self-start">
                    <Link to="/ontology" id="graph-catalog-link"><BookOpen aria-hidden /> {t("graph.catalog")}</Link>
                  </Button>
                  {controls}
                </div>
              </ScrollArea>
            </SheetContent>
          </Sheet>
          {view === "mindmap" && (
            <Sheet open={treeOpen} onOpenChange={setTreeOpen}>
              <SheetContent side="left" className="w-[85vw] max-w-sm gap-0">
                <SheetHeader>
                  <SheetTitle>{t("graph.mind.tree")}</SheetTitle>
                  <SheetDescription>{t("graph.mind.treeDescription")}</SheetDescription>
                </SheetHeader>
                {mindReady && mindTree("min-h-0 flex-1 grid-rows-[auto_auto_minmax(0,1fr)] px-4 pb-4")}
              </SheetContent>
            </Sheet>
          )}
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
