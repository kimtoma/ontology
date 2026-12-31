/* The Mind map canvas: Cytoscape.js with the dagre layout, left to right. Lazy-loaded from the
   graph page like the Explore canvas (they share the Cytoscape chunk). It draws the rows
   lib/graph-mindmap.ts computes; opening, closing and selecting are decided by the page. */

import { sealUri } from "@/lib/verified-seal"
import cytoscape, { type Core, type ElementDefinition, type NodeSingular, type StylesheetJson } from "cytoscape"
import dagre from "cytoscape-dagre"
import { useEffect, useImperativeHandle, useLayoutEffect, useRef, type Ref } from "react"

import { geist, type GeistTheme, SANS_STACK } from "@/lib/geist-colors"
import { graphColors } from "@/lib/graph-data"
import type { MindElement } from "@/lib/graph-mindmap"

cytoscape.use(dagre)

const FONT_SIZE = 12
const MAX_FIT_ZOOM = 1.1
const MIN_START_ZOOM = 0.9

export interface MindmapHandle {
  fit(): void
  /** Center a tree node (after a search pick); *soft*: only when it is out of view. */
  focus(id: string, soft?: boolean): void
}

export interface MindmapCanvasProps {
  elements: MindElement[]
  /** changes on another grouping: laid out and fitted from scratch */
  sceneKey: string
  /** the branch just opened or closed: it stays where it was on the screen */
  anchorId: string | null
  dark: boolean
  label: string
  onToggle: (id: string) => void
  onSelect: (ref: string | null, treeId: string | null) => void
  onMore: (of: string) => void
  handleRef: Ref<MindmapHandle>
}

/** Width of a label in the canvas font (Korean glyphs are about twice as wide as Latin ones). */
let measureCtx: CanvasRenderingContext2D | null | undefined
function textWidth(text: string, weight: number): number {
  if (measureCtx === undefined) measureCtx = document.createElement("canvas").getContext("2d")
  if (!measureCtx) return text.length * FONT_SIZE * 0.75
  measureCtx.font = `${weight} ${FONT_SIZE}px ${SANS_STACK}`
  return measureCtx.measureText(text).width
}
const nodeWidth = (ele: NodeSingular) => {
  const bold = ele.hasClass("grp") || ele.hasClass("root")
  // a confirmed concept keeps room for its seal after the name
  return Math.ceil(textWidth(String(ele.data("label")), bold ? 600 : 400)) + 20 + (ele.data("verified") ? SEAL_ROOM : 0)
}
/** width a node gains for the seal, and the seal's size */
const SEAL_ROOM = 16
const SEAL_SIZE = 14

function stylesheet(theme: GeistTheme): StylesheetJson {
  const c = (n: Parameters<typeof geist>[1]) => geist(theme, n)
  const pal = graphColors(theme)
  return [
    { selector: "node", style: {
      shape: "round-rectangle", label: "data(label)", "font-family": SANS_STACK, "font-size": FONT_SIZE,
      color: pal.text, "text-valign": "center", "text-halign": "center", "text-wrap": "none",
      width: nodeWidth, height: 26, "background-color": pal.background, "border-width": 1,
      "border-color": c("gray-500"), "min-zoomed-font-size": 7,
      "transition-property": "opacity", "transition-duration": 150,
    } },
    { selector: "node.grp", style: { "background-color": c("gray-100"), "font-weight": 600, "border-color": c("gray-500") } },
    { selector: "node.root", style: {
      "background-color": pal.text, color: pal.background, "border-width": 0, "font-weight": 600, height: 30,
    } },
    // a concept: its colour as a thick left-to-right outline
    { selector: "node.concept", style: { "border-color": "data(color)", "border-width": 2 } },
    { selector: "node.closed", style: { "border-style": "double", "border-width": 4 } },
    { selector: "node.more", style: {
      "background-color": c("gray-100"), "border-style": "dashed", "border-color": c("gray-500"),
      color: c("gray-900"), "font-size": 11, height: 22,
    } },
    { selector: "node.more[?final]", style: { "border-style": "dotted" } },
    // the seal at the right end of a confirmed concept's box (the name moves left to make room)
    ...(["yes", "stale"] as const).map((state) => ({
      selector: `node[verified = "${state}"]`, style: {
        "background-image": sealUri(state, { blue: c("blue-700"), background: pal.background, gray: c("gray-700") }),
        "background-width": SEAL_SIZE, "background-height": SEAL_SIZE, "background-position-x": "100%",
        "background-position-y": "50%", "background-offset-x": -6, "background-image-opacity": 1,
        "text-margin-x": -SEAL_ROOM / 2,
      },
    })),
    // the open node: a heavy outline in the text colour (blue is kept for the confirmed seal)
    { selector: "node[?selected]", style: {
      "background-color": c("gray-200"), "border-color": pal.text, "border-width": 2.5, "font-weight": 600,
    } },
    { selector: "node.hover", style: { "underlay-color": pal.text, "underlay-opacity": 0.08, "underlay-padding": 4 } },
    { selector: "edge", style: {
      "curve-style": "taxi", "taxi-direction": "rightward", "taxi-turn": 18, width: 1.2,
      "line-color": c("gray-500"), "target-arrow-shape": "none",
      "transition-property": "opacity", "transition-duration": 150,
    } },
    { selector: ".dim", style: { opacity: 0.2 } },
  ]
}

