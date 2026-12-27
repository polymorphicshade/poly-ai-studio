import { Loader2 } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { Hint, Notice, Segmented, SelectField, TextArea, TextField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { message as reason, request, send } from "@/lib/api"
import { API, avatarUrl, type Character, type Chat, EMPTY_SCENE, names, type Scene, sceneOf } from "./api"
import { Avatar } from "./avatar"
import { MemoryList, useMemories } from "./memories"

type SceneProps = { value: Scene; onChange: (patch: Partial<Scene>) => void }

export function SceneFields({ value, onChange }: SceneProps) {
  const text = (key: Exclude<keyof Scene, "learns">) => ({ value: value[key], onChange: (v: string) => onChange({ [key]: v }) })
  return (
    <div className="space-y-4">
      <TextField label="Name of the chat" maxLength={80} placeholder="Friday night at the bar" {...text("title")} />
      <TextArea label="How they talk" maxLength={4000} placeholder="Short, dry sentences. Swears when nervous. Always answers in French." {...text("style")} />
      <TextArea label="The situation" maxLength={8000} placeholder="Where you two are, and what is going on" hint="How it all starts. What happens later goes into Current context, above the message box." {...text("situation")} />
      <TextArea label="Who you are to them" maxLength={4000} placeholder="An old friend from school called Sam" {...text("user")} />
      <TextArea label="First message" maxLength={4000} placeholder="Well, look who's still alive." hint="Opens the conversation. Without one, you write first." {...text("greeting")} />
    </div>
  )
}

/** Whose memory gets what the characters learn in a chat. */
function LearnsField({ value, onChange, name, group }: SceneProps & { name: string; group: boolean }) {
  const own = group ? "the characters' own memories" : `${name}'s own memories`
  return (
    <div className="space-y-1.5">
      <Label>What {name} learns in this chat</Label>
      <Segmented
        aria-label={`What ${name} learns in this chat`}
        value={value.learns}
        onChange={(learns) => onChange({ learns })}
        options={[{ value: "character", label: "Remember in every chat" }, { value: "chat", label: "Only in this chat" }]}
      />
      <Hint>{value.learns === "character" ? `Goes to ${own}, which stay when you delete the chat.` : `Stays here, and goes when you delete the chat. What is in ${own} is still known here.`}</Hint>
    </div>
  )
}

const MOST = 8 // characters in a chat

/** Who is in the chat. */
function CastField({ people, value, least, onChange }: { people: Character[]; value: string[]; /** How many have to stay. */ least: number; onChange: (value: string[]) => void }) {
  const cast = value.flatMap((id) => people.find((p) => p.id === id) ?? [])
  return (
    <div className="space-y-4">
      <Hint>Everyone in a chat hears what is said, and you decide who speaks next. They know each other's names and the few words under them. Write under "The situation" what else they know about each other.</Hint>
      <div role="group" aria-label="Characters in this chat" className="divide-y rounded-lg border">
        {people.map((p) => {
          const isIn = value.includes(p.id)
          return (
            <label key={p.id} className="hover:bg-muted flex cursor-pointer items-center gap-3 p-2.5 first:rounded-t-lg last:rounded-b-lg has-disabled:cursor-default has-disabled:opacity-60">
              <Checkbox checked={isIn} disabled={isIn ? value.length <= least : value.length >= MOST} onCheckedChange={(on) => onChange(on ? [...value, p.id] : value.filter((id) => id !== p.id))} />
              <Avatar name={p.name} src={avatarUrl(p)} className="size-8 text-xs" />
              <span className="min-w-0">
                <span className="block truncate font-medium">{p.name}</span>
                {p.tagline && <span className="text-muted-foreground block truncate text-xs">{p.tagline}</span>}
              </span>
            </label>
          )
        })}
      </div>
      {people.length === 1 && <Hint>Make or load another character to have more than one in a chat.</Hint>}
      {cast.length > 1 && <SelectField label="Who says the first message" value={value[0]} onChange={(id) => onChange([id, ...value.filter((other) => other !== id)])} options={cast.map((p) => ({ value: p.id, label: p.name }))} />}
    </div>
  )
}

type Savers = Map<string, ReturnType<typeof useMemories>["save"]>

/** What one of the characters only remembers in this chat. ``savers`` gets what stores it, to be called with the rest of the form. */
function ChatMemories({ character, chat, savers, onError }: { character: Character; chat: string; savers: Savers; onError: (reason: string) => void }) {
  const { save, ...memories } = useMemories(character.id, chat, onError)
  useEffect(() => {
    savers.set(character.id, save)
    return () => void savers.delete(character.id)
  })
  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        <Label>What {character.name} remembers of this chat</Label>
        <Hint>{character.name} only has these here, and they are deleted with the chat. Those for every chat are in {character.name}'s own settings.</Hint>
      </div>
      <MemoryList {...memories} movable />
    </div>
  )
}

