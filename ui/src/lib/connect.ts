/* The Connect page's endpoints and ready-to-copy client settings (MCP and REST for outside
   agents, web/agent_api.py). Pure functions: the page fills them with the real token right
   after creating or rotating one, and with TOKEN_PLACEHOLDER everywhere else. */

import type { AgentToken, AgentTools, TokenScope } from "@/lib/api"

export const TOKEN_PLACEHOLDER = "<TOKEN>"
/** The server name agents see (`claude mcp add ... ontology`). */
export const SERVER_NAME = "ontology"

/** *server*: the MCP server name the snippets suggest (`ontology-<project slug>`). */
export interface Endpoints { mcp: string; rest: string; openapi: string; server?: string }

/** The suggested MCP server name of project *slug*: agents can add one per project. */
export const serverName = (slug?: string | null) => (slug ? `${SERVER_NAME}-${slug}` : SERVER_NAME)

/** Absolute URLs of the agent surfaces, from the page's own origin (the paths are the same for
    every project: a token reads the project it was created in). */
export function endpoints(origin: string, tools: Pick<AgentTools, "mcp_path" | "rest_base">,
                          project?: string | null): Endpoints {
  const base = origin.replace(/\/+$/, "")
  const rest = base + tools.rest_base
  return { mcp: base + tools.mcp_path, rest, openapi: `${rest}/openapi.json`, server: serverName(project) }
}

export type SnippetId = "claudeCode" | "desktop" | "curl" | "cli"
export const SNIPPETS: SnippetId[] = ["claudeCode", "desktop", "curl", "cli"]


/** The client setting *id* for *token* (*query*: the search word of the curl example). */
export function snippet(id: SnippetId, ep: Endpoints, token: string, query = "contract"): string {
  const auth = `Authorization: Bearer ${token}`
  const server = ep.server ?? SERVER_NAME
  if (id === "claudeCode") {
    return `claude mcp add --transport http ${server} ${ep.mcp} --header "${auth}"`
  }
  if (id === "desktop") {
    return JSON.stringify(
      { mcpServers: { [server]: { type: "http", url: ep.mcp, headers: { Authorization: `Bearer ${token}` } } } },
      null, 2)
  }
  if (id === "cli") {
    // the remote `onto` CLI: `--token-stdin` asks for the token at a hidden prompt, so the raw
    // token never sits on a command line or in shell history, not even right after issuing it;
    // `onto verify` then checks a claim over /agent/v1
    const base = ep.rest.replace(/\/agent\/v1$/, "")
    const project = ep.server && ep.server !== SERVER_NAME ? ` --project ${ep.server.slice(SERVER_NAME.length + 1)}` : ""
    return [
      `onto login --server ${base}${project} --token-stdin`,
      "onto whoami",
      `onto verify "${query}" --json`,
    ].join("\n")
  }
  return `curl -H "${auth}" "${ep.rest}/concepts?q=${query}&limit=5"`
}

/** One JSON-RPC `tools/call` on the MCP endpoint with *token*: what an outside agent sends.
    Returns the parsed reply (a JSON-RPC result or error) and the HTTP status. */
export async function callMcpTool(mcpUrl: string, token: string, name: string,
                                  args: Record<string, unknown>): Promise<{ status: number; body: unknown }> {
  const resp = await fetch(mcpUrl, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "application/json, text/event-stream",
               authorization: `Bearer ${token}` },
    body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } }),
  })
  const text = await resp.text()
  let body: unknown = text
  try { body = JSON.parse(text) } catch { /* not JSON: shown as text */ }
  return { status: resp.status, body }
}

/** The broadest scope of a token: read or propose (older services: read). */
export function tokenScope(token: Pick<AgentToken, "scopes">): TokenScope {
  const scopes = token.scopes ?? []
  return scopes.includes("propose") ? "propose" : "read"
}
