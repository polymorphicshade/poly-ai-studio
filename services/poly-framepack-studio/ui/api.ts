import { createContext, useContext } from "react"
import { getJson } from "@/lib/api"

export const API = "/api/framepack"

export type Limits = { default: number; min: number; max: number; description?: string }
export type Options = {
  latent_types: string[]
  caches: string[]
  sequence: { min_images: number; max_images: number }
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
export type Setting = { value: number | boolean | string; min: number | null; max: number | null; description: string }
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
}
export type LastState = { generation_type: string | null; settings: Record<string, unknown>; files: Record<string, string | null> }

/** A video to work on: one of yours, or the result of a job, which stays on the server. */
export type Video = { file: File } | { job: string; url: string; name: string }

export type Data = { options: Options; loras: { folder: string; loras: string[] }; presets: Presets; reload: () => Promise<void> }
export async function load(): Promise<Omit<Data, "reload">> {
  const [options, loras, presets] = await Promise.all([getJson<Options>(`${API}/options`), getJson<Data["loras"]>(`${API}/loras`), getJson<Presets>(`${API}/presets`)])
  return { options, loras, presets }
}

export const DataContext = createContext<Data | null>(null)
export function useData(): Data {
  const data = useContext(DataContext)
  if (!data) throw new Error("No data")
  return data
}

export const isOver = (job: Job) => job.status === "done" || job.status === "error" || job.status === "cancelled"
