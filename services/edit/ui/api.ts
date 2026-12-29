import { getJson } from "@/lib/api"
import type { Status } from "@/lib/jobs"
import type { Timeline, Title } from "./timeline"

export const API = "/api/edit"

export type QualityName = "draft" | "fast" | "best"
/** What a changed video was made from, and how. */
export type Change = {
  /** The id of the video, and where the part begins in it */
  source: string
  start: number
  seconds: number
  prompt: string
  references: string[]
  quality: QualityName
  size: 640 | 848
  fps: 16 | 24
  seed: number
  steps: number
  strength: number
  reference_strength: number
  refine: boolean
  trial: boolean
  clip: string | null
}
/** A file of the project. ``pictures``: how many are next to each other in what the timeline shows of it. */
export type Item = { id: string; kind: "video" | "image" | "audio"; name: string; created: number; duration: number; width?: number; height?: number; fps?: number; audio: boolean; pictures: number; change: Change | null }
export type Export = { id: string; file: string; created: number; width: number; height: number; fps: number; seconds: number; size: number }
export type Job = {
  id: string
  kind: "change" | "export"
  status: Status
  message: string
  error: string | null
  progress: { step: number; total: number }
  preview: string | null
  started: number | null
  created: number
  result: string | null
  params: Partial<Change>
}
export type Project = {
  id: string
  name: string
  media: Item[]
  timeline: Timeline
  exports: Export[]
  /** Of the finished video */
  canvas: { width: number; height: number; fps: number }
  jobs: Job[]
}
export type Row = { id: string; name: string; updated: number; clips: number; exports: number; working: boolean }
export type Quality = { id: QualityName; label: string; description: string; steps: number; guided: boolean; download_gb: number }
export type Options = { qualities: Quality[]; most_frames: number; trial_seconds: number; qwen_chat: boolean }

export const load = () => getJson<Row[]>(`${API}/projects`)
export const projectUrl = (id: string) => `${API}/projects/${id}`
export const mediaUrl = (project: string, id: string) => `${projectUrl(project)}/media/${id}`
export const lookUrl = (project: string, id: string) => `${mediaUrl(project, id)}/look`
export const exportUrl = (project: string, id: string) => `${projectUrl(project)}/exports/${id}`
export const isWorking = (job: Job) => job.status === "queued" || job.status === "running"

/** The title as a picture, as it will be in the finished video. */
export function titleUrl({ text, position, size, colour, style }: Title, canvas: Project["canvas"]): string {
  const small = Math.min(1, 1280 / Math.max(canvas.width, canvas.height))
  const how = { text, position, size: String(size), colour, style, width: String(Math.max(16, Math.round(canvas.width * small))), height: String(Math.max(16, Math.round(canvas.height * small))) }
  return `${API}/title?${new URLSearchParams(how)}`
}
