import { getJson } from "@/lib/api"

export const API = "/api/blender"

export type Settings = {
  provider: "local" | "anthropic" | "openrouter"
  model: string
  effort: "low" | "medium" | "high" | "xhigh" | "max"
  /** Whether the model can see pictures */
  sees: boolean
  /** After how many answers of the model a request ends */
  steps: number
}
export type Step = { kind: "say" | "python" | "look"; text: string; code?: string; output?: string; ok?: boolean; image?: string }
export type Entry = {
  id: string
  role: "user" | "assistant"
  text: string
  time: number
  images?: string[]
  steps?: Step[]
  /** The version it became. On something from the user: what they did themselves */
  version?: string | null
  error?: string | null
  model?: string
  tokens?: { input: number; output: number }
}
export type Version = { id: string; time: number; title: string; text: string }
export type Run = { state: "idle" | "waiting" | "running"; message: string; text: string; progress: { step: number; total: number }; steps: Step[]; error: string | null }
export type Project = { id: string; name: string; updated: number; settings: Settings; chat: Entry[]; versions: Version[]; run: Run }
export type Row = { id: string; name: string; updated: number; state: Run["state"] }
export type Options = { problem: string | null; formats: { id: string; name: string }[]; reads: string[] }

export const MAX_IMAGES = 4

export const load = () => getJson<Row[]>(`${API}/projects`)
export const projectUrl = (id: string) => `${API}/projects/${id}`
export const imageUrl = (project: string, name: string) => `${projectUrl(project)}/images/${name}`
export const versionUrl = (project: string, version: string) => `${projectUrl(project)}/versions/${version}`

/** Who does the work, in a few words. */
export const worker = ({ provider, model }: Settings) => model || { local: "Qwen Chat", anthropic: "Anthropic", openrouter: "OpenRouter" }[provider]

/** 1234567 -> "1.2M" */
export const short = (n: number) => (n < 1000 ? String(n) : n < 1e6 ? `${Math.round(n / 1000)}K` : `${(n / 1e6).toFixed(1)}M`)

/** The version to show: the one that was picked, for as long as it is there, or the newest. */
export const shownVersion = (versions: Version[], picked: string | null): Version | undefined => versions.find((v) => v.id === picked) ?? versions[0]
