/* Authority · Personal agents (bring your own agent): one pairing card with the setting of
   each client, then the project's active tokens and their usage. Tokens are made, rotated and
   revoked on the Agents page; here they are only read. */

import { useQuery } from "@tanstack/react-query"

import { CopyButton } from "@/components/copy-field"
import { ErrorState } from "@/components/empty-state"
import { ProjectLink as Link } from "@/components/project-link"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { keys } from "@/hooks/queries"
import { fmtNumber, useT, type MessageKey } from "@/i18n"
import { api } from "@/lib/api"
import { roleLabel, useCan, useRole } from "@/lib/auth"
import { endpoints, snippet, TOKEN_PLACEHOLDER, tokenScope, type Endpoints } from "@/lib/connect"
import { ago } from "@/lib/ops"
import { useProject } from "@/lib/project"

const USAGE_DAYS = 30

/** Client names are product names: the same in every language. */
const CLIENTS = [
  { id: "claudeCode", name: "Claude Code" },
  { id: "codex", name: "Codex" },
  { id: "cursor", name: "Cursor" },
  { id: "antigravity", name: "Antigravity" },
  { id: "cli", name: "onto CLI" },
] as const
type ClientId = (typeof CLIENTS)[number]["id"]

/** The setting that pairs client *id* with this project's MCP endpoint (or, for the CLI, the
    service itself). The token is always the placeholder: a raw token is shown only once, on
    the Agents page. */
function pairingSnippet(id: ClientId, ep: Endpoints, origin: string, project?: string | null): string {
  const server = ep.server ?? "ontology"
  const bearer = `Bearer ${TOKEN_PLACEHOLDER}`
  if (id === "claudeCode") return snippet("claudeCode", ep, TOKEN_PLACEHOLDER)
  if (id === "codex") {
    return `[mcp_servers.${server}]\nurl = "${ep.mcp}"\nbearer_token_env_var = "ONTOLOGY_TOKEN"`
  }
  if (id === "cursor") {
    return JSON.stringify({ mcpServers: { [server]: { url: ep.mcp, headers: { Authorization: bearer } } } }, null, 2)
  }
  if (id === "antigravity") {
    return JSON.stringify({ mcpServers: { [server]: { serverUrl: ep.mcp, headers: { Authorization: bearer } } } }, null, 2)
  }
  const base = origin.replace(/\/+$/, "")
  return [
    `onto login --server ${base}${project ? ` --project ${project}` : ""} --token-stdin`,
    `onto verify "<claim>" --json`,
  ].join("\n")
}

const SECTION = "rounded-lg bg-background-100 shadow-border"

function Pairing() {
  const t = useT()
  const slug = useProject()?.slug
  const tools = useQuery({ queryKey: keys.agentTools, queryFn: api.agent.tools, staleTime: Infinity })
  const origin = window.location.origin
  // the paths are fixed (web/agent_api.py); the answer only confirms them
  const ep = endpoints(origin, tools.data ?? { mcp_path: "/mcp", rest_base: "/agent/v1" }, slug)
  return (
    <section aria-labelledby="authority-pair" id="authority-pair-card" className={`${SECTION} space-y-4 p-6`}>
      <h2 id="authority-pair" className="text-heading-16">{t("authority.agents.pair")}</h2>
      <Tabs defaultValue="claudeCode" className="gap-4">
        <div className="no-scrollbar overflow-x-auto">
          <TabsList variant="line" aria-label={t("authority.agents.clients")} className="w-full justify-start gap-4">
            {CLIENTS.map((c) => (
              <TabsTrigger key={c.id} value={c.id} data-client={c.id} className="flex-none px-0">{c.name}</TabsTrigger>
            ))}
          </TabsList>
        </div>
        {CLIENTS.map((c) => {
          const text = pairingSnippet(c.id, ep, origin, slug)
          return (
            <TabsContent key={c.id} value={c.id} className="space-y-3">
              <div className="flex items-center justify-between gap-3">
                <p className="text-copy-13 text-gray-900">{t(`authority.agents.hint.${c.id}` as MessageKey)}</p>
                <CopyButton text={text} what={t("authority.agents.snippet", { client: c.name })} />
              </div>
              <pre data-pairing={c.id}
                   className="overflow-x-auto rounded-md border border-gray-400 bg-background-200 p-4 text-label-13-mono whitespace-pre text-gray-1000">
                {text}
              </pre>
            </TabsContent>
          )
        })}
      </Tabs>
      <p className="text-copy-13 text-gray-900">
        {t("authority.agents.token", { placeholder: TOKEN_PLACEHOLDER })}{" "}
        <Link to="/connect" id="authority-manage-tokens" className="text-gray-1000 underline underline-offset-4">
          {t("authority.agents.manage")}
        </Link>
      </p>
    </section>
  )
}

