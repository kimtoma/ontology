import { GradeLabel } from "@/components/grade-chip"
import { ProjectLink } from "@/components/project-link"
import { useRuleText } from "@/hooks/use-rule-text"
import { Badge } from "@/components/ui/badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { tn, useT, type MessageKey } from "@/i18n"
import { conceptLabel, type ProfileColumn, type ProfileTable, type SourceKind, type SourceProfile } from "@/lib/api"
import { fmtNumber } from "@/i18n/core"

const MAX_CONCEPTS = 3

function useOriginText() {
  const t = useT()
  return (table: ProfileTable) => {
    const o = table.origin
    switch (o.kind) {
      case "file": return t("sourceProfile.origin.file", { file: o.file ?? "" })
      case "sheet": return t("sourceProfile.origin.sheet", { file: o.file ?? "", sheet: o.sheet ?? "" })
      case "sqlite": return t("sourceProfile.origin.sqlite", { file: o.file ?? "" })
      case "table": return t("sourceProfile.origin.table")
      case "view": return t("sourceProfile.origin.view", { tables: table.derived_from.join(", ") })
      default: return t("sourceProfile.origin.unknown")
    }
  }
}

function Values({ col }: { col: ProfileColumn }) {
  const t = useT()
  if (col.masked) {
    return (
      <span className="text-muted-foreground">
        {t("sourceProfile.hidden")} · {t(`sourceProfile.hidden.${col.masked}` as MessageKey)}
      </span>
    )
  }
  const range = col.min !== undefined && col.max !== undefined ? `${col.min}–${col.max}` : null
  return (
    <span className="flex flex-wrap gap-1">
      {range && <span className="tabular-nums">{range}</span>}
      {col.top?.map((v, i) => (
        <Badge key={i} variant="secondary" className="max-w-40 font-normal">
          <span className="truncate">{v.value}</span><span className="tabular-nums">×{fmtNumber(v.count)}</span>
        </Badge>
      ))}
    </span>
  )
}

function Concepts({ col }: { col: ProfileColumn }) {
  const t = useT()
  const shown = col.concepts.slice(0, MAX_CONCEPTS)
  const more = col.concepts.length - shown.length
  return (
    <span className="flex flex-wrap gap-1">
      {shown.map((c) => (
        <Badge key={c.id} asChild variant="outline" className="max-w-48 font-normal">
          <ProjectLink to={`/ontology?concept=${encodeURIComponent(c.id)}`} title={conceptLabel(c.label)}><span className="truncate">{conceptLabel(c.label)}</span></ProjectLink>
        </Badge>
      ))}
      {more > 0 && <span className="text-xs text-muted-foreground">{t("sourceProfile.moreConcepts", { n: more })}</span>}
    </span>
  )
}

function ColumnsTable({ table, stats }: { table: ProfileTable; stats: boolean }) {
  const t = useT()
  const ruleText = useRuleText()
  const graded = table.columns.some((c) => c.grade && c.rule)
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="sticky left-0 bg-background">{t("sourceProfile.col.column")}</TableHead>
          <TableHead>{t("sourceProfile.col.type")}</TableHead>
          {stats && <TableHead className="text-right">{t("sourceProfile.col.nulls")}</TableHead>}
          {stats && <TableHead className="text-right">{t("sourceProfile.col.distinct")}</TableHead>}
          {stats && <TableHead className="min-w-44">{t("sourceProfile.col.values")}</TableHead>}
          {graded && <TableHead>{t("sourceProfile.col.grade")}</TableHead>}
          <TableHead>{t("sourceProfile.col.references")}</TableHead>
          <TableHead>{t("sourceProfile.col.concepts")}</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {table.columns.map((c) => (
          <TableRow key={c.name} data-column={c.name}>
            <TableCell className="sticky left-0 bg-background whitespace-nowrap">
              <div className="font-medium">{c.name}</div>
              {c.original && <div className="text-xs text-muted-foreground">{c.original}</div>}
            </TableCell>
            <TableCell className="text-xs whitespace-nowrap text-muted-foreground">{c.type}</TableCell>
            {stats && (
              <TableCell className="text-right whitespace-nowrap tabular-nums">
                {c.nulls !== undefined && table.rows ? (
                  <span title={t("sourceProfile.nullsTitle", { nulls: fmtNumber(c.nulls), rows: fmtNumber(table.rows) })}>
                    {Math.round((100 * c.nulls) / table.rows)}%
                    <span className="sr-only"> ({t("sourceProfile.nullsTitle", { nulls: fmtNumber(c.nulls), rows: fmtNumber(table.rows) })})</span>
                  </span>
                ) : null}
              </TableCell>
            )}
            {stats && <TableCell className="text-right whitespace-nowrap tabular-nums">{c.distinct !== undefined ? fmtNumber(c.distinct) : null}</TableCell>}
            {stats && <TableCell className="min-w-44 whitespace-normal"><Values col={c} /></TableCell>}
            {graded && (
              <TableCell className="whitespace-nowrap">
                {c.grade && c.rule && (
                  <div className="flex items-center gap-2"><GradeLabel code={c.grade} /><span className="text-xs">{ruleText(c.rule)}</span></div>
                )}
              </TableCell>
            )}
            <TableCell className="whitespace-nowrap">
              {c.references && (
                <span>
                  → {c.references.table}.{c.references.column}
                  {c.references.inferred && <span className="ml-1 text-xs text-muted-foreground">({t("sourceProfile.inferred")})</span>}
                </span>
              )}
            </TableCell>
            <TableCell className="whitespace-normal"><Concepts col={c} /></TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

/** Every table of a structured source: where it came from, then one table of all its columns. */
export function SourceProfileTables({ profile, kind }: { profile: SourceProfile; kind: SourceKind }) {
  const t = useT()
  const originText = useOriginText()
  const database = kind === "database"
  const unconfirmed = profile.tables.some((tb) => tb.columns.some((c) => c.masked === "unconfirmed"))
  return (
    <div className="grid gap-4">
      {database && <p className="text-xs text-muted-foreground">{t("sourceProfile.databaseNote")}</p>}
      {unconfirmed && <p className="text-xs text-muted-foreground">{t("sourceProfile.hint.unconfirmed")}</p>}
      {profile.unavailable && profile.unavailable !== "not_built" && (
        <p className="text-xs text-muted-foreground">{t(`sourceProfile.unavailable.${profile.unavailable}` as MessageKey)}</p>
      )}
      {profile.tables.map((tb) => (
        <div key={tb.name} className="grid gap-1.5" data-table={tb.name}>
          <h4 className="flex flex-wrap items-baseline gap-x-2 text-sm font-medium">
            <span className="break-all">{tb.name}</span>
            {tb.rows != null && <span className="text-xs font-normal text-muted-foreground">{tn("sourceProfile.rows", tb.rows)}</span>}
          </h4>
          <p className="text-xs text-muted-foreground">{t("sourceProfile.originLabel")}: {originText(tb)}</p>
          {tb.skipped && <p className="text-xs text-amber-900">{t("sourceProfile.skipped", { reason: t(`sourceProfile.skipped.${tb.skipped}` as MessageKey) })}</p>}
          <ColumnsTable table={tb} stats={!database} />
        </div>
      ))}
    </div>
  )
}
