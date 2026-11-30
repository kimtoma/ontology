import type { MindTreeNode } from "@/lib/api"
import {
  branchIds, defaultOpen, filterRows, MIND_CAP, mindElements, pathTo, reveal, shorten, visibleRows,
} from "@/lib/graph-mindmap"

const leaf = (id: string, extra: Partial<MindTreeNode> = {}): MindTreeNode => ({
  id: `L:${id}`, ref: id, label: id.toUpperCase(), count: 0, type: "class", kind: "entity", origin: "document",
  source: "docs", ...extra,
})
const branch = (id: string, children: MindTreeNode[], extra: Partial<MindTreeNode> = {}): MindTreeNode => ({
  id, label: id, count: children.length, children, group: "kind", key: id, ...extra,
})

// root > docs > (entity: a, b, big(term with 30 children)), (rule: r); db > (term: t)
const many = Array.from({ length: 30 }, (_, i) => leaf(`m${String(i).padStart(2, "0")}`))
const TREE: MindTreeNode = branch("root", [
  branch("s:docs", [
    branch("k:entity", [leaf("a"), leaf("b"), { ...leaf("big"), id: "L:big", children: many, count: 30 }]),
    branch("k:rule", [leaf("r", { kind: "rule" })]),
  ], { group: "source", key: "docs" }),
  branch("s:db", [branch("k:term", [leaf("t", { kind: "term", origin: "structured" })])], { group: "source", key: "db" }),
], { group: "root", label: "toy" })

describe("open state", () => {
  it("opens two levels on arrival and every branch on Expand all", () => {
    expect(defaultOpen(TREE)).toEqual(new Set(["root", "s:docs", "s:db"]))
    expect(branchIds(TREE)).toEqual(new Set(["root", "s:docs", "k:entity", "L:big", "k:rule", "s:db", "k:term"]))
  })

  it("shows the open part in reading order, closed branches without children", () => {
    const rows = visibleRows(TREE, defaultOpen(TREE), new Set())
    expect(rows.map((r) => r.node.id)).toEqual(["root", "s:docs", "k:entity", "k:rule", "s:db", "k:term"])
    expect(rows.map((r) => r.depth)).toEqual([0, 1, 2, 2, 1, 2])
    expect(rows.find((r) => r.node.id === "k:entity")).toMatchObject({ open: false, parent: "s:docs" })
    // closing a branch hides everything below it
    const closed = visibleRows(TREE, new Set(["root"]), new Set())
    expect(closed.map((r) => r.node.id)).toEqual(["root", "s:docs", "s:db"])
  })

  it("caps a branch at 25 children with a +N more row, all of them once revealed", () => {
    const open = branchIds(TREE)
    const rows = visibleRows(TREE, open, new Set())
    const under = rows.filter((r) => r.parent === "L:big")
    expect(under).toHaveLength(MIND_CAP + 1)
    expect(under[MIND_CAP]).toMatchObject({ more: { of: "L:big", hidden: 5 } })
    const all = visibleRows(TREE, open, new Set(["L:big"])).filter((r) => r.parent === "L:big")
    expect(all).toHaveLength(30)
    expect(all.some((r) => r.more)).toBe(false)
  })

  it("counts the server's own cap as a +N more row that cannot be revealed", () => {
    const capped = branch("root", [leaf("x")], { hidden: 7, group: "root" })
    const rows = visibleRows(capped, new Set(["root"]), new Set(["root"]))
    expect(rows[rows.length - 1].more).toEqual({ of: "root", hidden: 7, final: true })
  })
})

describe("reveal and search", () => {
  it("opens the branches down to a concept and reveals a cap it sits behind", () => {
    expect(pathTo(TREE, (n) => n.ref === "t")?.map((n) => n.id)).toEqual(["root", "s:db", "k:term", "L:t"])
    const r = reveal(TREE, { ref: "m29" }, defaultOpen(TREE), new Set())!
    expect(r.id).toBe("L:m29")
    expect([...r.open]).toEqual(expect.arrayContaining(["root", "s:docs", "k:entity", "L:big"]))
    expect(r.revealed).toEqual(new Set(["L:big"]))  // m29 is the 30th child
    const rows = visibleRows(TREE, r.open, r.revealed)
    expect(rows.some((row) => row.node.id === "L:m29")).toBe(true)
    // a concept within the cap reveals nothing
    expect(reveal(TREE, { ref: "m01" }, new Set(), new Set())!.revealed.size).toBe(0)
    expect(reveal(TREE, { ref: "nope" }, new Set(), new Set())).toBeNull()
    expect(reveal(TREE, { treeId: "L:r" }, new Set(), new Set())!.open).toEqual(new Set(["root", "s:docs", "k:rule"]))
  })

  it("filters the tree to the matches under their branches", () => {
    const { rows, matches } = filterRows(TREE, "m2")
    expect(matches).toBe(10)  // m20..m29
    expect(rows.slice(0, 4).map((r) => r.node.id)).toEqual(["root", "s:docs", "k:entity", "L:big"])
    expect(rows.every((r) => r.node.id.startsWith("L:m2") || r.open)).toBe(true)
    expect(filterRows(TREE, "  ").rows).toEqual([])
    expect(filterRows(TREE, "m", 3).matches).toBe(3)
  })
})

describe("mindElements", () => {
  it("labels branches with their count, marks the root, closed branches, selection and dimming", () => {
    const rows = visibleRows(TREE, new Set(["root", "s:docs"]), new Set())
    const els = mindElements(rows, {
      label: (n) => n.label, color: () => "#123456", dimmed: new Set(["k:rule"]), selectedRef: null,
    })
    const byId = new Map(els.filter((e) => e.group === "nodes").map((e) => [e.data.id, e]))
    expect(byId.get("root")!.classes).toContain("root")
    expect((byId.get("s:docs")!.data as { label: string }).label).toBe("s:docs · 2")
    expect(byId.get("k:entity")!.classes).toContain("closed")
    expect((byId.get("k:entity")!.data as { label: string }).label).toBe("k:entity · 3 ▸")
    expect(byId.get("k:rule")!.classes).toContain("dim")
    expect(els.filter((e) => e.group === "edges")).toHaveLength(rows.length - 1)
    const open = visibleRows(TREE, branchIds(TREE), new Set())
    const sel = mindElements(open, { label: (n) => n.label, color: () => "#123456", dimmed: new Set(), selectedRef: "a" })
    const a = sel.find((e) => e.data.id === "L:a")!
    expect(a.data).toMatchObject({ ref: "a", selected: true, color: "#123456", label: "A" })
    expect(a.classes).toContain("leaf")
    expect(sel.find((e) => e.data.id === "more:L:big")!.data).toMatchObject({ more: true, of: "L:big" })
  })

  it("shortens long names", () => {
    expect(shorten("x".repeat(40))).toHaveLength(32)
    expect(shorten("short")).toBe("short")
  })
})
