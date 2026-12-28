import { AudioLines, Check, Loader2, Play } from "lucide-react"
import { useCallback, useEffect, useMemo, useState } from "react"
import { toast } from "sonner"
import { AudioInput } from "@/components/audio-input"
import { Notice, type Option, Segmented, SelectField, TextArea, TextField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { type Voice, VoicePicker } from "@/components/voice-picker"
import { attempt, form, getJson, message as reason, request, send } from "@/lib/api"
import type { Clip } from "@/lib/audio"
import { useObjectUrl } from "@/lib/hooks"
import { API, type CharacterVoice, type Engine, MOODS } from "./api"

type Library = { voices: Voice[]; languages: Option[]; minSeconds: number }
type Info = { languages: string[] | Record<string, string>; reference_audio?: { min_seconds: number } }

export const NAMES: Record<Engine, string> = { "qwen-tts": "Qwen TTS", chatterbox: "Chatterbox" }
const NOTES: Record<Engine, string> = {
  "qwen-tts": "Follows your description, and changes with mood and moment: tone, tempo, pauses, whispering, laughing and more, also within one reply.",
  chatterbox: "Changes with the mood and pauses too, but only from calm to dramatic. It can't follow a description.",
}
const DEFAULTS: Record<Engine, CharacterVoice> = {
  "qwen-tts": { engine: "qwen-tts", id: "", language: "Auto", description: "" },
  chatterbox: { engine: "chatterbox", id: "", language: "en", description: "" },
}
type Source = "library" | "recording" | "make"

/** The voices of one speech service, or why there are none. */
function useLibrary(engine: Engine | undefined) {
  const [library, setLibrary] = useState<Library | null>(null)
  const [error, setError] = useState("")
  const reload = useCallback(async () => {
    if (!engine) return
    try {
      const [info, voices] = await Promise.all([getJson<Info>(`/api/${engine}/info`), getJson<Voice[]>(`/api/${engine}/voices`)])
      const languages = Array.isArray(info.languages) ? info.languages.map((l) => ({ value: l, label: l === "Auto" ? "Whatever the text is in" : l })) : Object.entries(info.languages).map(([value, label]) => ({ value, label }))
      setLibrary({ voices, languages, minSeconds: info.reference_audio?.min_seconds ?? 5 })
      setError("")
    } catch (e) {
      setError(reason(e))
    }
  }, [engine])
  useEffect(() => {
    setLibrary(null)
    setError("")
    reload()
  }, [reload])
  return { library, error, reload }
}

type Purpose = "character" | "me" | "face" | "message"
const SILENT: Record<Purpose, string> = { character: "Replies are text only.", me: "Your messages are text only.", face: "The mouth says the words in silence.", message: "" }
const DIRECTED: Record<Purpose, string> = {
  character: "In a chat, the character decides both for every part of a reply.",
  me: "In a chat, you can choose both for each message, with the sound waves under it.",
  face: "You choose both for each text.",
  message: "",
}

type VoiceEditorProps = { value: CharacterVoice | null; onChange: (voice: CharacterVoice | null) => void; name: string; /** me: your own. face: of a picture that speaks. message: only for one message, which needs a voice and is heard as it is. */ use?: Purpose; /** Which service tries it out. */ api?: string }

/** A voice file gives the sound; the description and the mood say how it is used. */
export function VoiceEditor({ value, onChange, name, use: purpose = "character", api = API }: VoiceEditorProps) {
  const [source, setSource] = useState<Source>("library")
  const engine = value?.engine
  const { library, error, reload } = useLibrary(engine)
  const languageName = useMemo(() => {
    const names = new Map(library?.languages.map((l) => [l.value, l.label]))
    return (code: string) => names.get(code) ?? code
  }, [library])
  const set = (patch: Partial<CharacterVoice>) => value && onChange({ ...value, ...patch })
  /** Puts a recording into the service's library, and uses it. */
  const use = async (audio: File, as: string, more: Record<string, unknown> = {}) => {
    const voice = await send<Voice>("POST", `/api/${engine}/voices`, form({ name: as, ref_audio: audio, ...more }))
    await reload()
    set({ id: voice.id })
    setSource("library")
    toast.success(`Saved the voice "${voice.name}"`)
  }
  const sources: { value: Source; label: string }[] = [{ value: "library", label: "Choose a voice" }, { value: "recording", label: "Use a recording" }]
  if (engine === "qwen-tts") sources.push({ value: "make", label: "Make one" })

  return (
    <div className="space-y-5">
      <div className="space-y-1.5">
        <Segmented
          aria-label="Voice"
          value={engine ?? "none"}
          onChange={(next) => {
            setSource("library")
            if (next === "none") onChange(null)
            else if (next !== engine) onChange({ ...DEFAULTS[next], description: value?.description ?? "" })
          }}
          options={[...(purpose === "message" ? [] : [{ value: "none" as const, label: "No voice" }]), { value: "qwen-tts", label: NAMES["qwen-tts"] }, { value: "chatterbox", label: NAMES.chatterbox }]}
        />
        <p className="text-muted-foreground text-xs">{engine ? NOTES[engine] : SILENT[purpose]}</p>
      </div>
      {engine && error && <Notice tone="warning">{`${error}. Start it with: docker compose up -d ${engine}`}</Notice>}
      {engine && !library && !error && <Loader2 className="text-muted-foreground mx-auto size-5 animate-spin" />}
      {value && engine && library && (
        <>
          {/* Chatterbox can't read it, but the chat model of a character does. */}
          {(engine === "qwen-tts" || purpose === "character") && (
            <TextArea
              label="Describe the voice"
              maxLength={1500}
              value={value.description}
              onChange={(description) => set({ description })}
              placeholder="A husky woman's voice in her late thirties with a slight Irish accent, dry and unhurried. Gets quiet instead of loud when she is angry, and faster when something excites her."
              hint={engine === "qwen-tts" ? "In your own words: how it sounds, and how it changes with the mood. The sound itself comes from the voice file below." : "Chatterbox itself doesn't read this, but it helps to decide the mood of each reply."}
            />
          )}
          <div className="space-y-3">
            <Segmented aria-label="Voice file" value={source} onChange={setSource} options={sources} />
            {source === "library" && <VoicePicker label="Voice file" voices={library.voices} value={value.id} onChange={(id) => set({ id })} languageName={languageName} api={`/api/${engine}`} reload={reload} />}
            {source === "recording" && <Recording name={name} minSeconds={library.minSeconds} onUse={use} />}
            {source === "make" && <Make name={name} description={value.description} language={value.language} onUse={use} />}
          </div>
          <SelectField label="Speaks" value={value.language} onChange={(language) => set({ language })} options={library.languages} />
          {purpose !== "message" && value.id && source === "library" && <Try voice={value} use={purpose} api={api} />}
        </>
      )}
    </div>
  )
}

type Use = (audio: File, as: string, more?: Record<string, unknown>) => Promise<void>

function Recording({ name, minSeconds, onUse }: { name: string; minSeconds: number; onUse: Use }) {
  const [clip, setClip] = useState<Clip | null>(null)
  const short = clip?.seconds != null && clip.seconds < minSeconds
  return (
    <AudioInput
      label="Voice file"
      hint={`At least ${minSeconds} seconds of clear speech by one person. Only use voices you have permission for.`}
      clip={clip}
      onChange={setClip}
      minSeconds={minSeconds}
      extra={<UseVoice name={name} disabled={short} onUse={(as) => onUse(clip!.file, as)} />}
    />
  )
}

function Make({ name, description, language, onUse }: { name: string; description: string; language: string; onUse: Use }) {
  const [text, setText] = useState("Well, there you are. I was starting to think you had forgotten about me, and that would have been a real shame.")
  const [clip, setClip] = useState<{ audio: Blob; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const url = useObjectUrl(clip?.audio)
  const make = async () => {
    setBusy(true)
    await attempt(async () => {
      const response = await request("/api/qwen-tts/tts/design", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, voice_description: description.trim(), language }) })
      setClip({ audio: await response.blob(), text })
    })
    setBusy(false)
  }
  return (
    <div className="space-y-3 rounded-lg border p-3">
      <TextArea label="Make a voice file from the description" hint="It says this. Something in the character's own tone works best." value={text} onChange={setText} className="min-h-16" />
      <Button type="button" variant="outline" disabled={!description.trim() || !text.trim() || busy} onClick={make}>
        {busy ? <Loader2 className="animate-spin" /> : <AudioLines />} {clip ? "Make another one" : description.trim() ? "Make it" : "Describe the voice first"}
      </Button>
      {clip && (
        <div className="space-y-2">
          <audio controls autoPlay src={url} aria-label={`The voice for ${name || "the character"}`} />
          <UseVoice name={name} disabled={busy} onUse={(as) => onUse(new File([clip.audio], "voice.wav", { type: "audio/wav" }), as, { ref_text: clip.text, language, description: description.trim().slice(0, 500) })} />
        </div>
      )}
    </div>
  )
}

