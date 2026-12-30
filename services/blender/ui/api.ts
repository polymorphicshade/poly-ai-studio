import { getJson } from "@/lib/api"
import { shortName } from "@/lib/chat-models"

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
  /** The names of the models that came with it */
  files?: string[]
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

/** The Blender that you can see and use */
export type Desktop = {
  /** Why there is none, if so */
  problem: string | null
  running: boolean
  starting: boolean
  busy: boolean
  /** The project that is open in it */
  project: string
  /** There is something that isn't a version yet */
  changed: boolean
  saving: boolean
  /** Where AI Studio is over https. 0: nowhere */
  https_port: number
}

export const MAX_IMAGES = 4
export const MAX_FILES = 4

export const load = () => getJson<Row[]>(`${API}/projects`)
export const projectUrl = (id: string) => `${API}/projects/${id}`
export const imageUrl = (project: string, name: string) => `${projectUrl(project)}/images/${name}`
export const versionUrl = (project: string, version: string) => `${projectUrl(project)}/versions/${version}`

/** Who does the work, in a few words. */
export const worker = ({ provider, model }: Settings) => (provider === "local" ? shortName(model) : model) || { local: "Qwen Chat", anthropic: "Anthropic", openrouter: "OpenRouter" }[provider]

/** What there is to see of Blender for a project: it, a way to open it, another project, or the reason why browsers don't show it. */
export const desktopView = ({ running, project }: Desktop, id: string, secure: boolean) => (!secure ? "insecure" : running && project === id ? "open" : running && project ? "other" : "closed")

/** The same page over https. */
export const secureUrl = ({ hostname, hash }: { hostname: string; hash: string }, port: number) => `https://${hostname}${port === 443 ? "" : `:${port}`}/${hash}`

const ending = (name: string) => name.slice(name.lastIndexOf(".") + 1).toLowerCase()
export const isBlend = ({ name }: { name: string }) => ending(name) === "blend"

/** What was picked or dropped: pictures to go by, models that Blender can read, and what is of no use. */
export function sorted<T extends { name: string; type: string }>(files: T[], reads: string[]) {
  const pictures: T[] = [], models: T[] = [], others: T[] = []
  for (const file of files) (reads.includes(ending(file.name)) ? models : file.type.startsWith("image/") ? pictures : others).push(file)
  return { pictures, models, others }
}

/** With more models. There can only be one .blend, because it takes the place of the scene: the last one counts. */
export function withModels<T extends { name: string }>(now: T[], more: T[]): T[] {
  const all = [...now, ...more], blend = all.findLast(isBlend)
  return all.filter((file) => file === blend || !isBlend(file)).slice(0, MAX_FILES)
}

/** 1234567 -> "1.2M" */
export const short = (n: number) => (n < 1000 ? String(n) : n < 1e6 ? `${Math.round(n / 1000)}K` : `${(n / 1e6).toFixed(1)}M`)

/** The version to show: the one that was picked, for as long as it is there, or the newest. */
export const shownVersion = (versions: Version[], picked: string | null): Version | undefined => versions.find((v) => v.id === picked) ?? versions[0]
