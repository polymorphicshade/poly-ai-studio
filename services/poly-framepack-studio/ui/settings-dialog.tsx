import { Loader2 } from "lucide-react"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { NumberField, Section, SwitchField, TextArea } from "@/components/fields"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { attempt, getJson, send } from "@/lib/api"
import { API, type Setting, useData } from "./api"

type Models = { cache: string; models: { name: string; repo: string; used_by: string; downloaded: boolean }[] }

const LABELS: Record<string, string> = {
  gpu_memory_preservation: "GPU memory to keep free (GB)",
  mp4_crf: "Compression of the videos",
  clean_up_videos: "Delete the partial videos when a job is done",
  override_system_prompt: "Use my own system prompt",
  system_prompt_template: "System prompt of the text encoder",
  enhancer_prompt_template: "Instruction for improving a prompt",
}
const TECHNICAL = ["override_system_prompt", "system_prompt_template", "enhancer_prompt_template"]

export function SettingsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Framepack settings</DialogTitle>
          <DialogDescription>They apply to every video, whoever makes it.</DialogDescription>
        </DialogHeader>
        <Contents close={() => onOpenChange(false)} />
      </DialogContent>
    </Dialog>
  )
}

function Contents({ close }: { close: () => void }) {
  const { loras } = useData()
  const [settings, setSettings] = useState<Record<string, Setting> | null>(null)
  const [models, setModels] = useState<Models | null>(null)
  const [changed, setChanged] = useState<Record<string, Setting["value"] | null>>({})
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    attempt(async () => {
      const [s, m] = await Promise.all([getJson<Record<string, Setting>>(`${API}/settings`), getJson<Models>(`${API}/models`)])
      setSettings(s)
      setModels(m)
    })
  }, [])
  if (!settings) return <Loader2 className="text-muted-foreground mx-auto my-8 size-6 animate-spin" />

  const save = async () => {
    setBusy(true)
    const done = await attempt(() => send("PUT", `${API}/settings`, Object.fromEntries(Object.entries(changed).filter(([, v]) => v !== null))))
    setBusy(false)
    if (!done) return
    toast.success("Saved")
    close()
  }
  const field = (name: string) => {
    const { value, min, max, description } = settings[name]
    const now = name in changed ? changed[name] : value
    const change = (v: Setting["value"] | null) => setChanged({ ...changed, [name]: v })
    const label = LABELS[name] ?? name
    if (typeof value === "boolean") return <SwitchField key={name} label={label} hint={description} checked={now === true} onChange={change} />
    if (typeof value === "number") return <NumberField key={name} label={label} hint={description} integer min={min} max={max} value={now as number | null} onChange={change} />
    return <TextArea key={name} label={label} hint={description} className="font-mono text-xs md:text-xs" value={String(now)} onChange={change} />
  }
  return (
    <form
      className="space-y-5"
      onSubmit={(e) => {
        e.preventDefault()
        save()
      }}
    >
      {Object.keys(settings).filter((name) => !TECHNICAL.includes(name)).map(field)}
      <Section title="Prompt templates">{TECHNICAL.filter((name) => name in settings).map(field)}</Section>
      <div className="space-y-2">
        <h3 className="font-medium">Models</h3>
        <p className="text-muted-foreground text-xs">They download by themselves when they are needed.</p>
        <ul className="divide-y rounded-lg border">
          {models?.models.map((m) => (
            <li key={m.name} className="flex items-center gap-3 px-3 py-2">
              <div className="min-w-0 flex-1">
                <p className="truncate">{m.repo}</p>
                <p className="text-muted-foreground text-xs">{m.used_by}</p>
              </div>
              <Badge variant={m.downloaded ? "default" : "secondary"}>{m.downloaded ? "Downloaded" : "Not downloaded"}</Badge>
            </li>
          ))}
        </ul>
        <p className="text-muted-foreground text-xs">
          LoRA files are read from <code>{loras.folder}</code> on the server.
        </p>
      </div>
      <div className="flex justify-end">
        <Button type="submit" disabled={busy || !Object.keys(changed).length}>
          Save
        </Button>
      </div>
    </form>
  )
}
