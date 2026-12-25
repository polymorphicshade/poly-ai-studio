import { Loader2, Mic2, Sparkles } from "lucide-react"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { AudioInput } from "@/components/audio-input"
import { CopyButton, Facts, SubmitBar } from "@/components/common"
import { Field, Hint, NumberField, Picker, Row, Segmented, SelectField, SliderField } from "@/components/fields"
import { ToolLayout } from "@/components/service"
import { type GenValues, GenerationOptions, setOptions, speak, type Speech, SpeechResults, timing } from "@/components/speech"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { SaveVoice, type Voice, VoicePicker } from "@/components/voice-picker"
import type { WorkspaceProps } from "@/components/workspaces"
import { attempt, form, message, request, send } from "@/lib/api"
import type { Clip } from "@/lib/audio"
import { plural, seconds } from "@/lib/format"
import { useSettings } from "@/lib/hooks"
import { type Entry, type Job, useQueue } from "@/lib/queue"
import { API, optionsFor, type Prompt, useData } from "./api"
import { MODES, SAMPLE_TEXT, SOURCES, sourcesFor } from "./modes"
import { SavedPrompts, SpokenText } from "./text"

const DEFAULTS = {
  mode: "turbo",
  text: SAMPLE_TEXT,
  language: "fr",
  version: "",
  voiceSource: "builtin",
  voiceId: "podcast",
  gen: {} as Record<string, GenValues>, // by mode
  preset: {} as Record<string, string>,
  spokenLanguage: "",
  translateFrom: "",
  iterations: 1 as number | null,
  takes: 1 as number | null,
}

