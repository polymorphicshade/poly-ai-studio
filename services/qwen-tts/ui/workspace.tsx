import { Loader2, Mic2 } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { AudioInput } from "@/components/audio-input"
import { Facts, SubmitBar } from "@/components/common"
import { Field, Hint, Notice, Picker, Row, Section, Segmented, SelectField, SliderField, SwitchField, TextArea, TextField } from "@/components/fields"
import { CHANGES_SETTINGS, ToolLayout } from "@/components/service"
import { type GenValues, GenerationOptions, setOptions, type Speech, speechOf, SpeechResults, timing } from "@/components/speech"
import { fetchFile } from "@/components/video"
import { Button } from "@/components/ui/button"
import { SaveVoice, type Voice, VoicePicker } from "@/components/voice-picker"
import type { WorkspaceProps } from "@/components/workspaces"
import { attempt, form, message, send } from "@/lib/api"
import type { Clip } from "@/lib/audio"
import { title } from "@/lib/format"
import { useLatest, useSettings } from "@/lib/hooks"
import { type Entry, type Job, useQueue } from "@/lib/queue"
import { API, useData } from "./api"
import { DESIGN_EXAMPLES, type Mode, MODES, SAMPLE_TEXTS, STYLE_EXAMPLES } from "./samples"

const DEFAULTS = {
  mode: "design" as Mode,
  text: "Hello! This is Qwen TTS. [pause 400ms] What would you like me to say?",
  language: "Auto",
  description: DESIGN_EXAMPLES[0],
  style: STYLE_EXAMPLES[0],
  instruct: "",
  controls: {} as Record<string, string>,
  controlSource: "library",
  voiceId: "aiden",
  cloneSource: "upload", // of cross-lingual and styled clones, and of converted voices
  cloneVoiceId: "",
  transcript: "",
  heard: false, // whether the transcript came from Whisper, so that it belongs to a clip
  embeddingOnly: false,
  sourceLanguage: "Auto",
  targetLanguage: "French",
  performer: "auto",
  performerVoiceId: "ryan",
  performerDescription: "",
  converter: "auto",
  conversion: {} as Record<string, number | null>,
  gen: {} as GenValues,
  takes: 1 as number | null,
}

const filled = (values: Record<string, string>) => {
  const entries = Object.entries(values).filter(([, v]) => v)
  return entries.length ? Object.fromEntries(entries) : undefined
}

