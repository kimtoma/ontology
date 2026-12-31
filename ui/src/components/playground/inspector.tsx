/* The side panel of the playground: what an answer points at (a concept's definition,
   evidence and relations), shown beside the answer instead of over it. */

import { useQuery } from "@tanstack/react-query"

import { ConceptBody, OriginBadge } from "@/components/concept-sheet"
import { ConfirmControl } from "@/components/confirm-control"
import { ErrorState } from "@/components/empty-state"
import { VerifiedBadge } from "@/components/verified-badge"
import { Badge } from "@/components/ui/badge"
import { Skeleton } from "@/components/ui/skeleton"
import { keys } from "@/hooks/queries"
import { useT } from "@/i18n"
import { api, conceptLabel } from "@/lib/api"
import { CKIND_LABEL } from "@/lib/labels"

function Details({ conceptId, onOpen }: { conceptId: string; onOpen: (id: string) => void }) {
  const t = useT()
  const q = useQuery({ queryKey: [...keys.concept(conceptId), null], queryFn: () => api.concept(conceptId) })
  const c = q.data
  if (q.error) return <div className="p-4"><ErrorState error={q.error} onRetry={() => q.refetch()} /></div>
  if (!c) return <div className="grid gap-3 p-4"><Skeleton className="h-5 w-1/2" /><Skeleton className="h-20" /><Skeleton className="h-32" /></div>
  return (
    <div className="p-4" id="inspector-details">
      <h3 className="text-base font-semibold break-words">
        {conceptLabel(c.name)} <VerifiedBadge mark={c.human_verified} />
      </h3>
      {c.subject_kind && (
        <div className="mt-1"><ConfirmControl kind={c.subject_kind} id={conceptId} mark={c.human_verified} revision={c.revision} /></div>
      )}
      <div className="mt-1 mb-4 flex flex-wrap items-center gap-1.5">
        <OriginBadge origin={c.origin} />
        <Badge variant="outline" className="font-normal">{CKIND_LABEL[c.kind] ?? c.kind}</Badge>
        <span className="text-xs text-muted-foreground">{t("concept.evidenceCount", { n: c.evidence_count })}</span>
      </div>
      {c.status === "model_unverified" && (
        <p role="note" className="mb-4 flex items-start gap-2 text-label-13 text-amber-900" id="inspector-unverified">
          <span aria-hidden className="mt-1.5 size-1.5 shrink-0 rounded-full bg-amber-700" />
          {t("workbench.ask.unverified")}
        </p>
      )}
      <ConceptBody c={c} onOpen={onOpen} />
    </div>
  )
}

export function Inspector({ conceptId, onOpen }: { conceptId: string | null; onOpen: (id: string) => void }) {
  const t = useT()
  return (
    <div className="flex h-full min-h-0 flex-col" id="playground-inspector">
      <div className="min-h-0 flex-1 overflow-y-auto">
        {conceptId ? <Details conceptId={conceptId} onOpen={onOpen} />
          : <p className="p-4 text-sm leading-relaxed text-muted-foreground" id="inspector-empty">{t("playground.panel.empty")}</p>}
      </div>
    </div>
  )
}
