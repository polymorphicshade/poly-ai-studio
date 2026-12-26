import type { Person } from "@services/qwen-image/ui/api"
import { getJson } from "@/lib/api"

export const API = "/api/animation"

export type Settings = {
  retarget: "off" | "fit" | "bones"
  keep_inside: boolean
  hands: boolean
  face: boolean
  loop: boolean
  face_again: boolean
  face_hair: boolean
  face_video: boolean
  aspect: "avatar" | "video" | "16:9" | "9:16" | "4:3" | "3:4" | "1:1"
  description: string
  background: "avatar" | "plain" | "described"
  background_text: string
  picture_size: 768 | 1024 | 1328
  strength: number
  consistent: boolean
  picture_steps: number | null
  picture_cfg: number
  negative_prompt: string
  picture_model: string
  seed: number | null
  prompt: string
  timing: "video" | "even"
  speed: number
  part_seconds: number
  interpolation: "none" | "2x" | "4x"
  video_size: number
  hold: number
  chain: boolean
  video_steps: number | null
}
export type Stage = "poses" | "pictures" | "video"
export type Run = {
  /** waiting: another project is being worked on */
  state: "idle" | "waiting" | "running"
  stage: Stage | null
  frame: string | null
  done: number
  count: number
  message: string
  progress: { step: number; total: number }
  preview: string | null
  error: string | null
}
export type Frame = {
  id: string
  time: number
  prompt: string
  seed: number
  /** Whether a pose was searched for. Without one after that, nobody was found. */
  looked: boolean
  pose: Person | null
  edited: boolean
  picture: { version: string; own: boolean; stale: boolean; seed: number | null } | null
}
export type Video = { id: string; file: string; created: number; seconds: number; seed: number; prompt: string; frames: number; loop: boolean }
export type Avatar = { version: string; width: number; height: number; looked: boolean; pose: Person | null; edited: boolean }
export type Motion = { version: string; name: string; width: number; height: number; fps: number; duration: number; thumbnails: number[] }
export type Project = {
  id: string
  name: string
  updated: number
  settings: Settings
  avatar: Avatar | null
  /** Of the face alone, if there is one */
  face: { version: string; width: number; height: number } | null
  motion: Motion | null
  frames: Frame[]
  size: { width: number; height: number } | null
  fitted: boolean
  timing: { seconds: number[]; speed: number; length: number } | null
  videos: Video[]
  run: Run
}
export type Row = { id: string; name: string; updated: number; avatar: string | null; frames: number; videos: number; state: Run["state"] }

export const MAX_FRAMES = 10

export const load = () => getJson<Row[]>(`${API}/projects`)
export const projectUrl = (id: string) => `${API}/projects/${id}`
export const avatarUrl = (project: Project) => (project.avatar ? `${projectUrl(project.id)}/avatar?${project.avatar.version}` : undefined)
export const faceUrl = (project: Project) => (project.face ? `${projectUrl(project.id)}/face?${project.face.version}` : undefined)
export const motionUrl = (project: Project) => (project.motion ? `${projectUrl(project.id)}/motion?${project.motion.version}` : undefined)
export const thumbnailUrl = (project: Project, index: number) => `${projectUrl(project.id)}/motion/thumbnails/${index}?${project.motion?.version}`
export const frameUrl = (project: Project, frame: Frame) => `${projectUrl(project.id)}/frames/${frame.id}/image`
export const pictureUrl = (project: Project, frame: Frame) => (frame.picture ? `${projectUrl(project.id)}/frames/${frame.id}/picture?${frame.picture.version}` : undefined)
export const videoUrl = (project: Project, video: Video) => `${projectUrl(project.id)}/videos/${video.id}`

/** What a run is doing, in words. */
export function doing(run: Run, frames: Frame[]): string {
  if (run.state === "waiting") return "Waiting for another project"
  const number = frames.findIndex((f) => f.id === run.frame) + 1
  const of = run.count > 1 ? ` (${Math.min(run.done + 1, run.count)} of ${run.count})` : ""
  if (run.stage === "poses") return `${number ? `Finding the pose in key frame ${number}` : "Finding the pose of the character"}${of}`
  if (run.stage === "pictures") return `Making key picture ${number || ""}${of}`
  if (run.stage === "video") return "Making the video"
  return "Starting"
}

/** The thumbnail that is closest to a time. */
export const nearest = (times: number[], time: number) => times.reduce((best, t, i) => (Math.abs(t - time) < Math.abs(times[best] - time) ? i : best), 0)
