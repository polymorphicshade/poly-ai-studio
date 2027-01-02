import { form, getJson, send } from "@/lib/api"
import { shortName } from "@/lib/chat-models"

export const API = "/api/code"

export type Cli = "claude" | "opencode" | "shell"
export type Provider = "own" | "local" | "anthropic" | "openrouter"
export type Setup = {
  cli: Cli
  provider: Provider
  model: string
  /** How much the model can hold, in tokens, if it is known */
  context: number | null
  auto_approve: boolean
  /** It only reaches its model. Not with provider own: see signsIn */
  offline: boolean
  git_name: string
  git_email: string
}
export type State = "running" | "restarting" | "stopped"
export type Instance = { id: string; name: string; created: number; work: string; home: string; clone: string; /** The one it works on, if it belongs to the Godot tab */ game: string | null; /** The project of the Reverse Engineer tab, if it belongs to one */ reverse: string | null; setup: Setup; state: State }
export type NewInstance = Setup & { name: string; work: string | null; home: string; clone: string }
/** ``problem``: why nothing can be started, if so, and the other two the same for games and for reverse engineering */
export type Options = { problem: string | null; game_problem: string | null; reverse_problem: string | null; folders: { homes: string[]; work: string[] }; local_context: number }

export const CLIS: Record<Cli, string> = { claude: "Claude Code", opencode: "OpenCode", shell: "Shell" }
export const PROVIDERS: Record<Provider, string> = { local: "Qwen Chat, on this machine", anthropic: "Anthropic, with the key in the settings", openrouter: "OpenRouter, with the key in the settings", own: "Sign in inside of it" }

export const SETUP: Setup = { cli: "claude", provider: "local", model: "", context: null, auto_approve: false, offline: false, git_name: "", git_email: "" }

export const loadAll = () => getJson<Instance[]>(`${API}/instances`)
/** Those of games and of reverse engineering are in the tabs for that. */
export const load = async () => (await loadAll()).filter((i) => !isElsewhere(i))
export const isElsewhere = (instance: Instance) => !!(instance.game || instance.reverse)
export const instanceUrl = (id: string) => `${API}/instances/${id}`

/** What an agent can be given at once: see the service's app.py. */
export const FILES = { most: 20, largest: 500 * 2 ** 20 }

/** Puts files where the agent finds them. Returns what they are called there. */
export const attach = async (id: string, files: File[]) => (files.length ? (await send<{ name: string }[]>("POST", `${instanceUrl(id)}/attachments`, form({ files }))).map((f) => f.name) : [])

/** Whether it needs the internet for that. */
export const signsIn = ({ cli, provider }: Setup) => cli !== "shell" && provider === "own"
export const isOffline = (setup: Setup) => setup.offline && !signsIn(setup)

/** A name for a new instance that no other one has. */
export function freeName(cli: Cli, instances: { name: string }[]): string {
  const taken = new Set(instances.map((i) => i.name))
  for (let n = 1; ; n++) {
    const name = n === 1 ? CLIS[cli] : `${CLIS[cli]} ${n}`
    if (!taken.has(name)) return name
  }
}

/** The colours of the dot that shows a state. */
export const stateDot = (state: State) => (state === "running" ? "bg-success" : state === "restarting" ? "bg-warning" : "border-muted-foreground border")

/** What it runs with, in a few words. */
export function summary({ cli, provider, model }: Setup): string {
  if (cli === "shell") return CLIS.shell
  const from = provider === "local" ? shortName(model) || "Qwen Chat" : model || (provider === "own" ? "" : "Anthropic")
  return [CLIS[cli], from].filter(Boolean).join(" · ")
}

export const terminalUrl = (page: { protocol: string; host: string }, id: string, cols: number, rows: number) =>
  `${page.protocol === "https:" ? "wss" : "ws"}://${page.host}${instanceUrl(id)}/terminal?cols=${cols}&rows=${rows}`

/** The text a program puts on the clipboard (OSC 52: "c;<base64>"), or null if it only asks what is on it. */
export function clipboardText(data: string): string | null {
  const text = data.slice(data.indexOf(";") + 1)
  if (!text || text === "?") return null
  try {
    return new TextDecoder().decode(Uint8Array.from(atob(text), (c) => c.charCodeAt(0)))
  } catch {
    return null
  }
}
