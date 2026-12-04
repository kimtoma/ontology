import { Loader2 } from "lucide-react"
import { useState } from "react"

import { GradeChip, GradeLabel } from "@/components/grade-chip"
import { KindBadge } from "@/components/kind-badge"
import { NativeSelect } from "@/components/native-select"
import { DetectedHigher, LowerWarning } from "@/components/source-grades"
import { Button } from "@/components/ui/button"
import {
  Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle,
} from "@/components/ui/sheet"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useT, type MessageKey } from "@/i18n"
import type { GradeCode, Source } from "@/lib/api"
import { isLower, isStaleUpward, useConfirmGrades } from "@/hooks/use-confirm-grades"
import { useCan } from "@/lib/auth"
import { GRADE_CODES } from "@/lib/grade-tone"
import { KIND_LABEL, fmtTime } from "@/lib/labels"
import { useArchived } from "@/lib/project"

const RULES = ["rrn", "financial", "id_document", "phone", "subscriber_id", "email", "name", "address", "birth",
               "marked_confidential", "marked_internal"]

/** An unknown rule key shows the key itself. */
function useRuleText() {
  const t = useT()
  return (key: string) => (RULES.includes(key) ? t(`grade.rule.${key}` as MessageKey) : key)
}

/** The side panel of one source: its grade, who confirmed it and why the rules chose it. */
export function SourceSheet({ source, onClose }: { source: Source | null; onClose: () => void }) {
  return (
    <Sheet open={!!source} onOpenChange={(o) => { if (!o) onClose() }}>
      <SheetContent className="w-full gap-0 sm:max-w-xl" aria-describedby="source-sheet-desc" focusSelf>
        {source?.grade && <SourceSheetBody key={source.name} source={source} />}
      </SheetContent>
    </Sheet>
  )
}

function SourceSheetBody({ source }: { source: Source }) {
  const t = useT()
  const ruleText = useRuleText()
  const grade = source.grade!
  const mayGrade = useCan("sources.grade")
  const archived = useArchived()
  const canGrade = mayGrade && !archived
  const [choice, setChoice] = useState<GradeCode>(grade.confirmed ?? grade.detected ?? "R")
  const confirm = useConfirmGrades()
  const columns = grade.findings.columns ?? []
  const documents = grade.findings.documents ?? []
  const noFindings = !columns.length && !documents.length
  const note = source.kind === "database" ? "database" : source.kind === "documents" ? "documents" : "files"
  return (
    <>
      <SheetHeader className="border-b">
        <SheetTitle className="break-all">{source.name}</SheetTitle>
        <SheetDescription id="source-sheet-desc" className="flex flex-wrap items-center gap-2">
          <KindBadge kind={source.kind} />
          <span>{KIND_LABEL[source.kind]}</span>
          <span className="sr-only">{t("sourceSheet.description")}</span>
        </SheetDescription>
      </SheetHeader>
      <div className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto p-4">
        <section className="grid gap-2">
          <h3 className="text-sm font-medium">{t("sourceSheet.grade")}</h3>
          <div><GradeChip grade={grade} /></div>
          <p className="text-xs text-muted-foreground">
            {grade.confirmed
              ? t("sourceSheet.confirmedBy", { by: grade.confirmed_by ?? "", date: fmtTime(grade.confirmed_at) })
              : t("sourceSheet.unconfirmed")}
          </p>
          <p className="text-xs text-muted-foreground">
            {grade.detected
              ? t("sourceSheet.detected", { label: t(`grade.${grade.detected}` as MessageKey), date: fmtTime(grade.detected_at) })
              : grade.findings.incomplete
                ? t(`sourceSheet.incomplete.${grade.findings.incomplete}` as MessageKey)
                : t("sourceSheet.notBuilt")}
          </p>
          {isStaleUpward(grade.confirmed, grade.detected) && !(canGrade && isLower(choice, grade.detected)) && (
            <DetectedHigher detected={grade.detected!} />
          )}
          {canGrade && (
            <div className="grid gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <NativeSelect value={choice} aria-label={t("sources.grade.choose")} className="w-auto"
                              onChange={(e) => setChoice(e.target.value as GradeCode)}>
                  {GRADE_CODES.map((c) => <option key={c} value={c}>{t(`grade.${c}` as MessageKey)}</option>)}
                </NativeSelect>
                <Button disabled={confirm.isPending} onClick={() => confirm.mutate({ [source.name]: choice })}>
                  {confirm.isPending && <Loader2 className="animate-spin" aria-hidden />}
                  {confirm.isPending ? t("sources.grade.confirming") : t("sources.grade.confirm")}
                </Button>
              </div>
              {isLower(choice, grade.detected) && <LowerWarning detected={grade.detected!} />}
            </div>
          )}
        </section>
        <section className="grid gap-2">
          <h3 className="text-sm font-medium">{t("sourceSheet.findings")}</h3>
          {columns.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("sourceSheet.col.table")}</TableHead>
                  <TableHead>{t("sourceSheet.col.column")}</TableHead>
                  <TableHead>{t("sourceSheet.col.grade")}</TableHead>
                  <TableHead>{t("sourceSheet.col.reason")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {columns.map((c) => (
                  <TableRow key={`${c.table}.${c.column}.${c.rule}`}>
                    <TableCell className="break-all whitespace-normal">{c.table}</TableCell>
                    <TableCell className="break-all whitespace-normal">{c.column}</TableCell>
                    <TableCell><GradeLabel code={c.grade} /></TableCell>
                    <TableCell className="whitespace-normal">{ruleText(c.rule)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {documents.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("sourceSheet.col.document")}</TableHead>
                  <TableHead>{t("sourceSheet.col.grade")}</TableHead>
                  <TableHead>{t("sourceSheet.col.reason")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {documents.map((d) => (
                  <TableRow key={d.document}>
                    <TableCell className="break-all whitespace-normal">{d.document}</TableCell>
                    <TableCell><GradeLabel code={d.grade} /></TableCell>
                    <TableCell className="whitespace-normal">{d.rules.map(ruleText).join(", ")}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          {noFindings && grade.detected && (
            <p className="text-xs text-muted-foreground">{t("sourceSheet.noFindings")}</p>
          )}
          <p className="text-xs text-muted-foreground">{t(`sourceSheet.note.${note}` as MessageKey)}</p>
        </section>
      </div>
    </>
  )
}
