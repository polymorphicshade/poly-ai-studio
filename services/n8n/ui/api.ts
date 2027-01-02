import type { AgentEntry, AgentRun, AgentSettings } from "@/lib/agent"
import { getJson } from "@/lib/api"

export const API = "/api/n8n"

export type Entry = AgentEntry & {
  /** The workflows that it changed */
  workflows?: { id: string; name: string }[]
  /** With it, that can be taken back */
  undo?: string | null
  undone?: boolean
}
export type Chat = { id: string; name: string; on: boolean; settings: AgentSettings; chat: Entry[]; run: AgentRun }
export type Row = { id: string; name: string; on: boolean; state: AgentRun["state"] }

export const load = () => getJson<Row[]>(`${API}/workflows`)
export const workflowUrl = (id: string) => `${API}/workflows/${id}`

/** n8n's page for a workflow. Without one: the page with all of them. */
export const pageOf = (id: string | null) => (id ? `workflow/${id}` : "home/workflows")

/** Which workflow is open in n8n: null for none. ``path`` is what its page says about itself. */
export const workflowAt = (path: string) => {
  const id = /^\/workflow\/([\w-]+)(?:\/|$)/.exec(path)?.[1]
  return id && id !== "new" ? id : null
}

/** What to call a workflow that begins with a request. */
export function nameFor(request: string): string {
  const [line] = request.trim().split("\n")
  const words = line.replace(/^(please |can you |could you )+/i, "").replace(/[.!?:]+$/, "")
  const short = words.length > 48 ? `${words.slice(0, 48).replace(/\s+\S*$/, "")}…` : words
  return short.charAt(0).toUpperCase() + short.slice(1) || "Workflow"
}
