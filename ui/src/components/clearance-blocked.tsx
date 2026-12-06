import { Lock } from "lucide-react"

import { EmptyState } from "@/components/empty-state"
import { useT } from "@/i18n"
import { useClearanceSentence } from "@/lib/clearance"

/** The one blocked state of every content page of a locked project (no request is sent). */
export function ClearanceBlocked() {
  const t = useT()
  const text = useClearanceSentence("clearance.blocked.text")
  return (
    <div id="clearance-blocked" role="status">
      <EmptyState icon={Lock} title={t("clearance.blocked.title")} hint={text} />
    </div>
  )
}
