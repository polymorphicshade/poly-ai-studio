import { createContext, useContext } from "react"
import type { Voice } from "@/components/voice-picker"
import type { GenOption, GenValues } from "@/components/speech"
import { getJson } from "@/lib/api"

export const API = "/api/chatterbox"

type Option = Omit<GenOption, "default"> & { defaults: Record<string, number | boolean | null> }
export type Info = {
  max_chunk_chars?: number
  languages: Record<string, string>
  sample_texts: Record<string, string>
  multilingual_versions: { default: string; choices: string[] }
  event_tags: string[]
  generation_options: Record<string, Option>
  presets: { id: string; label: string; description: string; options: GenValues }[]
  reference_audio?: { min_seconds: number }
}
export type Prompt = { id: string; name: string; text: string; mode?: string | null; language?: string | null; version?: string | null; voice_id?: string | null; generation?: GenValues | null }

export type Data = { info: Info; voices: Voice[]; prompts: Prompt[]; reload: () => Promise<void> }

export async function load(): Promise<Omit<Data, "reload">> {
  const [info, voices, prompts] = await Promise.all([getJson<Info>(`${API}/info`), getJson<Voice[]>(`${API}/voices`), getJson<Prompt[]>(`${API}/prompts`)])
  return { info, voices, prompts }
}

export const DataContext = createContext<Data | null>(null)
export function useData(): Data {
  const data = useContext(DataContext)
  if (!data) throw new Error("No data")
  return data
}

/** The generation options a model has, with that model's defaults. */
export function optionsFor(info: Info, model: string): Record<string, GenOption> {
  return Object.fromEntries(Object.entries(info.generation_options).flatMap(([key, { defaults, ...o }]) => (model in defaults ? [[key, { ...o, default: defaults[model] }]] : [])))
}
