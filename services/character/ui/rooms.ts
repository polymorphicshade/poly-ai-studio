import { useCallback, useEffect, useRef, useState } from "react"
import { getJson } from "@/lib/api"
import { useLatest, usePolling, useVisible } from "@/lib/hooks"
import { API, audioUrl, type Conversation, load, type Row } from "./api"
import type { Player } from "./player"

const HASH = "#character"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)
export const PAGE = 60

/** The characters, and which one is open. The address has it, so that it survives a reload and Back works. */
export function useCharacters(first: Row[]) {
  const [rows, setRows] = useState(first)
  const [openId, setOpenId] = useState<string | null>(() => idInHash() ?? (matchMedia("(min-width: 48rem)").matches ? first[0]?.id : null) ?? null)
  const visible = useVisible()
  const refresh = useCallback(async () => setRows(await load()), [])
  usePolling(refresh, 1500, visible && rows.some((r) => r.state !== "idle"))
  useEffect(() => {
    const read = () => {
      if (location.hash.startsWith(HASH)) setOpenId((now) => idInHash() ?? now)
    }
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [])
  useEffect(() => {
    if (visible && openId && location.hash === HASH) history.replaceState(null, "", `${HASH}/${openId}`)
  }, [visible, openId])
  const go = useCallback((id: string | null) => {
    if (id) location.hash = `${HASH}/${id}`
    else history.replaceState(null, "", HASH)
    setOpenId(id)
  }, [])
  return { rows, refresh, openId, go }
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
    const recorded = next.messages.filter((m) => m.audio && m.role === "character").map((m) => m.id)
    if (heard.current && latest.current.voiceOn) for (const m of recorded) if (!heard.current.has(m)) player.add({ id: m, url: audioUrl(id, m) })
    heard.current = new Set([...(heard.current ?? []), ...recorded])
    setChat((now) => {
      if (now?.state !== next.state || now?.total !== next.total) latest.current.onChange()
      return next
    })
  }, [id, latest, player.add])

  /** Runs a change, then shows the conversation as it is after that. */
  const refresh = useCallback(async (change?: () => Promise<unknown>) => {
    await change?.()
    const turn = ++newest.current
    const next = await getJson<Conversation>(`${API}/characters/${id}/messages?limit=${latest.current.limit}`)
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
