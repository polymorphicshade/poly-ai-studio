import { createContext, useContext } from "react"
import type { GenOption } from "@/components/speech"
import type { Voice } from "@/components/voice-picker"
import { getJson } from "@/lib/api"

export const API = "/api/qwen-tts"

export type Info = {
  languages: string[]
  controls: Record<string, string[]>
  generation_options: Record<string, GenOption>
  reference_audio: { min_seconds: number; max_seconds: number }
  transcription: { auto_transcribe: boolean }
  voice_conversion?: { converters: Record<string, { available: boolean; detail?: string }> }
}
export type Data = { info: Info; voices: Voice[]; reload: () => Promise<void> }

export async function load(): Promise<Omit<Data, "reload">> {
  const [info, voices] = await Promise.all([getJson<Info>(`${API}/info`), getJson<Voice[]>(`${API}/voices`)])
  return { info, voices }
}

export const DataContext = createContext<Data | null>(null)
export function useData(): Data {
  const data = useContext(DataContext)
  if (!data) throw new Error("No data")
  return data
}
