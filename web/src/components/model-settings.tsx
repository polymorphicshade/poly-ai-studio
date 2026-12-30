import { Loader2 } from "lucide-react"
import { useId, useState } from "react"
import type { AgentSettings } from "../lib/agent"
import { message } from "../lib/api"
import { useModels } from "../lib/providers"
import { ModelField } from "./chat-model"
import { Hint, Notice, NumberField, SelectField, SwitchField, TextField } from "./fields"
import { Button } from "./ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "./ui/dialog"

/** What the dialog says about one tool. */
export type ModelWords = {
  title: string
  description: string
  /** What is hard for the model on this machine */
  local: string
  /** What another provider gets to see */
  sent: string
  effort: string
  sees: string
  steps: string
}

/** Which model does the work, and how. */
export function ModelSettingsDialog({ settings, words, onSave, onClose }: { settings: AgentSettings; words: ModelWords; onSave: (settings: AgentSettings) => Promise<void>; onClose: () => void }) {
  const [s, setS] = useState(settings)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const { models, error: noModels } = useModels(s.provider === "local" ? null : s.provider)
  const list = useId()
  const billed = `Billed to your key in the settings of AI Studio. ${words.sent}`
  const change = (patch: Partial<AgentSettings>) => setS((now) => ({ ...now, ...patch }))
  const name = models?.find((m) => m.id === s.model)?.name

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{words.title}</DialogTitle>
          <DialogDescription>{words.description}</DialogDescription>
        </DialogHeader>
        <form
          className="grid grid-cols-1 gap-4"
          onSubmit={async (e) => {
            e.preventDefault()
            setBusy(true)
            setError("")
            await onSave(s).then(onClose, (e) => setError(message(e)))
            setBusy(false)
          }}
        >
          <SelectField label="Model" value={s.provider} hint={s.provider === "local" ? `On this machine, free and private. ${words.local}` : billed} onChange={(v) => change({ provider: v as AgentSettings["provider"], model: "" })} options={[{ value: "local", label: "Qwen Chat, on this machine" }, { value: "anthropic", label: "Anthropic" }, { value: "openrouter", label: "OpenRouter" }]} />
          <Notice>{noModels}</Notice>
          {s.provider === "local" && <ModelField label="Which one" value={s.model} onChange={(model) => change({ model })} />}
          {s.provider === "anthropic" && models && <SelectField label="Which one" value={s.model} onChange={(model) => change({ model })} options={[{ value: "", label: "Claude Opus 5.6 (recommended)" }, ...models.map((m) => ({ value: m.id, label: m.name }))]} />}
          {s.provider === "anthropic" && <Hint>If its safety checks decline a harmless request, Anthropic lets another of its models answer it. Claude Opus 5.6 needs an account in which data is kept for 30 days.</Hint>}
          {s.provider === "openrouter" && (
            <>
              <TextField label="Which one" list={list} value={s.model} onChange={(model) => change({ model })} hint={name ?? (models ? `Type to search OpenRouter's ${models.length} models. It has to be able to use tools, and best to see pictures` : undefined)} />
              <datalist id={list}>{models?.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</datalist>
            </>
          )}
          {s.provider !== "openrouter" && (
            <SelectField label="Effort" hint={words.effort} value={s.effort} onChange={(v) => change({ effort: v as AgentSettings["effort"] })} options={[["low", "Low"], ["medium", "Medium"], ["high", "High"], ["xhigh", "Very high"], ["max", "Highest"]].map(([value, label]) => ({ value, label }))} />
          )}
          <SwitchField label="It can see pictures" hint={`${words.sees} Turn it off for models that only know text`} checked={s.sees} onChange={(sees) => change({ sees })} />
          <NumberField label="Steps at most" hint={`A request ends after this many answers of the model, finished or not. ${words.steps}`} integer min={1} max={200} value={s.steps} onChange={(v) => change({ steps: v ?? 40 })} />
          <Notice>{error}</Notice>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="animate-spin" />} Save
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
