import { Loader2 } from "lucide-react"
import { useState } from "react"
import { Hint, Notice, Segmented, TextArea, TextField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { message as reason, request, send } from "@/lib/api"
import { API, type Character, type Chat, chatName, EMPTY_SCENE, type Scene, sceneOf } from "./api"
import { MemoryList, useMemories } from "./memories"

type SceneProps = { value: Scene; onChange: (patch: Partial<Scene>) => void }

export function SceneFields({ value, onChange }: SceneProps) {
  const text = (key: Exclude<keyof Scene, "learns">) => ({ value: value[key], onChange: (v: string) => onChange({ [key]: v }) })
  return (
    <div className="space-y-4">
      <TextField label="Name of the chat" maxLength={80} placeholder="Friday night at the bar" {...text("title")} />
      <TextArea label="How they talk" maxLength={4000} placeholder="Short, dry sentences. Swears when nervous. Always answers in French." {...text("style")} />
      <TextArea label="The situation" maxLength={8000} placeholder="Where you two are, and what is going on" {...text("situation")} />
      <TextArea label="Who you are to them" maxLength={4000} placeholder="An old friend from school called Sam" {...text("user")} />
      <TextArea label="First message" maxLength={4000} placeholder="Well, look who's still alive." hint="Opens the conversation. Without one, you write first." {...text("greeting")} />
    </div>
  )
}

/** Whose memory gets what the character learns in a chat. */
export function LearnsField({ value, onChange, name }: SceneProps & { name: string }) {
  return (
    <div className="space-y-1.5">
      <Label>What {name} learns in this chat</Label>
      <Segmented
        aria-label={`What ${name} learns in this chat`}
        value={value.learns}
        onChange={(learns) => onChange({ learns })}
        options={[{ value: "character", label: "Remember in every chat" }, { value: "chat", label: "Only in this chat" }]}
      />
      <Hint>{value.learns === "character" ? `Goes to ${name}'s own memories, which stay when you delete the chat.` : `Stays between you two here, and goes when you delete the chat. ${name} still knows everything from the general memories.`}</Hint>
    </div>
  )
}

/** Which chat of a character to change. Without one, a new chat begins. */
export type SceneSubject = { character: Character; chat?: Chat }

export function SceneEditor({ subject, onClose, onSaved }: { subject: SceneSubject | null; onClose: () => void; onSaved: (chat: Chat) => Promise<void> }) {
  return (
    <Dialog open={subject !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex h-[calc(100dvh-2rem)] max-h-[52rem] flex-col gap-0 p-0 sm:max-w-3xl" onInteractOutside={(e) => e.preventDefault()}>
        {subject && <Fields subject={subject} onClose={onClose} onSaved={onSaved} />}
      </DialogContent>
    </Dialog>
  )
}

function Fields({ subject: { character, chat }, onClose, onSaved }: { subject: SceneSubject; onClose: () => void; onSaved: (chat: Chat) => Promise<void> }) {
  // A new chat starts out like the last one, which is easier to change than an empty page.
  const [scene, setScene] = useState<Scene>(() => (chat ? sceneOf(chat) : character.chats[0] ? { ...sceneOf(character.chats[0]), title: "" } : EMPTY_SCENE))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const memories = useMemories(character.id, chat?.id ?? "", setError)
  const props = { value: scene, onChange: (patch: Partial<Scene>) => setScene((now) => ({ ...now, ...patch })) }

  const save = async () => {
    setBusy(true)
    setError("")
    try {
      const saved = await send<Chat>(chat ? "PUT" : "POST", chat ? `${API}/chats/${chat.id}` : `${API}/characters/${character.id}/chats`, scene)
      try {
        await memories.save(character.id, saved.id)
      } catch (e) {
        // A new one is taken back, so that another Save doesn't make a second one.
        if (!chat) await request(`${API}/chats/${saved.id}`, { method: "DELETE" }).catch(() => {})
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

  return (
    <form
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(e) => {
        e.preventDefault()
        save()
      }}
    >
      <DialogHeader className="p-6 pb-3">
        <DialogTitle>{chat ? chatName(chat) : `New chat with ${character.name}`}</DialogTitle>
        <DialogDescription>{chat ? `This only concerns this chat, from the next reply on. ${character.name}'s other chats stay as they are.` : "The same character in another scene. Everything here is optional."}</DialogDescription>
      </DialogHeader>
      <Tabs defaultValue="scene" className="min-h-0 flex-1 gap-0">
        <TabsList className="mx-6 w-auto">
          <TabsTrigger value="scene">Scene</TabsTrigger>
          <TabsTrigger value="memory">Memories</TabsTrigger>
        </TabsList>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          <TabsContent value="scene">
            <SceneFields {...props} />
          </TabsContent>
          <TabsContent value="memory" className="space-y-5">
            <LearnsField {...props} name={character.name} />
            <div className="space-y-3">
              <div className="space-y-1.5">
                <Label>Memories of this chat</Label>
                <Hint>{character.name} only has these here, and they are deleted with the chat. Those for every chat are in {character.name}'s own settings.</Hint>
              </div>
              <MemoryList {...memories} movable />
            </div>
          </TabsContent>
        </div>
      </Tabs>
      <DialogFooter className="flex-row flex-wrap items-center justify-end border-t p-4">
        <Notice className="mr-auto">{error}</Notice>
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy}>
          {busy && <Loader2 className="animate-spin" />} {chat ? "Save" : "Start the chat"}
        </Button>
      </DialogFooter>
    </form>
  )
}
