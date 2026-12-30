import { createContext, useContext } from "react"
import { getJson } from "@/lib/api"

export const API = "/api/wan"

export type Value = string | number | boolean | null
export type Limits = { default: Value; min?: number; max?: number; choices?: Value[]; description: string }
export type Options = {
  options: Record<string, Limits>
  modes: Record<string, string>
  retarget: Record<string, string>
  people: Record<string, string>
  masks: Record<string, string>
  face_areas: Record<string, string>
  samplers: Record<string, string>
  steps: { fast: number; normal: number }
  image_to_video: { options: Record<string, Limits>; transparent: Record<string, string>; steps: { fast: number; normal: number } }
  prompt: string
  negative_prompt: string
}
type State = { approx_download_gb: number; downloaded: boolean; loaded: boolean }
export type Variant = State & { name: string; label: string; description: string; /** The model for image to video, in the same size. */ image_to_video: State }
export type AddOn = { name: string; label: string; description: string; size_gb: number; downloaded: boolean }
export type Models = { default: string; loaded: string | null; variants: Variant[]; addons: AddOn[] }
/** A clip in the library. */
export type Motion = { id: string; name: string; duration: number; width: number; height: number; fps: number; audio: boolean; created: number }
export type Job = {
  id: string
  kind: string
  status: "queued" | "running" | "done" | "error" | "cancelled"
  progress: { step: number; total: number }
  message: string
  error: string | null
  started: number | null
  finished: number | null
  seed: number | null
  prompt: string | null
  variant: string | null
  info: { size?: [number, number]; fps?: number; frames?: number; seconds?: number; missing?: number; fitted?: boolean; transparent?: boolean; steps?: number; segments?: number; face?: { frames: number; made_at: number; pixels: number; found?: boolean } | null }
  params: Record<string, unknown>
  videos: { url: string }[]
  extras: Record<string, string>
  preview: string | null
  queue_position: number
}

export type Data = { options: Options; models: Models; loras: { folder: string; loras: string[] }; motions: Motion[]; reload: () => Promise<void> }
export async function load(): Promise<Omit<Data, "reload">> {
  const [options, models, loras, motions] = await Promise.all([
    getJson<Options>(`${API}/options`),
    getJson<Models>(`${API}/models`),
    getJson<Data["loras"]>(`${API}/loras`),
    getJson<Motion[]>(`${API}/motions`),
  ])
  return { options, models, loras, motions }
}

export const DataContext = createContext<Data | null>(null)
export function useData(): Data {
  const data = useContext(DataContext)
  if (!data) throw new Error("No data")
  return data
}

export const isOver = (job: Job) => job.status === "done" || job.status === "error" || job.status === "cancelled"
export const motionUrl = (motion: Motion) => `${API}/motions/${motion.id}/video`
export const thumbnailUrl = (motion: Motion) => `${API}/motions/${motion.id}/thumbnail`