export function Workspace({ storageKey, report }: WorkspaceProps) {
  const { info, voices, reload } = useData()
  const [s, set] = useSettings(storageKey, DEFAULTS)
  const [clip, setClip] = useState<Clip | null>(null)
  const [recording, setRecording] = useState<Clip | null>(null)
  const [error, setError] = useState("")
  const [transcribing, setTranscribing] = useState(false)
  const queue = useQueue(storageKey, speechOf)
  const { busy, entries } = queue
  useEffect(() => report({ busy, unsaved: entries.length > 0 }), [report, busy, entries.length])

  const { mode } = s
  const latest = useLatest({ clip, s })
  const languages = info.languages.map((l) => ({ value: l, label: l === "Auto" ? "Detect it" : l }))
  const minSeconds = info.reference_audio.min_seconds
  const voiceName = (id: string) => voices.find((v) => v.id === id)?.name ?? id
  const picksSource = mode === "cross" || mode === "styled" || mode === "convert"
  const usesClip = mode === "clone" || (picksSource && s.cloneSource === "upload")
  const usesTranscript = mode === "clone" || mode === "cross"
  const usesControls = mode === "design" || mode === "control" || mode === "styled"

  /** Fills in the transcript of the clip. What you typed yourself is only replaced when you ask for it. */
  const transcribe = async (of: Clip, replace: boolean) => {
    setTranscribing(true)
    try {
      const { text } = await send<{ text: string }>("POST", `${API}/transcribe`, form({ audio: of.file, language: mode === "cross" ? s.sourceLanguage : s.language }))
      if (latest.current.clip === of && (replace || !latest.current.s.transcript.trim())) set({ transcript: text, heard: true })
    } catch (e) {
      toast.error(`The clip could not be transcribed: ${message(e)}`)
    } finally {
      if (latest.current.clip === of) setTranscribing(false)
    }
  }
  const asked = useRef<Clip | null>(null)
  const takeClip = (picked: Clip | null) => {
    // What Whisper heard in the previous clip isn't what this one says.
    const now = s.heard ? { ...s, transcript: "", heard: false } : s
    if (s.heard) set({ transcript: "", heard: false })
    setClip(picked)
    latest.current = { clip: picked, s: now }
    setTranscribing(false)
    const wanted = mode === "clone" || mode === "cross"
    if (picked && picked !== asked.current && wanted && info.transcription.auto_transcribe && !now.transcript.trim() && !s.embeddingOnly) {
      asked.current = picked
      transcribe(picked, false)
    }
  }
  const transcriptShown = usesTranscript && !s.embeddingOnly

  const makeJob = (take: number): Job => {
    if (mode !== "convert" && !s.text.trim()) throw new Error("Write what should be said")
    const options = setOptions(s.gen)
    if (typeof options?.seed === "number") options.seed += take
    const base = { text: s.text, language: s.language, generation: options }
    const controls = filled(s.controls)
    const job = (path: string, label: string, body: FormData | object): Job => ({ label, text: s.text, path: `${API}/tts/${path}`, body })
    const needClip = () => {
      if (!clip) throw new Error("Add a clip of the voice to clone: choose a file, drop one or record it")
      return clip.file
    }
    const needDescription = () => {
      if (!s.description.trim()) throw new Error("Describe the voice")
      return s.description
    }
    const library = s.cloneSource === "library"
    if (library && picksSource && !voices.some((v) => v.id === s.cloneVoiceId)) throw new Error(mode === "convert" ? "Pick the new voice" : "Pick the voice to clone")
    const converting = { converter: s.converter === "auto" ? undefined : s.converter, conversion: setOptions(s.conversion) }

    switch (mode) {
      case "design":
        return job("design", "Designed voice", { ...base, voice_description: needDescription(), controls })
      case "control": {
        const designed = s.controlSource === "description"
        return job("control", `Emotion · ${designed ? "designed voice" : voiceName(s.voiceId)}`, { ...base, controls, instruct: s.instruct || null, ...(designed ? { voice_description: needDescription() } : { voice_id: s.voiceId }) })
      }
      case "voice":
        return job("voice", voiceName(s.voiceId), { ...base, voice_id: s.voiceId })
      case "style":
        return job("style", `Style · ${voiceName(s.voiceId)}`, { ...base, voice_id: s.voiceId, instruct: s.style })
      case "clone":
        return job("clone", `Clone · ${needClip().name}`, form({ ...base, ref_audio: needClip(), ref_text: s.embeddingOnly ? undefined : s.transcript.trim(), x_vector_only: s.embeddingOnly }))
      case "cross": {
        const voice = library ? { voice_id: s.cloneVoiceId } : { ref_audio: needClip(), ref_text: s.embeddingOnly ? undefined : s.transcript.trim(), x_vector_only: s.embeddingOnly, source_language: s.sourceLanguage === "Auto" ? undefined : s.sourceLanguage }
        return job("cross-lingual", `${library ? voiceName(s.cloneVoiceId) : needClip().name} → ${s.targetLanguage}`, form({ text: s.text, target_language: s.targetLanguage, generation: options, ...voice }))
      }
      case "styled": {
        if (s.performer === "description" && !s.performerDescription.trim()) throw new Error("Describe the performer's voice, or choose Automatic")
        return job(
          "styled-clone",
          `Styled clone · ${library ? voiceName(s.cloneVoiceId) : needClip().name}`,
          form({
            ...base,
            ...(library ? { voice_id: s.cloneVoiceId } : { ref_audio: needClip() }),
            performer_voice_id: s.performer === "library" ? s.performerVoiceId : undefined,
            performer_description: s.performer === "description" ? s.performerDescription.trim() : undefined,
            controls,
            instruct: s.instruct,
            ...converting,
          }),
        )
      }
      case "convert": {
        if (!recording) throw new Error("Add the speech to convert: record it, choose a file or drop one")
        const { file } = recording
        const body = form({ source_audio: file, ...(library ? { voice_id: s.cloneVoiceId } : { ref_audio: needClip() }), ...converting })
        return { label: `${file.name} → ${library ? voiceName(s.cloneVoiceId) : needClip().name}`, path: `${API}/tts/convert`, body }
      }
    }
  }

  const submit = () => {
    setError("")
    try {
      const count = s.takes ?? 1
      queue.add(Array.from({ length: count }, (_, take) => {
        const job = makeJob(take)
        return count > 1 ? { ...job, label: `${job.label} · take ${take + 1} of ${count}` } : job
      }))
    } catch (e) {
      setError(message(e))
    }
  }
  const saveVoice = async (name: string) => {
    const voice = await send<Voice>("POST", `${API}/voices`, form({ name, ref_audio: clip?.file, ref_text: transcriptShown || s.heard ? s.transcript.trim() : undefined, language: mode === "cross" ? s.sourceLanguage : s.language }))
    await reload()
    set({ voiceId: voice.id, cloneVoiceId: voice.id })
    toast.success(`Saved "${voice.name}" to the library`)
  }

  const picker = (value: string, onChange: (id: string) => void, choice: Voice[], label?: string) => <VoicePicker label={label} voices={choice} value={value} onChange={onChange} api={API} reload={reload} />
  const stylable = voices.filter((v) => v.supports_style)

  const settings = (
    <>
      <div className="space-y-2">
        <Segmented aria-label="Mode" value={mode} onChange={(id) => set({ mode: id })} options={MODES.map((m) => ({ value: m.id, label: m.label }))} />
        <Hint>{MODES.find((m) => m.id === mode)?.hint}</Hint>
      </div>

      {mode === "control" && (
        <Field label="Voice">
          <Segmented aria-label="Voice" value={s.controlSource} onChange={(controlSource) => set({ controlSource })} options={[{ value: "library", label: "Library voice" }, { value: "description", label: "Describe a voice" }]} />
        </Field>
      )}
      {(mode === "design" || (mode === "control" && s.controlSource === "description")) && (
        <Examples of={DESIGN_EXAMPLES} onPick={(description) => set({ description })}>
          <TextArea label="Voice description" value={s.description} onChange={(description) => set({ description })} />
        </Examples>
      )}
      {mode === "control" && s.controlSource === "library" && picker(s.voiceId, (voiceId) => set({ voiceId }), stylable)}
      {mode === "style" && picker(s.voiceId, (voiceId) => set({ voiceId }), stylable)}
      {mode === "voice" && picker(s.voiceId, (voiceId) => set({ voiceId }), voices)}

      {mode === "convert" && <AudioInput label="Speech to convert" hint="Say it the way it should sound. Background noise is converted too, so record somewhere quiet." clip={recording} onChange={setRecording} />}
      {picksSource && (
        <Field label={mode === "convert" ? "New voice" : "Voice to clone"}>
          <Segmented aria-label={mode === "convert" ? "New voice" : "Voice to clone"} value={s.cloneSource} onChange={(cloneSource) => set({ cloneSource })} options={[{ value: "upload", label: "A clip" }, { value: "library", label: "Library voice" }]} />
        </Field>
      )}
      {picksSource && s.cloneSource === "library" && picker(s.cloneVoiceId, (cloneVoiceId) => set({ cloneVoiceId }), mode === "styled" ? voices.filter((v) => v.kind !== "native") : voices, "Library")}
      {usesClip && (
        <AudioInput label="Clip of the voice" hint="3 to 15 seconds of clean speech works best" clip={clip} onChange={takeClip} minSeconds={minSeconds} extra={<SaveVoice save={saveVoice} disabled={transcribing} />} />
      )}
      {usesClip && usesTranscript && (
        <>
          {transcriptShown && (
            <TextArea
              label="What the clip says"
              hint="Left empty, Whisper fills it in"
              readOnly={transcribing}
              placeholder={transcribing ? "Transcribing…" : "Exactly what is said in the clip"}
              value={s.transcript}
              onChange={(transcript) => set(transcript.trim() ? { transcript } : { transcript, heard: false })}
              action={
                clip && (
                  <Button type="button" variant="link" size="sm" className="h-auto p-0 text-xs" disabled={transcribing} onClick={() => transcribe(clip, true)}>
                    {transcribing && <Loader2 className="animate-spin" />} Transcribe
                  </Button>
                )
              }
            />
          )}
          <SwitchField label="Clone without a transcript" hint="Uses only the sound of the voice, which is less faithful" checked={s.embeddingOnly} onChange={(embeddingOnly) => set({ embeddingOnly })} />
        </>
      )}

      {mode === "styled" && (
        <Field label="Performer" hint="Speaks the line with your emotion and style, before its timbre is replaced. One close to the target's gender and pitch converts best: Automatic picks one.">
          <Segmented aria-label="Performer" value={s.performer} onChange={(performer) => set({ performer })} options={[{ value: "auto", label: "Automatic" }, { value: "library", label: "Built-in voice" }, { value: "description", label: "Describe a voice" }]} />
          {s.performer === "library" && (
            <Picker aria-label="Performer voice" value={s.performerVoiceId} onChange={(performerVoiceId) => set({ performerVoiceId })} options={voices.filter((v) => v.kind !== "cloned").map((v) => ({ value: v.id, label: `${v.name} · ${v.language} · ${v.gender}`, group: v.kind === "native" ? "Native speakers" : "Designed voices" }))} />
          )}
          {s.performer === "description" && <TextArea aria-label="Description of the performer" value={s.performerDescription} onChange={(performerDescription) => set({ performerDescription })} placeholder="For example: expressive adult female voice" />}
        </Field>
      )}

      {mode === "style" && (
        <Examples of={STYLE_EXAMPLES} onPick={(style) => set({ style })}>
          <TextArea label="Style" className="min-h-14" value={s.style} onChange={(style) => set({ style })} />
        </Examples>
      )}
      {usesControls && (
        <Section key={mode} title="Emotion and delivery" defaultOpen={mode !== "design"} note={filled(s.controls) && `${Object.keys(filled(s.controls)!).length} chosen`}>
          <Row>
            {Object.entries(info.controls).map(([name, choices]) => (
              <SelectField key={name} label={title(name)} value={s.controls[name] ?? ""} onChange={(v) => set((now) => ({ controls: { ...now.controls, [name]: v } }))} options={[{ value: "", label: "Up to the model" }, ...choices.map((c) => ({ value: c, label: title(c) }))]} />
            ))}
          </Row>
          {mode !== "design" && <TextField label="Extra instruction" placeholder="For example: voice cracks on the last word" value={s.instruct} onChange={(instruct) => set({ instruct })} />}
        </Section>
      )}

      {mode === "cross" && (
        <Row>
          {s.cloneSource === "upload" && <SelectField label="Language of the clip" value={s.sourceLanguage} onChange={(sourceLanguage) => set({ sourceLanguage })} options={languages} />}
          <SelectField label="Speak in" value={s.targetLanguage} onChange={(targetLanguage) => set({ targetLanguage })} options={languages.filter((l) => l.value !== "Auto")} />
        </Row>
      )}
      {mode !== "convert" && <TextArea
        label={mode === "cross" ? `Text, in ${s.targetLanguage}` : "Text"}
        className="min-h-32"
        placeholder="What should be said?"
        value={s.text}
        onChange={(text) => set({ text })}
        hint={
          <>
            <code>[pause 800ms]</code> adds a silence, <code>[style: whispering]…[/style]</code> gives a part its own style (built-in voices only).
          </>
        }
        action={
          mode === "cross" && (
            <Button type="button" variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => set({ text: SAMPLE_TEXTS[s.targetLanguage] ?? s.text })}>
              Sample text
            </Button>
          )
        }
      />}
      {mode !== "cross" && mode !== "convert" && <SelectField label="Language" value={s.language} onChange={(language) => set({ language })} options={languages} />}
      {(mode === "styled" || mode === "convert") && <Conversion converter={s.converter} values={s.conversion} set={set} />}
      {mode !== "convert" && <GenerationOptions options={info.generation_options} values={s.gen} onChange={(gen) => set({ gen })} />}
    </>
  )

  const useAsReference = ({ result }: Entry<Speech>) =>
    attempt(async () => {
      if (!result?.audio) return
      const file = await fetchFile(result.audio, `${result.meta.mode ?? "result"}.wav`)
      set({ mode: picksSource ? mode : "clone", cloneSource: "upload", transcript: "", heard: false })
      setTranscribing(false)
      setClip({ file, seconds: result.meta.duration ?? null })
    })

  return (
    <ToolLayout
      settings={settings}
      onSubmit={submit}
      actions={<SubmitBar label={mode === "convert" ? "Convert" : "Generate"} queue={queue} error={error} takes={s.takes} onTakes={(takes) => set({ takes })} />}
      results={
        <SpeechResults
          queue={queue}
          name="qwen-tts"
          empty="Your audio appears here. New work can be added while a request runs: it waits in line."
          details={({ result }) => <Meta meta={result!.meta} />}
          actions={(entry) => (
            <Button {...CHANGES_SETTINGS} variant="outline" size="sm" onClick={() => useAsReference(entry)} title="Clone the voice in this result">
              <Mic2 /> Use as reference
            </Button>
          )}
        />
      }
    />
  )
}

