/** What the tools have in common in which a model does what you ask for in a chat. */
import { shortName } from "./chat-models"

export type AgentSettings = {
  provider: "local" | "anthropic" | "openrouter"
  model: string
  effort: "low" | "medium" | "high" | "xhigh" | "max"
  /** Whether the model can see pictures */
  sees: boolean
  /** After how many answers of the model a request ends */
  steps: number
}
export type AgentStep = { kind: string; text: string; output?: string; ok?: boolean; image?: string }
export type AgentEntry = {
  id: string
  role: "user" | "assistant"
  text: string
  time: number
  /** Something that was done, not said */
  note?: boolean
  images?: string[]
  /** The names of the other files that came with it */
  files?: string[]
  steps?: AgentStep[]
  error?: string | null
  model?: string
  tokens?: { input: number; output: number }
}
export type AgentRun = { state: "idle" | "waiting" | "running"; message: string; text: string; progress: { step: number; total: number }; steps: AgentStep[]; error: string | null }

/** Who does the work, in a few words. */
export const worker = ({ provider, model }: AgentSettings) => (provider === "local" ? shortName(model) : model) || { local: "Qwen Chat", anthropic: "Anthropic", openrouter: "OpenRouter" }[provider]

/** 1234567 -> "1.2M" */
export const short = (n: number) => (n < 1000 ? String(n) : n < 1e6 ? `${Math.round(n / 1000)}K` : `${(n / 1e6).toFixed(1)}M`)
