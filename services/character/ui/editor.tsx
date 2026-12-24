import { cn } from "cn"
import { ImagePlus, Loader2, Plus, X } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { useDrop } from "@/components/images"
import { Hint, Notice, TextArea, TextField } from "@/components/fields"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import { form, getJson, message as reason, request, send } from "@/lib/api"
import { uid } from "@/lib/format"
import { useObjectUrl } from "@/lib/hooks"
import { API, avatarUrl, type Character, type Memory, type Profile } from "./api"
import { Avatar } from "./avatar"
import { ModelField } from "./model"
import { VoiceEditor } from "./voice"

const EMPTY: Profile = { name: "", tagline: "", personality: "", backstory: "", style: "", situation: "", user: "", greeting: "", voice: null, model: "" }
const KEYS = Object.keys(EMPTY) as (keyof Profile)[]
type Draft = { key: string; id?: number; text: string; learned: boolean }

export type Subject = { character?: Character; start?: Partial<Profile> }

/** Makes a character, or changes one. Nothing is stored before Save. */
export function Editor({ subject, onClose, onSaved }: { subject: Subject | null; onClose: () => void; onSaved: (character: Character) => Promise<void> }) {
  return (
    <Dialog open={subject !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex h-[min(52rem,calc(100dvh-2rem))] flex-col gap-0 p-0 sm:max-w-2xl" onInteractOutside={(e) => e.preventDefault()}>
        {subject && <Fields subject={subject} onClose={onClose} onSaved={onSaved} />}
      </DialogContent>
    </Dialog>
  )
}

function Fields({ subject: { character, start }, onClose, onSaved }: { subject: Subject; onClose: () => void; onSaved: (character: Character) => Promise<void> }) {
  const [profile, setProfile] = useState<Profile>(() => ({ ...EMPTY, ...(character ? Object.fromEntries(KEYS.map((k) => [k, character[k]])) : start) }))
  const [picture, setPicture] = useState<File | null | undefined>() // undefined: as it was
  const [known, setKnown] = useState<Memory[]>([])
  const [memories, setMemories] = useState<Draft[] | null>(character ? null : [])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [tab, setTab] = useState("who")
  const set = (patch: Partial<Profile>) => setProfile((now) => ({ ...now, ...patch }))
  const text = (key: Exclude<keyof Profile, "voice">) => ({ value: profile[key], onChange: (v: string) => set({ [key]: v }) })
  const id = character?.id
  useEffect(() => {
    if (!id) return
    getJson<Memory[]>(`${API}/characters/${id}/memories`).then((found) => {
      setKnown(found)
      setMemories(found.map((m) => ({ ...m, key: String(m.id) })))
    }, (e) => setError(reason(e)))
  }, [id])

  const save = async () => {
    if (!profile.name.trim()) {
      setTab("who")
      return setError("The character needs a name")
    }
    if (profile.voice && !profile.voice.id) {
      setTab("voice")
      return setError("This voice has no voice file yet: choose or make one, or pick \"No voice\"")
    }
    setBusy(true)
    setError("")
    try {
      let saved = await send<Character>(id ? "PUT" : "POST", id ? `${API}/characters/${id}` : `${API}/characters`, profile)
      const base = `${API}/characters/${saved.id}`
      try {
        if (picture) saved = await send<Character>("PUT", `${base}/avatar`, form({ image: picture }))
        else if (picture === null && character?.avatar) saved = await send<Character>("DELETE", `${base}/avatar`)
        if (memories) {
          const kept = new Map(memories.flatMap((m) => (m.id && m.text.trim() ? [[m.id, m.text.trim()] as const] : [])))
          for (const m of known) {
            if (!kept.has(m.id)) await request(`${base}/memories/${m.id}`, { method: "DELETE" })
            else if (kept.get(m.id) !== m.text) await send("PUT", `${base}/memories/${m.id}`, { text: kept.get(m.id) })
          }
          for (const m of memories) if (!m.id && m.text.trim()) await send("POST", `${base}/memories`, { text: m.text })
        }
      } catch (e) {
        // A new one is taken back, so that another Save doesn't make a second one.
        if (!id) await request(base, { method: "DELETE" }).catch(() => {})
        throw e
      }
      await onSaved(saved)
      onClose()
    } catch (e) {
      setError(reason(e))
    } finally {
      setBusy(false)
    }
  }

  const name = profile.name.trim() || "the character"
  return (
    <form
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(e) => {
        e.preventDefault()
        save()
      }}
    >
      <DialogHeader className="p-6 pb-3">
        <DialogTitle>{character ? `Edit ${character.name}` : "New character"}</DialogTitle>
        <DialogDescription>Only the name is needed. The more you write, the more of a person it becomes.</DialogDescription>
      </DialogHeader>
      <Tabs value={tab} onValueChange={setTab} className="min-h-0 flex-1 gap-0">
        <TabsList className="mx-6 w-auto">
          <TabsTrigger value="who">Character</TabsTrigger>
          <TabsTrigger value="scene">Scene</TabsTrigger>
          <TabsTrigger value="voice">Voice</TabsTrigger>
          <TabsTrigger value="memory">Memories</TabsTrigger>
        </TabsList>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          <TabsContent value="who" className="space-y-4">
            <div className="flex gap-4">
              <PictureInput name={profile.name} current={character && avatarUrl(character)} picture={picture} onChange={setPicture} />
              <div className="min-w-0 flex-1 space-y-3">
                <TextField label="Name" maxLength={80} autoFocus {...text("name")} />
                <TextField label="In a few words" maxLength={200} placeholder="Bartender with a sharp tongue" {...text("tagline")} />
              </div>
            </div>
            <TextArea label="Personality" maxLength={8000} placeholder="Sarcastic, proud, secretly kind. Can't stand rudeness." hint="Also say how the character takes things: an insult, a compliment, bad news. That decides the mood, and with it the voice." {...text("personality")} />
            <TextArea label="Backstory" maxLength={16000} placeholder="Where they grew up, what they do, what they lost, who matters to them" {...text("backstory")} />
            <ModelField value={profile.model} onChange={(model) => set({ model })} />
          </TabsContent>
          <TabsContent value="scene" className="space-y-4">
            <TextArea label="How they talk" maxLength={4000} placeholder="Short, dry sentences. Swears when nervous. Always answers in French." {...text("style")} />
            <TextArea label="The situation" maxLength={8000} placeholder="Where you two are, and what is going on" {...text("situation")} />
            <TextArea label="Who you are to them" maxLength={4000} placeholder="An old friend from school called Sam" {...text("user")} />
            <TextArea label="First message" maxLength={4000} placeholder="Well, look who's still alive." hint="Opens the conversation. Without one, you write first." {...text("greeting")} />
          </TabsContent>
          <TabsContent value="voice" className="min-w-0">
            <VoiceEditor value={profile.voice} onChange={(voice) => set({ voice })} name={profile.name} />
          </TabsContent>
          <TabsContent value="memory" className="space-y-3">
            <Hint>What {name} knows for good. Characters add to this by themselves when you tell them something worth remembering. They never change what you write here.</Hint>
            {memories === null && <Loader2 className="text-muted-foreground mx-auto size-5 animate-spin" />}
            {memories?.map((m, i) => (
              <div key={m.key} className="flex items-start gap-2">
                <Textarea aria-label={`Memory ${i + 1}`} rows={1} maxLength={1000} className="min-h-9 resize-none py-1.5" value={m.text} onChange={(e) => setMemories(memories.with(i, { ...m, text: e.target.value }))} />
                {m.learned && <Badge variant="secondary" className="mt-2">Learned</Badge>}
                <Button type="button" variant="ghost" size="icon" aria-label={`Forget memory ${i + 1}`} title="Forget this" onClick={() => setMemories(memories.toSpliced(i, 1))}>
                  <X />
                </Button>
              </div>
            ))}
            <Button type="button" variant="outline" size="sm" disabled={!memories} onClick={() => setMemories([...(memories ?? []), { key: uid(), text: "", learned: false }])}>
              <Plus /> Add a memory
            </Button>
          </TabsContent>
        </div>
      </Tabs>
      <DialogFooter className="flex-row flex-wrap items-center justify-end border-t p-4">
        <Notice className="mr-auto">{error}</Notice>
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy}>
          {busy && <Loader2 className="animate-spin" />} {character ? "Save" : "Create"}
        </Button>
      </DialogFooter>
    </form>
  )
}

