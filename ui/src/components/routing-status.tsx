import { CheckChip } from "@/components/status-chip"
import { useT, type MessageKey } from "@/i18n"
import type { RoutingStatus } from "@/lib/api"

/** Grade routing on the Status page's model card: the internal model with its state, the
    highest grade the external model may see, and what is misconfigured. Rendered only when the
    status payload has a `routing` block (routing on, or an internal model configured). */
export function RoutingRows({ routing }: { routing: RoutingStatus }) {
  const t = useT()
  const { internal } = routing
  return (
    <div className="mt-3 grid min-w-0 gap-3 border-t pt-3 text-sm" id="status-routing">
      <dl className="grid min-w-0 gap-2 sm:grid-cols-2">
        <div className="min-w-0" data-routing="internal">
          <dt className="text-xs text-muted-foreground">{t("status.routing.internal")}</dt>
          <dd className="flex flex-wrap items-center gap-2">
            {internal.model ? (
              <>
                <span className="font-medium break-all">{internal.model}</span>
                <CheckChip status={internal.ok ? "ok" : "error"}
                           label={t(internal.ok ? "status.routing.internal.ready" : "status.routing.internal.notReady")} />
              </>
            ) : <span className="text-muted-foreground">{t("status.routing.internal.none")}</span>}
          </dd>
          {internal.model && internal.detail && (
            <dd className="mt-0.5 text-xs break-all text-muted-foreground">{internal.detail}</dd>
          )}
        </div>
        <div className="min-w-0" data-routing="limit">
          <dt className="text-xs text-muted-foreground">{t("status.routing.limit")}</dt>
          <dd className="font-medium">
            {routing.enabled && routing.ceiling ? t(`grade.${routing.ceiling}` as MessageKey) : t("status.routing.limit.off")}
          </dd>
        </div>
      </dl>
      {routing.warnings.map((code) => (
        <p key={code} className="rounded-md border border-amber-400 bg-amber-100 p-3 text-xs" role="status" data-routing-warning={code}>
          {t(`status.routing.warn.${code}` as MessageKey)}
        </p>
      ))}
    </div>
  )
}