export function Workspace({ storageKey, report }: WorkspaceProps) {
  const { info, voices, reload } = useData()
  const [s, set] = useSettings(storageKey, DEFAULTS)
  const [reference, setReference] = useState<Clip | null>(null)
  const [recording, setRecording] = useState<Clip | null>(null)
  const [error, setError] = useState("")
  const [working, setWorking] = useState("")
  const queue = useQueue<Speech>()
  const { busy, entries } = queue
  useEffect(() => report({ busy, unsaved: entries.length > 0 }), [report, busy, entries.length])

  const mode = MODES.find((m) => m.id === s.mode) ?? MODES[0]
  const { model } = mode
  const languageName = (code: unknown) => info.languages[String(code)] ?? String(code ?? "")
  const languages = Object.entries(info.languages).map(([value, name]) => ({ value, label: name }))
  const minSeconds = info.reference_audio?.min_seconds ?? 5
  const sources = sourcesFor(mode.id)
  const source = sources.includes(s.voiceSource) ? s.voiceSource : sources[0]
  const target = model === "multilingual" ? s.language : "en"
  const translates = !!s.translateFrom && s.translateFrom !== target
  const generation = s.gen[mode.id] ?? {}
  const manyTakes = !!model || mode.id === "speechtranslate"

  // Any change of an option leaves the emotion preset it came from.
  const setGeneration = (values: GenValues) => set((now) => ({ gen: { ...now.gen, [mode.id]: values }, preset: { ...now.preset, [mode.id]: "" } }))
  const applyPreset = (id: string) => {
    const preset = info.presets.find((p) => p.id === id)
    if (!preset || !model) return set((now) => ({ preset: { ...now.preset, [mode.id]: "" } }))
    const own = optionsFor(info, model)
    const values = Object.fromEntries(Object.entries(preset.options).filter(([key]) => key in own))
    set((now) => ({ preset: { ...now.preset, [mode.id]: id }, gen: { ...now.gen, [mode.id]: { ...values, seed: generation.seed } } }))
  }

  /** The chosen voice, as fields for the request and as a name for the result. */
  const voiceFields = (audio: string, id: string): [Record<string, unknown>, string] => {
    if (source === "upload") {
      if (!reference) throw new Error("Add a clip of the voice to clone, or pick another voice")
      return [{ [audio]: reference.file }, reference.file.name]
    }
    if (source === "library") {
      const voice = voices.find((v) => v.id === s.voiceId)
      if (!voice) throw new Error("Pick a voice from the library")
      return [{ [id]: voice.id }, voice.name]
    }
    if (source === "builtin") return [{ [id]: "default" }, "built-in voice"]
    if (source === "source") return [{ keep_voice: true }, "original speaker"]
    return [{}, `${languageName(s.language)} sample`]
  }

  const makeJob = (take: number): Job<Speech> => {
    if (model) {
      if (!s.text.trim()) throw new Error("Write what should be said")
      const [voice, voiceName] = voiceFields("ref_audio", "voice_id")
      const options = Object.fromEntries(Object.entries(setOptions(generation) ?? {}).filter(([key]) => key in optionsFor(info, model)))
      if (typeof options.seed === "number") options.seed += take
      const passes = s.iterations ?? 1
      const body = form({
        text: s.text,
        ...voice,
        generation: Object.keys(options).length ? options : undefined,
        translate_from: translates ? s.translateFrom : undefined,
        iterations: passes > 1 ? passes : undefined,
        ...(model === "multilingual" && { language: s.language, version: s.version }),
      })
      const label = [mode.label, model === "multilingual" && languageName(s.language), translates && `from ${languageName(s.translateFrom)}`, passes > 1 && `${passes} passes`, voiceName]
      return { label: label.filter(Boolean).join(" · "), text: s.text, run: (signal) => speak(`${API}/tts/${model}`, body, signal) }
    }
    if (!recording) throw new Error("Add a recording first: choose a file, drop one or record it")
    const { file } = recording
    const job = (path: string, label: string, fields: Record<string, unknown>): Job<Speech> => {
      const body = form(fields)
      return { label, run: (signal) => speak(`${API}/${path}`, body, signal) }
    }
    if (mode.id === "vc") {
      const [voice, voiceName] = voiceFields("target_audio", "target_voice_id")
      return job("vc", `${file.name} → ${voiceName}`, { source_audio: file, ...voice })
    }
    if (mode.id === "speechtranslate") {
      const [voice, voiceName] = voiceFields("ref_audio", "voice_id")
      return job("translate/speech", `${file.name} → ${languageName(s.language)} · ${voiceName}`, { source_audio: file, language: s.language, source_language: s.spokenLanguage, version: s.version, ...voice })
    }
    const path = { whisper: "transcribe", denoise: "denoise", vocals: "vocals", watermark: "watermark" }[mode.id]!
    return job(path, `${mode.label} · ${file.name}`, { audio: file, language: mode.id === "whisper" ? s.spokenLanguage : undefined })
  }

  const submit = () => {
    setError("")
    try {
      const count = manyTakes ? (s.takes ?? 1) : 1
      queue.add(Array.from({ length: count }, (_, take) => {
        const job = makeJob(take)
        return count > 1 ? { ...job, label: `${job.label} · take ${take + 1} of ${count}` } : job
      }))
    } catch (e) {
      setError(message(e))
    }
  }

  const during = async (what: string, work: () => Promise<unknown>) => {
    setWorking(what)
    await attempt(work)
    setWorking("")
  }
  const cleanReference = () =>
    during("clean", async () => {
      if (!reference) return
      const blob = await (await request(`${API}/denoise`, { method: "POST", body: form({ audio: reference.file }) })).blob()
      setReference({ ...reference, file: new File([blob], `${reference.file.name.replace(/\.[^.]*$/, "")}-clean.wav`, { type: "audio/wav" }) })
    })
  const translateNow = () =>
    during("translate", async () => {
      const { text } = await send<{ text: string }>("POST", `${API}/translate`, form({ text: s.text, source: s.translateFrom, target }))
      set({ text, translateFrom: "" })
    })
  const saveVoice = async (name: string) => {
    const voice = await send<Voice>("POST", `${API}/voices`, form({ name, ref_audio: reference?.file, language: model === "multilingual" ? s.language : model ? "en" : undefined }))
    await reload()
    set({ voiceId: voice.id, voiceSource: "library" })
    toast.success(`Saved "${voice.name}" to the library`)
  }
  const loadPrompt = (p: Prompt) => {
    const id = MODES.find((m) => m.id === p.mode && m.model)?.id ?? mode.id
    set((now) => ({
      mode: id,
      text: p.text,
      language: p.language || now.language,
      version: p.version || "",
      gen: { ...now.gen, [id]: p.generation ?? {} },
      preset: { ...now.preset, [id]: "" },
      ...(p.voice_id === "default" ? { voiceSource: "builtin" } : p.voice_id ? { voiceSource: "library", voiceId: p.voice_id } : id === "multilingual" ? { voiceSource: "sample" } : {}),
    }))
    if (p.voice_id && p.voice_id !== "default" && !voices.some((v) => v.id === p.voice_id)) toast.warning(`Loaded, but its voice "${p.voice_id}" is no longer in the library`)
  }
  const makePrompt = (): Omit<Prompt, "id" | "name"> => {
    if (source === "upload") toast.info("The clip isn't kept with the prompt. Save it to the library to keep the voice.")
    return {
      text: s.text,
      mode: model,
      ...(model === "multilingual" && { language: s.language, ...(s.version && { version: s.version }) }),
      ...(source === "library" && { voice_id: s.voiceId }),
      ...(source === "builtin" && { voice_id: "default" }),
      generation: setOptions(generation),
    }
  }

  const versionField = (
    <SelectField label="Model version" value={s.version} onChange={(version) => set({ version })} options={[{ value: "", label: `Default (${info.multilingual_versions.default})` }, ...info.multilingual_versions.choices.map((v) => ({ value: v, label: v }))]} />
  )
  const options = model ? optionsFor(info, model) : {}
  const main = Object.entries(options).filter(([, o]) => o.primary)
  const preset = info.presets.find((p) => p.id === s.preset[mode.id])

  const settings = (
    <>
      <div className="space-y-2">
        <Segmented aria-label="Text to speech" value={mode.id} onChange={(id) => set({ mode: id })} options={MODES.filter((m) => m.model).map((m) => ({ value: m.id, label: m.label }))} />
        <Segmented aria-label="Work on a recording" value={mode.id} onChange={(id) => set({ mode: id })} options={MODES.filter((m) => !m.model).map((m) => ({ value: m.id, label: m.label }))} />
        <Hint>{mode.hint}</Hint>
      </div>

      {mode.id === "vc" && <AudioInput label="Speech to convert" clip={recording} onChange={setRecording} />}
      {mode.id === "speechtranslate" && <AudioInput label="Speech to translate" clip={recording} onChange={setRecording} />}
      {["whisper", "denoise", "vocals", "watermark"].includes(mode.id) && (
        <AudioInput label={{ whisper: "Audio to transcribe", denoise: "Recording to clean", vocals: "Song", watermark: "Audio to check" }[mode.id]!} hint={mode.id === "vocals" ? "Also works for speech over music. Up to 25 MB." : undefined} clip={recording} onChange={setRecording} />
      )}

      {mode.id === "whisper" && <SelectField label="Language" hint="Picking it avoids mistakes with short or noisy clips" value={s.spokenLanguage} onChange={(spokenLanguage) => set({ spokenLanguage })} options={[{ value: "", label: "Detect it" }, ...languages]} />}
      {mode.id === "speechtranslate" && (
        <Row>
          <SelectField label="Spoken in" value={s.spokenLanguage} onChange={(spokenLanguage) => set({ spokenLanguage })} options={[{ value: "", label: "Detect it" }, ...languages]} />
          <SelectField label="Translate into" value={s.language} onChange={(language) => set({ language })} options={languages} />
          {versionField}
        </Row>
      )}
      {model === "multilingual" && (
        <Row>
          <SelectField label="Language" value={s.language} onChange={(language) => set({ language })} options={languages} action={
            <Button type="button" variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => set({ text: info.sample_texts[s.language] ?? s.text })}>
              Sample text
            </Button>
          } />
          {versionField}
        </Row>
      )}

      {(model || mode.id === "vc" || mode.id === "speechtranslate") && (
        <>
          <Field label={mode.id === "vc" ? "New voice" : "Voice"}>
            <Segmented aria-label="Voice" value={source} onChange={(voiceSource) => set({ voiceSource })} options={sources.map((value) => ({ value, label: SOURCES[value] }))} />
            {source === "source" && <Hint>Clones the speaker of the recording, which needs 5 seconds of speech or more.</Hint>}
            {source === "sample" && <Hint>{`A native ${languageName(s.language)} speaker, downloaded on first use.`}</Hint>}
            {source === "builtin" && <Hint>The voice that comes with the model.</Hint>}
          </Field>
          {source === "library" && <VoicePicker voices={voices} value={s.voiceId} onChange={(voiceId) => set({ voiceId })} languageName={languageName} api={API} reload={reload} />}
          {source === "upload" && (
            <AudioInput
              label="Clip of the voice"
              hint={`About 10 seconds of clean speech works best, ${minSeconds} is the least.`}
              clip={reference}
              onChange={setReference}
              minSeconds={minSeconds}
              extra={
                <div className="space-y-2">
                  <Button type="button" variant="outline" size="sm" disabled={!!working} onClick={cleanReference}>
                    {working === "clean" ? <Loader2 className="animate-spin" /> : <Sparkles />} Remove background noise
                  </Button>
                  <SaveVoice save={saveVoice} />
                </div>
              }
            />
          )}
        </>
      )}

      {model && (
        <>
          <SavedPrompts current="" make={makePrompt} onLoad={loadPrompt} />
          <SpokenText value={s.text} onChange={(text) => set({ text })} model={model} generation={generation} voiceId={s.voiceId} />
          <Field label="Translate from" hint={translates ? `The text is translated from ${languageName(s.translateFrom)} to ${languageName(target)} when you generate. Marks such as [pause] stay as they are.` : `Write in another language and have it translated to ${languageName(target)} first.`}>
            <div className="flex gap-1.5">
              <Picker value={translates ? s.translateFrom : ""} onChange={(translateFrom) => set({ translateFrom })} options={[{ value: "", label: `No translation (${languageName(target)})` }, ...languages.filter((l) => l.value !== target)]} />
              <Button type="button" variant="outline" disabled={!translates || !!working || !s.text.trim()} onClick={translateNow} title="Replaces the text by its translation, so that you can read and change it first">
                {working === "translate" && <Loader2 className="animate-spin" />} Translate now
              </Button>
            </div>
          </Field>
          {info.presets.length > 0 && (
            <SelectField label="Emotion" hint={preset?.description ?? "Sets the options below to fit a mood"} value={preset?.id ?? ""} onChange={applyPreset} options={[{ value: "", label: "Custom" }, ...info.presets.map((p) => ({ value: p.id, label: p.label }))]} />
          )}
          {main.map(([key, o]) => (
            <SliderField key={key} label={o.label} hint={o.description} value={(generation[key] as number) ?? null} fallback={(o.default as number) ?? undefined} min={o.min ?? 0} max={o.max ?? 1} step={o.step ?? 0.05} onChange={(v) => setGeneration({ ...generation, [key]: v })} />
          ))}
          <GenerationOptions options={Object.fromEntries(Object.entries(options).filter(([, o]) => !o.primary))} values={generation} onChange={setGeneration} />
          <NumberField
            label="Clone passes"
            integer
            min={1}
            max={10}
            value={s.iterations}
            placeholder="1"
            onChange={(iterations) => set({ iterations })}
            hint={`With more than one, each pass clones the result of the pass before it, and the last one is kept. The voice drifts away from the original, like a copy of a copy. Every pass has to be ${minSeconds} seconds or longer, so write a sentence or two.`}
          />
        </>
      )}
    </>
  )

  const useAsReference = async (entry: Entry<Speech>) => {
    if (!entry.result?.audio) return
    const { audio, meta } = entry.result
    setReference({ file: new File([audio], `${meta.mode ?? "result"}.wav`, { type: "audio/wav" }), seconds: meta.duration ?? null })
    set({ voiceSource: "upload", ...(!model && { mode: "turbo" }) })
  }

  return (
    <ToolLayout
      settings={settings}
      onSubmit={submit}
      actions={<SubmitBar label={mode.action} queue={queue} error={error} takes={s.takes} onTakes={manyTakes ? (takes) => set({ takes }) : undefined} />}
      results={
        <SpeechResults
          queue={queue}
          name="chatterbox"
          empty="Your audio appears here. New work can be added while a request runs: it waits in line."
          details={(entry) => <Details entry={entry} languageName={languageName} />}
          actions={(entry) => entry.result?.audio && (
            <Button variant="outline" size="sm" onClick={() => useAsReference(entry)} title="Clone the voice in this result">
              <Mic2 /> Use as reference
            </Button>
          )}
        />
      }
    />
  )
}

