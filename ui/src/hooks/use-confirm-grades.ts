import { useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"

import { keys } from "@/hooks/queries"
import { t, tn, type MessageKey } from "@/i18n"
import { api, errorMessage, isClearanceRefusal, type GradeCode } from "@/lib/api"
import { gradeRank } from "@/lib/grade-tone"

/** Confirms grades for several sources in one call (same shape as the delete mutation). */
export function useConfirmGrades(onDone?: () => void) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (grades: Record<string, GradeCode>) => api.confirmGrades(grades),
    onSuccess: (_r, grades) => {
      toast.success(tn("sources.grade.done", Object.keys(grades).length))
      onDone?.()
    },
    onError: (e) => {
      const need = isClearanceRefusal(e) ? e.body?.required : undefined
      const description =
        typeof need === "string"
          ? t("sources.grade.clearance", { grade: t(`grade.${need}` as MessageKey) })
          : errorMessage(e)
      toast.error(t("sources.grade.failed"), { description })
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: keys.sources })
      qc.invalidateQueries({ queryKey: keys.sourceProfiles })
    },
  })
}

/** True when the last build detected a higher grade than the confirmed one. */
export const isStaleUpward = (confirmed: GradeCode | null, detected: GradeCode | null) =>
  !!confirmed && !!detected && gradeRank(detected) > gradeRank(confirmed)

/** True when *chosen* is below what the rules detected. */
export const isLower = (chosen: GradeCode, detected: GradeCode | null | undefined) =>
  !!detected && gradeRank(chosen) < gradeRank(detected)
