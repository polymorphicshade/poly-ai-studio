import { createContext, useContext } from "react"
import type { GenOption, GenValues } from "@/components/speech"
import { getJson } from "@/lib/api"

export const API = "/api/ace-step"

export type ModeId = "generate" | "cover" | "repaint" | "extend" | "extract" | "add" | "complete"
export type Model = { id: string; label: string; description: string; download_gb: number; downloaded: boolean; turbo: boolean; tasks: ModeId[]; defaults: Record<string, number | null> }
export type Info = {
  default_model: string
  main_download_gb: number
  models: Model[]
  languages: Record<string, string>
  tracks: Record<string, string>
  keys: string[]
  time_signatures: Record<string, string>
  limits: { min_seconds: number; max_seconds: number; min_bpm: number; max_bpm: number; caption: number; lyrics: number }
  generation_options: Record<string, Omit<GenOption, "default">>
}
export type Data = { info: Info; reload: () => Promise<void> }

export const load = () => getJson<Info>(`${API}/info`)

export const DataContext = createContext<Data | null>(null)
export function useData(): Data {
  const data = useContext(DataContext)
  if (!data) throw new Error("No data")
  return data
}

type Mode = { id: ModeId; label: string; action: string; hint: string }
export const MODES: Mode[] = [
  { id: "generate", label: "Song", action: "Generate", hint: "Makes a song or instrumental piece from a description and lyrics. Write them yourself, or have them written." },
  { id: "cover", label: "Cover", action: "Make a cover", hint: "The same song in another style, and with other lyrics if you like." },
  { id: "repaint", label: "Repaint", action: "Repaint", hint: "Makes one part of a song new, to change a line, fix a mistake or add a solo. The rest stays." },
  { id: "extend", label: "Extend", action: "Extend", hint: "Goes on where a song ends." },
  { id: "extract", label: "Extract track", action: "Extract", hint: "Takes one track, such as the vocals, out of a finished song." },
  { id: "add", label: "Add track", action: "Add track", hint: "Makes a new track, such as drums, that fits a recording." },
  { id: "complete", label: "Accompany", action: "Accompany", hint: "Makes the arrangement around a single track, such as your voice." },
]

export type Settings = {
  mode: ModeId
  model: string // empty: the default one, or one that can do the task
  idea: string
  caption: string
  lyrics: string
  instrumental: boolean
  language: string
  bpm: number | null
  key: string
  timeSignature: string
  duration: number | null
  plan: boolean
  similarity: number | null
  keepSound: number | null
  start: number | null
  end: number | null
  freedom: number | null
  added: number | null
  track: string
  tracks: string[]
  options: GenValues
}
export const DEFAULTS: Settings = {
  mode: "generate",
  model: "",
  idea: "",
  caption: "Warm indie folk, fingerpicked acoustic guitar, soft brushed drums, gentle female voice, intimate and hopeful",
  lyrics: "[Verse]\nMorning light on the kitchen floor\nCoffee steam and an open door\n\n[Chorus]\nStay a while, the road can wait\nEvery hour is worth being late",
  instrumental: false,
  language: "",
  bpm: null,
  key: "",
  timeSignature: "",
  duration: null,
  plan: true,
  similarity: 1,
  keepSound: 0,
  start: 0,
  end: null,
  freedom: 0.5,
  added: 30,
  track: "vocals",
  tracks: ["drums", "bass"],
  options: {},
}

/** The model that does it: the chosen one if it can, or the first that can. */
export function modelFor(info: Info, mode: ModeId, chosen: string): Model {
  const able = info.models.filter((m) => m.tasks.includes(mode))
  return able.find((m) => m.id === chosen) ?? able.find((m) => m.id === info.default_model) ?? able[0]
}

/** The options a model has, with its own defaults. */
export function optionsFor(info: Info, model: Model): Record<string, GenOption> {
  return Object.fromEntries(
    Object.entries(info.generation_options)
      .filter(([key]) => key !== "guidance" || !model.turbo)
      .map(([key, o]) => [key, { ...o, max: key === "steps" && model.turbo ? 8 : o.max, default: model.defaults[key] ?? null }]),
  )
}

/** The fields of a request, without the files. Throws what is missing. */
export function fields(s: Settings, info: Info, clip: { seconds: number | null } | null, take = 0): Record<string, unknown> {
  const model = modelFor(info, s.mode, s.model)
  const own = optionsFor(info, model)
  const options = Object.fromEntries(Object.entries(s.options).filter(([key, value]) => key in own && value != null))
  if (typeof options.seed === "number") options.seed += take
  if (typeof options.steps === "number") options.steps = Math.min(options.steps, own.steps.max ?? options.steps)
  const common = { model: model.id, ...options }
  const words = { caption: s.caption.trim(), lyrics: s.instrumental ? undefined : s.lyrics.trim(), instrumental: s.instrumental || undefined }
  const song = { ...words, language: s.instrumental ? undefined : s.language, bpm: s.bpm, key: s.key, time_signature: s.timeSignature }

  if (s.mode === "generate") {
    if (!s.caption.trim() && (s.instrumental || !s.lyrics.trim())) throw new Error("Describe the music, or write lyrics")
    return { ...common, ...song, duration: s.duration, plan: s.plan }
  }
  if (!clip) throw new Error("Add a recording first: choose a file, drop one or record it")
  const { max_seconds } = info.limits
  const longest = (clip.seconds ?? 0) + (s.mode === "extend" ? (s.added ?? 30) : 0)
  if (longest > max_seconds) throw new Error(`Songs can be ${max_seconds / 60} minutes long at most`)
  switch (s.mode) {
    case "cover":
      if (!s.caption.trim()) throw new Error("Describe the style of the new version")
      return { ...common, ...song, similarity: s.similarity ?? 1, keep_sound: s.keepSound ?? 0 }
    case "repaint":
      if (s.end != null && s.end - (s.start ?? 0) < 1) throw new Error("The part has to be at least 1 second long")
      return { ...common, ...song, start: s.start ?? 0, end: s.end, freedom: s.freedom ?? 0.5 }
    case "extend":
      return { ...common, ...song, seconds: s.added ?? 30 }
    case "extract":
      return { ...common, track: s.track }
    case "add":
      return { ...common, ...song, track: s.track }
    case "complete":
      if (!s.tracks.length) throw new Error("Choose at least one track")
      return { ...common, ...song, tracks: s.tracks.join(",") }
  }
}

export type Song = { caption: string; lyrics: string; language: string | null; bpm: number | null; key: string; time_signature: string; duration: number | null; instrumental: boolean }

/** What the planner wrote, as settings. */
export function fromSong(song: Song): Partial<Settings> {
  return {
    caption: song.caption,
    ...(song.instrumental ? { instrumental: true } : { instrumental: false, lyrics: song.lyrics, language: song.language ?? "" }),
    bpm: song.bpm,
    key: song.key,
    timeSignature: song.time_signature,
    duration: song.duration == null ? null : Math.round(song.duration),
  }
}
