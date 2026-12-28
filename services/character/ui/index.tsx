import { cn } from "cn"
import { MessageSquarePlus, Plus, UserRound } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { ask, confirm } from "@/components/dialogs"
import { ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { attempt, getJson, message, request, send } from "@/lib/api"
import { API, type Character as CharacterType, type Chat, EXAMPLES, load, roomName, sceneOf } from "./api"
import { Editor, type Subject } from "./editor"
import { RoomList } from "./list"
import { MeEditor, useMe } from "./me"
import { People } from "./people"
import { Room } from "./room"
import { useRooms, wide } from "./rooms"
import { LoadButton } from "./saved"
import { SceneEditor, type SceneSubject } from "./scene"
import { TemplateEditor } from "./template"

export default function Character() {
  return (
    <ServiceGate id="character" load={load}>
      {(people) => <CharacterPage first={people} />}
    </ServiceGate>
  )
}

function CharacterPage({ first }: { first: CharacterType[] }) {
  const { people, rooms, refresh, room, go } = useRooms(first)
  const [editing, setEditing] = useState<Subject | null>(null)
  const [scene, setScene] = useState<SceneSubject | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  const [managing, setManaging] = useState(false) // the characters
  const [templating, setTemplating] = useState(false) // the system message for all characters
  const { me, reload } = useMe()
  const [choosing, setChoosing] = useState(false) // your own voice
  const host = room && people.find((p) => p.id === room.character_id)

  /** Away from a chat that is gone. A phone goes back to the list. */
  const leave = (gone: (chat: Chat) => boolean) => {
    if (room && gone(room)) go((wide() && rooms.find((r) => !gone(r))?.id) || null)
  }
  const remove = async (character: CharacterType) => {
    if (!(await confirm({ title: `Delete ${character.name}?`, description: "Its memories, its voice messages and the chats with nobody else in them are deleted too. Chats with other characters go on without it. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${API}/characters/${character.id}`, { method: "DELETE" })
      leave((chat) => chat.characters.every((id) => id === character.id))
      await refresh()
    })
  }
  const removeChat = async (gone: Chat) => {
    if (!(await confirm({ title: `Delete "${roomName(gone, people)}"?`, description: "The messages and the memories of this chat are deleted. The characters stay, with what they remember in every chat. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${API}/chats/${gone.id}`, { method: "DELETE" })
      leave((chat) => chat.id === gone.id)
      await refresh()
    })
  }
  const rename = async (chat: Chat) => {
    const title = await ask({ title: "Rename this chat", value: chat.title, placeholder: roomName(chat, people), action: "Rename" })
    if (title) await attempt(async () => {
      // Its scene is replaced as a whole, so it had better be the latest.
      const now = await getJson<Chat>(`${API}/chats/${chat.id}`)
      await send("PUT", `${API}/chats/${chat.id}`, { ...sceneOf(now), title: title.slice(0, 80) })
      await refresh()
    })
  }
  const loaded = async (chat: string) => {
    await refresh()
    go(chat)
  }
  const list = (onDone?: () => void) => {
    /** Whatever is chosen here takes the place of the list on a phone. */
    const then = <T extends unknown[]>(work: (...args: T) => void) => (...args: T) => {
      onDone?.()
      work(...args)
    }
    return (
      <RoomList
        rooms={rooms}
        people={people}
        openId={room?.id}
        onOpen={then(go)}
        onNew={then(() => setScene({}))}
        onNewLike={then((like) => setScene({ like }))}
        onRename={then(rename)}
        onScene={then((chat) => setScene({ chat }))}
        onDelete={then(removeChat)}
        onPeople={then(() => setManaging(true))}
        onVoice={then(() => setChoosing(true))}
        onLoaded={async (chat) => {
          await loaded(chat)
          onDone?.()
        }}
      />
    )
  }

  return (
    <div className="flex h-full">
      <aside className={cn("bg-card shrink-0 border-r md:block md:w-72", room || !people.length ? "hidden" : "w-full")}>{list()}</aside>
      <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
        <SheetContent side="left" className="w-80 gap-0 p-0">
          <SheetHeader className="sr-only">
            <SheetTitle>Chats</SheetTitle>
            <SheetDescription>All your chats, and the characters in them</SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 pt-8">{list(() => setMenuOpen(false))}</div>
        </SheetContent>
      </Sheet>
      <div className={cn("min-w-0 flex-1", !room && people.length > 0 && "hidden md:block")}>
        {room && host ? (
          <Room key={room.id} character={host} people={people} room={room} me={me} onVoice={() => setChoosing(true)} onEdit={(character) => setEditing({ character })} onScene={(tab) => setScene({ chat: room, tab })} onNewChat={() => setScene({ like: room })} onDeleteChat={() => removeChat(room)} onMenu={() => setMenuOpen(true)} onChange={() => void refresh().catch((e) => toast.error(message(e)))} />
        ) : people.length ? (
          <NoRoom onNew={() => setScene({})} />
        ) : (
          <Welcome onStart={setEditing} onLoaded={loaded} />
        )}
      </div>
      <People open={managing} people={people} onClose={() => setManaging(false)} onNew={() => setEditing({})} onEdit={(character) => setEditing({ character })} onChat={(character) => setScene({ characters: [character.id] })} onDelete={remove} onLoaded={loaded} onTemplate={() => setTemplating(true)} />
      <Editor subject={editing} onClose={() => setEditing(null)} onSaved={async (character) => {
        await refresh()
        if (!editing?.character) go(character.chats[0].id) // a new one comes with a chat
      }} />
      <TemplateEditor open={templating} people={people} onClose={() => setTemplating(false)} onSaved={refresh} />
      <MeEditor open={choosing} onClose={() => setChoosing(false)} onSaved={reload} />
      <SceneEditor subject={scene} people={people} onClose={() => setScene(null)} onSaved={(saved) => loaded(saved.id)} />
    </div>
  )
}

/** No chat is open, or there is none any more. */
function NoRoom({ onNew }: { onNew: () => void }) {
  return (
    <div className="grid h-full place-items-center p-6">
      <div className="max-w-sm space-y-4 text-center">
        <MessageSquarePlus className="text-muted-foreground mx-auto size-10 opacity-50" />
        <p className="text-muted-foreground">Choose a chat on the left, or start one with any of your characters.</p>
        <Button onClick={onNew}>
          <MessageSquarePlus /> New chat
        </Button>
      </div>
    </div>
  )
}

function Welcome({ onStart, onLoaded }: { onStart: (subject: Subject) => void; onLoaded: (chat: string) => Promise<void> }) {
  return (
    <div className="grid h-full place-items-center overflow-y-auto p-6">
      <div className="max-w-lg space-y-6 text-center">
        <UserRound className="text-muted-foreground mx-auto size-10 opacity-50" />
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">Who do you want to talk to?</h1>
          <p className="text-muted-foreground">Make a character with a personality, a past and a voice. They remember what you tell them, and you can hear their mood.</p>
        </div>
        <div className="flex justify-center gap-2">
          <Button onClick={() => onStart({})}>
            <Plus /> New character
          </Button>
          <LoadButton onLoaded={onLoaded} />
        </div>
        <div className="space-y-2">
          <p className="text-muted-foreground text-xs">Or start from an example and change what you like</p>
          <div className="grid gap-3 sm:grid-cols-2">
            {EXAMPLES.map((e) => (
              <button key={e.tagline} type="button" onClick={() => onStart({ start: { ...e.profile, tagline: e.tagline }, scene: e.scene })} className="bg-card hover:border-ring focus-visible:ring-ring/50 flex items-center gap-3 rounded-lg border p-3 text-left outline-none transition-colors focus-visible:ring-[3px]">
                <span className="text-2xl">{e.emoji}</span>
                <span>
                  <span className="block font-medium">{e.profile.name}</span>
                  <span className="text-muted-foreground block text-xs">{e.tagline}</span>
                </span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
