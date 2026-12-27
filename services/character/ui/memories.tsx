import { Globe, Loader2, Plus, X } from "lucide-react"
import { useEffect, useState } from "react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { getJson, message as reason, request, send } from "@/lib/api"
import { uid } from "@/lib/format"
import { API, type Memory } from "./api"

type Draft = { key: string; id?: number; text: string; learned: boolean; everywhere?: boolean }

/** The memories of a character, or with ``chat`` those that only belong to that chat, to be changed and then saved with the rest of a
 * form. A character that doesn't exist yet (undefined), or a chat (""), has none. api: whose they are, if not a character's. */
export function useMemories(character: string | undefined, chat: string | null, onError: (reason: string) => void, api = `${API}/characters`) {
  const [known, setKnown] = useState<Memory[]>([])
  const [drafts, setDrafts] = useState<Draft[] | null>(character && chat !== "" ? null : [])
  // biome-ignore lint: loads once
  useEffect(() => {
    if (!character || chat === "") return
    getJson<Memory[]>(`${api}/${character}/memories`).then((all) => {
      const found = api === `${API}/characters` ? all.filter((m) => m.chat_id === chat) : all
      setKnown(found)
      setDrafts(found.map((m) => ({ key: String(m.id), id: m.id, text: m.text, learned: m.learned })))
    }, (e) => onError(reason(e)))
  }, [character, chat])

  /** ``owner`` and ``home`` are the ids of the character and the chat, which are new when these have just been made. */
  const save = async (owner: string, home: string | null) => {
    if (!drafts) return
    const base = `${api}/${owner}/memories`
    const kept = new Map(drafts.flatMap((m) => (m.id && m.text.trim() ? [[m.id, m] as const] : [])))
    for (const m of known) {
      const now = kept.get(m.id)
      const text = now?.text.trim()
      if (!now) await request(`${base}/${m.id}`, { method: "DELETE" })
      else if (now.everywhere) await send("PUT", `${base}/${m.id}`, { text, chat_id: null })
      else if (text !== m.text) await send("PUT", `${base}/${m.id}`, { text })
    }
    for (const m of drafts) if (!m.id && m.text.trim()) await send("POST", base, { text: m.text, chat_id: m.everywhere ? null : home })
  }
  return { drafts, setDrafts, save }
}

/** ``movable``: they belong to a chat, and can be given to the character for good. */
export function MemoryList({ drafts, setDrafts, movable }: Pick<ReturnType<typeof useMemories>, "drafts" | "setDrafts"> & { movable?: boolean }) {
  return (
    <div className="space-y-3">
      {drafts === null && <Loader2 className="text-muted-foreground mx-auto size-5 animate-spin" />}
      {drafts?.map((m, i) => (
        <div key={m.key} className="flex items-start gap-2">
          <Textarea aria-label={`Memory ${i + 1}`} rows={1} maxLength={1000} className="min-h-9 resize-none py-1.5" value={m.text} onChange={(e) => setDrafts(drafts.with(i, { ...m, text: e.target.value }))} />
          {m.learned && <Badge variant="secondary" className="mt-2">Learned</Badge>}
          {movable && (
            <Button type="button" variant={m.everywhere ? "secondary" : "ghost"} size="icon" aria-pressed={!!m.everywhere} aria-label={`Remember memory ${i + 1} in every chat`} title={m.everywhere ? "Will be remembered in every chat once you save. Click to keep it here." : "Remember this in every chat"} onClick={() => setDrafts(drafts.with(i, { ...m, everywhere: !m.everywhere }))}>
              <Globe className={m.everywhere ? "text-primary" : undefined} />
            </Button>
          )}
          <Button type="button" variant="ghost" size="icon" aria-label={`Forget memory ${i + 1}`} title="Forget this" onClick={() => setDrafts(drafts.toSpliced(i, 1))}>
            <X />
          </Button>
        </div>
      ))}
      <Button type="button" variant="outline" size="sm" disabled={!drafts} onClick={() => setDrafts([...(drafts ?? []), { key: uid(), text: "", learned: false }])}>
        <Plus /> Add a memory
      </Button>
    </div>
  )
}
