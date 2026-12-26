import { createContext, useContext } from "react"
import type { GenOption, GenValues } from "@/components/speech"
import { getJson } from "@/lib/api"

export const API = "/api/stable-audio"

export type Model = { id: string; label: string; description: string; max_seconds: number; download_gb: number; page: string; downloaded: boolean; token: boolean }
export type Info = { default_model: string; min_seconds: number; models: Model[]; generation_options: Record<string, GenOption> }
export type Data = { info: Info; reload: () => Promise<void> }

export const load = () => getJson<Info>(`${API}/info`)

export const DataContext = createContext<Data | null>(null)
export function useData(): Data {
  const data = useContext(DataContext)
  if (!data) throw new Error("No data")
  return data
}

export type ModeId = "generate" | "transform" | "inpaint" | "extend"
export const MODES: { id: ModeId; label: string; action: string; hint: string }[] = [
  { id: "generate", label: "From text", action: "Generate", hint: "Makes a sound effect or a piece of music from a description." },
  { id: "transform", label: "From a recording", action: "Transform", hint: "Turns a recording into something else and keeps its timing: beatbox drums and get real ones, or whoosh into the microphone for a spaceship." },
  { id: "inpaint", label: "Replace a part", action: "Replace", hint: "Makes parts of a recording new, so that they fit what is around them. The rest stays exactly as it is." },
  { id: "extend", label: "Extend", action: "Extend", hint: "Goes on where a recording ends. The recording itself stays exactly as it is." },
]

/** What a description begins with to say what kind of sound it is. The model has learned these words. */
export const KINDS = [
  { value: "", label: "As described" },
  { value: "TrackType: SFX", label: "Sound effect" },
  { value: "TrackType: Music, VocalType: Instrumental", label: "Music" },
  { value: "TrackType: Instrument", label: "Single instrument" },
]

export const EXAMPLES = [
  "Heavy wooden door creaks open slowly, then slams shut in a stone hallway, long reverb",
  "Rain on a tin roof with distant thunder, close and detailed, stereo",
  "Sword drawn from a metal scabbard, sharp ring, dry, close-up",
  "Large monster growl, deep and wet, slow breathing",
  "Sci-fi laser shot, short, punchy, with a falling pitch",
  "Lo-fi hip hop beat, dusty drums, mellow electric piano, vinyl crackle, 80 BPM",
]

export type Part = { start: number | null; end: number | null }
export type Settings = { mode: ModeId; model: string; kind: string; prompt: string; duration: number | null; strength: number | null; parts: Part[]; added: number | null; options: GenValues }
export const DEFAULTS: Settings = { mode: "generate", model: "", kind: "", prompt: EXAMPLES[0], duration: 5, strength: 0.6, parts: [{ start: 0, end: null }], added: 10, options: {} }

/** The description as the model gets it. Someone who writes the tags doesn't need them twice. */
export function fullPrompt(kind: string, prompt: string): string {
  const text = prompt.trim()
  return !kind || /TrackType:/i.test(text) ? text : [kind, text].filter(Boolean).join(", ")
}

/** The fields of a request, without the recording. Throws what is missing. */
export function fields(s: Settings, model: Model, clip: { seconds: number | null } | null, take = 0): Record<string, unknown> {
  const { seed, steps } = s.options
  const common = { prompt: fullPrompt(s.kind, s.prompt), model: model.id, steps, seed: typeof seed === "number" ? seed + take : undefined }
  const tooLong = (seconds: number) => {
    if (seconds > model.max_seconds) throw new Error(`${model.label} can do ${model.max_seconds} seconds at most, and this would be ${Math.ceil(seconds)}`)
  }
  if (s.mode === "generate") {
    if (!s.prompt.trim()) throw new Error("Describe the sound first")
    return { ...common, duration: s.duration ?? 5 }
  }
  if (!clip) throw new Error("Add a recording first: choose a file, drop one or record it")
  const length = clip.seconds ?? 0
  tooLong(length)
  if (s.mode === "transform") return { ...common, strength: s.strength ?? 0.6 }
  if (s.mode === "extend") {
    tooLong(length + (s.added ?? 10))
    return { ...common, seconds: s.added ?? 10 }
  }
  const regions = s.parts.map((p) => ({ start: p.start ?? 0, end: p.end ?? clip.seconds ?? model.max_seconds }))
  if (!regions.length) throw new Error("Add a part to replace")
  if (regions.some((r) => r.end <= r.start)) throw new Error("Each part has to end after it starts")
  return { ...common, regions }
}
