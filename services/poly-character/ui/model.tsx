import { useEffect, useState } from "react"
import { Hint, type Option, SelectField, TextField } from "@/components/fields"
import { getJson } from "@/lib/api"

type Model = { model: string; name: string; size_gb: number; own: boolean }
const OTHER = "\0other"

/** The chat model that plays the character: Qwen Chat's own, one that is on the disk, or any other by its name. */
export function ModelField({ value, onChange }: { value: string; onChange: (model: string) => void }) {
  const [found, setFound] = useState<{ default: string; models: Model[] } | null>(null)
  const [typing, setTyping] = useState(false)
  useEffect(() => {
    getJson<{ default: string; models: Model[] }>("/api/qwen-chat/models").then(setFound, () => setFound({ default: "", models: [] }))
  }, [])
  const listed = value === "" || !!found?.models.some((m) => m.model === value)
  const other = typing || (found !== null && !listed)
  const options: Option[] = [
    { value: "", label: `Same as Qwen Chat${found?.default ? ` (${found.default})` : ""}` },
    ...(found?.models ?? []).map((m) => ({ value: m.model, label: `${m.name} · ${m.size_gb} GB`, group: m.own ? "Your own files" : "Downloaded" })),
    { value: OTHER, label: "Another model…", group: "Hugging Face" },
  ]
  return (
    <div className="space-y-2">
      <SelectField
        label="Chat model"
        value={other ? OTHER : value}
        options={options}
        onChange={(next) => {
          setTyping(next === OTHER)
          if (next !== OTHER) onChange(next)
        }}
      />
      {other && <TextField aria-label="Name of the model" placeholder="owner/name-GGUF:Q4_K_M" maxLength={500} value={value} onChange={onChange} hint="A Hugging Face repository, or the address of one of its files. It downloads with the first message, which can take a long time and many GB." />}
      {!other && value !== "" && <Hint>Loads in place of Qwen Chat's own model, which takes a moment when you go back and forth.</Hint>}
    </div>
  )
}