function Details({ entry, languageName }: { entry: Entry<Speech>; languageName: (code: unknown) => string }) {
  const { meta, json } = entry.result!
  if (json && "watermarked" in json) {
    return (
      <div>
        <p className="font-medium">{json.watermarked ? "Watermarked" : "No watermark"}</p>
        <Facts items={[`score ${json.score}`, json.watermarked ? "Chatterbox generated this clip" : "No Chatterbox watermark was found"]} />
      </div>
    )
  }
  if (json) {
    return (
      <div className="space-y-2">
        <Textarea readOnly aria-label="Transcript" className="max-h-[70dvh]" value={String(json.text)} />
        <Facts items={[`${seconds(json.duration as number)} of audio`, `transcribed in ${seconds(json.elapsed as number)}`, !!json.language && languageName(json.language)]} />
        <CopyButton text={String(json.text)} />
      </div>
    )
  }
  const n = (key: string) => (typeof meta[key] === "number" ? (meta[key] as number) : 0)
  return (
    <>
      {!!meta.transcript && (
        <div className="space-y-1">
          <p><span className="text-muted-foreground">Heard{meta.source_language ? ` (${languageName(meta.source_language)})` : ""}:</span> {String(meta.transcript)}</p>
          <p><span className="text-muted-foreground">Said ({languageName(meta.language)}):</span> {String(meta.translation)}</p>
        </div>
      )}
      <Facts items={[...timing(meta), !!meta.model && String(meta.model), n("segments") > 1 && plural(n("segments"), "part"), n("iterations") > 0 && plural(n("iterations"), "clone pass", "clone passes"), meta.seed != null && `seed ${meta.seed}`]} />
    </>
  )
}
