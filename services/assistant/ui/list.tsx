import { cn } from "cn"
import { Download, FolderOpen, MoreHorizontal, Pencil, Plus, Trash2, UserRound } from "lucide-react"
import { useRef, useState } from "react"
import { toast } from "sonner"
import { confirm } from "@/components/dialogs"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { attempt, getJson, request, send } from "@/lib/api"
import { type Character, load as loadCharacters } from "@services/character/ui/api"
import { Avatar } from "@services/character/ui/avatar"
import { characterFile } from "@services/character/ui/saved"
import { API, type Assistant, assistantFile, avatarUrl } from "./api"

type ListProps = { rows: Assistant[]; selected?: Assistant; onSelect: (id: string) => void; onEdit: (assistant?: Assistant) => void; /** One was loaded. */ onMade: (assistant: Assistant) => Promise<void>; onDeleted: () => Promise<void> }

/** The assistants, above the chats with the one that is selected. */
export function AssistantList({ rows, selected, onSelect, onEdit, onMade, onDeleted }: ListProps) {
  const remove = async (assistant: Assistant) => {
    if (!(await confirm({ title: `Delete ${assistant.name}?`, description: "Its chats, memories and voice messages are deleted too. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${API}/assistants/${assistant.id}`, { method: "DELETE" })
      await onDeleted()
    })
  }
  return (
    <section aria-label="Assistants" className="border-b p-2">
      <div className="flex items-center justify-between pl-2">
        <h2 className="text-muted-foreground text-xs">Assistants</h2>
        <NewMenu onNew={() => onEdit()} onMade={onMade} />
      </div>
      <ul className="max-h-[35dvh] space-y-0.5 overflow-y-auto">
        {rows.map((a) => (
          <li key={a.id} className={cn("group flex items-center rounded-md", a.id === selected?.id ? "bg-accent" : "hover:bg-muted")}>
            <button type="button" aria-current={a.id === selected?.id ? "true" : undefined} className="focus-visible:ring-ring/50 flex min-w-0 flex-1 items-center gap-2.5 rounded-md px-2 py-1.5 text-left outline-none focus-visible:ring-[3px]" onClick={() => onSelect(a.id)}>
              <Avatar name={a.name} src={avatarUrl(a)} className="size-8 text-xs" />
              <span className="min-w-0">
                <span className="block truncate font-medium">{a.name}</span>
                {a.tagline && <span className="text-muted-foreground block truncate text-xs">{a.tagline}</span>}
              </span>
            </button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" className="size-8 opacity-0 group-hover:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100" aria-label={`More for ${a.name}`}>
                  <MoreHorizontal />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => onEdit(a)}>
                  <Pencil /> Edit
                </DropdownMenuItem>
                <DropdownMenuItem asChild>
                  <a href={assistantFile(a.id)} download>
                    <Download /> Save as a file
                  </a>
                </DropdownMenuItem>
                <DropdownMenuItem variant="destructive" onSelect={() => remove(a)}>
                  <Trash2 /> Delete
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** A new assistant, one from a file, or one made of a character. */
export function NewMenu({ onNew, onMade }: { onNew: () => void; onMade: (assistant: Assistant) => Promise<void> }) {
  const input = useRef<HTMLInputElement>(null)
  const [characters, setCharacters] = useState<Character[]>([])
  const add = (file: unknown) =>
    attempt(async () => {
      const made = await send<Assistant>("POST", `${API}/assistants/import`, file)
      await onMade(made)
      toast.success(`Loaded ${made.name}`)
    })
  const read = async (file: File) => {
    let data: unknown
    try {
      data = JSON.parse((await file.text()).replace(/^\ufeff/, ""))
    } catch {
      return toast.error(`${file.name} can't be read. It isn't a JSON file`)
    }
    const { type } = Object(data) as { type?: string }
    if (type !== "assistant" && type !== "character") return toast.error(`${file.name} is neither an assistant nor a character`)
    await add(data)
  }
  return (
    <>
      <DropdownMenu onOpenChange={(open) => open && loadCharacters().then(setCharacters, () => setCharacters([]))}>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon" className="size-7" aria-label="Add an assistant" title="Add an assistant">
            <Plus />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="max-h-[60dvh]">
          <DropdownMenuItem onSelect={onNew}>
            <Plus /> New assistant
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => input.current?.click()}>
            <FolderOpen /> Load from a file
          </DropdownMenuItem>
          {characters.length > 0 && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuLabel className="text-muted-foreground text-xs font-normal">Make one of a character</DropdownMenuLabel>
              {characters.map((c) => (
                <DropdownMenuItem key={c.id} onSelect={() => attempt(async () => add(await getJson(characterFile(c.id))))}>
                  <UserRound /> {c.name}
                </DropdownMenuItem>
              ))}
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <input ref={input} type="file" accept=".json,application/json" hidden aria-label="File with an assistant or a character" onChange={(e) => {
        const file = e.target.files?.[0]
        e.target.value = ""
        if (file) read(file)
      }} />
    </>
  )
}
