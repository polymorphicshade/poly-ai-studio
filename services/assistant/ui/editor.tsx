import { Loader2 } from "lucide-react"
import { useState } from "react"
import { ModelField } from "@/components/chat-model"
import { Hint, Notice, SelectField, SwitchField, TextArea, TextField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { form, message as reason, request, send } from "@/lib/api"
import { PictureInput } from "@services/character/ui/editor"
import { MemoryList, useMemories } from "@services/character/ui/memories"
import { TemperamentEditor } from "@services/character/ui/temperament"
import { VoiceEditor } from "@services/character/ui/voice"
import { EFFORTS } from "@services/qwen-chat/ui/composer"
import { API, type Assistant, avatarUrl, EMPTY, type Profile } from "./api"

const KEYS = Object.keys(EMPTY) as (keyof Profile)[]

/** start: what a new one begins with. */
export type Subject = { assistant?: Assistant; start?: Partial<Profile> }

/** Makes an assistant, or changes one. Nothing is stored before Save. */
export function Editor({ subject, onClose, onSaved }: { subject: Subject | null; onClose: () => void; onSaved: (assistant: Assistant) => Promise<void> }) {
  return (
    <Dialog open={subject !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex h-[calc(100dvh-2rem)] flex-col gap-0 p-0 sm:max-w-4xl" onInteractOutside={(e) => e.preventDefault()}>
        {subject && <Fields subject={subject} onClose={onClose} onSaved={onSaved} />}
      </DialogContent>
    </Dialog>
  )
}

function Fields({ subject: { assistant, start }, onClose, onSaved }: { subject: Subject; onClose: () => void; onSaved: (assistant: Assistant) => Promise<void> }) {
  const [profile, setProfile] = useState<Profile>(() => ({ ...EMPTY, ...(assistant ? Object.fromEntries(KEYS.map((k) => [k, assistant[k]])) : start) }))
  const [picture, setPicture] = useState<File | null | undefined>() // undefined: as it was
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [tab, setTab] = useState("who")
  const set = (patch: Partial<Profile>) => setProfile((now) => ({ ...now, ...patch }))
  const text = (key: "name" | "tagline" | "instructions" | "personality" | "backstory" | "greeting") => ({ value: profile[key], onChange: (v: string) => set({ [key]: v }) })
  const id = assistant?.id
  const memories = useMemories(id, null, setError, `${API}/assistants`)

  const save = async () => {
    if (!profile.name.trim()) {
      setTab("who")
      return setError("The assistant needs a name")
    }
    if (profile.voice && !profile.voice.id) {
      setTab("voice")
      return setError("This voice has no voice file yet: choose or make one, or pick \"No voice\"")
    }
    setBusy(true)
    setError("")
    try {
      let saved = await send<Assistant>(id ? "PUT" : "POST", id ? `${API}/assistants/${id}` : `${API}/assistants`, profile)
      const base = `${API}/assistants/${saved.id}`
      try {
        if (picture) saved = await send<Assistant>("PUT", `${base}/avatar`, form({ image: picture }))
        else if (picture === null && assistant?.avatar) saved = await send<Assistant>("DELETE", `${base}/avatar`)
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

  const name = profile.name.trim() || "the assistant"
  return (
    <form
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(e) => {
        e.preventDefault()
        save()
      }}
    >
      <DialogHeader className="p-6 pb-3">
        <DialogTitle>{assistant ? `Edit ${assistant.name}` : "New assistant"}</DialogTitle>
        <DialogDescription>Only the name is needed. Whatever its character, it helps with anything.</DialogDescription>
      </DialogHeader>
      <Tabs value={tab} onValueChange={setTab} className="min-h-0 flex-1 gap-0">
        <TabsList className="mx-6 w-auto justify-start overflow-x-auto [scrollbar-width:none]">
          <TabsTrigger value="who">Assistant</TabsTrigger>
          <TabsTrigger value="answers">Answers</TabsTrigger>
          <TabsTrigger value="temperament">Temperament</TabsTrigger>
          <TabsTrigger value="voice">Voice</TabsTrigger>
          <TabsTrigger value="memory">Memories</TabsTrigger>
        </TabsList>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          <TabsContent value="who" className="space-y-4">
            <div className="flex gap-4">
              <PictureInput name={profile.name} current={assistant && avatarUrl(assistant)} picture={picture} onChange={setPicture} />
              <div className="min-w-0 flex-1 space-y-3">
                <TextField label="Name" maxLength={80} autoFocus {...text("name")} />
                <TextField label="In a few words" maxLength={200} placeholder="Clear answers, dry humour" {...text("tagline")} />
              </div>
            </div>
            <TextArea label="Personality" maxLength={8000} placeholder="Calm and precise. Says plainly when an idea won't work, and what would." hint="It shows in how the assistant says things, not in what it can do." {...text("personality")} />
            <TextArea label="Backstory" maxLength={16000} placeholder="Where the character comes from and what it cares about" {...text("backstory")} />
            <TextArea label="Greeting" maxLength={4000} placeholder="Hello. What are we working on today?" hint="The first message in every new chat." {...text("greeting")} />
          </TabsContent>
          <TabsContent value="answers" className="space-y-4">
            <TextArea label="Instructions" maxLength={20000} placeholder="You help the users of a cooking app. Give amounts in grams, and keep answers short enough to read next to the stove." hint="What the assistant is there for, and rules for its answers. They count more than its personality." className="min-h-32" {...text("instructions")} />
            <ModelField value={profile.model} onChange={(model) => set({ model })} />
            <SelectField label="Thinking" hint="How much the model thinks before it answers. Without thinking, answers and the voice come the fastest." value={profile.effort} onChange={(effort) => set({ effort })} options={EFFORTS} />
            <SwitchField label="Tools" hint="Search the web, read web pages, calculate, and use AI Studio, such as your notebook. You can also change this and the thinking for a while, under the message box." checked={profile.tools} onChange={(tools) => set({ tools })} />
          </TabsContent>
          <TabsContent value="temperament">
            <TemperamentEditor value={profile.temperament} onChange={(temperament) => set({ temperament })} name={name} />
          </TabsContent>
          <TabsContent value="voice" className="min-w-0">
            <VoiceEditor value={profile.voice} onChange={(voice) => set({ voice })} name={profile.name} api={API} />
          </TabsContent>
          <TabsContent value="memory" className="space-y-4">
            <SwitchField label="Takes notes" hint={`After each reply, ${name} notes what you told it about yourself, and knows it in every chat.`} checked={profile.remembers} onChange={(remembers) => set({ remembers })} />
            <Hint>What {name} remembers. It never changes what you write here yourself, and always knows it, also when it takes no notes.</Hint>
            <MemoryList {...memories} />
          </TabsContent>
        </div>
      </Tabs>
      <DialogFooter className="flex-row flex-wrap items-center justify-end border-t p-4">
        <Notice className="mr-auto">{error}</Notice>
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy}>
          {busy && <Loader2 className="animate-spin" />} {assistant ? "Save" : "Create"}
        </Button>
      </DialogFooter>
    </form>
  )
}
