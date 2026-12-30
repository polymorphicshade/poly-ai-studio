import type { AgentEntry, AgentRun, AgentSettings } from "@/lib/agent"
import { getJson } from "@/lib/api"

export const API = "/api/draw"

export type Entry = AgentEntry & {
  /** The drawings that it changed */
  drawings?: { id: string; name: string }[]
  /** With it, that can be taken back */
  undo?: string | null
  undone?: boolean
}
export type Drawing = { id: string; name: string; settings: AgentSettings; chat: Entry[]; run: AgentRun }
export type Row = { id: string; name: string; state: AgentRun["state"] }

export const load = () => getJson<Row[]>(`${API}/drawings`)
export const drawingUrl = (id: string) => `${API}/drawings/${id}`

/** ExcaliDash's page for a drawing. Without one: the page with all of them. */
export const pageOf = (id: string | null) => (id ? `editor/${id}` : "")

/** Which drawing is open in ExcaliDash: null for none. ``path`` is what its page says about itself. */
export const drawingAt = (path: string) => /^\/editor\/([\w-]+)$/.exec(path)?.[1] ?? null

/** What to call a drawing that begins with a request. */
export function nameFor(request: string): string {
  const [line] = request.trim().split("\n")
  const words = line.replace(/^(please |can you |could you )+/i, "").replace(/[.!?:]+$/, "")
  const short = words.length > 48 ? `${words.slice(0, 48).replace(/\s+\S*$/, "")}…` : words
  return short.charAt(0).toUpperCase() + short.slice(1) || "Drawing"
}
