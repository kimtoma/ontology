import { useMutation, useQueryClient } from "@tanstack/react-query"

import { invalidateAfterConfirmation } from "@/hooks/queries"
import { api, type SubjectKind } from "@/lib/api"
import { useCan } from "@/lib/auth"
import { useArchived } from "@/lib/project"

/** Confirming and taking a confirmation back, for one concept, Term or relation. *revision*:
    the one the page shows -- the service refuses when the subject changed since. */
export function useConfirmation(kind: SubjectKind, id: string, revision?: number | null) {
  const qc = useQueryClient()
  const done = () => invalidateAfterConfirmation(qc)
  const confirm = useMutation({ mutationFn: () => api.confirm(kind, id, revision), onSuccess: done })
  const undo = useMutation({ mutationFn: () => api.unconfirm(kind, id), onSuccess: done })
  return { confirm, undo, busy: confirm.isPending || undo.isPending, error: confirm.error ?? undo.error }
}

/** Who may confirm here: a reviewer, on a project that is not archived, on the newest
    revision (an older one is read-only). */
export function useMayConfirm(readOnly?: boolean): boolean {
  const can = useCan("review.decide")
  const archived = useArchived()
  return can && !archived && !readOnly
}

