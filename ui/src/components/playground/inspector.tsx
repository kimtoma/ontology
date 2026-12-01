/* The side panel of the playground: what an answer points at, shown beside the answer instead
   of over it. Two tabs on the same concept: its details (definition, evidence, relations) and
   its neighbourhood in the ontology graph. Picking a node or a related concept moves both. */

import { useQuery } from "@tanstack/react-query"
import { ExternalLink, ListChecks, Network, PanelRightClose, ScrollText } from "lucide-react"
import { useTheme } from "next-themes"
import { lazy, Suspense, useMemo, useRef, useState } from "react"

import { ConceptBody, OriginBadge } from "@/components/concept-sheet"
import { ChecksPanel } from "@/components/playground/checks-panel"
import { ErrorState } from "@/components/empty-state"
import type { ExploreHandle } from "@/components/graph/explore-canvas"
import { ProjectLink as Link } from "@/components/project-link"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { keys } from "@/hooks/queries"
import { useT } from "@/i18n"
import { api } from "@/lib/api"
import { buildGraph, layersFor } from "@/lib/graph-data"
import { adjacency, DEFAULT_RELS, explore, exploreElements, layoutFor } from "@/lib/graph-explore"
import { CKIND_LABEL } from "@/lib/labels"
import { cn } from "@/lib/utils"

const ExploreCanvas = lazy(() => import("@/components/graph/explore-canvas"))

export type InspectorTab = "details" | "graph" | "checks"
const CONCEPT_NODE = /^(term|concept)-/
const RELS = new Set(DEFAULT_RELS)
const NONE: ReadonlySet<string> = new Set()

function Details({ conceptId, onOpen }: { conceptId: string; onOpen: (id: string) => void }) {
  const t = useT()
  const q = useQuery({ queryKey: [...keys.concept(conceptId), null], queryFn: () => api.concept(conceptId) })
  const c = q.data
  if (q.error) return <div className="p-4"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
  if (!c) return <div className="grid gap-3 p-4"><Skeleton className="h-5 w-1/2" /><Skeleton className="h-20" /><Skeleton className="h-32" /></div>
  return (
    <div className="p-4" id="inspector-details">
      <h3 className="text-base font-semibold break-words">{c.name}</h3>
      <div className="mt-1 mb-4 flex flex-wrap items-center gap-1.5">
        <OriginBadge origin={c.origin} />
        <Badge variant="outline" className="font-normal">{CKIND_LABEL[c.kind] ?? c.kind}</Badge>
        <span className="text-xs text-muted-foreground">{t("concept.evidenceCount", { n: c.evidence_count })}</span>
      </div>
      <ConceptBody c={c} onOpen={onOpen} />
    </div>
  )
}