function ActiveTokens() {
  const t = useT()
  const tokens = useQuery({ queryKey: keys.agentTokens, queryFn: api.agent.tokens })
  const usage = useQuery({ queryKey: keys.agentUsage, queryFn: () => api.agent.usage(USAGE_DAYS) })
  const active = (tokens.data ?? []).filter((x) => x.status === "active")
  const calls = new Map((usage.data?.by_token ?? []).map((u) => [u.token_id, u.calls]))
  const u = usage.data
  const stats: [string, string][] = [
    [t("authority.agents.usage.tokens"), tokens.data ? fmtNumber(active.length) : "—"],
    [t("authority.agents.usage.calls"), u ? fmtNumber(u.total) : "—"],
    [t("authority.agents.usage.ok"), u && u.total ? `${Math.round((u.ok / u.total) * 100)}%` : "—"],
  ]
  return (
    <section aria-labelledby="authority-tokens" id="authority-tokens-card" className={SECTION}>
      <div className="space-y-4 p-6">
        <h2 id="authority-tokens" className="text-heading-16">{t("authority.agents.active")}</h2>
        <dl aria-label={t("authority.agents.usage", { days: USAGE_DAYS })} id="authority-usage"
            className="grid grid-cols-3 divide-x divide-gray-400">
          {stats.map(([label, value], i) => (
            <div key={label} className={i === 0 ? "pr-6" : "px-6"}>
              <dt className="text-label-12 text-gray-900">{label}</dt>
              <dd className="mt-1 text-heading-24 tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
        <p className="text-label-12 text-gray-900">{t("authority.agents.usage", { days: USAGE_DAYS })}</p>
      </div>
      {tokens.error ? <div className="px-6 pb-6"><ErrorState error={tokens.error} onRetry={() => tokens.refetch()} /></div>
        : !tokens.data ? <div className="px-6 pb-6"><Skeleton className="h-12" /></div>
        : !active.length ? (
          <div className="space-y-1 border-t border-gray-400 px-6 py-8 text-center" id="authority-no-tokens">
            <p className="text-heading-16">{t("authority.agents.none")}</p>
            <p className="text-copy-14 text-gray-900">{t("authority.agents.none.hint")}</p>
          </div>
        ) : (
          <ul id="authority-token-list" className="divide-y divide-gray-400 border-t border-gray-400">
            {active.map((tok) => (
              <li key={tok.id} data-token={tok.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-6 py-3">
                <span className="min-w-0 flex-1 truncate text-label-14 font-medium text-gray-1000">{tok.name || tok.id}</span>
                <span className="text-label-12-mono text-gray-900">{tok.id}</span>
                <span className="text-label-12 text-gray-900">{t(`connect.scope.${tokenScope(tok)}` as MessageKey)}</span>
                <span className="text-label-12 text-gray-900 tabular-nums">
                  {tok.last_used_at ? t("authority.agents.lastUsed", { ago: ago(tok.last_used_at) }) : t("authority.agents.neverUsed")}
                  {calls.get(tok.id) ? ` · ${fmtNumber(calls.get(tok.id)!)}` : ""}
                </span>
              </li>
            ))}
          </ul>
        )}
    </section>
  )
}

export function AuthorityAgents() {
  const t = useT()
  const manage = useCan("agent.tokens")
  const role = useRole()
  return (
    <>
      <Pairing />
      {manage ? <ActiveTokens /> : (
        <p role="note" id="authority-agents-denied" className="text-copy-14 text-gray-900">
          {t("authority.agents.denied", { role: roleLabel(role) })}
        </p>
      )}
    </>
  )
}