export type SceneTab = "scene" | "cast" | "memory"
/** Which chat to change. Without one, a new chat begins: with the scene and the characters of the one it is to be ``like``, with these ``characters``, or
 * with nothing chosen yet. */
export type SceneSubject = { chat?: Chat; like?: Chat; characters?: string[]; tab?: SceneTab }
type EditorProps = { /** Everyone there is. */ people: Character[]; onClose: () => void; onSaved: (chat: Chat) => Promise<void> }

export function SceneEditor({ subject, ...props }: EditorProps & { subject: SceneSubject | null }) {
  return (
    <Dialog open={subject !== null} onOpenChange={(open) => !open && props.onClose()}>
      <DialogContent className="flex h-[calc(100dvh-2rem)] max-h-[52rem] flex-col gap-0 p-0 sm:max-w-3xl" onInteractOutside={(e) => e.preventDefault()}>
        {subject && <Fields subject={subject} {...props} />}
      </DialogContent>
    </Dialog>
  )
}

function Fields({ subject: { chat, like, characters, tab: first }, people, onClose, onSaved }: EditorProps & { subject: SceneSubject }) {
  const [ids, setIds] = useState(() => (chat ?? like)?.characters ?? characters ?? (people.length === 1 ? [people[0].id] : []))
  const [tab, setTab] = useState<string>(first ?? (ids.length ? "scene" : "cast"))
  const [scene, setScene] = useState<Scene>(() => {
    if (chat) return sceneOf(chat)
    // A new chat with someone starts out like the last one, which is easier to change than an empty page.
    const before = like ?? people.find((p) => p.id === characters?.[0])?.chats[0]
    return before ? { ...sceneOf(before), title: "" } : EMPTY_SCENE
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const cast = ids.flatMap((id) => people.find((p) => p.id === id) ?? [])
  const savers = useRef<Savers>(new Map()).current
  const props = { value: scene, onChange: (patch: Partial<Scene>) => setScene((now) => ({ ...now, ...patch })) }

  const save = async () => {
    if (!ids.length) {
      setTab("cast")
      return setError("Choose who is in the chat")
    }
    setBusy(true)
    setError("")
    try {
      const saved = await send<Chat>(chat ? "PUT" : "POST", chat ? `${API}/chats/${chat.id}` : `${API}/characters/${ids[0]}/chats`, { ...scene, characters: ids })
      try {
        for (const [id, saveMemories] of savers) await saveMemories(id, saved.id)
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
        <DialogTitle>{chat ? chat.title || names(cast) : cast.length ? `New chat with ${names(cast)}` : "New chat"}</DialogTitle>
        <DialogDescription>{chat ? "This only concerns this chat, from the next reply on. Other chats stay as they are." : "Any of your characters, alone or together, in a scene of their own. Only who is in it is needed."}</DialogDescription>
      </DialogHeader>
      <Tabs value={tab} onValueChange={setTab} className="min-h-0 flex-1 gap-0">
        <TabsList className="mx-6 w-auto">
          <TabsTrigger value="scene">Scene</TabsTrigger>
          <TabsTrigger value="cast">Characters</TabsTrigger>
          <TabsTrigger value="memory">Memories</TabsTrigger>
        </TabsList>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          <TabsContent value="scene">
            <SceneFields {...props} />
          </TabsContent>
          <TabsContent value="cast">
            <CastField people={people} value={ids} least={chat ? 1 : 0} onChange={setIds} />
          </TabsContent>
          {/* Always there, because what was changed in it is saved with the rest. */}
          <TabsContent value="memory" forceMount className="space-y-6 data-[state=inactive]:hidden">
            {!cast.length && <Hint>Choose who is in the chat first, under Characters.</Hint>}
            {cast.length > 0 && <LearnsField {...props} name={cast.length > 1 ? "everyone" : names(cast)} group={cast.length > 1} />}
            {cast.map((c) => (
              <ChatMemories key={c.id} character={c} chat={chat?.id ?? ""} savers={savers} onError={setError} />
            ))}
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
