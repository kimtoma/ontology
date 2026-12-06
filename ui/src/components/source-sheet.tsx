import { Loader2 } from "lucide-react"
import { useState, type ReactNode } from "react"

import { GradeChip, GradeLabel } from "@/components/grade-chip"
import { KindBadge } from "@/components/kind-badge"
import { NativeSelect } from "@/components/native-select"
import { DetectedHigher, LowerWarning } from "@/components/source-grades"
import { SourceProfileTables } from "@/components/source-profile"
import { useRuleText } from "@/hooks/use-rule-text"
import { Button } from "@/components/ui/button"
import {
  Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle,
} from "@/components/ui/sheet"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useT, type MessageKey } from "@/i18n"
import { useClearanceSentence } from "@/lib/clearance"
import { useSourceProfile } from "@/hooks/queries"
import { isClearanceRefusal, type GradeCode, type Source, type SourceProfile } from "@/lib/api"
import { isLower, isStaleUpward, useConfirmGrades } from "@/hooks/use-confirm-grades"
import { useCan } from "@/lib/auth"
import { GRADE_CODES } from "@/lib/grade-tone"
import { KIND_LABEL, fmtTime } from "@/lib/labels"
import { useArchived } from "@/lib/project"

/** The side panel of one source: its grade, who confirmed it and why the rules chose it. */
export function SourceSheet({ source, onClose }: { source: Source | null; onClose: () => void }) {
  return (
    <Sheet open={!!source} onOpenChange={(o) => { if (!o) onClose() }}>
      <SheetContent className={`w-full gap-0 ${source && source.kind !== "documents" ? "sm:max-w-[min(1120px,94vw)]" : "sm:max-w-3xl"}`} aria-describedby="source-sheet-desc" focusSelf>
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
  const structured = source.kind !== "documents"
  const flaggedTable = (rows: typeof columns) => rows.length > 0 && (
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
        {rows.map((c) => (
          <TableRow key={`${c.table}.${c.column}.${c.rule}`}>
            <TableCell className="break-all whitespace-normal">{c.table}</TableCell>
            <TableCell className="break-all whitespace-normal">{c.column}</TableCell>
            <TableCell><GradeLabel code={c.grade} /></TableCell>
            <TableCell className="whitespace-normal">{ruleText(c.rule)}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
  const flagged = flaggedTable(columns)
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
        {structured && <ProfileSection source={source} fallback={flagged || null} renderFlagged={flaggedTable} />}
        <section className="grid gap-2">
          <h3 className="text-sm font-medium">{t("sourceSheet.findings")}</h3>
          {structured ? null : flagged}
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

/** The columns of a structured source (summary + lineage + concepts, the grade's reason in
    each row); flagged columns the answer has no row for follow it, and when the answer is
    missing or empty, the flagged columns of the grade findings take its place. */
function ProfileSection({ source, fallback, renderFlagged }: {
  source: Source
  fallback: ReactNode
  renderFlagged: (rows: NonNullable<SourceProfile["flagged_elsewhere"]>) => ReactNode
}) {
  const t = useT()
  const q = useSourceProfile(source.name)
  const refused = useClearanceSentence("clearance.blocked.profile")
  const profile = q.data
  const shown = profile && profile.tables.length > 0
  return (
    <section className="grid gap-2">
      <h3 className="text-sm font-medium">{t("sourceProfile.title")}</h3>
      {q.isPending && (
        <p className="flex items-center gap-1 text-xs text-muted-foreground" role="status">
          <Loader2 className="size-3 animate-spin" aria-hidden />{t("sourceProfile.loading")}
        </p>
      )}
      {q.isError && (
        <p className="text-xs text-muted-foreground" role="alert">
          {isClearanceRefusal(q.error) ? refused : t("sourceProfile.error")}
        </p>
      )}
      {profile && shown && <SourceProfileTables profile={profile} kind={source.kind} />}
      {profile && shown && renderFlagged(profile.flagged_elsewhere ?? [])}
      {profile && !shown && profile.unavailable && (
        <p className="text-xs text-muted-foreground">{t(`sourceProfile.unavailable.${profile.unavailable}` as MessageKey)}</p>
      )}
      {!q.isPending && !shown && fallback}
    </section>
  )
}
