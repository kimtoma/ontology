/* Connect page: the MCP tool catalogue (`GET /agent/tools`) and a quiet sandbox that runs a
   read tool live. With a pasted token the sandbox sends the real MCP `tools/call` an outside
   agent would send; without one it previews the same question through the signed-in console
   API (search, verify, SPARQL), so nothing is counted against a token. */

import { useMutation } from "@tanstack/react-query"
import { Loader2, Play, Wrench } from "lucide-react"
import { useState, type FormEvent } from "react"

import { CopyButton } from "@/components/copy-field"
import { NativeSelect } from "@/components/native-select"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { fmtNumber, useT, type MessageKey } from "@/i18n"
import { api, errorMessage, type AgentToolSpec, type AgentToolsInfo } from "@/lib/api"
import { callMcpTool } from "@/lib/connect"

type CatalogTool = AgentToolSpec & { scope?: string; rate_weight?: number }

/* The server describes its tools in English (the text an agent reads). The catalogue shows the
   same text in the reader's language for the tools it knows, and the server's for any other. */
const TOOL_DESCRIPTIONS: Record<string, MessageKey> = {
  list_revisions: "connect.tool.list_revisions",
  get_ontology_summary: "connect.tool.get_ontology_summary",
  search_concepts: "connect.tool.search_concepts",
  get_concept: "connect.tool.get_concept",
  verify_claim: "connect.tool.verify_claim",
  sparql_query: "connect.tool.sparql_query",
  list_exports: "connect.tool.list_exports",
  propose_claim: "connect.tool.propose_claim",
  report_conflict: "connect.tool.report_conflict",
}

