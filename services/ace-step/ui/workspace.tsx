import { Loader2, PenLine, Repeat2, Sparkles } from "lucide-react"
import { useEffect, useState } from "react"
import { AudioInput } from "@/components/audio-input"
import { Facts, SubmitBar } from "@/components/common"
import { Field, Hint, NumberField, Row, Section, Segmented, SelectField, SliderField, SwitchField, TextArea } from "@/components/fields"
import { CHANGES_SETTINGS, ToolLayout } from "@/components/service"
import { GenerationOptions, type Speech, speechOf, SpeechResults, timing } from "@/components/speech"
import { Button } from "@/components/ui/button"
import { fetchFile } from "@/components/video"
import type { WorkspaceProps } from "@/components/workspaces"
import { attempt, form, message, send } from "@/lib/api"
import type { Clip } from "@/lib/audio"
import { useSettings } from "@/lib/hooks"
import { type Entry, type Job, useQueue } from "@/lib/queue"
import { API, DEFAULTS, fields, fromSong, type Info, modelFor, MODES, optionsFor, type Song, useData } from "./api"

export function Workspace({ storageKey, report }: WorkspaceProps) {
  const { info, reload } = useData()
  const [s, set] = useSettings(storageKey, DEFAULTS)
  const [clip, setClip] = useState<Clip | null>(null)
  const [reference, setReference] = useState<Clip | null>(null)
  const [error, setError] = useState("")
  const [writing, setWriting] = useState("")
  const [takes, setTakes] = useState<number | null>(1)
  const reloadModels = () => {
    if (info.models.some((m) => !m.downloaded)) reload().catch(() => {}) // something may be now
  }
  const queue = useQueue(storageKey, speechOf, reloadModels)
  const { entries } = queue
  const busy = queue.busy || !!writing
  useEffect(() => report({ busy, unsaved: entries.length > 0 }), [report, busy, entries.length])

  const mode = MODES.find((m) => m.id === s.mode) ?? MODES[0]
  const model = modelFor(info, mode.id, s.model)
  const { limits } = info
  const hasSong = mode.id !== "extract"
  const hasReference = mode.id === "generate" || mode.id === "cover"

  const makeJob = (take: number, count: number): Job => {
    const body = form({ ...fields(s, info, clip, take), audio: mode.id === "generate" ? undefined : clip?.file, reference: hasReference ? reference?.file : undefined })
    const tracks = mode.id === "complete" ? s.tracks : mode.id === "extract" || mode.id === "add" ? [s.track] : []
    const label = [mode.label, mode.id !== "generate" && clip?.file.name, tracks.map((t) => info.tracks[t]).join(", "), model.label, count > 1 && `take ${take + 1} of ${count}`]
    return {
      label: label.filter(Boolean).join(" · "),
      text: hasSong ? [s.caption.trim(), !s.instrumental && s.lyrics.trim()].filter(Boolean).join("\n") : undefined,
      path: `${API}/music/${mode.id}`,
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
  const words = async (what: "write" | "improve", body: object) => {
    setWriting(what)
    await attempt(async () => set(fromSong(await send<Song>("POST", `${API}/${what}`, body))))
    reloadModels()
    setWriting("")
  }
  const write = () => words("write", { idea: s.idea, instrumental: s.instrumental, language: s.language || null })
  const improve = () =>
    words("improve", {
      caption: s.caption, lyrics: s.instrumental ? "[Instrumental]" : s.lyrics, language: (!s.instrumental && s.language) || null,
      bpm: s.bpm, key: s.key, time_signature: s.timeSignature, duration: s.duration,
    })
  const useAsSource = ({ result }: Entry<Speech>) =>
    attempt(async () => {
      if (!result?.audio) return
      setClip({ file: await fetchFile(result.audio, `${result.meta.mode ?? "song"}.wav`), seconds: result.meta.duration ?? null })
      if (mode.id === "generate") set({ mode: "extend" })
    })

  const languages = Object.entries(info.languages).map(([value, label]) => ({ value, label }))
  const tracks = Object.entries(info.tracks).map(([value, label]) => ({ value, label }))
  const details = [s.bpm && `${s.bpm} BPM`, s.key, info.time_signatures[s.timeSignature]].filter(Boolean).join(", ")
  const row = (ids: string[], label: string) => (
    <Segmented aria-label={label} value={mode.id} onChange={(id) => set({ mode: id })} options={MODES.filter((m) => ids.includes(m.id)).map((m) => ({ value: m.id, label: m.label }))} />
  )

  const settings = (
    <>
      <div className="space-y-2">
        {row(["generate", "cover", "repaint", "extend"], "Songs")}
        {row(["extract", "add", "complete"], "Tracks")}
        <Hint>{mode.hint}</Hint>
      </div>

      <SelectField label="Model" hint={model.downloaded ? model.description : `${model.description} ${download(info, model.download_gb)}`} value={model.id} onChange={(id) => set({ model: id })} options={info.models.filter((m) => m.tasks.includes(mode.id)).map((m) => ({ value: m.id, label: m.label }))} />

      {mode.id !== "generate" && <AudioInput label={mode.id === "add" || mode.id === "complete" ? "Recording" : "Song"} hint={`Up to ${limits.max_seconds / 60} minutes`} clip={clip} onChange={setClip} />}

      {(mode.id === "extract" || mode.id === "add") && <SelectField label="Track" value={s.track} onChange={(track) => set({ track })} options={tracks} />}
      {mode.id === "complete" && (
        <Field label="Tracks to add">
          <div className="flex flex-wrap gap-1.5">
            {tracks.map((t) => {
              const on = s.tracks.includes(t.value)
              return (
                <Button key={t.value} type="button" size="sm" variant={on ? "default" : "outline"} aria-pressed={on} onClick={() => set({ tracks: on ? s.tracks.filter((x) => x !== t.value) : [...s.tracks, t.value] })}>
                  {t.label}
                </Button>
              )
            })}
          </div>
        </Field>
      )}

      {mode.id === "cover" && (
        <>
          <SliderField label="Follow the original" hint="How closely to follow its melody and structure. About 0.2 only takes over the style." value={s.similarity} fallback={1} min={0} max={1} step={0.05} onChange={(similarity) => set({ similarity })} />
          <SliderField label="Keep the sound" hint="How much of the original's sound itself to keep. 0 makes everything new." value={s.keepSound} fallback={0} min={0} max={1} step={0.05} onChange={(keepSound) => set({ keepSound })} />
        </>
      )}
      {mode.id === "repaint" && (
        <>
          <Row>
            <NumberField label="From (seconds)" value={s.start} min={0} max={clip?.seconds ?? limits.max_seconds} placeholder="0" onChange={(start) => set({ start })} />
            <NumberField label="To (seconds)" value={s.end} min={0} max={clip?.seconds ?? limits.max_seconds} placeholder="The end" onChange={(end) => set({ end })} />
          </Row>
          <SliderField label="Freedom" hint="How far the new part may move away from what is around it" value={s.freedom} fallback={0.5} min={0} max={1} step={0.05} onChange={(freedom) => set({ freedom })} />
        </>
      )}
      {mode.id === "extend" && <SliderField label="Add" hint="In seconds" value={s.added} fallback={30} min={1} max={300} step={1} onChange={(added) => set({ added })} />}

      {mode.id === "generate" && (
        <TextArea
          label="Idea"
          hint="Have the description, the lyrics and the details below written for you. Replaces what is there."
          value={s.idea}
          onChange={(idea) => set({ idea })}
          className="min-h-14"
          maxLength={2000}
          placeholder="A cheerful song about a cat that wants to be an astronaut"
          action={
            <Button type="button" variant="outline" size="sm" disabled={busy || !s.idea.trim()} onClick={write}>
              {writing === "write" ? <Loader2 className="animate-spin" /> : <PenLine />} Write it for me
            </Button>
          }
        />
      )}
      {hasSong && (
        <>
          <TextArea
            label="Description"
            hint={{ cover: "The style of the new version", repaint: "What the new part sounds like", add: "What the new track sounds like" }[mode.id as string] ?? "Style, instruments, mood and voice"}
            value={s.caption}
            onChange={(caption) => set({ caption })}
            maxLength={limits.caption}
            action={mode.id === "generate" && (
              <Button type="button" variant="outline" size="sm" disabled={busy || (!s.caption.trim() && !s.lyrics.trim())} onClick={improve} title="Adds detail to the description, structures the lyrics and fills in what is missing">
                {writing === "improve" ? <Loader2 className="animate-spin" /> : <Sparkles />} Improve
              </Button>
            )}
          />
          <SwitchField label="Instrumental" hint="No vocals" checked={s.instrumental} onChange={(instrumental) => set({ instrumental })} />
          {!s.instrumental && (
            <>
              <TextArea label="Lyrics" hint="Put a tag above each part: [Verse], [Chorus], [Bridge], [Guitar Solo], [Outro]." value={s.lyrics} onChange={(lyrics) => set({ lyrics })} maxLength={limits.lyrics} className="min-h-40" />
              <SelectField label="Language" value={s.language} onChange={(language) => set({ language })} options={[{ value: "", label: "Detect it" }, ...languages]} />
            </>
          )}
          {mode.id === "generate" && (
            <>
              <NumberField label="Length (seconds)" hint={s.plan ? "Leave it empty for a length that suits the song" : "Leave it empty for 2 minutes"} value={s.duration} min={limits.min_seconds} max={limits.max_seconds} placeholder="Automatic" onChange={(duration) => set({ duration })} />
              <SwitchField label="Plan the song first" hint="A language model works out the tempo, key, structure and a richer description. Better for whole songs; off is faster." checked={s.plan} onChange={(plan) => set({ plan })} />
            </>
          )}
          <Section title="Tempo and key" note={details || undefined}>
            <NumberField label="Tempo (BPM)" integer value={s.bpm} min={limits.min_bpm} max={limits.max_bpm} placeholder="Automatic" onChange={(bpm) => set({ bpm })} />
            <SelectField label="Key" value={s.key} onChange={(key) => set({ key })} options={[{ value: "", label: "Automatic" }, ...[...new Set([...info.keys, ...(s.key ? [s.key] : [])])].map((k) => ({ value: k, label: k }))]} />
            <SelectField label="Time signature" value={s.timeSignature} onChange={(timeSignature) => set({ timeSignature })} options={[{ value: "", label: "Automatic" }, ...Object.entries(info.time_signatures).map(([value, label]) => ({ value, label }))]} />
          </Section>
        </>
      )}
      {hasReference && (
        <Section title="Reference" note={reference?.file.name}>
          <AudioInput label="Music with the sound you want" hint="Imitates its timbre, mix and mood, not its melody." clip={reference} onChange={setReference} />
        </Section>
      )}
      <GenerationOptions options={optionsFor(info, model)} values={s.options} onChange={(options) => set({ options })} />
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
          name="ace-step"
          empty="Your music appears here. New work can be added while a request runs: it waits in line."
          details={(entry) => <Details entry={entry} info={info} />}
          actions={(entry) => entry.result?.audio && (
            <Button {...CHANGES_SETTINGS} variant="outline" size="sm" onClick={() => useAsSource(entry)} title="Extend, repaint or cover this result">
              <Repeat2 /> Use as song
            </Button>
          )}
        />
      }
    />
  )
}

const download = (info: Info, gb: number) => `Downloads on first use: ${gb ? `${gb} GB, and ` : ""}${info.main_download_gb} GB that all models need.`

function Details({ entry, info }: { entry: Entry<Speech>; info: Info }) {
  const { meta } = entry.result!
  const facts = [
    ...timing(meta), info.models.find((m) => m.id === meta.model)?.label, !!meta.bpm && `${meta.bpm} BPM`, !!meta.key && String(meta.key),
    info.time_signatures[String(meta.time_signature)], `seed ${meta.seed}`,
  ]
  return (
    <>
      {!!meta.caption && <p className="text-xs"><span className="text-muted-foreground">Planned as:</span> {String(meta.caption)}</p>}
      <Facts items={facts} />
    </>
  )
}
