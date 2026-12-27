import { cn } from "cn"
import { AudioLines, Loader2, MessageSquarePlus, Plus, UserRound, Users } from "lucide-react"
import { useState } from "react"
import { confirm } from "@/components/dialogs"
import { ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { attempt, message, request } from "@/lib/api"
import { API, avatarUrl, type Character as CharacterType, type Chat, chatName, EXAMPLES, load } from "./api"
import { Avatar } from "./avatar"
import { Editor, type Subject } from "./editor"
import { MeEditor, useMe } from "./me"
import { toast } from "sonner"
import { Room } from "./room"
import { useCharacters } from "./rooms"
import { LoadButton } from "./saved"
import { SceneEditor, type SceneSubject } from "./scene"

export default function Character() {
  return (
    <ServiceGate id="character" load={load}>
      {(rows) => <CharacterPage first={rows} />}
    </ServiceGate>
  )
}

function CharacterPage({ first }: { first: CharacterType[] }) {
  const { rows, refresh, open, chat, go } = useCharacters(first)
  const [editing, setEditing] = useState<Subject | null>(null)
  const [scene, setScene] = useState<SceneSubject | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  const { me, reload } = useMe()
  const [choosing, setChoosing] = useState(false) // your own voice

  const remove = async (character: CharacterType) => {
    if (!(await confirm({ title: `Delete ${character.name}?`, description: "Its chats, memories and voice messages are deleted too. Chats with other characters go on without it. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${API}/characters/${character.id}`, { method: "DELETE" })
      go(rows.find((r) => r.id !== character.id)?.id ?? null)
      await refresh()
    })
  }
  const removeChat = async (character: CharacterType, gone: Chat) => {
    if (!(await confirm({ title: `Delete "${chatName(gone)}"?`, description: "The messages and the memories of this chat are deleted. What the characters remember in every chat stays. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${API}/chats/${gone.id}`, { method: "DELETE" })
      go(character.id)
      await refresh()
    })
  }
  const loaded = async (character: string, chat: string) => {
    await refresh()
    go(character, chat)
  }
  const list = (onOpen?: () => void) => (
    <Contacts rows={rows} openId={open?.id} chatId={chat?.id} onNew={() => {
      onOpen?.()
      setEditing({})
    }} onVoice={() => {
      onOpen?.()
      setChoosing(true)
    }} onNewChat={(character) => {
      onOpen?.()
      setScene({ character })
    }} onOpen={(id, chat) => {
      go(id, chat)
      onOpen?.()
    }} onLoaded={async (character, chat) => {
      await loaded(character, chat)
      onOpen?.()
    }} />
  )

  return (
    <div className="flex h-full">
      <aside className={cn("bg-card shrink-0 border-r md:block md:w-72", open || !rows.length ? "hidden" : "w-full")}>{list()}</aside>
      <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
        <SheetContent side="left" className="w-80 gap-0 p-0">
          <SheetHeader className="sr-only">
            <SheetTitle>Characters</SheetTitle>
            <SheetDescription>Everyone you can chat with</SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 pt-8">{list(() => setMenuOpen(false))}</div>
        </SheetContent>
      </Sheet>
      <div className={cn("min-w-0 flex-1", !open && rows.length > 0 && "hidden md:block")}>
        {open && chat ? (
          <Room key={chat.id} character={open} people={rows} room={chat} me={me} onVoice={() => setChoosing(true)} onEdit={(character) => setEditing({ character })} onScene={(tab) => setScene({ character: open, chat, tab })} onNewChat={() => setScene({ character: open })} onDelete={() => remove(open)} onDeleteChat={() => removeChat(open, chat)} onMenu={() => setMenuOpen(true)} onChange={() => void refresh().catch((e) => toast.error(message(e)))} />
        ) : open ? (
          <NoChat character={open} onNewChat={() => setScene({ character: open })} onEdit={() => setEditing({ character: open })} onDelete={() => remove(open)} onBack={() => go(null)} />
        ) : (
          <Welcome onStart={setEditing} onLoaded={loaded} />
        )}
      </div>
      <Editor subject={editing} onClose={() => setEditing(null)} onSaved={async (character) => {
        await refresh()
        if (character.id !== open?.id) go(character.id)
      }} />
      <MeEditor open={choosing} onClose={() => setChoosing(false)} onSaved={reload} />
      <SceneEditor subject={scene} people={rows} onClose={() => setScene(null)} onSaved={async (saved) => {
        await refresh()
        go(open && saved.characters.includes(open.id) ? open.id : saved.character_id, saved.id)
      }} />
    </div>
  )
}

function when(seconds: number): string {
  const date = new Date(seconds * 1000)
  return date.toDateString() === new Date().toDateString() ? date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : date.toLocaleDateString(undefined, { day: "numeric", month: "short" })
}

/** What a chat looks like in the list: what happens in it, or else its last message. */
function preview({ last, state, characters }: Chat, rows: CharacterType[]): string | null {
  if (state === "thinking") return "typing…"
  const speaker = last?.role === "user" ? "You" : last?.role === "narrator" ? "Narrator" : characters.length > 1 && rows.find((r) => r.id === last?.character_id)?.name
  return last && `${speaker ? `${speaker}: ` : ""}${last.text.replaceAll("*", "")}`
}

type ContactsProps = { rows: CharacterType[]; openId?: string; chatId?: string; onOpen: (id: string, chat?: string) => void; onNew: () => void; onVoice: () => void; onNewChat: (character: CharacterType) => void; onLoaded: (character: string, chat: string) => Promise<void> }

/** Everyone, and the chats with the one that is open. */
function Contacts({ rows, openId, chatId, onOpen, onNew, onVoice, onNewChat, onLoaded }: ContactsProps) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex gap-2 p-3">
        <Button variant="outline" className="flex-1 justify-start" onClick={onNew}>
          <Plus /> New character
        </Button>
        <LoadButton onLoaded={onLoaded} />
      </div>
      <nav aria-label="Characters" className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
        {rows.map((row) => {
          const isOpen = row.id === openId
          const latest = row.chats[0]
          const busy = row.chats.find((c) => c.state !== "idle")
          return (
            <div key={row.id}>
              <button type="button" aria-current={isOpen ? "page" : undefined} onClick={() => isOpen || onOpen(row.id)} className={cn("focus-visible:ring-ring/50 flex w-full items-center gap-3 rounded-md p-2 text-left outline-none focus-visible:ring-[3px]", isOpen ? "bg-accent" : "hover:bg-muted")}>
                <Avatar name={row.name} src={avatarUrl(row)} className="size-10" />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline gap-2">
                    <span className="truncate font-medium">{row.name}</span>
                    {latest?.last && <span className="text-muted-foreground ml-auto shrink-0 text-xs">{when(latest.last.created)}</span>}
                  </span>
                  <span className="text-muted-foreground flex items-center gap-1.5 text-xs">
                    {busy && <Loader2 className="text-primary size-3 shrink-0 animate-spin" />}
                    <span className="truncate">{(latest && preview(busy ?? latest, rows)) || row.tagline || "No messages yet"}</span>
                  </span>
                </span>
              </button>
              {isOpen && (
                <div role="group" aria-label={`Chats with ${row.name}`} className="mt-0.5 mb-2 ml-6 space-y-0.5 border-l pl-2">
                  {row.chats.map((c) => (
                    <button key={c.id} type="button" aria-current={c.id === chatId ? "true" : undefined} title={preview(c, rows) ?? undefined} onClick={() => onOpen(row.id, c.id)} className={cn("focus-visible:ring-ring/50 flex w-full items-center gap-1.5 rounded-md px-2 py-1.5 text-left text-xs outline-none focus-visible:ring-[3px]", c.id === chatId ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted")}>
                      {c.characters.length > 1 && <Users className="size-3 shrink-0" aria-label="Several characters" />}
                      <span className="truncate">{chatName(c)}</span>
                      {c.state !== "idle" ? <Loader2 className="text-primary ml-auto size-3 shrink-0 animate-spin" /> : <span className="text-muted-foreground ml-auto shrink-0 font-normal">{when(c.last?.created ?? c.created)}</span>}
                    </button>
                  ))}
                  <button type="button" onClick={() => onNewChat(row)} className="text-muted-foreground hover:bg-muted hover:text-foreground focus-visible:ring-ring/50 flex w-full items-center gap-1.5 rounded-md px-2 py-1.5 text-left text-xs outline-none focus-visible:ring-[3px]">
                    <MessageSquarePlus className="size-3.5" /> New chat
                  </button>
                </div>
              )}
            </div>
          )
        })}
        {!rows.length && <p className="text-muted-foreground p-4 text-center">Your characters appear here</p>}
      </nav>
      <div className="border-t p-2">
        <Button variant="ghost" className="text-muted-foreground w-full justify-start" onClick={onVoice}>
          <AudioLines /> Your voice
        </Button>
      </div>
    </div>
  )
}

/** A character whose chats were all deleted. */
function NoChat({ character, onNewChat, onEdit, onDelete, onBack }: { character: CharacterType; onNewChat: () => void; onEdit: () => void; onDelete: () => void; onBack: () => void }) {
  return (
    <div className="grid h-full place-items-center overflow-y-auto p-6">
      <div className="max-w-sm space-y-4 text-center">
        <Avatar name={character.name} src={avatarUrl(character)} className="mx-auto size-24 text-3xl" />
        <div className="space-y-1">
          <h1 className="text-lg font-medium">{character.name}</h1>
          <p className="text-muted-foreground">There is no chat with {character.name} at the moment.</p>
        </div>
        <Button onClick={onNewChat}>
          <MessageSquarePlus /> New chat
        </Button>
        <div className="flex justify-center gap-1">
          <Button variant="ghost" size="sm" className="md:hidden" onClick={onBack}>
            All characters
          </Button>
          <Button variant="ghost" size="sm" onClick={onEdit}>
            Edit
          </Button>
          <Button variant="ghost" size="sm" className="text-destructive" onClick={onDelete}>
            Delete
          </Button>
        </div>
      </div>
    </div>
  )
}

function Welcome({ onStart, onLoaded }: { onStart: (subject: Subject) => void; onLoaded: (character: string, chat: string) => Promise<void> }) {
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
