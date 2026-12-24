import { cn } from "cn"
import { Loader2, Plus, UserRound } from "lucide-react"
import { useState } from "react"
import { confirm } from "@/components/dialogs"
import { ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { attempt, message, request } from "@/lib/api"
import { API, avatarUrl, type Character as CharacterType, EXAMPLES, load, type Row } from "./api"
import { Avatar } from "./avatar"
import { Editor, type Subject } from "./editor"
import { toast } from "sonner"
import { Room } from "./room"
import { useCharacters } from "./rooms"

export default function Character() {
  return (
    <ServiceGate id="character" load={load}>
      {(rows) => <CharacterPage first={rows} />}
    </ServiceGate>
  )
}

function CharacterPage({ first }: { first: Row[] }) {
  const { rows, refresh, openId, go } = useCharacters(first)
  const [editing, setEditing] = useState<Subject | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  const open = rows.find((r) => r.id === openId)

  const remove = async (character: CharacterType) => {
    if (!(await confirm({ title: `Delete ${character.name}?`, description: "The conversation, the memories and the voice messages are deleted too. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${API}/characters/${character.id}`, { method: "DELETE" })
      go(rows.find((r) => r.id !== character.id)?.id ?? null)
      await refresh()
    })
  }
  const list = (onOpen?: () => void) => (
    <Contacts rows={rows} openId={open?.id} onNew={() => {
      onOpen?.()
      setEditing({})
    }} onOpen={(id) => {
      go(id)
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
        {open ? (
          <Room key={open.id} character={open} onEdit={() => setEditing({ character: open })} onDelete={() => remove(open)} onMenu={() => setMenuOpen(true)} onChange={() => void refresh().catch((e) => toast.error(message(e)))} />
        ) : (
          <Welcome onStart={(start) => setEditing({ start })} />
        )}
      </div>
      <Editor subject={editing} onClose={() => setEditing(null)} onSaved={async (character) => {
        await refresh()
        go(character.id)
      }} />
    </div>
  )
}

function when(seconds: number): string {
  const date = new Date(seconds * 1000)
  return date.toDateString() === new Date().toDateString() ? date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) : date.toLocaleDateString(undefined, { day: "numeric", month: "short" })
}

function Contacts({ rows, openId, onOpen, onNew }: { rows: Row[]; openId?: string; onOpen: (id: string) => void; onNew: () => void }) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="p-3">
        <Button variant="outline" className="w-full justify-start" onClick={onNew}>
          <Plus /> New character
        </Button>
      </div>
      <nav aria-label="Characters" className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-3">
        {rows.map((row) => (
          <button key={row.id} type="button" aria-current={row.id === openId ? "page" : undefined} onClick={() => onOpen(row.id)} className={cn("focus-visible:ring-ring/50 flex w-full items-center gap-3 rounded-md p-2 text-left outline-none focus-visible:ring-[3px]", row.id === openId ? "bg-accent" : "hover:bg-muted")}>
            <Avatar name={row.name} src={avatarUrl(row)} className="size-10" />
            <span className="min-w-0 flex-1">
              <span className="flex items-baseline gap-2">
                <span className="truncate font-medium">{row.name}</span>
                {row.last && <span className="text-muted-foreground ml-auto shrink-0 text-xs">{when(row.last.created)}</span>}
              </span>
              <span className="text-muted-foreground flex items-center gap-1.5 text-xs">
                {row.state !== "idle" && <Loader2 className="text-primary size-3 shrink-0 animate-spin" />}
                <span className="truncate">{row.state === "thinking" ? "typing…" : row.last ? `${row.last.role === "user" ? "You: " : ""}${row.last.text.replaceAll("*", "")}` : row.tagline || "No messages yet"}</span>
              </span>
            </span>
          </button>
        ))}
        {!rows.length && <p className="text-muted-foreground p-4 text-center">Your characters appear here</p>}
      </nav>
    </div>
  )
}

function Welcome({ onStart }: { onStart: (start?: Subject["start"]) => void }) {
  return (
    <div className="grid h-full place-items-center overflow-y-auto p-6">
      <div className="max-w-lg space-y-6 text-center">
        <UserRound className="text-muted-foreground mx-auto size-10 opacity-50" />
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">Who do you want to talk to?</h1>
          <p className="text-muted-foreground">Make a character with a personality, a past and a voice. They remember what you tell them, and you can hear their mood.</p>
        </div>
        <Button onClick={() => onStart()}>
          <Plus /> New character
        </Button>
        <div className="space-y-2">
          <p className="text-muted-foreground text-xs">Or start from an example and change what you like</p>
          <div className="grid gap-3 sm:grid-cols-2">
            {EXAMPLES.map((e) => (
              <button key={e.tagline} type="button" onClick={() => onStart({ ...e.profile, tagline: e.tagline })} className="bg-card hover:border-ring focus-visible:ring-ring/50 flex items-center gap-3 rounded-lg border p-3 text-left outline-none transition-colors focus-visible:ring-[3px]">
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
