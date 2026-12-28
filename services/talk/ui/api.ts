import type { CharacterVoice } from "@services/character/ui/api"
import { getJson } from "@/lib/api"

export const API = "/api/talk"

/** A part of the picture, in its pixels. */
export type Square = { x: number; y: number; size: number }
export type QualityName = "best" | "live"
export type Face = {
  id: string
  name: string
  created: number
  width: number
  height: number
  square: Square
  /** Whether there is a face in the square, and it isn't only where one usually is */
  found: boolean
  /** The version of the whole picture */
  picture: string
  /** Of what the square shows */
  version: string
  voice: CharacterVoice | null
  quality: QualityName
  /** The version of its idle loop, if it has one */
  idle: string | null
}
export type Clip = {
  id: string
  face: string
  kind: "speech" | "idle"
  name: string
  quality: QualityName
  seed: number
  text: string
  how: { emotion?: string; direction?: string }
  voice: CharacterVoice | null
  silent: boolean
  status: "queued" | "running" | "done" | "error" | "cancelled"
  message: string
  /** Of seconds of video */
  progress: { step: number; total: number }
  error: string | null
  created: number
  seconds: number | null
  live: string | null
  videos: { url: string }[]
}
export type Quality = { id: QualityName; label: string; description: string; live: boolean; download_gb: number; downloaded: boolean }
export type Loaded = { faces: Face[]; qualities: Quality[]; needs: Record<string, boolean> }

export const load = async (): Promise<Loaded> => {
  const [faces, options] = await Promise.all([getJson<Face[]>(`${API}/faces`), getJson<Omit<Loaded, "faces">>(`${API}/options`)])
  return { faces, ...options }
}
export const faceUrl = (id: string) => `${API}/faces/${id}`
export const clipUrl = (id: string) => `${API}/clips/${id}`
export const pictureUrl = (face: Face) => `${faceUrl(face.id)}/picture?${face.picture}`
export const portraitUrl = (face: Face) => `${faceUrl(face.id)}/portrait?${face.version}`
export const isOver = (clip: Clip) => clip.status === "done" || clip.status === "error" || clip.status === "cancelled"

export const SMALLEST = 64
type Size = Pick<Face, "width" | "height">
const between = (value: number, least: number, most: number) => Math.round(Math.min(most, Math.max(least, value)))
export const largest = ({ width, height }: Size) => Math.min(width, height)

/** The square somewhere else, but never outside of the picture. */
export const moved = ({ size }: Square, x: number, y: number, picture: Size): Square => ({ x: between(x, 0, picture.width - size), y: between(y, 0, picture.height - size), size })

/** The square larger or smaller, around the same middle where there is room. */
export function resized(square: Square, to: number, picture: Size): Square {
  const size = between(to, SMALLEST, largest(picture))
  const less = (square.size - size) / 2
  return moved({ ...square, size }, square.x + less, square.y + less, picture)
}

/** What a program sends to have the face say something. */
export const example = (origin: string, id: string) => `curl ${origin}${faceUrl(id)}/clips \\
  -H 'Content-Type: application/json' \\
  -d '{"text": "Good morning! You have two meetings today.", "quality": "live"}'`
