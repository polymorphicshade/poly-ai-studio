import { Loader2, RotateCcw } from "lucide-react"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { NumberField, Row, Section, SelectField, SwitchField, TextArea } from "@/components/fields"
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
  save_metadata: "Save the settings next to every video",
  toolbox_autosave_enabled: "Keep processed videos",
  auto_cleanup_on_startup: "Delete the temporary files when AI Studio starts",
  startup_model_type: "Type of video",
  startup_preset_name: "Preset",
  override_system_prompt: "Use my own system prompt",
  system_prompt_template: "System prompt of the text encoder",
  enhancer_prompt_template: "Instruction for improving a prompt",
}
const HINTS: Record<string, string> = {
  clean_up_videos: "A longer one is written after every part. Only the last one is kept",
  auto_cleanup_on_startup: "Uploads, and processed videos that were not kept",
  save_metadata: "With the start image. The outputs need them to show how a video was made",
  toolbox_autosave_enabled: "Off: they are temporary, until you press \"Keep it\" on the result",
}
const STARTUP = ["startup_model_type", "startup_preset_name"]
const TECHNICAL = ["override_system_prompt", "system_prompt_template", "enhancer_prompt_template"]

export function SettingsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-2xl">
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
  const { loras, presets, reload } = useData()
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
    await reload()
    toast.success("Saved")
    close()
  }
  const cleanUp = async () => {
    setBusy(true)
    await attempt(async () => {
      const { report } = await send<{ report: string }>("POST", `${API}/cleanup`)
      toast.success(report || "The temporary files are gone")
    })
    setBusy(false)
  }
  const valueOf = (name: string) => String(changed[name] ?? settings[name].value ?? "")
  const type = valueOf("startup_model_type")
  const field = (name: string) => {
    const { value, min, max, default: initial } = settings[name]
    const description = HINTS[name] ?? settings[name].description
    const now = name in changed ? changed[name] : value
    const change = (v: Setting["value"] | null) => setChanged({ ...changed, [name]: v })
    const label = LABELS[name] ?? name
    if (typeof value === "boolean") return <SwitchField key={name} label={label} hint={description} checked={now === true} onChange={change} />
    if (typeof value === "number") return <NumberField key={name} label={label} hint={description} integer={name !== "gpu_memory_preservation"} min={min} max={max} value={now as number | null} onChange={change} />
    return (
      <TextArea
        key={name}
        label={label}
        hint={description}
        className="font-mono text-xs md:text-xs"
        value={String(now)}
        onChange={change}
        action={
          now !== initial && (
            <Button type="button" variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => change(initial)}>
              <RotateCcw /> Original text
            </Button>
          )
        }
      />
    )
  }
  return (
    <form
      className="space-y-5"
      onSubmit={(e) => {
        e.preventDefault()
        save()
      }}
    >
      {Object.keys(settings).filter((name) => ![...TECHNICAL, ...STARTUP].includes(name)).map(field)}
      <Section title="What a new workspace starts with" note={type || undefined}>
        <Row>
          <SelectField label={LABELS.startup_model_type} value={type} onChange={(v) => setChanged({ ...changed, startup_model_type: v, startup_preset_name: "" })} options={(settings.startup_model_type.choices ?? []).map((v) => ({ value: v, label: v || "The usual" }))} />
          <SelectField label={LABELS.startup_preset_name} disabled={!type} value={valueOf("startup_preset_name")} onChange={(v) => setChanged({ ...changed, startup_preset_name: v })} options={[{ value: "", label: "None" }, ...(presets[type] ?? []).map((v) => ({ value: v, label: v }))]} />
        </Row>
      </Section>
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
      <div className="flex flex-wrap justify-between gap-2">
        <Button type="button" variant="outline" disabled={busy} title="Uploads, and processed videos that were not kept" onClick={cleanUp}>
          Delete the temporary files
        </Button>
        <Button type="submit" disabled={busy || !Object.keys(changed).length}>
          Save
        </Button>
      </div>
    </form>
  )
}
