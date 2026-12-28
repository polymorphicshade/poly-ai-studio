import { Loader2 } from "lucide-react"
import { useId, useState } from "react"
import { ModelField } from "@/components/chat-model"
import { Hint, Notice, NumberField, SelectField, SwitchField, TextField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { message } from "@/lib/api"
import { useModels } from "@/lib/providers"
import type { Settings } from "./api"

const HINTS = {
  local: "On this machine, free and private. Large scenes are hard for it: ask for one thing at a time",
  anthropic: "Billed to your key in the settings of AI Studio. The scene's pictures and code are sent there",
  openrouter: "Billed to your key in the settings of AI Studio. The scene's pictures and code are sent there",
}

export function SettingsDialog({ settings, onSave, onClose }: { settings: Settings; onSave: (settings: Settings) => Promise<void>; onClose: () => void }) {
  const [s, setS] = useState(settings)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const { models, error: noModels } = useModels(s.provider === "local" ? null : s.provider)
  const list = useId()
  const change = (patch: Partial<Settings>) => setS((now) => ({ ...now, ...patch }))
  const name = models?.find((m) => m.id === s.model)?.name

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Who builds it</DialogTitle>
          <DialogDescription>For this project, from the next request on.</DialogDescription>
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
          <SelectField label="Model" value={s.provider} hint={HINTS[s.provider]} onChange={(v) => change({ provider: v as Settings["provider"], model: "" })} options={[{ value: "local", label: "Qwen Chat, on this machine" }, { value: "anthropic", label: "Anthropic" }, { value: "openrouter", label: "OpenRouter" }]} />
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
            <SelectField label="Effort" hint="More of it makes better scenes, and takes longer" value={s.effort} onChange={(v) => change({ effort: v as Settings["effort"] })} options={[["low", "Low"], ["medium", "Medium"], ["high", "High"], ["xhigh", "Very high"], ["max", "Highest"]].map(([value, label]) => ({ value, label }))} />
          )}
          <SwitchField label="It can see pictures" hint="It then looks at the scene while it builds. Turn it off for models that only know text" checked={s.sees} onChange={(sees) => change({ sees })} />
          <NumberField label="Steps at most" hint="A request ends after this many answers of the model, finished or not. What was built is kept" integer min={1} max={200} value={s.steps} onChange={(v) => change({ steps: v ?? 40 })} />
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
