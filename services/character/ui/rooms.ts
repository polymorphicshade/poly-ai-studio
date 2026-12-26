import { useCallback, useEffect, useRef, useState } from "react"
import { getJson } from "@/lib/api"
import { useLatest, usePolling, useVisible } from "@/lib/hooks"
import { API, audioUrl, type Character, type Conversation, load } from "./api"
import type { Player } from "./player"

const HASH = "#character"
/** #character/<character>/<chat>, or without the chat, for the one last talked in */
type Place = { character: string; chat: string | null }
const inHash = (): Place | null => {
  if (!location.hash.startsWith(`${HASH}/`)) return null
  const [character, chat] = location.hash.slice(HASH.length + 1).split("/").map(decodeURIComponent)
  return { character, chat: chat || null }
}
const address = ({ character, chat }: Place) => [HASH, character, ...(chat ? [chat] : [])].join("/")
export const PAGE = 60

/** The characters, and which chat is open. The address has it, so that it survives a reload and Back works. */
export function useCharacters(first: Character[]) {
  const [rows, setRows] = useState(first)
  const [place, setPlace] = useState<Place | null>(() => inHash() ?? (first[0] && matchMedia("(min-width: 48rem)").matches ? { character: first[0].id, chat: null } : null))
  const visible = useVisible()
  const refresh = useCallback(async () => setRows(await load()), [])
  usePolling(refresh, 1500, visible && rows.some((r) => r.chats.some((c) => c.state !== "idle")))
  useEffect(() => {
    const read = () => {
      if (location.hash.startsWith(HASH)) setPlace((now) => inHash() ?? now)
    }
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [])
  const open = rows.find((r) => r.id === place?.character)
  const chat = open && (open.chats.find((c) => c.id === place?.chat) ?? open.chats[0])
  const [character, chatId] = [open?.id, chat?.id ?? null]
  // The chat that is open stays open, also when there is news in another one, which then comes first.
  useEffect(() => {
    if (character && chatId) setPlace((now) => (now?.character === character && now.chat !== chatId ? { character, chat: chatId } : now))
  }, [character, chatId])
  useEffect(() => {
    if (visible && character && (location.hash === HASH || inHash()?.character === character)) history.replaceState(null, "", address({ character, chat: chatId }))
  }, [visible, character, chatId])
  const go = useCallback((character: string | null, chat: string | null = null) => {
    if (character) location.hash = address({ character, chat })
    else history.replaceState(null, "", HASH)
    setPlace(character ? { character, chat } : null)
  }, [])
  return { rows, refresh, open, chat, go }
}

/** The open conversation, asked for again and again while the character is busy. New voice messages play by themselves. */
export function useConversation(id: string, player: Player, voiceOn: boolean, onChange: () => void) {
  const [chat, setChat] = useState<Conversation | null>(null)
  const [limit, setLimit] = useState(PAGE)
  const visible = useVisible()
  const latest = useLatest({ limit, voiceOn, onChange })
  const newest = useRef(0) // answers can overtake each other
  const heard = useRef<Set<number> | null>(null) // recordings that need not play by themselves

  const show = useCallback((next: Conversation) => {
    const recorded = next.messages.filter((m) => m.audio && m.role === "character")
    if (heard.current && latest.current.voiceOn) for (const m of recorded) if (!heard.current.has(m.id)) player.add({ id: m.id, url: audioUrl(id, m) })
    heard.current = new Set([...(heard.current ?? []), ...recorded.map((m) => m.id)])
    setChat((now) => {
      if (now?.state !== next.state || now?.total !== next.total) latest.current.onChange()
      return next
    })
  }, [id, latest, player.add])

  /** Runs a change, then shows the conversation as it is after that. */
  const refresh = useCallback(async (change?: () => Promise<unknown>) => {
    await change?.()
    const turn = ++newest.current
    const next = await getJson<Conversation>(`${API}/chats/${id}/messages?limit=${latest.current.limit}`)
    if (turn === newest.current) show(next)
  }, [id, latest, show])

  // limit is read by refresh
  // biome-ignore lint: loads again when more is asked for
  useEffect(() => {
    refresh().catch(() => {})
  }, [refresh, limit])
  usePolling(refresh, 700, chat !== null && chat.state !== "idle")
  usePolling(refresh, 15_000, visible && chat?.state === "idle")
  /** One that is played by hand need not play again by itself. */
  const heardIt = useCallback((message: number) => heard.current?.add(message), [])
  return { chat, refresh, more: () => setLimit((n) => n + 200), heardIt }
}
