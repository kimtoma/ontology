/* Playground: question the unified ontology in one conversation. A grounded chat answer and
   SPARQL run on the latest snapshot; data questions go through the upstream NL->SQL agent of
   one structured source. One input box; the service routes each input. Lazy-loaded from App. */

import { Bot, FlaskConical, Hammer } from "lucide-react"
import { useCallback } from "react"
import { useSearchParams } from "react-router"

import { ProjectLink as Link } from "@/components/project-link"

import { ConceptSheet } from "@/components/concept-sheet"
import { EmptyState, ErrorState } from "@/components/empty-state"
import { PageHeader } from "@/components/page-header"
import { ConceptOpener } from "@/components/playground/concept-opener"
import { PlaygroundThread } from "@/components/playground/thread"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { useOntology, useSources, useStatus } from "@/hooks/queries"
import { t, useT } from "@/i18n"
import { isNoSnapshot } from "@/lib/api"
import { COMPOSER_MODES, type ComposerMode } from "@/lib/playground"

function ProviderBadge() {
  const { data } = useStatus()
  const p = data?.providers
  if (!p) return null
  return (
    <Link to="/status" title={t("playground.providerTitle")} id="playground-provider">
      <Badge variant="outline" className="max-w-full gap-1.5 font-normal">
        <Bot aria-hidden /> <span className="truncate">{p.chat_provider} · {p.chat_model}</span>
        <span className="hidden text-muted-foreground sm:inline">{t("playground.embeddings", { model: p.embed_model })}</span>
      </Badge>
    </Link>
  )
}

/** `?mode=`; the earlier `?tab=chat|sql|sparql` links still pick their mode. */
function modeOf(params: URLSearchParams): ComposerMode {
  const raw = params.get("mode") ?? params.get("tab")
  return COMPOSER_MODES.includes(raw as ComposerMode) ? (raw as ComposerMode) : "auto"
}

export default function PlaygroundPage() {
  const t = useT()
  const [params, setParams] = useSearchParams()
  const ontology = useOntology()
  const sources = useSources()
  const structured = (sources.data ?? []).filter((s) => s.kind !== "documents" && s.built).map((s) => s.name)
  const sqlSource = structured.find((name) => name === params.get("source")) ?? null
  const conceptId = params.get("concept")
  const set = useCallback((patch: Record<string, string | null>) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      for (const [k, v] of Object.entries(patch)) {
        if (v) next.set(k, v)
        else next.delete(k)
      }
      return next
    }, { replace: true })
  }, [setParams])
  const openConcept = useCallback((id: string) => set({ concept: id }), [set])

  return (
    <ConceptOpener.Provider value={openConcept}>
      <PageHeader title={t("playground.title")}
                  description={t("playground.description")}
                  actions={<ProviderBadge />} />
      {isNoSnapshot(ontology.error) ? (
        <EmptyState icon={FlaskConical} title={t("ontology.empty.title")}
                    hint={t("playground.empty.hint")}
                    action={<Button asChild><Link to="/build"><Hammer aria-hidden /> {t("ontology.goBuild")}</Link></Button>} />
      ) : ontology.error ? <ErrorState error={ontology.error} onRetry={() => ontology.refetch()} />
        : !ontology.data ? <Skeleton className="h-64" />
        : (
          <PlaygroundThread mode={modeOf(params)} source={sqlSource} sources={structured}
                            onMode={(m) => set({ mode: m === "auto" ? null : m, tab: null })}
                            onSource={(s) => set({ source: s })} />
        )}
      <ConceptSheet conceptId={conceptId} onClose={() => set({ concept: null })} onOpen={openConcept} />
    </ConceptOpener.Provider>
  )
}
