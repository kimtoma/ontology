/* The Explore canvas: Cytoscape.js with the fcose (force-directed) and dagre (top-down)
   layouts. Lazy-loaded from the graph page, so the three libraries live in its chunk only.
   It draws the elements lib/graph-explore.ts computes; every decision is made there. */

import cytoscape, { type Core, type ElementDefinition, type StylesheetJson } from "cytoscape"
import dagre from "cytoscape-dagre"
import fcose from "cytoscape-fcose"
import { useEffect, useImperativeHandle, useLayoutEffect, useRef, type Ref } from "react"

import { geist, type GeistTheme, SANS_STACK } from "@/lib/geist-colors"
import { graphColors } from "@/lib/graph-data"
import type { ExploreElement } from "@/lib/graph-explore"

cytoscape.use(fcose)
cytoscape.use(dagre)

/** a fit never zooms in further than this */
const MAX_FIT_ZOOM = 1.15
/** a new scene never starts smaller than this (labels would be unreadable) */
const MIN_START_ZOOM = 0.8

export interface ExploreHandle {
  /** Fit every node in view. */
  fit(): void
}

export interface ExploreCanvasProps {
  elements: ExploreElement[]
  layout: "fcose" | "dagre"
  /** changes when the scene is a new one (another center or layout): laid out from scratch,
      with the center pinned in the middle; otherwise new nodes join the current positions */
  sceneKey: string
  centerId: string
  dark: boolean
  selectedId: string | null
  /** legend filter: drawn faint */
  dimmed: ReadonlySet<string>
  label: string
  onSelect: (id: string | null) => void
  onExplore: (id: string) => void
  onMore: (of: string) => void
  handleRef: Ref<ExploreHandle>
}

function stylesheet(theme: GeistTheme): StylesheetJson {
  const c = (n: Parameters<typeof geist>[1]) => geist(theme, n)
  const pal = graphColors(theme)
  const text = {
    color: pal.text, "font-family": SANS_STACK, "text-outline-color": pal.background, "text-outline-width": 2,
  }
  return [
    { selector: "node", style: {
      ...text, "background-color": "data(color)", label: "data(label)", "font-size": 12,
      "text-valign": "bottom", "text-margin-y": 4, "text-wrap": "ellipsis", "text-max-width": "140px",
      width: "data(size)", height: "data(size)", "min-zoomed-font-size": 6, "border-width": 0,
      "transition-property": "opacity", "transition-duration": 150,
    } },
    { selector: "node[?ring]", style: { "border-width": 2.5, "border-color": pal.ring } },
    { selector: "node[?center]", style: {
      "border-width": 3, "border-color": pal.text, "font-size": 13, "font-weight": 600, "z-index": 10,
    } },
    { selector: "node[?more]", style: {
      shape: "round-rectangle", "background-color": c("gray-100"), "border-width": 1, "border-color": c("gray-500"),
      color: c("gray-900"), "text-valign": "center", "text-margin-y": 0, height: 22,
      width: (ele: cytoscape.NodeSingular) => String(ele.data("label")).length * 6.5 + 16, "font-size": 11, "text-outline-width": 0,
    } },
    { selector: "node.hover, node:selected", style: { label: "data(name)", "z-index": 20 } },
    { selector: "node:selected", style: {
      "overlay-color": pal.text, "overlay-opacity": 0.12, "overlay-padding": 6,
    } },
    { selector: "edge", style: {
      width: 1.2, "line-color": c("gray-500"), "curve-style": "bezier", "target-arrow-shape": "none",
      "arrow-scale": 0.8, "transition-property": "opacity", "transition-duration": 150,
    } },
    { selector: "edge[?arrow], edge[rel = \"fk\"]", style: { "target-arrow-shape": "triangle" } },
    { selector: "edge[rel = \"fk\"]", style: { "line-color": c("gray-700"), "target-arrow-color": c("gray-700") } },
    { selector: "edge[rel = \"isa\"]", style: {
      "line-color": pal.relation.broader, "target-arrow-color": pal.relation.broader, width: 1.6,
    } },
    { selector: "edge[rel = \"related\"]", style: { "line-color": pal.relation.related, "line-style": "dashed" } },
    { selector: "edge[rel = \"same\"]", style: { "line-color": pal.relation.same, "line-style": "dashed", width: 2 } },
    { selector: "edge[rel = \"evidence\"]", style: { "line-color": pal.evidence, "line-style": "dotted", opacity: 0.7 } },
    { selector: "edge[rel = \"more\"]", style: { "line-style": "dashed", "line-color": c("gray-500") } },
    { selector: "edge[label != \"\"], edge.hover", style: {
      ...text, color: c("gray-900"), "font-size": 9, "text-rotation": "autorotate", "min-zoomed-font-size": 8,
      "text-outline-width": 0, "text-background-color": pal.background, "text-background-opacity": 0.85,
      "text-background-padding": "1px",
    } },
    { selector: "edge[label != \"\"]", style: { label: "data(label)" } },
    // a hovered link names itself (the API label, e.g. a document relation's verb)
    // in the top-down hierarchy every link is broader/narrower: no need to say so on each
    { selector: "edge.tree", style: { label: "" } },
    { selector: "edge.hover", style: { label: "data(title)", "z-index": 30 } },
    { selector: ".faded", style: { opacity: 0.18 } },
    { selector: ".dim", style: { opacity: 0.14 } },
  ]
}

