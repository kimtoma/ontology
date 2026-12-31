/* Governance › Members: what each member confirmed, per area (source), and the expert
   designation an owner gives once the member has enough standing confirmations there. Reads
   the same `/contributors` answer as the contributor card and the Overview panel. */

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { Loader2 } from "lucide-react"
import { useState, type FormEvent } from "react"

import { findContributor } from "@/lib/verified-seal"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { ExpertWord } from "@/components/verified-badge"
import { keys } from "@/hooks/queries"
import { useT } from "@/i18n"
import { api, errorMessage, type Contributors } from "@/lib/api"
import { toastError } from "@/lib/toast-error"

function useExpertChange() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (v: { area: string; actor: string; expert: boolean }) => api.setExpert(v.area, v.actor, v.expert),
    onSuccess: (data) => {
      qc.setQueryData(keys.contributors, data)
      // every "Confirmed: <name> · Expert" on the other pages
      for (const key of [keys.conceptsAll, keys.conceptAll, keys.graph]) qc.invalidateQueries({ queryKey: key })
    },
    onError: (err) => toastError(err, errorMessage(err)),
  })
}

/** One member's cell: the total, then one line per area with the action. */
export function MemberExpertise({ email, data }: { email: string; data: Contributors | undefined }) {
  const t = useT()
  const change = useExpertChange()
  if (!data) return <span className="text-gray-900">—</span>
  const person = findContributor(data, email)
  if (!person || (!person.total && !person.areas.length)) {
    return <span className="text-gray-900" data-contrib-total={0}>{t("members.contrib.none")}</span>
  }
  return (
    <div className="grid min-w-52 gap-2 whitespace-normal" data-contrib-total={person.total}>
      <span className="text-label-13 tabular-nums">
        {t("members.contrib.total", { n: person.total })}
        {person.overturned !== undefined && person.overturned > 0 && (
          <span className="text-gray-900"> · {t("members.contrib.overturned", { n: person.overturned })}</span>
        )}
      </span>
      <ul className="grid gap-1.5">
        {person.areas.map((a) => {
          const busy = change.isPending && change.variables?.area === a.area && change.variables.actor === person.actor
          return (
            <li key={a.area} data-area={a.area} data-expert={a.expert || undefined} data-eligible={a.eligible || undefined}
                className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-label-13">
                <span className="font-medium">{a.area || t("contrib.noArea")}</span>{" "}
                <span className="text-gray-900 tabular-nums">{t("members.contrib.count", { n: a.count })}</span>
                {a.expert && <> · <ExpertWord /></>}
              </span>
              {a.expert ? (
                <Button type="button" size="xs" variant="outline" disabled={busy} data-action="expert-remove"
                        onClick={() => change.mutate({ area: a.area, actor: person.actor, expert: false })}>
                  {busy && <Loader2 className="animate-spin" aria-hidden />} {t("members.expert.remove")}
                </Button>
              ) : (
                <Button type="button" size="xs" disabled={busy || !a.eligible} data-action="expert-designate"
                        aria-describedby={a.eligible ? undefined : `need-${person.actor}-${a.area}`}
                        onClick={() => change.mutate({ area: a.area, actor: person.actor, expert: true })}>
                  {busy && <Loader2 className="animate-spin" aria-hidden />} {t("members.expert.designate")}
                </Button>
              )}
              {!a.expert && !a.eligible && (
                <span id={`need-${person.actor}-${a.area}`} className="w-full text-label-12 text-gray-900 tabular-nums" data-need>
                  {t("members.expert.need", { area: a.area, count: a.count, threshold: data.threshold })}
                </span>
              )}
            </li>
          )
        })}
      </ul>
    </div>
  )
}

/** Under the table: how many standing confirmations in one area make a member eligible. */
export function ExpertThreshold({ data }: { data: Contributors | undefined }) {
  const t = useT()
  const qc = useQueryClient()
  const [value, setValue] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: (n: number) => api.setExpertThreshold(n),
    onSuccess: (next) => { qc.setQueryData(keys.contributors, next); setValue(null) },
    onError: (err) => toastError(err, errorMessage(err)),
  })
  if (!data) return null
  const shown = value ?? String(data.threshold)
  const n = Number(shown)
  const valid = Number.isInteger(n) && n >= 1 && n <= 10000
  const submit = (e: FormEvent) => { e.preventDefault(); if (valid && n !== data.threshold) save.mutate(n) }
  return (
    <form onSubmit={submit} className="grid gap-1.5 border-t border-gray-400 pt-4" id="expert-threshold">
      <Label htmlFor="expert-threshold-value">{t("members.expert.threshold")}</Label>
      <div className="flex flex-wrap items-center gap-2">
        <Input id="expert-threshold-value" type="number" min={1} max={10000} inputMode="numeric" value={shown}
               onChange={(e) => setValue(e.target.value)} className="h-8 w-24 tabular-nums" aria-invalid={!valid || undefined} />
        <Button type="submit" size="sm" variant="outline" disabled={!valid || n === data.threshold || save.isPending}>
          {save.isPending && <Loader2 className="animate-spin" aria-hidden />} {t("members.expert.threshold.save")}
        </Button>
      </div>
      <p className="text-label-12 text-gray-900">{t("members.expert.threshold.hint")}</p>
    </form>
  )
}
