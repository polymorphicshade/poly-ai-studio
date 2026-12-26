import { Loader2, RotateCcw } from "lucide-react"
import { useState } from "react"
import { Hint, Notice, type Option, Section, SelectField, SliderField, TextField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { message as reason, send } from "@/lib/api"
import { title } from "@/lib/format"
import { API, audioUrl, type Character, type CharacterVoice, type Manner, type Me, type Message, MOODS } from "./api"
import { NAMES, VoiceEditor } from "./voice"

const PLAIN: Manner = { emotion: "neutral", intensity: "moderate", delivery: "normal", pace: "normal", direction: "", pause: 0, undertone: "neutral", undertone_intensity: "slight" }
const named = (values: string[], other: Record<string, string> = {}): Option[] => values.map((value) => ({ value, label: other[value] ?? title(value.replaceAll("_", " ")) }))
const EMOTIONS: Option[] = Object.entries(MOODS).map(([value, m]) => ({ value, label: `${m.emoji} ${m.label}` }))
const UNDERTONES: Option[] = [{ value: "neutral", label: "None" }, ...EMOTIONS.filter((o) => o.value !== "neutral")]
const INTENSITIES = named(["slight", "moderate", "strong", "extreme"])
const HINTS = named(["slight", "moderate", "strong"], { slight: "A hint", moderate: "Noticeable", strong: "Strong" })
const DELIVERIES = named(["normal", "whisper", "soft", "breathy", "loud", "shouting", "crying", "laughing", "trembling"])
const PACES = named(["very_slow", "slow", "normal", "fast", "very_fast"])

type Props = { chat: string; character: Character; me: Me; message: Message; onClose: () => void; onRecorded: () => Promise<void> }

/** How a message is spoken, to see and to change. Recording it again takes the place of the recording it has. */
export function SpeechEditor({ message, ...props }: Omit<Props, "message"> & { message: Message | null }) {
  return (
    <Dialog open={message !== null} onOpenChange={(open) => !open && props.onClose()}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] flex-col gap-0 p-0 sm:max-w-2xl" onInteractOutside={(e) => e.preventDefault()}>
        {message && <Fields key={message.id} message={message} {...props} />}
      </DialogContent>
    </Dialog>
  )
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)
/** The keys in one order, to compare and to send. */
const mannerOf = (part: Manner): Manner => Object.fromEntries(Object.keys(PLAIN).map((k) => [k, part[k as keyof Manner]])) as Manner
const voiceOf = (voice: CharacterVoice): CharacterVoice => ({ engine: voice.engine, id: voice.id, language: voice.language, description: voice.description })

function Fields({ chat, character, me, message, onClose, onRecorded }: Props) {
  const mine = message.role === "user"
  const speaker = mine ? me : character
  const own = speaker.voice && voiceOf(speaker.voice)
  const usedVoice = message.voice ? voiceOf(message.voice) : own
  const usedParts = message.parts.length ? message.parts.map(mannerOf) : [PLAIN]
  const [parts, setParts] = useState<Manner[]>(usedParts)
  const [voice, setVoice] = useState(usedVoice)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [fresh, setFresh] = useState(false) // recorded just now, so it plays by itself
  const words = message.parts.length ? message.parts.map((p) => p.text) : [message.text]
  const changed = !same(parts, usedParts) || !same(voice, usedVoice)
  const directed = voice?.engine === "qwen-tts"

  const record = async () => {
    if (!voice?.id) return setError("Choose a voice file first")
    setBusy(true)
    setError("")
    try {
      await send<Message>("PUT", `${API}/chats/${chat}/messages/${message.id}/speech`, { parts, voice })
      setFresh(true)
      await onRecorded()
    } catch (e) {
      setError(reason(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(e) => {
        e.preventDefault()
        record()
      }}
    >
      <DialogHeader className="p-6 pb-3">
        <DialogTitle>How this message sounds</DialogTitle>
        <DialogDescription>{mine ? `Choose how you say this, and record it. Only the voice changes: ${character.name} reads the words.` : `${character.name} chose this for the moment. Change what you like and record it again: the words stay, and only this message changes.`}</DialogDescription>
      </DialogHeader>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 pb-4">
        {parts.map((part, i) => {
          const set = (patch: Partial<Manner>) => setParts((now) => now.with(i, { ...now[i], ...patch }))
          return (
            // biome-ignore lint: the parts of a message never change places
            <fieldset key={i} className="space-y-3 rounded-lg border p-3">
              <legend className="sr-only">Part {i + 1}</legend>
              <p className="border-l-2 pl-3 leading-relaxed whitespace-pre-wrap">{words[i]}</p>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <SelectField label="Mood" value={part.emotion} onChange={(emotion) => set({ emotion })} options={EMOTIONS} />
                <SelectField label="How much" value={part.intensity} onChange={(intensity) => set({ intensity })} options={INTENSITIES} disabled={part.emotion === "neutral"} />
                <SelectField label="Undertone" value={part.undertone} onChange={(undertone) => set({ undertone })} options={UNDERTONES} />
                <SelectField label="How clearly" value={part.undertone_intensity} onChange={(undertone_intensity) => set({ undertone_intensity })} options={HINTS} disabled={part.undertone === "neutral"} />
                <SelectField label="Delivery" value={part.delivery} onChange={(delivery) => set({ delivery })} options={DELIVERIES} />
                {directed && <SelectField label="Pace" value={part.pace} onChange={(pace) => set({ pace })} options={PACES} />}
                {i > 0 && (
                  <div className="col-span-2">
                    <SliderField label="Pause before it (seconds)" value={part.pause} onChange={(pause) => set({ pause: Math.min(5, Math.max(0, pause ?? 0)) })} min={0} max={5} step={0.1} />
                  </div>
                )}
              </div>
              {directed && <TextField label="How to say it" placeholder="Slowly, stressing 'never', barely holding back a laugh" maxLength={400} value={part.direction} onChange={(direction) => set({ direction })} />}
            </fieldset>
          )
        })}
        {voice?.engine === "chatterbox" && <Hint>Chatterbox takes the nearest of its presets for the mood, and can't follow a pace or directions.</Hint>}
        <Section title="Voice" note={voice ? [NAMES[voice.engine], voice.id, own && !same(voice, own) && "only this message"].filter(Boolean).join(" · ") : undefined}>
          <VoiceEditor value={voice} onChange={setVoice} name={mine ? "My voice" : character.name} use="message" />
          {own && !same(voice, own) && (
            <Button type="button" variant="outline" size="sm" className="justify-self-start" onClick={() => setVoice(own)}>
              <RotateCcw /> Use {mine ? "your" : `${character.name}'s`} voice as it is now
            </Button>
          )}
        </Section>
      </div>
      <DialogFooter className="flex-row flex-wrap items-center justify-end border-t p-4">
        <Notice className="w-full">{error}</Notice>
        {message.audio && <audio key={message.recorded} controls autoPlay={fresh} src={audioUrl(chat, message)} aria-label="The recording" className="h-9 min-w-0 flex-1 basis-48" />}
        <Button type="button" variant="ghost" disabled={!changed || busy} onClick={() => {
          setParts(usedParts)
          setVoice(usedVoice)
        }}>
          Undo
        </Button>
        <Button type="button" variant="outline" onClick={onClose}>
          Close
        </Button>
        <Button type="submit" disabled={busy}>
          {busy && <Loader2 className="animate-spin" />} {busy ? "Recording…" : message.audio ? "Record again" : "Record"}
        </Button>
      </DialogFooter>
    </form>
  )
}