export default function MindmapCanvas(props: MindmapCanvasProps) {
  const box = useRef<HTMLDivElement>(null)
  const cy = useRef<Core | null>(null)
  const scene = useRef<string | null>(null)
  const latest = useRef(props)
  useLayoutEffect(() => { latest.current = props })

  useImperativeHandle(props.handleRef, () => ({
    fit() {
      const core = cy.current
      if (!core) return
      core.fit(core.elements(), 30)
      if (core.zoom() > MAX_FIT_ZOOM) { core.zoom(MAX_FIT_ZOOM); core.center() }
    },
    focus(id: string, soft?: boolean) {
      // after the card opens the canvas is narrower: wait for that resize before measuring
      requestAnimationFrame(() => requestAnimationFrame(() => {
        const core = cy.current
        const n = core?.getElementById(id)
        if (!core || !n || n.empty()) return
        core.resize()
        if (soft) {
          const bb = n.renderedBoundingBox()
          const margin = 24
          if (bb.x1 >= margin && bb.y1 >= margin && bb.x2 <= core.width() - margin && bb.y2 <= core.height() - margin) return
        }
        const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
        const zoom = soft ? core.zoom() : Math.max(core.zoom(), 1)
        if (reduce) { core.zoom(zoom); core.center(n) } else core.animate({ center: { eles: n }, zoom }, { duration: 250 })
      }))
    },
  }), [])

  useEffect(() => {
    const core = cytoscape({
      container: box.current, style: stylesheet(latest.current.dark ? "dark" : "light"),
      minZoom: 0.1, maxZoom: 3, boxSelectionEnabled: false, autoungrabify: true, autounselectify: true,
    })
    cy.current = core
    if (box.current) (box.current as HTMLDivElement & { __cy?: Core }).__cy = core
    core.on("tap", "node", (e) => {
      const d = e.target.data()
      const p = latest.current
      if (d.more) { if (!d.final) p.onMore(d.of) }
      else if (d.ref) p.onSelect(d.ref, d.id)
      else p.onToggle(d.id)
    })
    // a concept with concepts below it (a Term, a broader concept): double-click opens / closes
    core.on("dbltap", "node.concept.branch", (e) => latest.current.onToggle(e.target.id()))
    core.on("tap", (e) => { if (e.target === core) latest.current.onSelect(null, null) })
    core.on("mouseover", "node", (e) => { e.target.addClass("hover"); box.current?.style.setProperty("cursor", "pointer") })
    core.on("mouseout", "node", (e) => { e.target.removeClass("hover"); box.current?.style.removeProperty("cursor") })
    const ro = new ResizeObserver(() => core.resize())
    if (box.current) ro.observe(box.current)
    return () => { ro.disconnect(); core.destroy(); cy.current = null }
  }, [])

  useEffect(() => { cy.current?.style(stylesheet(props.dark ? "dark" : "light")) }, [props.dark])

  useEffect(() => {
    const core = cy.current
    if (!core) return
    const fresh = scene.current !== props.sceneKey
    scene.current = props.sceneKey
    // the anchor's place on the screen before the change
    const anchor = !fresh && props.anchorId ? core.getElementById(props.anchorId) : null
    const before = anchor && anchor.nonempty() ? { ...anchor.renderedPosition() } : null
    core.batch(() => {
      core.elements().remove()
      core.add(props.elements as ElementDefinition[])
    })
    // siblings stay in reading order (the tree's order: best connected first), top to bottom;
    // dagre lays LR out as a transposed TB, which flips the order it is given
    core.layout({
      name: "dagre", rankDir: "LR", nodeSep: 6, rankSep: 56, edgeSep: 4, fit: false, animate: false,
      sort: (a: cytoscape.SingularElementArgument, b: cytoscape.SingularElementArgument) => b.data("idx") - a.data("idx"),
    } as never).run()
    if (fresh) {
      core.fit(core.elements(), 30)
      if (core.zoom() > MAX_FIT_ZOOM) { core.zoom(MAX_FIT_ZOOM); core.center() }
      else if (core.zoom() < MIN_START_ZOOM && core.nodes().length > 20) {
        // a big tree starts at reading size, its root at the left (a small one stays fitted)
        core.zoom(MIN_START_ZOOM)
        const root = core.nodes(".root").first()
        const bb = core.elements().boundingBox()
        if (root.nonempty()) core.pan({ x: 40 - bb.x1 * MIN_START_ZOOM, y: core.height() / 2 - root.position().y * MIN_START_ZOOM })
      }
    } else if (before && props.anchorId) {
      const after = core.getElementById(props.anchorId)
      if (after.nonempty()) {
        const now = after.renderedPosition()
        core.panBy({ x: before.x - now.x, y: before.y - now.y })
      }
    }
  }, [props.elements, props.sceneKey, props.anchorId])

  return (
    <div className="absolute inset-0">
      <div ref={box} className="size-full" role="img" aria-label={props.label} data-testid="mindmap-cy" />
    </div>
  )
}