function layoutOptions(name: "fcose" | "dagre", fresh: boolean, centerId: string, animate: boolean, count: number) {
  if (name === "dagre") {
    // subClassOf runs narrower -> broader: bottom-to-top puts the broader concept on top
    return { name, rankDir: "BT", nodeSep: 24, rankSep: 80, fit: false, animate, animationDuration: 300 }
  }
  return {
    name, quality: "default", randomize: fresh, animate, animationDuration: 350, fit: false,
    // a big scene packs tighter, so a fit keeps its labels readable; a small one spreads out
    nodeRepulsion: count > 40 ? 5000 : 12000, idealEdgeLength: count > 40 ? 55 : count > 15 ? 100 : 130,
    nodeSeparation: count > 40 ? 50 : 90, numIter: 2500,
    fixedNodeConstraint: fresh ? [{ nodeId: centerId, position: { x: 0, y: 0 } }] : undefined,
  }
}

export default function ExploreCanvas(props: ExploreCanvasProps) {
  const box = useRef<HTMLDivElement>(null)
  const cy = useRef<Core | null>(null)
  const scene = useRef<string | null>(null)
  const latest = useRef(props)
  useLayoutEffect(() => { latest.current = props })

  useImperativeHandle(props.handleRef, () => ({
    fit() {
      const core = cy.current
      if (!core) return
      core.fit(core.elements(), 40)
      if (core.zoom() > MAX_FIT_ZOOM) { core.zoom(MAX_FIT_ZOOM); core.center() }
    },
  }), [])

  // one Cytoscape instance per mount
  useEffect(() => {
    const core = cytoscape({
      container: box.current, style: stylesheet(latest.current.dark ? "dark" : "light"),
      minZoom: 0.15, maxZoom: 3, boxSelectionEnabled: false,
      selectionType: "single", autoungrabify: false,
    })
    cy.current = core
    // the Playwright smoke test reads the scene from here
    if (box.current) (box.current as HTMLDivElement & { __cy?: Core }).__cy = core
    core.on("tap", "node", (e) => {
      const d = e.target.data()
      if (d.more) latest.current.onMore(d.of)
      else latest.current.onSelect(d.id)
    })
    core.on("dbltap", "node", (e) => { if (!e.target.data("more")) latest.current.onExplore(e.target.id()) })
    core.on("tap", (e) => { if (e.target === core) latest.current.onSelect(null) })
    core.on("mouseover", "node", (e) => { e.target.addClass("hover"); box.current?.style.setProperty("cursor", "pointer") })
    core.on("mouseout", "node", (e) => { e.target.removeClass("hover"); box.current?.style.removeProperty("cursor") })
    core.on("mouseover", "edge", (e) => { e.target.addClass("hover") })
    core.on("mouseout", "edge", (e) => { e.target.removeClass("hover") })
    // a small scene is not blown up to fill the screen: labels stay at reading size
    // and a big one starts at reading size around its center (Fit shows all of it)
    core.on("layoutstop", () => {
      core.fit(core.elements(), 40)
      if (core.zoom() > MAX_FIT_ZOOM) {
        core.zoom(MAX_FIT_ZOOM)
        core.center()
      } else if (core.zoom() < MIN_START_ZOOM) {
        core.zoom(MIN_START_ZOOM)
        core.center(core.getElementById(latest.current.centerId))
      }
    })
    const ro = new ResizeObserver(() => core.resize())
    if (box.current) ro.observe(box.current)
    return () => { ro.disconnect(); core.destroy(); cy.current = null }
  }, [])

  useEffect(() => { cy.current?.style(stylesheet(props.dark ? "dark" : "light")) }, [props.dark])

  // elements: replace, keeping the positions of the nodes that stay (new ones start next to
  // the node they hang off), then lay out
  useEffect(() => {
    const core = cy.current
    if (!core) return
    const fresh = scene.current !== props.sceneKey
    const first = scene.current === null
    scene.current = props.sceneKey
    const old = new Map(core.nodes().map((n) => [n.id(), { ...n.position() }]))
    core.batch(() => {
      core.elements().remove()
      core.add(props.elements as ElementDefinition[])
      if (props.layout === "dagre") core.edges().addClass("tree")
      if (!fresh) {
        for (const n of core.nodes()) {
          const p = old.get(n.id()) ?? n.neighborhood("node").map((m) => old.get(m.id())).find(Boolean)
          if (p) n.position({ x: p.x + (old.has(n.id()) ? 0 : Math.random() * 30 - 15), y: p.y + (old.has(n.id()) ? 0 : Math.random() * 30 - 15) })
        }
      }
    })
    const animate = !first && !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
    core.layout(layoutOptions(props.layout, fresh, props.centerId, animate, core.nodes().length) as never).run()
  }, [props.elements, props.layout, props.sceneKey, props.centerId])

  // selection, its neighbourhood and the legend filter
  useEffect(() => {
    const core = cy.current
    if (!core) return
    core.batch(() => {
      core.elements().removeClass("faded dim")
      core.nodes().unselect()
      const sel = props.selectedId ? core.getElementById(props.selectedId) : null
      if (sel && sel.nonempty()) {
        sel.select()
        const hood = sel.closedNeighborhood()
        core.elements().not(hood).addClass("faded")
      }
      for (const id of props.dimmed) {
        const n = core.getElementById(id)
        n.addClass("dim")
        n.connectedEdges().addClass("dim")
      }
    })
  }, [props.selectedId, props.dimmed, props.elements])

  // Cytoscape sets position: relative on its container, so the box fills a positioned parent
  return (
    <div className="absolute inset-0">
      <div ref={box} className="size-full" role="img" aria-label={props.label} data-testid="explore-cy" />
    </div>
  )
}
