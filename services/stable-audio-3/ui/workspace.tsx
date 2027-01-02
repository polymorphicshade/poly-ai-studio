import { Plus, Repeat2, Sparkles, X } from "lucide-react"
import { useEffect, useState } from "react"
import { AudioInput } from "@/components/audio-input"
import { Facts, SubmitBar } from "@/components/common"
import { Field, Hint, NumberInput, Notice, Segmented, SelectField, SliderField, TextArea } from "@/components/fields"
import { CHANGES_SETTINGS, ToolLayout } from "@/components/service"
import { GenerationOptions, type Speech, speechOf, SpeechResults, timing } from "@/components/speech"
import { Button } from "@/components/ui/button"
import { fetchFile } from "@/components/video"
import type { WorkspaceProps } from "@/components/workspaces"
import { attempt, form, message } from "@/lib/api"
import type { Clip } from "@/lib/audio"
import { useSettings } from "@/lib/hooks"
import { type Entry, type Job, useQueue } from "@/lib/queue"
import { API, DEFAULTS, EXAMPLES, fields, KINDS, type Model, MODES, type Part, useData } from "./api"

export function Workspace({ storageKey, report }: WorkspaceProps) {
  const { info, reload } = useData()
  const [s, set] = useSettings(storageKey, DEFAULTS)
  const [clip, setClip] = useState<Clip | null>(null)
  const [error, setError] = useState("")
  const [takes, setTakes] = useState<number | null>(1)
  const queue = useQueue(storageKey, speechOf, () => {
    if (info.models.some((m) => !m.downloaded)) reload().catch(() => {}) // it may be now
  })
  const { busy, entries } = queue
  useEffect(() => report({ busy, unsaved: entries.length > 0 }), [report, busy, entries.length])

  const mode = MODES.find((m) => m.id === s.mode) ?? MODES[0]
  const model = info.models.find((m) => m.id === s.model) ?? info.models.find((m) => m.id === info.default_model) ?? info.models[0]

  const makeJob = (take: number, count: number): Job => {
    const body = form({ audio: mode.id === "generate" ? undefined : clip?.file, ...fields(s, model, clip, take) })
    const label = [mode.label, mode.id !== "generate" && clip?.file.name, model.label, count > 1 && `take ${take + 1} of ${count}`]
    return {
      label: label.filter(Boolean).join(" · "),
      text: s.prompt.trim(),
      path: `${API}/audio/${mode.id}`,
      body,
    }
  }
  const submit = () => {
    setError("")
    try {
      const count = takes ?? 1
      queue.add(Array.from({ length: count }, (_, take) => makeJob(take, count)))
    } catch (e) {
      setError(message(e))
    }
  }
  const useAsSource = ({ result }: Entry<Speech>) =>
    attempt(async () => {
      if (!result?.audio) return
      setClip({ file: await fetchFile(result.audio, `${result.meta.mode ?? "sound"}.wav`), seconds: result.meta.duration ?? null })
      if (mode.id === "generate") set({ mode: "transform" })
    })

  const settings = (
    <>
      <div className="space-y-2">
        <Segmented aria-label="What to do" value={mode.id} onChange={(id) => set({ mode: id })} options={MODES.map((m) => ({ value: m.id, label: m.label }))} />
        <Hint>{mode.hint}</Hint>
      </div>

      <Field label="Model" hint={model.description}>
        <Segmented aria-label="Model" value={model.id} onChange={(id) => set({ model: id })} options={info.models.map((m) => ({ value: m.id, label: m.label }))} />
      </Field>
      <Download model={model} />

      {mode.id !== "generate" && <AudioInput label="Recording" hint={`Up to ${model.max_seconds} seconds with ${model.label}`} clip={clip} onChange={setClip} />}

      <TextArea
        label="Description"
        hint={mode.id === "generate" ? "In English. Name the source, the material, the place, the distance and the recording. It can't make understandable speech or singing." : "In English. What it should sound like. Can be empty."}
        value={s.prompt}
        onChange={(prompt) => set({ prompt })}
        maxLength={2000}
        action={
          <Button type="button" variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => set({ prompt: EXAMPLES[(EXAMPLES.indexOf(s.prompt) + 1) % EXAMPLES.length] })}>
            <Sparkles /> Example
          </Button>
        }
      />
      <SelectField label="Kind of sound" value={s.kind} onChange={(kind) => set({ kind })} options={KINDS} />

      {mode.id === "generate" && <SliderField label="Length" hint="In seconds" value={s.duration} fallback={5} min={info.min_seconds} max={model.max_seconds} step={0.5} onChange={(duration) => set({ duration })} />}
      {mode.id === "transform" && (
        <SliderField label="Change" hint="About 0.45 changes the timbre, 0.6 the style, and 0.9 keeps only the rough shape of the recording." value={s.strength} fallback={0.6} min={0.05} max={1} step={0.05} onChange={(strength) => set({ strength })} />
      )}
      {mode.id === "inpaint" && <Parts parts={s.parts} length={clip?.seconds ?? null} onChange={(parts) => set({ parts })} />}
      {mode.id === "extend" && <SliderField label="Add" hint={`In seconds. With the recording, ${model.max_seconds} at most.`} value={s.added} fallback={10} min={1} max={model.max_seconds - 1} step={1} onChange={(added) => set({ added })} />}

      <GenerationOptions options={info.generation_options} values={s.options} onChange={(options) => set({ options })} />
    </>
  )

  return (
    <ToolLayout
      settings={settings}
      onSubmit={submit}
      actions={<SubmitBar label={mode.action} queue={queue} error={error} takes={takes} onTakes={setTakes} />}
      results={
        <SpeechResults
          queue={queue}
          name="stable-audio"
          empty="Your sounds appear here. New work can be added while a request runs: it waits in line."
          details={({ result }) => <Facts items={[...timing(result!.meta), info.models.find((m) => m.id === result!.meta.model)?.label, `${result!.meta.steps} steps`, `seed ${result!.meta.seed}`]} />}
          actions={(entry) => entry.result?.audio && (
            <Button {...CHANGES_SETTINGS} variant="outline" size="sm" onClick={() => useAsSource(entry)} title="Transform, repair or extend this result">
              <Repeat2 /> Use as recording
            </Button>
          )}
        />
      }
    />
  )
}