export function ToolCatalog({ tools }: { tools: AgentToolsInfo }) {
  const t = useT()
  const list = (tools.tools ?? []) as CatalogTool[]
  const write = new Set(tools.write_tools ?? [])
  if (!list.length) return null
  return (
    <Card className="gap-3 py-4" id="connect-tools">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-base"><Wrench className="size-4" aria-hidden /> {t("connect.tools")}</CardTitle>
        <CardDescription>{t("connect.tools.hint", { n: fmtNumber(list.length), protocol: tools.protocol })}</CardDescription>
      </CardHeader>
      <CardContent className="relative overflow-x-auto px-4">
        <table className="w-full min-w-[40rem] border-collapse text-left text-label-13">
          <thead>
            <tr className="text-label-12 text-gray-900">
              <th scope="col" className="border-b border-gray-400 py-2 pr-4 font-normal">{t("connect.tools.col.tool")}</th>
              <th scope="col" className="border-b border-gray-400 py-2 pr-4 font-normal">{t("connect.tools.col.scope")}</th>
              <th scope="col" className="border-b border-gray-400 py-2 pr-4 font-normal">{t("connect.tools.col.effect")}</th>
              <th scope="col" className="border-b border-gray-400 py-2 text-right font-normal">{t("connect.tools.col.weight")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-400">
            {list.map((tool) => {
              const scope = tool.scope ?? (write.has(tool.name) ? "propose" : "read")
              const readOnly = tool.annotations?.readOnlyHint ?? scope === "read"
              const described = Object.hasOwn(TOOL_DESCRIPTIONS, tool.name) ? t(TOOL_DESCRIPTIONS[tool.name]) : tool.description
              return (
                <tr key={tool.name} data-tool={tool.name} data-scope={scope}>
                  <td className="py-3 pr-4 align-top">
                    <code className="font-mono text-label-13-mono text-gray-1000">{tool.name}</code>
                    <p className="mt-1 max-w-[44rem] text-copy-13 text-gray-900" data-tool-description>{described}</p>
                  </td>
                  <td className="py-3 pr-4 align-top whitespace-nowrap text-gray-1000" data-tool-scope>
                    {t(scope === "propose" ? "connect.scope.propose" : "connect.scope.read")}
                  </td>
                  <td className="py-3 pr-4 align-top whitespace-nowrap text-gray-900" data-read-only={readOnly}>
                    {t(readOnly ? "connect.tools.readOnly" : "connect.tools.writes")}
                  </td>
                  <td className="py-3 text-right align-top text-gray-900 tabular-nums" data-tool-weight>
                    {t("connect.tools.weight", { n: fmtNumber(tool.rate_weight ?? 1) })}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </CardContent>
    </Card>
  )
}

const SANDBOX_TOOLS = ["search_concepts", "verify_claim", "sparql_query"] as const
type SandboxTool = typeof SANDBOX_TOOLS[number]

const SAMPLE_SPARQL = "SELECT ?s ?p ?o WHERE { ?s ?p ?o } LIMIT 5"

function argsOf(tool: SandboxTool, input: string): Record<string, unknown> {
  if (tool === "search_concepts") return { query: input, limit: 5 }
  if (tool === "verify_claim") return { statement: input }
  return { query: input, limit: 20 }
}

/** The same question through the signed-in console API (no token, nothing counted). */
function preview(tool: SandboxTool, input: string): Promise<unknown> {
  if (tool === "search_concepts") return api.concepts({ q: input, size: 5 })
  if (tool === "verify_claim") return api.verifyClaim({ statement: input })
  return api.playgroundSparql({ query: input, limit: 20 })
}

export function ToolSandbox({ mcpUrl, tools }: { mcpUrl: string; tools: AgentToolsInfo }) {
  const t = useT()
  const offered = SANDBOX_TOOLS.filter((n) => !tools.tools || tools.tools.some((x) => x.name === n))
  const [tool, setTool] = useState<SandboxTool>(offered[0] ?? "search_concepts")
  const [input, setInput] = useState("")
  const [token, setToken] = useState("")
  const run = useMutation({
    mutationFn: async (v: { tool: SandboxTool; input: string; token: string }) => {
      const started = performance.now()
      const viaMcp = !!v.token
      let body: unknown
      if (viaMcp) {
        // a refused call is an error, not a result: say which refusal it was
        const reply = await callMcpTool(mcpUrl, v.token, v.tool, argsOf(v.tool, v.input))
        if (reply.status === 401) throw new Error(t("connect.sandbox.error.401"))
        if (reply.status === 429) throw new Error(t("connect.sandbox.error.429"))
        if (reply.status < 200 || reply.status >= 300) throw new Error(t("connect.sandbox.error.http", { status: reply.status }))
        body = reply.body
      } else body = await preview(v.tool, v.input)
      return { viaMcp, body, ms: Math.round(performance.now() - started) }
    },
  })
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (input.trim() && !run.isPending) run.mutate({ tool, input: input.trim(), token: token.trim() })
  }
  const json = run.data ? JSON.stringify(run.data.body, null, 2) : ""
  if (!offered.length) return null
  return (
    <Card className="gap-3 py-4" id="connect-sandbox">
      <CardHeader className="px-4">
        <CardTitle className="text-base">{t("connect.sandbox")}</CardTitle>
        <CardDescription>{t("connect.sandbox.hint")}</CardDescription>
      </CardHeader>
      <CardContent className="grid min-w-0 gap-3 px-4">
        <form onSubmit={submit} className="grid gap-3" id="sandbox-form">
          <div className="grid gap-3 sm:grid-cols-[14rem_minmax(0,1fr)]">
            <div className="grid content-start gap-1">
              <label htmlFor="sandbox-tool" className="text-xs font-medium text-muted-foreground">{t("connect.sandbox.tool")}</label>
              <NativeSelect id="sandbox-tool" value={tool} className="h-9 font-mono text-label-13-mono"
                            onChange={(e) => { setTool(e.target.value as SandboxTool); run.reset() }}>
                {offered.map((n) => <option key={n} value={n}>{n}</option>)}
              </NativeSelect>
            </div>
            <div className="grid content-start gap-1">
              <label htmlFor="sandbox-input" className="text-xs font-medium text-muted-foreground">{t(`connect.sandbox.input.${tool}`)}</label>
              {tool === "sparql_query" ? (
                <Textarea id="sandbox-input" value={input} rows={3} spellCheck={false} placeholder={SAMPLE_SPARQL}
                          className="min-h-20 font-mono text-label-13-mono" onChange={(e) => setInput(e.target.value)} />
              ) : (
                <Input id="sandbox-input" value={input} className="h-9" autoComplete="off"
                       placeholder={t(`connect.sandbox.placeholder.${tool}`)} onChange={(e) => setInput(e.target.value)} />
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="grid min-w-0 flex-1 gap-1 sm:max-w-sm">
              <label htmlFor="sandbox-token" className="text-xs font-medium text-muted-foreground">{t("connect.sandbox.token")}</label>
              <Input id="sandbox-token" type="password" value={token} className="h-9 font-mono" autoComplete="off"
                     placeholder="aok_…" aria-describedby="sandbox-token-hint" onChange={(e) => setToken(e.target.value)} />
            </div>
            <Button type="submit" size="sm" disabled={!input.trim() || run.isPending} id="btn-sandbox-run">
              {run.isPending ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />} {t("connect.sandbox.run")}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground" id="sandbox-token-hint">{t("connect.sandbox.token.hint")}</p>
        </form>
        {run.isError && <p role="alert" className="text-sm break-words text-destructive" id="sandbox-error">{errorMessage(run.error)}</p>}
        {run.data && !run.isPending && (
          <div className="grid min-w-0 grid-cols-1 gap-2" data-via={run.data.viaMcp ? "mcp" : "console"} id="sandbox-result">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-muted-foreground tabular-nums">
                {t(run.data.viaMcp ? "connect.sandbox.via.mcp" : "connect.sandbox.via.console")} · {fmtNumber(run.data.ms)} ms
              </p>
              <CopyButton text={json} what="JSON" />
            </div>
            <pre className="max-h-96 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-label-12-mono leading-relaxed whitespace-pre-wrap break-all"
                 id="sandbox-json">{json}</pre>
          </div>
        )}
      </CardContent>
    </Card>
  )
}