function MiniGraph({ center, onOpen, onCenter }: {
  center: string; onOpen: (id: string, node?: string | null) => void; onCenter: (node: string) => void
}) {
  const t = useT()
  const { resolvedTheme } = useTheme()
  const dark = resolvedTheme === "dark"
  const [revealed, setRevealed] = useState<Set<string>>(new Set())
  const [selected, setSelected] = useState<string | null>(null)
  const handle = useRef<ExploreHandle>(null)
  const rels = [...RELS]
  const q = useQuery({
    queryKey: keys.graphNeighborhood(center, 1, rels.join(",")),
    queryFn: () => api.graphNeighborhood(center, 1, rels),
    placeholderData: (prev) => prev,
  })
  const scene = useMemo(() => {
    if (!q.data) return null
    const adj = adjacency(q.data)
    const degree = new Map(q.data.nodes.map((n) => [n.id, n.degree]))
    const nodes = new Map(buildGraph(q.data, { layers: layersFor("all", false), colorMode: "type", theme: dark ? "dark" : "light" })
      .nodes.map((n) => [n.id, { ...n, degree: degree.get(n.id) ?? n.degree }]))
    const nh = explore(q.data, adj, { center: q.data.center, depth: 1, rels: RELS, revealed })
    return { elements: exploreElements(nh, nodes, adj), center: q.data.center, label: nodes.get(q.data.center)?.label ?? center,
             alone: nh.depth.size <= 1 }
  }, [q.data, dark, revealed, center])
  if (q.error && !q.data) return <div className="p-4"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
  if (!scene) return <div className="p-4"><Skeleton className="h-64" /></div>
  return (
    <div className="flex h-full min-h-0 flex-col" id="inspector-graph" data-center={scene.center}>
      <div className="flex items-center justify-between gap-2 border-b px-3 py-1.5 text-xs text-muted-foreground">
        <span className="truncate">{t("playground.panel.graphOf", { label: scene.label })}</span>
        <Button size="sm" variant="ghost" asChild className="h-7 shrink-0">
          <Link to={`/graph?focus=${encodeURIComponent(scene.center)}`} id="inspector-graph-link">
            <ExternalLink aria-hidden /> {t("playground.panel.openGraph")}
          </Link>
        </Button>
      </div>
      <div className="relative min-h-64 flex-1">
        <Suspense fallback={<Skeleton className="absolute inset-3" />}>
          <ExploreCanvas elements={scene.elements} layout={layoutFor(RELS)} sceneKey={scene.center} centerId={scene.center}
                         dark={dark} selectedId={selected} dimmed={NONE}
                         label={t("graph.explore.canvas", { label: scene.label })}
                         onSelect={(id) => {
                           setSelected(id)
                           // a node picked in the graph is the concept of the details tab too
                           if (id && CONCEPT_NODE.test(id)) onOpen(id, id)
                         }}
                         onExplore={(id) => { setRevealed(new Set()); onCenter(id) }}
                         onMore={(of) => setRevealed((r) => new Set([...r, of]))} handleRef={handle} />
        </Suspense>
      </div>
      <p className="border-t px-3 py-1.5 text-xs text-muted-foreground" id="inspector-graph-note">
        {scene.alone ? t("playground.panel.graphAlone") : t("playground.panel.graphHint")}
      </p>
    </div>
  )
}

/** *conceptId*: the concept of the details tab; *node*: the center of the graph tab (the
    concept's own node unless it was folded into a Term); *start*: where the graph tab
    starts before anything is picked (the project's most connected class). */
export function Inspector({ conceptId, node, start, tab, onTab, onOpen, onNode, onClose }: {
  conceptId: string | null
  node: string | null
  start?: string | null
  tab: InspectorTab
  onTab: (tab: InspectorTab) => void
  onOpen: (id: string, node?: string | null) => void
  onNode: (node: string) => void
  onClose: () => void
}) {
  const t = useT()
  const center = node ?? conceptId ?? (tab === "graph" ? start ?? null : null)
  return (
    <div className="flex h-full min-h-0 flex-col" id="playground-inspector" data-tab={tab}>
      <div className="flex items-center gap-1 border-b px-2 py-1.5">
        <div role="tablist" aria-label={t("playground.panel.title")} className="flex items-center gap-0.5 rounded-md bg-muted p-0.5">
          {([["details", ScrollText], ["graph", Network], ["checks", ListChecks]] as const).map(([key, Icon]) => (
            <button key={key} type="button" role="tab" aria-selected={tab === key} data-panel-tab={key}
                    onClick={() => onTab(key)}
                    className={cn("inline-flex items-center gap-1 rounded px-2.5 py-1 text-xs font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:focus-ring",
                                  tab === key && "bg-background text-foreground shadow-sm")}>
              <Icon className="size-3.5" aria-hidden /> {t(`playground.panel.${key}`)}
            </button>
          ))}
        </div>
        <Button type="button" size="icon" variant="ghost" className="ml-auto size-7" onClick={onClose}
                aria-label={t("playground.panel.close")} id="inspector-close">
          <PanelRightClose aria-hidden />
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto" role="tabpanel">
        {tab === "checks" ? (
          <ChecksPanel />
        ) : !center ? (
          <p className="p-4 text-sm leading-relaxed text-muted-foreground" id="inspector-empty">{t("playground.panel.empty")}</p>
        ) : tab === "graph" ? (
          <MiniGraph key={center} center={center} onOpen={onOpen} onCenter={onNode} />
        ) : conceptId ? (
          <Details conceptId={conceptId} onOpen={(id) => onOpen(id, id)} />
        ) : (
          <p className="p-4 text-sm leading-relaxed text-muted-foreground">{t("playground.panel.empty")}</p>
        )}
      </div>
    </div>
  )
}