function UseVoice({ name, disabled, onUse }: { name: string; disabled?: boolean; onUse: (as: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const use = async () => {
    setBusy(true)
    await attempt(() => onUse(name.trim() || "Character"))
    setBusy(false)
  }
  return (
    <Button type="button" size="sm" disabled={disabled || busy} onClick={use}>
      {busy ? <Loader2 className="animate-spin" /> : <Check />} Use this voice
    </Button>
  )
}

function Try({ voice, use, api }: { voice: CharacterVoice; use: Purpose; api: string }) {
  const [text, setText] = useState("Oh, really? I would never have guessed.")
  const [emotion, setEmotion] = useState("sarcasm")
  const [direction, setDirection] = useState("")
  const [audio, setAudio] = useState<Blob | null>(null)
  const [busy, setBusy] = useState(false)
  const url = useObjectUrl(audio)
  const speak = async () => {
    setBusy(true)
    await attempt(async () => {
      const body = { voice, parts: [{ text, emotion, intensity: "strong", direction }] }
      setAudio(await (await request(`${api}/speak`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).blob())
    })
    setBusy(false)
  }
  return (
    <div className="space-y-3 rounded-lg border p-3">
      <div className="grid gap-3 sm:grid-cols-[1fr_11rem]">
        <TextField label="Try it" value={text} onChange={setText} />
        <SelectField label="Mood" value={emotion} onChange={setEmotion} options={Object.entries(MOODS).map(([value, m]) => ({ value, label: `${m.emoji} ${m.label}` }))} />
      </div>
      {voice.engine === "qwen-tts" && <TextField label="How to say it" hint={DIRECTED[use]} placeholder="Slowly, stressing 'never', barely holding back a laugh" maxLength={400} value={direction} onChange={setDirection} />}
      <div className="flex items-center gap-3">
        <Button type="button" variant="outline" size="sm" disabled={busy || !text.trim()} onClick={speak}>
          {busy ? <Loader2 className="animate-spin" /> : <Play />} Listen
        </Button>
        {audio && <audio controls autoPlay src={url} className="min-w-0 flex-1" />}
      </div>
    </div>
  )
}
