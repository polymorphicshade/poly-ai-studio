import type { AgentEntry, AgentRun, AgentSettings } from "@/lib/agent"
import { getJson } from "@/lib/api"

export const API = "/api/browser"

export type Chat = { settings: AgentSettings; chat: AgentEntry[]; run: AgentRun }
export type State = {
  /** Why there is none, if so */
  problem: string | null
  running: boolean
  starting: boolean
  /** Where AI Studio is over https. 0: nowhere */
  https_port: number
}
/** ``time``: in seconds. ``done``: it is completely there */
export type Download = { name: string; size: number; time: number; done: boolean }

export const load = () => getJson<State>(`${API}/state`)
export const fileUrl = (name: string) => `${API}/files/${encodeURIComponent(name)}`

/** What there is to see: the browser, a way to open it, or the reason why this page can't show it. */
export const viewOf = ({ running }: State, secure: boolean) => (!secure ? "insecure" : running ? "open" : "closed")

/** The files that have been downloaded since ``before``. Nothing is new to somebody who has just come. */
export const arrived = (before: Download[] | null, now: Download[]) => (before ? now.filter((f) => f.done && !before.some((b) => b.done && b.name === f.name && b.time === f.time)) : [])
