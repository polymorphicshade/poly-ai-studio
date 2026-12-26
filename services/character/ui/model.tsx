import { useState } from "react"
import { Hint, SelectField, TextField } from "@/components/fields"
import { EXAMPLE, modelOptions, OTHER, useChatModels } from "@/lib/chat-models"

/** The chat model that plays the character: Qwen Chat's own, one that is on the disk, or any other by its name. */
export function ModelField({ value, onChange }: { value: string; onChange: (model: string) => void }) {
  const found = useChatModels()
  const [typing, setTyping] = useState(false)
  const listed = value === "" || !!found?.models.some((m) => m.model === value)
  const other = typing || (found !== null && !listed)
  return (
    <div className="space-y-2">
      <SelectField
        label="Chat model"
        value={other ? OTHER : value}
        options={modelOptions(found, `Same as Qwen Chat${found?.default ? ` (${found.default})` : ""}`)}
        onChange={(next) => {
          setTyping(next === OTHER)
          if (next !== OTHER) onChange(next)
        }}
      />
      {other && <TextField aria-label="Name of the model" placeholder={EXAMPLE} maxLength={500} value={value} onChange={onChange} hint="A Hugging Face repository, or the address of one of its files. It downloads with the first message, which can take a long time and many GB." />}
      {!other && value !== "" && <Hint>Loads in place of Qwen Chat's own model, which takes a moment when you go back and forth.</Hint>}
    </div>
  )
}
