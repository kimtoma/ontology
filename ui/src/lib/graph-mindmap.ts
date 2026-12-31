/* Mind map view of the graph page: the hierarchy the server builds (`/ontology/graph/tree`),
   which branches are open, the rows both the canvas and the indented tree draw, and the search
   that reveals a concept. Pure (no Cytoscape import): the tests and the page share it. */

import { sealState, type SealState } from "@/lib/verified-seal"
import type { MindGroup, MindTreeNode } from "@/lib/api"
import { t } from "@/i18n"

/** Children shown per branch before a "+N more" row. */
export const MIND_CAP = 25
/** Branches open on arrival: the root and its children (two levels shown below the root). */
export const MIND_OPEN_DEPTH = 2

export const mindGroupLabel = (g: MindGroup) => t(`graph.mind.group.${g}`)

const kids = (n: MindTreeNode) => n.children ?? []
export const hasKids = (n: MindTreeNode) => kids(n).length > 0

/** The branches open on arrival: every branch above *depth*. */
export function defaultOpen(tree: MindTreeNode, depth = MIND_OPEN_DEPTH): Set<string> {
  const out = new Set<string>()
  const walk = (n: MindTreeNode, d: number) => {
    if (d >= depth || !hasKids(n)) return
    out.add(n.id)
    kids(n).forEach((c) => walk(c, d + 1))
  }
  walk(tree, 0)
  return out
}

/** Every branch (Expand all). */
export function branchIds(tree: MindTreeNode): Set<string> {
  const out = new Set<string>()
  const walk = (n: MindTreeNode) => {
    if (!hasKids(n)) return
    out.add(n.id)
    kids(n).forEach(walk)
  }
  walk(tree)
  return out
}

export interface MindRow {
  node: MindTreeNode
  /** 0 = the root */
  depth: number
  parent: string | null
  open: boolean
  /** a "+N more" row of *parent*: its hidden children */
  more?: { of: string; hidden: number; final?: boolean }
}

/** Rows of the open part of the tree, in reading order. Each open branch shows its first
    *cap* children and a "+N more" row (all of them once revealed). */
export function visibleRows(tree: MindTreeNode, open: ReadonlySet<string>, revealed: ReadonlySet<string>,
                            cap = MIND_CAP): MindRow[] {
  const rows: MindRow[] = []
  const walk = (n: MindTreeNode, depth: number, parent: string | null) => {
    const isOpen = hasKids(n) && open.has(n.id)
    rows.push({ node: n, depth, parent, open: isOpen })
    if (!isOpen) return
    const all = kids(n)
    const shown = revealed.has(n.id) ? all : all.slice(0, cap)
    shown.forEach((c) => walk(c, depth + 1, n.id))
    const hidden = all.length - shown.length + (n.hidden ?? 0)
    if (hidden > 0) {
      rows.push({
        node: { id: `more:${n.id}`, label: t("graph.explore.more", { n: hidden }), count: 0 },
        depth: depth + 1, parent: n.id, open: false,
        // the server's own cap cannot be revealed
        more: { of: n.id, hidden, ...(all.length === shown.length ? { final: true } : {}) },
      })
    }
  }
  walk(tree, 0, null)
  return rows
}

/** The nodes from the root to the first node *match* accepts (null if none). */
export function pathTo(tree: MindTreeNode, match: (n: MindTreeNode) => boolean): MindTreeNode[] | null {
  const walk = (n: MindTreeNode, trail: MindTreeNode[]): MindTreeNode[] | null => {
    const here = [...trail, n]
    if (match(n)) return here
    for (const c of kids(n)) {
      const found = walk(c, here)
      if (found) return found
    }
    return null
  }
  return walk(tree, [])
}

export interface Reveal { open: Set<string>; revealed: Set<string>; id: string }

/** Open the branches down to a concept (its first place in the tree; *treeId* picks one) and
    reveal every branch where it sits past the cap. Null if the tree does not hold it. */
export function reveal(tree: MindTreeNode, target: { ref?: string; treeId?: string },
                       open: ReadonlySet<string>, revealed: ReadonlySet<string>, cap = MIND_CAP): Reveal | null {
  const path = pathTo(tree, (n) => (target.treeId ? n.id === target.treeId : !!target.ref && n.ref === target.ref))
  if (!path) return null
  const nextOpen = new Set(open)
  const nextRevealed = new Set(revealed)
  path.slice(0, -1).forEach((n, i) => {
    nextOpen.add(n.id)
    if (kids(n).indexOf(path[i + 1]) >= cap) nextRevealed.add(n.id)
  })
  return { open: nextOpen, revealed: nextRevealed, id: path[path.length - 1].id }
}

