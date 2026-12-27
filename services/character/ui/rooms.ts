import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { getJson } from "@/lib/api"
import { useLatest, usePolling, useVisible } from "@/lib/hooks"
import { API, audioUrl, type Character, type Conversation, load, roomsOf } from "./api"
import type { Player } from "./player"

const HASH = "#character"
/** #character/<chat>. It used to be #character/<character>/<chat>, or only the character. */
const inHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.split("/").at(-1) ?? "") : "") || null
export const PAGE = 60
/** Whether the list is next to the chat, and not in its place. */
export const wide = () => matchMedia("(min-width: 48rem)").matches

/** The chat rooms, everyone who can be in them, and which one is open. The address has it, so that it survives a reload and Back works. */
export function useRooms(first: Character[]) {
  const [people, setPeople] = useState(first)
  const rooms = useMemo(() => roomsOf(people), [people])
  const [openId, setOpenId] = useState<string | null>(() => inHash() ?? (wide() ? (rooms[0]?.id ?? null) : null))
  const visible = useVisible()
  const refresh = useCallback(async () => setPeople(await load()), [])
  usePolling(refresh, 1500, visible && rooms.some((r) => r.state !== "idle"))
  useEffect(() => {
    const read = () => {
      if (location.hash.startsWith(HASH)) setOpenId((now) => inHash() ?? now)
    }
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [])
  const room = rooms.find((r) => r.id === openId) ?? people.find((p) => p.id === openId)?.chats[0]
  const roomId = room?.id
  // An old address with a character: from now on it is that chat.
  useEffect(() => {
    if (roomId) setOpenId(roomId)
  }, [roomId])
  useEffect(() => {
    if (visible && roomId && (location.hash === HASH || inHash() === openId)) history.replaceState(null, "", `${HASH}/${roomId}`)
  }, [visible, roomId, openId])
  const go = useCallback((chat: string | null) => {
    if (chat) location.hash = `${HASH}/${chat}`
    else history.replaceState(null, "", HASH)
    setOpenId(chat)
  }, [])
  return { people, rooms, refresh, room, go }
}

/** The open conversation, asked for again and again while the character is busy. New voice messages play by themselves. */
export function useConversation(id: string, player: Player, voiceOn: boolean, onChange: () => void) {
  const [chat, setChat] = useState<Conversation | null>(null)
  const [limit, setLimit] = useState(PAGE)
  const visible = useVisible()
  const latest = useLatest({ limit, voiceOn, onChange })
  const newest = useRef(0) // answers can overtake each other
  const heard = useRef<Set<number> | null>(null) // recordings that need not play by themselves
  const oldest = useRef(0) // the first message that was there. Those from before it, which you ask for later, are no news

  const show = useCallback((next: Conversation) => {
    const recorded = next.messages.filter((m) => m.audio)
    if (heard.current && latest.current.voiceOn) for (const m of recorded) if (m.id >= oldest.current && !heard.current.has(m.id)) player.add({ id: m.id, url: audioUrl(id, m) })
    heard.current = new Set([...(heard.current ?? []), ...recorded.map((m) => m.id)])
    oldest.current = next.messages[0]?.id ?? 0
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
