import { createContext, useContext } from "react"
import { getJson } from "@/lib/api"

export const API = "/api/framepack"

export type Limits = { default: number; min: number; max: number; description?: string }
export type AxisKind = "choice" | "text" | "number"
export type Options = {
  latent_types: string[]
  caches: string[]
  sequence: { min_images: number; max_images: number }
  randomize: { min_images: number; max_images: number } & Record<"total_seconds" | "min_seconds" | "max_seconds" | "stay" | "free", Limits>
  plot: { axes: Record<string, { label: string; kind: AxisKind; example: string | string[] }>; max_videos: number }
  options: Record<string, Limits>
  postprocess: {
    upscale_models: Record<string, { scale: number; description: string }>
    tile_sizes: number[]
    interpolation: string[]
    loop_types: string[]
    export_formats: string[]
    filters: Record<string, Limits>
    filter_presets: Record<string, Record<string, number>>
  }
}
export type Presets = Record<string, string[]>
export type Operation = { op: string } & Record<string, unknown>
export type Setting = { value: number | boolean | string; default: number | boolean | string | null; min: number | null; max: number | null; choices: string[] | null; description: string }
export type Job = {
  id: string
  kind: string
  model_type?: string | null
  status: "queued" | "running" | "done" | "error" | "cancelled"
  progress: { step: number; total: number }
  message: string | null
  error: string | null
  started: number | null
  finished: number | null
  seed?: number | null
  prompt?: string | null
  queue_position: number
  params: Record<string, unknown>
  videos: { url: string; final?: boolean; format?: string }[]
  files?: { metadata?: string; image?: string }
  preview?: string | null
  children?: string[] // of a plot: the addresses of its videos
  parent?: string | null // the plot it is a part of, and its place in it
  cell?: string | null
  info?: { temporary?: boolean; failed?: string[]; frames?: string; count?: number }
  log?: string[]
}
/** How a video was made. */
export type State = { generation_type: string | null; settings: Record<string, unknown> }
export type LastState = State & { files: Record<string, string | null> }
export type Output = {
  id: string
  name: string
  kind: string
  created: number
  size: number
  format: string
  prompt: string | null
  seed: number | null
  model_type: string | null
  url: string
  thumbnail: string
  last_frame: string
  info: string | null
}

/** A video on the server: the result of a job, or an earlier one. The API takes its ID as a source. */
export type ServerVideo = { job: string; url: string; name: string; lastFrame: string; seed?: number | null; settings?: () => Promise<State> }
/** A video to work on. */
export type Video = { file: File } | ServerVideo

export type Data = {
  options: Options
  loras: { folder: string; loras: string[] }
  presets: Presets
  settings: Record<string, Setting>
  workflows: Record<string, Operation[]>
  reload: () => Promise<void>
}
export async function load(): Promise<Omit<Data, "reload">> {
  const [options, loras, presets, settings, workflows] = await Promise.all([
    getJson<Options>(`${API}/options`),
    getJson<Data["loras"]>(`${API}/loras`),
    getJson<Presets>(`${API}/presets`),
    getJson<Data["settings"]>(`${API}/settings`),
    getJson<Data["workflows"]>(`${API}/workflows`),
  ])
  return { options, loras, presets, settings, workflows }
}

export const DataContext = createContext<Data | null>(null)
export function useData(): Data {
  const data = useContext(DataContext)
  if (!data) throw new Error("No data")
  return data
}

export const isOver = (job: Job) => job.status === "done" || job.status === "error" || job.status === "cancelled"
/** Post-processing jobs aren't in the queue of the generations. */
export const isGeneration = (job: Job) => !job.id.startsWith("pp-")
