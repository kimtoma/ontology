import { Check, Loader2, Undo2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import { VerifiedBadge, VerifiedLine } from "@/components/verified-badge"
import { useConfirmation, useMayConfirm } from "@/hooks/use-confirmation"
import { useT } from "@/i18n"
import { errorMessage, type HumanVerified, type SubjectKind } from "@/lib/api"

/** The confirmation of a concept or a Term in its sheet: who confirmed it, or that nobody
    has, with the action a reviewer can take. A confirmation that came from a review decision
    is undone in Review, so it has no button here. */
export function ConfirmControl({ kind, id, mark, readOnly, revision }: {
  kind: SubjectKind
  id: string
  mark: HumanVerified | null | undefined
  /** the revision the page shows */
  revision?: number | null
  /** an older revision: show the state, offer nothing */
  readOnly?: boolean
}) {
  const t = useT()
  const may = useMayConfirm(readOnly)
  const { confirm, undo, busy, error } = useConfirmation(kind, id, revision)
  const explicit = mark?.origin === "explicit"
  return (
    <div className="grid gap-1.5" data-confirm-control={mark ? (mark.stale ? "stale" : "yes") : "no"}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        {mark ? <VerifiedLine mark={mark} /> : <span className="text-xs text-muted-foreground">{t("verified.none")}</span>}
        {may && (!mark || mark.stale) && (
          <Button type="button" size="sm" variant={mark ? "outline" : "default"} disabled={busy} id="btn-confirm"
                  onClick={() => confirm.mutate()}>
            {confirm.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Check aria-hidden />}
            {mark ? t("verified.confirmAgain") : t("verified.confirm")}
          </Button>
        )}
        {may && mark && !mark.stale && explicit && (
          <Button type="button" size="sm" variant="ghost" disabled={busy} id="btn-unconfirm" className="text-muted-foreground"
                  onClick={() => undo.mutate()}>
            {undo.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Undo2 aria-hidden />}
            {t("verified.undo")}
          </Button>
        )}
      </div>
      {mark?.stale && <p className="text-xs text-muted-foreground">{t("verified.stale.tip")}</p>}
      {mark && !mark.stale && !explicit && may && (
        <p className="text-xs text-muted-foreground">{t("verified.decidedInReview")}</p>
      )}
      {error && <p className="text-xs text-destructive" role="alert">{errorMessage(error)}</p>}
    </div>
  )
}

/** The same for a relation, in one line of the relations list: the badge, and a small
    confirm (or take back) button for a reviewer. */
export function RelationConfirm({ id, mark, readOnly, revision }: {
  id: string
  mark: HumanVerified | null | undefined
  revision?: number | null
  readOnly?: boolean
}) {
  const t = useT()
  const may = useMayConfirm(readOnly)
  const { confirm, undo, busy, error } = useConfirmation("relation", id, revision)
  return (
    <span className="inline-flex items-center gap-1" data-relation-confirm={id}>
      <VerifiedBadge mark={mark} size="sm" />
      {may && (!mark || mark.stale) && (
        <Button type="button" size="xs" variant="ghost" disabled={busy} className="text-muted-foreground"
                onClick={() => confirm.mutate()}>
          {confirm.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Check aria-hidden />}
          {mark ? t("verified.confirmAgain") : t("verified.confirm")}
        </Button>
      )}
      {may && mark && !mark.stale && (
        <Button type="button" size="xs" variant="ghost" disabled={busy} className="text-muted-foreground"
                aria-label={t("verified.undo")} title={t("verified.undo")} onClick={() => undo.mutate()}>
          {undo.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Undo2 aria-hidden />}
        </Button>
      )}
      {error && <span className="text-xs text-destructive" role="alert">{errorMessage(error)}</span>}
    </span>
  )
}
