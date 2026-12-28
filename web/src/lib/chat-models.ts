import { useEffect, useState } from "react"
import type { Option } from "@/components/fields"
import { getJson } from "./api"
import { useVisible } from "./hooks"

type Found = { default: string; models: { model: string; name: string; size_gb: number; own: boolean }[] }

/** The value of the option to type a name. */
export const OTHER = "\0other"
export const EXAMPLE = "owner/name-GGUF:Q4_K_M"

/** The chat models that are on the disk, and the one that is set for Qwen Chat. null: not known yet. */
export function useChatModels() {
  const [found, setFound] = useState<Found | null>(null)
  const visible = useVisible()
  useEffect(() => {
    if (visible) getJson<Found>("/api/qwen-chat/models").then(setFound, () => setFound((now) => now ?? { default: "", models: [] }))
  }, [visible])
  return found
}

/** A short name for a model, which can also be the address of a file. */
export function shortName(model: string): string {
  const last = model.replace(/\/+$/, "").split("/").at(-1) ?? ""
  try {
    return decodeURIComponent(last).replace(/\.gguf$/, "")
  } catch {
    return last
  }
}

/** What there is to choose from. The configured model is the empty value. */
export const modelOptions = (found: Found | null, usual: string): Option[] => [
  { value: "", label: usual },
  ...(found?.models ?? []).map((m) => ({ value: m.model, label: `${m.name} · ${m.size_gb} GB`, group: m.own ? "Your own files" : "Downloaded" })),
  { value: OTHER, label: "Another model…", group: "Hugging Face" },
]