/** The tree panel's search: every node whose label matches, under its ancestors (all shown
    open). At most *limit* matches. */
export function filterRows(tree: MindTreeNode, query: string, limit = 200): { rows: MindRow[]; matches: number } {
  const q = query.trim().toLowerCase()
  if (!q) return { rows: [], matches: 0 }
  let matches = 0
  const keep = new Set<string>()
  const hit = new Set<string>()
  const walk = (n: MindTreeNode, trail: MindTreeNode[]) => {
    if (matches >= limit) return
    if (n.ref && n.label.toLowerCase().includes(q)) {
      matches++
      hit.add(n.id)
      for (const a of trail) keep.add(a.id)
      keep.add(n.id)
    }
    kids(n).forEach((c) => walk(c, [...trail, n]))
  }
  walk(tree, [])
  const rows: MindRow[] = []
  const emit = (n: MindTreeNode, depth: number, parent: string | null) => {
    if (!keep.has(n.id)) return
    const open = kids(n).some((c) => keep.has(c.id))
    rows.push({ node: n, depth, parent, open })
    if (open) kids(n).forEach((c) => emit(c, depth + 1, n.id))
  }
  emit(tree, 0, null)
  return { rows, matches }
}

/* --- canvas elements --------------------------------------------------------------------- */

export interface MindNodeData {
  id: string
  /** drawn label: the name (shortened) and, on a branch, its count */
  label: string
  /** full name (hover, aria) */
  name: string
  /** concept colour ("" for grouping branches) */
  color: string
  ref?: string
  /** the graph node is open in the detail card */
  selected?: boolean
  more?: boolean
  final?: boolean
  of?: string
  /** reading order: the layout keeps siblings in it */
  idx: number
  /** a person confirmed the concept (yes) or the confirmation needs another look (stale) */
  verified?: SealState
}
export interface MindElement {
  group: "nodes" | "edges"
  data: MindNodeData | { id: string; source: string; target: string; idx: number }
  classes?: string
}

/** Longest drawn name; the full one shows on hover and in the card. */
export const MIND_LABEL_MAX = 32
export const shorten = (s: string, max = MIND_LABEL_MAX) => (s.length > max ? `${s.slice(0, max - 1)}…` : s)

export interface MindElementOptions {
  label: (n: MindTreeNode) => string
  color: (n: MindTreeNode) => string
  /** tree ids drawn faint (legend filter) */
  dimmed: ReadonlySet<string>
  selectedRef: string | null
}

/** Cytoscape element definitions of the visible rows. */
export function mindElements(rows: MindRow[], opts: MindElementOptions): MindElement[] {
  const out: MindElement[] = []
  for (const [idx, r] of rows.entries()) {
    const n = r.node
    if (r.more) {
      out.push({ group: "nodes", classes: "mm more", data: {
        id: n.id, label: n.label, name: n.label, color: "", more: true, of: r.more.of, idx,
        ...(r.more.final ? { final: true } : {}),
      } })
    } else {
      const name = opts.label(n)
      const branch = hasKids(n)
      const cls = ["mm", r.depth === 0 ? "root" : "", n.ref ? "concept" : "grp", branch ? "branch" : "leaf",
        branch && !r.open ? "closed" : "", opts.dimmed.has(n.id) ? "dim" : ""].filter(Boolean).join(" ")
      out.push({ group: "nodes", classes: cls, data: {
        id: n.id, name, color: n.ref ? opts.color(n) : "", idx,
        // a branch says how many concepts it holds; a closed one points where it opens
        label: branch ? `${shorten(name)} · ${n.count}${r.open ? "" : " ▸"}` : shorten(name),
        ...(n.ref ? { ref: n.ref } : {}),
        ...(n.ref && sealState(n.human_verified) ? { verified: sealState(n.human_verified) } : {}),
        ...(n.ref && n.ref === opts.selectedRef ? { selected: true } : {}),
      } })
    }
    if (r.parent) out.push({ group: "edges", classes: "mm", data: { id: `e:${n.id}`, source: r.parent, target: n.id, idx } })
  }
  return out
}
