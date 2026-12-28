import type { CharacterVoice } from "@services/character/ui/api"
import { NAMES, VoiceEditor } from "@services/character/ui/voice"
import { AudioLines, Loader2, VolumeX } from "lucide-react"
import { useEffect, useState } from "react"
import { Field, Notice } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import type { Voice } from "@/components/voice-picker"
import { getJson, message } from "@/lib/api"
import { API, type Face } from "./api"

type Save = (voice: CharacterVoice | null) => Promise<unknown>

/** What a voice is called in its library. Its id, as long as nobody answers. */
function useVoiceName(voice: CharacterVoice | null) {
  const [name, setName] = useState("")
  const engine = voice?.engine
  const id = voice?.id
  useEffect(() => {
    setName("")
    if (!engine) return
    let current = true
    getJson<Voice[]>(`/api/${engine}/voices`).then((voices) => current && setName(voices.find((v) => v.id === id)?.name ?? ""), () => {})
    return () => {
      current = false
    }
  }, [engine, id])
  return name || id
}

export function VoiceField({ face, onSave }: { face: Face; onSave: Save }) {
  const [open, setOpen] = useState(false)
  const name = useVoiceName(face.voice)
  return (
    <Field label="Voice (optional)" hint={face.voice ? undefined : "Without one, the mouth says the words in silence"}>
      <Button type="button" variant="outline" className="justify-start font-normal" onClick={() => setOpen(true)}>
        {face.voice ? <AudioLines /> : <VolumeX />}
        <span className="truncate">{face.voice ? `${name} · ${NAMES[face.voice.engine]}` : "No voice"}</span>
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex max-h-[calc(100dvh-2rem)] flex-col gap-0 p-0 sm:max-w-2xl" onInteractOutside={(e) => e.preventDefault()} onKeyDown={(e) => e.stopPropagation()}>
          {open && <Fields face={face} onSave={onSave} onClose={() => setOpen(false)} />}
        </DialogContent>
      </Dialog>
    </Field>
  )
}

function Fields({ face, onSave, onClose }: { face: Face; onSave: Save; onClose: () => void }) {
  const [voice, setVoice] = useState(face.voice)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const save = async () => {
    if (voice && !voice.id) return setError("This voice has no voice file yet: choose or make one, or pick \"No voice\"")
    setBusy(true)
    try {
      await onSave(voice)
      onClose()
    } catch (e) {
      setError(message(e))
      setBusy(false)
    }
  }
  return (
    <>
      <DialogHeader className="p-6 pb-3">
        <DialogTitle>The voice of {face.name}</DialogTitle>
        <DialogDescription>It is used for every text, also for those that your apps send.</DialogDescription>
      </DialogHeader>
      <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-4">
        <VoiceEditor value={voice} onChange={setVoice} name={face.name} use="face" api={API} />
      </div>
      <DialogFooter className="border-t p-4 sm:items-center">
        <Notice className="flex-1">{error}</Notice>
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="button" disabled={busy} onClick={save}>
          {busy && <Loader2 className="animate-spin" />} Save
        </Button>
      </DialogFooter>
    </>
  )
}