/** The download needs an account that has accepted the model's terms, which nobody can do from here. */
function Download({ model }: { model: Model }) {
  if (model.downloaded) return null
  if (model.token) return <Hint>{`Downloads ${model.download_gb} GB when it is first used.`}</Hint>
  return (
    <Notice tone="warning">
      To download this model ({model.download_gb} GB), accept its terms on its{" "}
      <a className="underline" href={model.page} target="_blank" rel="noreferrer">Hugging Face page</a>, make a{" "}
      <a className="underline" href="https://huggingface.co/settings/tokens" target="_blank" rel="noreferrer">token</a>, set it as HF_TOKEN in AI Studio's .env file and run: docker compose up -d
    </Notice>
  )
}

function Parts({ parts, length, onChange }: { parts: Part[]; length: number | null; onChange: (parts: Part[]) => void }) {
  const change = (i: number, patch: Partial<Part>) => onChange(parts.map((p, j) => (j === i ? { ...p, ...patch } : p)))
  return (
    <Field label="Parts to replace" hint="From and to, in seconds. An empty end is the end of the recording.">
      <div className="space-y-1.5">
        {parts.map((part, i) => (
          // biome-ignore lint: the parts have no other name than their place
          <div key={i} className="flex items-center gap-1.5">
            <NumberInput id={undefined} aria-label={`Start of part ${i + 1}`} value={part.start} min={0} max={length} placeholder="0" onChange={(start) => change(i, { start })} />
            <span className="text-muted-foreground text-xs">to</span>
            <NumberInput id={undefined} aria-label={`End of part ${i + 1}`} value={part.end} min={0} max={length} placeholder={length == null ? "End" : String(Number(length.toFixed(2)))} onChange={(end) => change(i, { end })} />
            <Button type="button" variant="ghost" size="icon" aria-label={`Remove part ${i + 1}`} disabled={parts.length < 2} onClick={() => onChange(parts.filter((_, j) => j !== i))}>
              <X />
            </Button>
          </div>
        ))}
        <Button type="button" variant="outline" size="sm" onClick={() => onChange([...parts, { start: parts.at(-1)?.end ?? null, end: null }])}>
          <Plus /> Add a part
        </Button>
      </div>
    </Field>
  )
}
