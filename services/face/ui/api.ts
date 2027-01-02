import { getJson } from "@/lib/api"

export const API = "/api/face"

export type Settings = {
  start: number
  end: number | null
  person: "largest" | "left" | "right"
  area: "face" | "head"
  margin: number
  colour: boolean
  expressions: boolean
  smooth: number
  relight: boolean
  relight_strength: number
  prompt: string
  resolution: "480p" | "720p"
  share: number
  fast: boolean
  steps: number | null
  guidance: number
  negative_prompt: string
  segment_frames: number
  context_frames: 1 | 5
  model: string
  loras: Record<string, number>
  seed: number | null
}
export type Stage = "find" | "extract" | "check" | "picture" | "try" | "whole"
export type Run = {
  /** waiting: another project is being worked on */
  state: "idle" | "waiting" | "running"
  stage: Stage | null
  message: string
  progress: { step: number; total: number }
  preview: string | null
  error: string | null
}
export type Video = { version: string; name: string; width: number; height: number; fps: number; duration: number; audio: boolean }
export type Face = { id: string; width: number; height: number; origin: "upload" | "video" | "made" | "extracted"; /** There is one without the background, too */ cutout?: boolean; name?: string; prompt?: string; seed?: number; at?: number }
/** Someone at one moment of the video. All numbers are shares of the picture; the box is left, top, right and bottom. */
export type Someone = { x: number; y: number; box: [number, number, number, number] }
export type Spot = { x: number; y: number; at: number }
/** ``seen``: in how many frames there is a face. ``pixels``: how large the head is there. */
export type Check = { version: string; frames: number | null; seen: number | null; pixels: number | null; stale: boolean }
export type Result = {
  id: string
  kind: "whole" | "try"
  file: string
  created: number
  /** The version of the video it was made from */
  source: string
  face: string
  spot: Spot | null
  seed: number
  /** Where a try begins in that video */
  start: number
  seconds: number
  width: number
  height: number
  seen: number | null
  /** Whether there was a face in the picture of the face */
  found: boolean
  settings: Settings
}
export type Project = {
  id: string
  name: string
  updated: number
  settings: Settings
  video: Video | null
  faces: Face[]
  /** The one that is used */
  face: string | null
  spot: Spot | null
  people: { version: string; at: number; faces: Someone[] } | null
  check: Check | null
  results: Result[]
  run: Run
}
export type Row = { id: string; name: string; updated: number; video: string | null; faces: number; results: number; state: Run["state"] }

export const load = () => getJson<Row[]>(`${API}/projects`)
export const projectUrl = (id: string) => `${API}/projects/${id}`
export const videoUrl = (project: Project, version: string) => `${projectUrl(project.id)}/video?version=${version}`
export const faceUrl = (project: Project, id: string) => `${projectUrl(project.id)}/faces/${id}`
export const downloadUrl = (project: Project, face: Face) => `${faceUrl(project, face.id)}?download=true${face.cutout ? "&cutout=true" : ""}`
export const peopleUrl = (project: Project) => `${projectUrl(project.id)}/people?${project.people?.version}`
export const checkUrl = (project: Project) => `${projectUrl(project.id)}/check?${project.check?.version}`
export const resultUrl = (project: Project, result: Result) => `${projectUrl(project.id)}/results/${result.id}`

const DOING: Record<Stage, string> = {
  find: "Looking for the faces",
  extract: "Extracting the faces",
  check: "Checking what will be made anew",
  picture: "Making the picture of the face",
  try: "Trying it on a short part",
  whole: "Changing the face in the video",
}
/** What a run is doing, in words. */
export const doing = ({ state, stage }: Run) => (state === "waiting" ? "Waiting for another project" : stage ? DOING[stage] : "Starting")

/** Which of the faces that were found is the one that was pointed at, or -1. */
export const chosen = ({ spot, people }: Pick<Project, "spot" | "people">) => (spot && people?.at === spot.at ? people.faces.findIndex((f) => f.x === spot.x && f.y === spot.y) : -1)

/** What a check says, in words, and whether it is something to look at. */
export function verdict({ frames, seen, pixels }: Check): { text: string; bad: boolean } {
  if (!frames || seen == null) return { text: "", bad: false }
  const missing = frames - seen
  const size = pixels ? ` The head is about ${pixels} pixels large.` : ""
  if (missing <= 0) return { text: `The face is followed in every frame.${size}`, bad: false }
  return { text: `The face is followed in ${seen} of ${frames} frames. The others stay as they are.${size}`, bad: missing > frames / 10 }
}
