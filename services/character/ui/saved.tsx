import { FolderOpen, Loader2 } from "lucide-react"
import { useRef, useState } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { message as reason, send } from "@/lib/api"
import { API, type Character, type Chat, chatName, names } from "./api"

/** Where a character, or the settings of a chat, can be saved as a file. */
export const characterFile = (id: string) => `${API}/characters/${id}/export`
export const scenarioFile = (chat: string) => `${API}/chats/${chat}/export`

type Saved = { type: "character" | "scenario" }

/** What is in a file that was saved here. The service checks the rest of it. */
export function readSaved(name: string, text: string): Saved {
  let data: unknown
  try {
    data = JSON.parse(text.replace(/^\ufeff/, ""))
  } catch {
    throw new Error(`${name} can't be read. It isn't a JSON file`)
  }
  const { type } = Object(data) as Partial<Saved>
  if (type !== "character" && type !== "scenario") throw new Error(`${name} is neither a character nor a scenario`)
  return data as Saved
}

/** Loads saved characters and scenarios, any number at once. The characters come first, because the scenarios need them. */
export function LoadButton({ onLoaded, ...props }: { onLoaded: (character: string, chat: string) => Promise<void> } & Omit<React.ComponentProps<typeof Button>, "onClick" | "children">) {
  const input = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)

  const load = async (files: File[]) => {
    setBusy(true)
    const failed = (e: unknown) => void toast.error(reason(e))
    const read = await Promise.all(files.map((f) => f.text().then((text) => readSaved(f.name, text)).catch(failed)))
    const saved = read.filter((s) => s !== undefined)
    const done: { name: string; character: string; chat: string }[] = []
    for (const one of saved.filter((s) => s.type === "character")) {
      await send<Character>("POST", `${API}/characters/import`, one).then((c) => done.push({ name: c.name, character: c.id, chat: c.chats[0].id }), failed)
    }
    for (const one of saved.filter((s) => s.type === "scenario")) {
      await send<Chat>("POST", `${API}/chats/import`, one).then((c) => done.push({ name: chatName(c), character: c.character_id, chat: c.id }), failed)
    }
    const last = done.at(-1)
    if (last) {
      await onLoaded(last.character, last.chat).catch(failed)
      toast.success(`Loaded ${names(done)}`)
    }
    setBusy(false)
  }

  return (
    <>
      <Button type="button" variant="outline" title="Load characters and scenarios that were saved as files" {...props} disabled={busy} onClick={() => input.current?.click()}>
        {busy ? <Loader2 className="animate-spin" /> : <FolderOpen />} Load
      </Button>
      <input ref={input} type="file" accept=".json,application/json" multiple hidden aria-label="Files with characters or scenarios" onChange={(e) => {
        const files = [...(e.target.files ?? [])]
        e.target.value = ""
        if (files.length) load(files)
      }} />
    </>
  )
}
