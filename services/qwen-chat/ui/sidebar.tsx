import { cn } from "cn"
import { Download, Loader2, MoreHorizontal, Pencil, Plus, Search, Settings2, Trash2 } from "lucide-react"
import { ask, confirm } from "@/components/dialogs"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { attempt, request, send } from "@/lib/api"
import { API, type ChatRow } from "./api"
import type { Chats } from "./chats"

function age(seconds: number): string {
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(seconds * 1000).setHours(0, 0, 0, 0)) / 86_400_000)
  return days <= 0 ? "Today" : days === 1 ? "Yesterday" : days < 7 ? "This week" : days < 31 ? "This month" : "Older"
}

export function Sidebar({ chats, onSettings, onOpen }: { chats: Chats; onSettings: () => void; onOpen?: () => void }) {
  const { chats: rows, query, setQuery, openId, go, live, setJump } = chats
  const open = (id: string | null) => {
    go(id)
    onOpen?.()
  }
  const rename = async (chat: ChatRow) => {
    const title = await ask({ title: "Rename this chat", value: chat.title, action: "Rename" })
    if (title) await attempt(async () => {
      await send("PATCH", `${API}/chats/${chat.id}`, { title: title.slice(0, 200) })
      await chats.reload(chat.id)
    })
  }
  const remove = async (chat: ChatRow) => {
    if (!(await confirm({ title: `Delete "${chat.title}"?`, description: "Its messages and attachments are deleted too. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${API}/chats/${chat.id}`, { method: "DELETE" })
      if (chat.id === openId) go(null)
      await chats.refreshList()
    })
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="space-y-2 p-3">
        <Button variant="outline" className="w-full justify-start" onClick={() => open(null)}>
          <Plus /> New chat
        </Button>
        <div className="relative">
          <Search className="text-muted-foreground absolute top-2 left-2.5 size-4" />
          <Input aria-label="Search chats" placeholder="Search chats" className="h-8 pl-8" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setQuery("")} />
        </div>
      </div>
      <nav aria-label="Chats" className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {rows?.map((chat, i) => (
          <div key={chat.id}>
            {!query && (i === 0 || age(rows[i - 1].updated) !== age(chat.updated)) && <p className="text-muted-foreground px-2 pt-3 pb-1 text-xs">{age(chat.updated)}</p>}
            <div className={cn("group flex items-start rounded-md", chat.id === openId ? "bg-accent" : "hover:bg-muted")}>
              <button
                type="button"
                aria-current={chat.id === openId ? "page" : undefined}
                title={chat.title}
                className="focus-visible:ring-ring/50 min-w-0 flex-1 rounded-md px-2 py-1.5 text-left outline-none focus-visible:ring-[3px]"
                onClick={() => {
                  if (chat.match) setJump(chat.match.message_id)
                  open(chat.id)
                }}
              >
                <span className="flex items-center gap-1.5">
                  {(chat.running || live[chat.id]) && <Loader2 aria-label="Writing a reply" className="text-primary size-3.5 shrink-0 animate-spin" />}
                  <span className="truncate">{chat.title}</span>
                </span>
                {chat.match && <span className="text-muted-foreground line-clamp-2 text-xs">{chat.match.snippet}</span>}
              </button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="icon" className="size-8 opacity-0 group-hover:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100" aria-label={`More for ${chat.title}`}>
                    <MoreHorizontal />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onSelect={() => rename(chat)}>
                    <Pencil /> Rename
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <a href={`${API}/chats/${chat.id}/export`} download>
                      <Download /> Export as Markdown
                    </a>
                  </DropdownMenuItem>
                  <DropdownMenuItem variant="destructive" onSelect={() => remove(chat)}>
                    <Trash2 /> Delete
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>
        ))}
        {rows?.length === 0 && <p className="text-muted-foreground p-4 text-center">{query ? "No chat has these words" : "Your chats appear here"}</p>}
      </nav>
      <div className="border-t p-2">
        <Button variant="ghost" className="w-full justify-start" onClick={onSettings}>
          <Settings2 /> Chat settings
        </Button>
      </div>
    </div>
  )
}
