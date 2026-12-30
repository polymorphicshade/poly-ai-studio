import type { AgentEntry, AgentRun, AgentSettings } from "@/lib/agent"
import { getJson } from "@/lib/api"

export const API = "/api/pixel-art"

export type Entry = AgentEntry & {
  /** What it made. The name begins with the number of the run */
  runs?: { id: string; name: string }[]
}
export type Project = { id: string; name: string; settings: AgentSettings; chat: Entry[]; run: AgentRun }
export type Row = { id: string; name: string; state: AgentRun["state"] }

export const load = () => getJson<Row[]>(`${API}/projects`)
export const projectUrl = (id: string) => `${API}/projects/${id}`

/** What to call a project that begins with a request. */
export function nameFor(request: string): string {
  const [line] = request.trim().split("\n")
  const words = line.replace(/^(please |can you |could you |make me |make |create |draw )+/i, "").replace(/[.!?:]+$/, "")
  const short = words.length > 40 ? `${words.slice(0, 40).replace(/\s+\S*$/, "")}…` : words
  return short.charAt(0).toUpperCase() + short.slice(1) || "Project"
}
