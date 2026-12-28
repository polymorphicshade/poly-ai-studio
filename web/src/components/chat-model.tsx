import { useState } from "react"
import { EXAMPLE, modelOptions, OTHER, useChatModels } from "../lib/chat-models"
import { Hint, SelectField, TextField } from "./fields"

/** The chat model on this machine that does the work: Qwen Chat's own, one that is on the disk, or any other by its name. */
export function ModelField({ label = "Chat model", value, onChange }: { label?: string; value: string; onChange: (model: string) => void }) {
  const found = useChatModels()
  const [typing, setTyping] = useState(false)
  const listed = value === "" || !!found?.models.some((m) => m.model === value)
  const other = typing || (found !== null && !listed)
  return (
    <div className="space-y-2">
      <SelectField
        label={label}
        value={other ? OTHER : value}
        options={modelOptions(found, `Same as Qwen Chat${found?.default ? ` (${found.default})` : ""}`)}
        onChange={(next) => {
          setTyping(next === OTHER)
          if (next !== OTHER) onChange(next)
        }}
      />
      {other && <TextField aria-label="Name of the model" placeholder={EXAMPLE} maxLength={500} value={value} onChange={onChange} hint="A Hugging Face repository, or the address of one of its files. It downloads when it is first used, which can take a long time and many GB." />}
      {!other && value !== "" && <Hint>Loads in place of Qwen Chat's own model, which takes a moment when you go back and forth.</Hint>}
    </div>
  )
}