function Meta({ meta }: { meta: Speech["meta"] }) {
  const text = (key: string) => (typeof meta[key] === "string" && meta[key] ? (meta[key] as string) : null)
  return (
    <>
      <Facts items={[...timing(meta), text("converter"), meta.seed != null && `seed ${meta.seed}`]} />
      {text("instruct") && <Facts items={[`Instruction: ${text("instruct")}`]} />}
      {text("ref_text_auto") && <Facts items={[`Transcript of the clip: ${text("ref_text_auto")}`]} />}
    </>
  )
}

function Examples({ of, onPick, children }: { of: string[]; onPick: (text: string) => void; children: React.ReactNode }) {
  return (
    <div className="space-y-2">
      {children}
      <div className="flex flex-wrap gap-1">
        {of.map((text) => (
          <Button key={text} type="button" variant="secondary" size="sm" title={text} className="h-6 max-w-56 px-2 text-xs font-normal" onClick={() => onPick(text)}>
            <span className="truncate">{text}</span>
          </Button>
        ))}
      </div>
    </div>
  )
}

function Conversion({ converter, values, set }: { converter: string; values: Record<string, number | null>; set: (patch: Partial<typeof DEFAULTS>) => void }) {
  const converters = useData().info.voice_conversion?.converters ?? {}
  const missing = (name: string) => !!converters[name] && !converters[name].available
  const none = Object.keys(converters).length > 0 && Object.keys(converters).every(missing)
  const change = (key: string) => (value: number | null) => set({ conversion: { ...values, [key]: value } })
  const choices = [["auto", "Automatic"], ["seed-vc", "Seed-VC: best quality"], ["openvoice", "OpenVoice: lighter and faster"]].filter(([name]) => !missing(name))
  return (
    <Section title="Voice conversion" defaultOpen={none}>
      {none && <Notice tone="warning">{`No voice converter is installed. ${converters["seed-vc"]?.detail ?? ""}`}</Notice>}
      <SelectField label="Converter" value={converter} onChange={(v) => set({ converter: v })} options={choices.map(([value, label]) => ({ value, label }))} />
      {converter !== "openvoice" && (
        <>
          <SliderField label="Steps" hint="30 to 50 gives a cleaner, closer timbre; 4 to 10 is faster" value={values.steps ?? null} fallback={25} min={1} max={200} step={1} onChange={change("steps")} />
          <SliderField label="Guidance" hint="Higher pushes harder towards the new voice, lower keeps more of the original one" value={values.cfg_rate ?? null} fallback={0.7} min={0} max={1} step={0.05} onChange={change("cfg_rate")} />
        </>
      )}
      {converter !== "seed-vc" && <SliderField label="OpenVoice tau" hint="Lower is steadier, higher can sound more natural but less consistent" value={values.tau ?? null} fallback={0.3} min={0.05} max={1} step={0.05} onChange={change("tau")} />}
    </Section>
  )
}
