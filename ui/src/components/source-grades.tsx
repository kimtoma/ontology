import { Loader2, TriangleAlert } from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { GradeLabel } from "@/components/grade-chip"
import { NativeSelect } from "@/components/native-select"
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { isLower, useConfirmGrades } from "@/hooks/use-confirm-grades"
import { tn, useT, type MessageKey } from "@/i18n"
import type { GradeCode, Source } from "@/lib/api"
import { GRADE_CODES } from "@/lib/grade-tone"
import { cn } from "@/lib/utils"

/** A native checkbox like the one in the new-project dialog; `indeterminate` is a DOM property. */
export function GradeCheckbox({ checked, indeterminate = false, label, onChange }: {
  checked: boolean
  indeterminate?: boolean
  label: string
  onChange: (checked: boolean) => void
}) {
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => { if (ref.current) ref.current.indeterminate = indeterminate }, [indeterminate])
  return (
    <input ref={ref} type="checkbox" aria-label={label} checked={checked}
           onChange={(e) => onChange(e.target.checked)}
           className="size-4 align-middle accent-primary focus-visible:focus-ring" />
  )
}

/** The warning line for a grade below the detected one. */
export function LowerWarning({ detected, className }: { detected: GradeCode; className?: string }) {
  const t = useT()
  return (
    <p className={cn("text-xs text-amber-900", className)}>
      {t("sources.grade.lower", { detected: t(`grade.${detected}` as MessageKey) })}
    </p>
  )
}

/** The warning line for a later build that detected a higher grade than the confirmed one. */
export function DetectedHigher({ detected, className }: { detected: GradeCode; className?: string }) {
  const t = useT()
  return (
    <p className={cn("flex items-start gap-1 text-xs text-amber-900", className)}>
      <TriangleAlert className="mt-px size-3 shrink-0" aria-hidden />
      <span>{t("grade.detectedHigher", { label: t(`grade.${detected}` as MessageKey) })}</span>
    </p>
  )
}

/** The row above the table while sources are selected, and the dialog both of its controls open. */
export function GradeSelectionBar({ selected, onClear }: { selected: Source[]; onClear: () => void }) {
  const t = useT()
  const [pending, setPending] = useState<Record<string, GradeCode> | null>(null)
  const confirm = useConfirmGrades(() => { setPending(null); onClear() })
  const undetected = selected.some((s) => !s.grade?.detected)

  const detectedGrades = () => Object.fromEntries(
    selected.map((s) => [s.name, s.grade!.detected as GradeCode])) as Record<string, GradeCode>
  const uniform = (code: GradeCode) => Object.fromEntries(selected.map((s) => [s.name, code])) as Record<string, GradeCode>

  return (
    <>
      {selected.length > 0 && (
        <div className="mb-3 flex flex-wrap items-center gap-2" id="grade-bar">
          <span className="text-sm font-medium" role="status">{tn("sources.grade.selected", selected.length)}</span>
          <Button size="sm" disabled={undetected}
                  title={undetected ? t("sources.grade.confirmDetected.none") : undefined}
                  onClick={() => setPending(detectedGrades())}>
            {t("sources.grade.confirmDetected")}
          </Button>
          <NativeSelect value="" aria-label={t("sources.grade.setTo")} className="h-8 w-auto text-sm"
                        onChange={(e) => { if (e.target.value) setPending(uniform(e.target.value as GradeCode)) }}>
            <option value="">{t("sources.grade.setTo")}</option>
            {GRADE_CODES.map((c) => <option key={c} value={c}>{t(`grade.${c}` as MessageKey)}</option>)}
          </NativeSelect>
          <Button size="sm" variant="ghost" onClick={onClear}>{t("sources.grade.clear")}</Button>
        </div>
      )}
      <AlertDialog open={!!pending}
                   onOpenChange={(o) => { if (!o && !confirm.isPending) setPending(null) }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("sources.grade.dialog.title")}</AlertDialogTitle>
            <AlertDialogDescription>{t("sources.grade.dialog.body")}</AlertDialogDescription>
          </AlertDialogHeader>
          <ul className="grid max-h-64 gap-2 overflow-y-auto">
            {selected.filter((s) => pending?.[s.name]).map((s) => {
              const code = pending![s.name]
              return (
                <li key={s.name} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
                  <span className="min-w-0 font-medium break-all">{s.name}</span>
                  <GradeLabel code={code} />
                  {isLower(code, s.grade?.detected) && <LowerWarning detected={s.grade!.detected!} className="basis-full" />}
                </li>
              )
            })}
          </ul>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={confirm.isPending}>{t("common.cancel")}</AlertDialogCancel>
            <Button disabled={confirm.isPending} onClick={() => pending && confirm.mutate(pending)}>
              {confirm.isPending && <Loader2 className="animate-spin" aria-hidden />}
              {confirm.isPending ? t("sources.grade.confirming") : t("sources.grade.confirm")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
