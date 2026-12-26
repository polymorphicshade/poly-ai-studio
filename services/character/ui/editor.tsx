import { cn } from "cn"
import { ImagePlus, Loader2 } from "lucide-react"
import { useRef, useState } from "react"
import { useDrop } from "@/components/images"
import { Hint, Notice, TextArea, TextField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { form, message as reason, request, send } from "@/lib/api"
import { useObjectUrl } from "@/lib/hooks"
import { AgentField } from "./agent"
import { API, avatarUrl, type Character, EMPTY_SCENE, type Profile, type Scene } from "./api"
import { Avatar } from "./avatar"
import { MemoryList, useMemories } from "./memories"
import { ModelField } from "./model"
import { SceneFields } from "./scene"
import { SystemMessageEditor } from "./system-message"
import { TemperamentEditor } from "./temperament"
import { VoiceEditor } from "./voice"

const EMPTY: Profile = { name: "", tagline: "", personality: "", backstory: "", temperament: {}, voice: null, model: "", system_message: "", agent: false }
const KEYS = Object.keys(EMPTY) as (keyof Profile)[]

/** start and scene: what a new character and its first chat begin with. */
export type Subject = { character?: Character; start?: Partial<Profile>; scene?: Partial<Scene> }

/** Makes a character, or changes one. Nothing is stored before Save. */
export function Editor({ subject, onClose, onSaved }: { subject: Subject | null; onClose: () => void; onSaved: (character: Character) => Promise<void> }) {
  return (
    <Dialog open={subject !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex h-[calc(100dvh-2rem)] flex-col gap-0 p-0 sm:max-w-4xl" onInteractOutside={(e) => e.preventDefault()}>
        {subject && <Fields subject={subject} onClose={onClose} onSaved={onSaved} />}
      </DialogContent>
    </Dialog>
  )
}

function Fields({ subject: { character, start, scene: begin }, onClose, onSaved }: { subject: Subject; onClose: () => void; onSaved: (character: Character) => Promise<void> }) {
  const [profile, setProfile] = useState<Profile>(() => ({ ...EMPTY, ...(character ? Object.fromEntries(KEYS.map((k) => [k, character[k]])) : start) }))
  const [picture, setPicture] = useState<File | null | undefined>() // undefined: as it was
  const [scene, setScene] = useState<Scene>({ ...EMPTY_SCENE, ...begin })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [tab, setTab] = useState("who")
  const set = (patch: Partial<Profile>) => setProfile((now) => ({ ...now, ...patch }))
  const text = (key: Exclude<keyof Profile, "voice" | "temperament" | "agent">) => ({ value: profile[key], onChange: (v: string) => set({ [key]: v }) })
  const id = character?.id
  const memories = useMemories(id, null, setError)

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
      let saved = await send<Character>(id ? "PUT" : "POST", id ? `${API}/characters/${id}` : `${API}/characters`, id ? profile : { ...profile, chat: scene })
      const base = `${API}/characters/${saved.id}`
      try {
        if (picture) saved = await send<Character>("PUT", `${base}/avatar`, form({ image: picture }))
        else if (picture === null && character?.avatar) saved = await send<Character>("DELETE", `${base}/avatar`)
        await memories.save(saved.id, null)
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
        <TabsList className="mx-6 w-auto justify-start overflow-x-auto [scrollbar-width:none]">
          <TabsTrigger value="who">Character</TabsTrigger>
          <TabsTrigger value="temperament">Temperament</TabsTrigger>
          {!character && <TabsTrigger value="scene">First scene</TabsTrigger>}
          <TabsTrigger value="voice">Voice</TabsTrigger>
          <TabsTrigger value="memory">Memories</TabsTrigger>
          <TabsTrigger value="system">System message</TabsTrigger>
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
            <AgentField value={profile.agent} onChange={(agent) => set({ agent })} />
          </TabsContent>
          <TabsContent value="temperament">
            <TemperamentEditor value={profile.temperament} onChange={(temperament) => set({ temperament })} name={name} />
          </TabsContent>
          {!character && (
            <TabsContent value="scene" className="space-y-4">
              <Hint>For your first chat with {name}. You can have more chats later, each with a scene of its own.</Hint>
              <SceneFields value={scene} onChange={(patch) => setScene((now) => ({ ...now, ...patch }))} />
            </TabsContent>
          )}
          <TabsContent value="voice" className="min-w-0">
            <VoiceEditor value={profile.voice} onChange={(voice) => set({ voice })} name={profile.name} />
          </TabsContent>
          <TabsContent value="memory" className="space-y-3">
            <Hint>What {name} knows for good, in every chat. Characters add to this by themselves when you tell them something worth remembering. They never change what you write here. A chat can have memories of its own: see its settings.</Hint>
            <MemoryList {...memories} />
          </TabsContent>
          <TabsContent value="system">
            <SystemMessageEditor value={profile.system_message} onChange={(system_message) => set({ system_message })} name={name} />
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
