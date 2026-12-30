import { getJson } from "@/lib/api"
import type { Settings as Builder } from "@services/blender/ui/api"
import type { Setup } from "@services/code/ui/api"

export const API = "/api/godot"

export type Platform = "web" | "windows" | "linux" | "macos"
export type Row = { id: string; name: string; created: number; updated: number; /** An instance of the Code service */ agent: string | null; published: boolean }
export type Version = { id: string; time: number; title: string; text: string; picture: boolean }
export type Model = { slug: string; name: string; description: string; /** Its project in the 3D tab */ project: string | null; state: "building" | "ready" | "failed"; error: string | null; updated: number; file: string }
export type Build = {
  id: string
  platform: Platform
  /** null: it was made of something that wasn't a version */
  version: string | null
  time: number
  state: "waiting" | "running" | "ready" | "failed"
  size: number
  error: string | null
  /** What Godot complained about, although it did export the game */
  errors: string
  log: string
  /** Where it can be played, under API */
  url: string | null
}
export type Game = Omit<Row, "published"> & {
  assets: Partial<Builder>
  /** There is something that isn't a version yet */
  changed: boolean
  versions: Version[]
  models: Model[]
  builds: Build[]
  link: { url: string; build: string; time: number } | null
}
export type Options = { problem: string | null; platforms: { id: Platform; name: string }[] }
export type NewGame = { name: string; description: string; agent: Setup & { home: string }; /** false: it waits for files */ start: boolean }

export const load = () => getJson<Row[]>(`${API}/games`)
export const gameUrl = (id: string) => `${API}/games/${id}`
export const versionUrl = (game: string, version: string) => `${gameUrl(game)}/versions/${version}`

export const isBusy = (build: Build) => build.state === "waiting" || build.state === "running"

/** Whether something is going on that ends by itself, so it's worth looking often. */
export const isWorking = (game: Game) => game.builds.some(isBusy) || game.models.some((m) => m.state === "building")

/** The newest build for a platform: of a version, or of anything. They are sorted by time. */
export const newest = (builds: Build[], platform: Platform, version?: string) => builds.find((b) => b.platform === platform && (version === undefined || b.version === version))

/** The address of a shared game, to send to others. */
export const shareUrl = (page: { origin: string }, link: { url: string }) => `${page.origin}${API}/${link.url}`

/** What to tell the agent about an export that failed. Its terminal takes one message, so it isn't too long. */
export function complaint(build: Pick<Build, "error" | "errors" | "platform">): string {
  const text = (build.error || build.errors).trim()
  return `Exporting the game for ${build.platform} shows these errors. Find out why, and fix them:\n\n${text.length > 4000 ? `${text.slice(0, 4000)}\n…` : text}`
}

/** The settings of the Blender service, with its usual ones for what isn't set. */
export const builder = (assets: Partial<Builder>): Builder => ({ provider: "local", model: "", effort: "medium", sees: true, steps: 40, ...assets })