function PictureInput({ name, current, picture, onChange }: { name: string; current?: string; picture: File | null | undefined; onChange: (picture: File | null) => void }) {
  const input = useRef<HTMLInputElement>(null)
  const chosen = useObjectUrl(picture)
  const { over, props } = useDrop(([file]) => onChange(file))
  const src = picture === undefined ? current : picture ? chosen : undefined
  return (
    <div className="flex flex-col items-center gap-1" {...props}>
      <button type="button" aria-label="Choose a picture" title="Choose a picture, or drop one here" onClick={() => input.current?.click()} className={cn("group focus-visible:ring-ring/50 relative size-28 rounded-full outline-none focus-visible:ring-[3px]", over && "ring-primary ring-2")}>
        <Avatar name={name} src={src} className="size-28 text-3xl" />
        <span className={cn("absolute inset-0 grid place-items-center rounded-full bg-black/50 text-white transition-opacity", src || name ? "opacity-0 group-hover:opacity-100 group-focus-visible:opacity-100" : "bg-muted text-muted-foreground")}>
          <ImagePlus className="size-6" />
        </span>
      </button>
      {src ? (
        <Button type="button" variant="ghost" size="sm" className="h-6 text-xs" onClick={() => onChange(null)}>
          Remove
        </Button>
      ) : (
        <span className="text-muted-foreground text-xs">Picture</span>
      )}
      <input ref={input} type="file" accept="image/*" hidden aria-label="Picture" onChange={(e) => {
        const file = e.target.files?.[0]
        e.target.value = ""
        if (file) onChange(file)
      }} />
    </div>
  )
}
