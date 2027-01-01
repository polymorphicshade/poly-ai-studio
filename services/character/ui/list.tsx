import { cn } from "cn"
import { AudioLines, Clapperboard, Download, Loader2, MessageSquarePlus, MoreHorizontal, Pencil, Search, Trash2, UserRound } from "lucide-react"
import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { castOf, type Character, type Chat, findRooms, lastActive, names, roomLabels } from "./api"
import { Avatars } from "./avatar"
import { LoadButton, scenarioFile } from "./saved"

function when(seconds: number): string {
  const date = new Date(seconds * 1000)
  return date.toDateString() === new Date().toDateString() ? date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : date.toLocaleDateString(undefined, { day: "numeric", month: "short" })
}

/** What a chat looks like in the list: what happens in it, or else its last message. */
function preview({ last, state, characters }: Chat, people: Character[]): string {
  if (state === "thinking") return "typing…"
  if (!last) return "No messages yet"
  const speaker = last.role === "user" ? "You" : last.role === "narrator" ? "Narrator" : last.role === "director" ? "Story" : characters.length > 1 && people.find((p) => p.id === last.character_id)?.name
  return `${speaker ? `${speaker}: ` : ""}${last.text.replaceAll("*", "")}`
}

type RoomListProps = {
  rooms: Chat[]
  people: Character[]
  openId?: string
  onOpen: (chat: string) => void
  onNew: () => void
  /** Another chat with the same characters and scene. */
  onNewLike: (chat: Chat) => void
  onRename: (chat: Chat) => void
  onScene: (chat: Chat) => void
  onDelete: (chat: Chat) => void
  /** To see, make and change characters. */
  onPeople: () => void
  /** To choose your own voice. */
  onVoice: () => void
  onLoaded: (chat: string) => Promise<void>
}

/** The left panel: every chat room, whoever is in it, the one last talked in first. */
export function RoomList({ rooms, people, openId, onOpen, onNew, onNewLike, onRename, onScene, onDelete, onPeople, onVoice, onLoaded }: RoomListProps) {
  const [query, setQuery] = useState("")
  const found = findRooms(rooms, people, query)
  const labels = roomLabels(rooms, people)
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="space-y-2 p-3">
        <div className="flex gap-2">
          <Button variant="outline" className="flex-1 justify-start" disabled={!people.length} onClick={onNew}>
            <MessageSquarePlus /> New chat
          </Button>
          <LoadButton onLoaded={onLoaded} />
        </div>
        {rooms.length > 0 && (
          <div className="relative">
            <Search className="text-muted-foreground absolute top-2 left-2.5 size-4" />
            <Input aria-label="Search chats" placeholder="Search chats" title="By name, character or last message" className="h-8 pl-8" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setQuery("")} />
          </div>
        )}
      </div>
      <nav aria-label="Chats" className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
        {found.map((room) => {
          const cast = castOf(room, people)
          const label = labels.get(room.id) ?? ""
          const isOpen = room.id === openId
          return (
            <div key={room.id} className={cn("group flex items-center rounded-md", isOpen ? "bg-accent" : "hover:bg-muted")}>
              <button type="button" aria-current={isOpen ? "page" : undefined} title={`${label}\n${names(cast)}`} onClick={() => onOpen(room.id)} className="focus-visible:ring-ring/50 flex min-w-0 flex-1 items-center gap-3 rounded-md p-2 text-left outline-none focus-visible:ring-[3px]">
                <Avatars cast={cast} className="size-10" />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline gap-2">
                    <span className="truncate font-medium">{label}</span>
                    <span className="text-muted-foreground ml-auto shrink-0 text-xs">{when(lastActive(room))}</span>
                  </span>
                  <span className="text-muted-foreground flex items-center gap-1.5 text-xs">
                    {room.state !== "idle" && <Loader2 className="text-primary size-3 shrink-0 animate-spin" />}
                    <span className="truncate">{preview(room, people)}</span>
                  </span>
                </span>
              </button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="icon" className="size-8 shrink-0 opacity-0 group-hover:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100" aria-label={`More for ${label}`}>
                    <MoreHorizontal />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onSelect={() => onRename(room)}>
                    <Pencil /> Rename
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => onScene(room)}>
                    <Clapperboard /> Scene, characters and memories
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => onNewLike(room)}>
                    <MessageSquarePlus /> New chat like this one
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <a href={scenarioFile(room.id)} download title="The settings of this chat, without the messages">
                      <Download /> Save this scenario
                    </a>
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem variant="destructive" onSelect={() => onDelete(room)}>
                    <Trash2 /> Delete
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          )
        })}
        {!found.length && <p className="text-muted-foreground p-4 text-center">{query.trim() ? "No chat has these words" : "Your chats appear here"}</p>}
      </nav>
      <div className="space-y-0.5 border-t p-2">
        <Button variant="ghost" className="text-muted-foreground w-full justify-start" onClick={onPeople}>
          <UserRound /> Characters {people.length > 0 && <span className="ml-auto text-xs">{people.length}</span>}
        </Button>
        <Button variant="ghost" className="text-muted-foreground w-full justify-start" onClick={onVoice}>
          <AudioLines /> Your voice
        </Button>
      </div>
    </div>
  )
}
