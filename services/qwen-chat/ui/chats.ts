import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { getJson, message as reason, request, send } from "@/lib/api"
import { useLatest, useVisible } from "@/lib/hooks"
import { answerOf, type JobList } from "@/lib/jobs"
import { API, advance, type Chat, type ChatRow, events, type Message } from "./api"

const HASH = "#qwen-chat"
const NEW = "new"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)

/** Marks the jobs that are about a chat. */
export const tagOf = (chat: string) => `chat/${chat}`

/** A reply that is being received. ``message`` is null until the server starts on it, e.g. while the GPU is busy. */
export type Live = { message: Message | null; status: string }

/** The list of chats, the open one, and the replies being written, which go on whichever chat is open. */
export function useChats() {
  const [query, setQuery] = useState("")
  const [chats, setChats] = useState<ChatRow[] | null>(null)
  const [openId, setOpenId] = useState<string | null>(null)
  const [chat, setChat] = useState<Chat | null>(null)
  const [live, setLive] = useState<Record<string, Live>>({})
  const [jump, setJump] = useState<number | null>(null)
  const visible = useVisible()
  const latest = useLatest({ query, openId, live })
  const waiting = useRef(new Map<string, AbortController>()) // the requests that have no answer yet

  const refreshList = useCallback(async () => {
    const { query } = latest.current
    const { chats } = await getJson<{ chats: ChatRow[] }>(`${API}/chats?${new URLSearchParams({ q: query.trim() })}`)
    if (query === latest.current.query) setChats(chats)
  }, [latest])
  useEffect(() => {
    const timer = setTimeout(() => refreshList().catch((e) => toast.error(reason(e))), query ? 200 : 0)
    return () => clearTimeout(timer)
  }, [query, refreshList])

  // The address has the open chat, so that it survives a reload and Back works.
  const go = useCallback((id: string | null, replace = false) => {
    const hash = `${HASH}/${id ?? NEW}`
    if (replace) history.replaceState(null, "", hash)
    else if (location.hash !== hash) location.hash = hash
    setOpenId(id)
  }, [])
  useEffect(() => {
    const read = () => {
      const id = idInHash()
      if (id) setOpenId(id === NEW ? null : id)
    }
    read()
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [])
  useEffect(() => {
    if (visible && location.hash === HASH) history.replaceState(null, "", `${HASH}/${openId ?? NEW}`)
  }, [visible, openId])

  const reload = useCallback(
    async (id: string) => {
      if (latest.current.openId === id) {
        const fresh = await getJson<Chat>(`${API}/chats/${encodeURIComponent(id)}`)
        if (latest.current.openId === id) setChat(fresh)
      }
      await refreshList()
    },
    [latest, refreshList],
  )

  /** Shows a reply as it arrives. ``accepted`` runs once the server has taken the message. */
  const receive = useCallback(
    async (id: string, ask: (signal: AbortSignal) => Promise<Response>, accepted?: () => void) => {
      let now: Live = { message: null, status: "" }
      let timer: ReturnType<typeof setTimeout> | undefined
      const show = () => {
        clearTimeout(timer)
        timer = undefined
        const shown = now
        setLive((all) => ({ ...all, [id]: shown }))
      }
      const forget = () => {
        clearTimeout(timer)
        setLive(({ [id]: _, ...rest }) => rest)
      }
      show()
      const control = new AbortController()
      waiting.current.set(id, control)
      let response: Response
      try {
        response = await ask(control.signal)
      } catch (e) {
        forget()
        if (control.signal.aborted) return
        throw e
      } finally {
        waiting.current.delete(id)
      }
      accepted?.()
      if (response.status === 204) {
        // it finished just now
        await reload(id)
        return forget()
      }
      try {
        for await (const event of events(response)) {
          if (event.type === "status") now = { ...now, status: event.text }
          else if (event.type === "start") now = { message: event.message, status: event.status }
          else if (now.message) now = { ...now, message: advance(now.message, event) }
          if (event.type === "start") {
            show()
            await reload(id) // your message, the title and the order of the list
          } else {
            timer ??= setTimeout(show, 50) // rendering Markdown for every token would be a waste
          }
        }
      } catch {
        // The connection broke. The server goes on writing, so pick it up again below.
      }
      if (now.message?.status === "running") {
        await new Promise((r) => setTimeout(r, 2000))
        try {
          return await receive(id, (signal) => request(`${API}/chats/${id}/stream`, { signal }))
        } catch (e) {
          toast.error(`The connection was lost. Reload the page to see the rest of the reply. (${reason(e)})`)
        }
      }
      await reload(id).catch((e) => toast.error(reason(e)))
      forget()
    },
    [reload],
  )

  useEffect(() => {
    if (!openId) return setChat(null)
    let left = false
    getJson<Chat>(`${API}/chats/${encodeURIComponent(openId)}`).then(
      async (opened) => {
        if (left) return
        setChat(opened)
        const pickUp = (ask: (signal: AbortSignal) => Promise<Response>) => {
          if (!left && !latest.current.live[openId]) receive(openId, ask).catch((e) => toast.error(reason(e)))
        }
        if (opened.running) return pickUp((signal) => request(`${API}/chats/${openId}/stream`, { signal }))
        // A message from before the page was closed may still wait for its turn on the GPU.
        const { jobs } = await getJson<JobList>(`/api/jobs?${new URLSearchParams({ tag: tagOf(openId), status: "active" })}`).catch(() => ({ jobs: [] }))
        if (jobs.length) pickUp((signal) => answerOf(jobs.at(-1)!.id, signal))
      },
      (e) => {
        if (left) return
        toast.error(reason(e))
        go(null, true)
      },
    )
    return () => {
      left = true
    }
  }, [openId, go, latest, receive])

  /** Stops the reply of a chat. A message that still waits for its turn on the GPU is taken back. */
  const stop = useCallback(
    async (id: string) => {
      const control = waiting.current.get(id)
      control?.abort()
      // Also then: the server may have taken the message just now.
      const { stopped } = await send<{ stopped: Message | null }>("POST", `${API}/chats/${id}/stop`)
      if (control && stopped) await reload(id)
    },
    [reload],
  )

  const showVersion = useCallback(
    async (messageId: number) => {
      const id = latest.current.openId
      if (!id) return
      const other = await send<Chat>("POST", `${API}/chats/${id}/version`, { message_id: messageId })
      if (latest.current.openId === id) setChat(other)
    },
    [latest],
  )

  const current = chat?.id === openId ? chat : null
  const reply = openId ? live[openId] : undefined
  return {
    query, setQuery, chats, refreshList, openId, go, live, jump, setJump, receive, stop, reload, showVersion,
    /** The open chat with the reply being written in it; null for a new one, or while it loads. */
    chat: current && reply?.message ? { ...current, messages: current.messages.map((m) => (m.id === reply.message!.id ? reply.message! : m)) } : current,
    reply,
    loading: !!openId && !current,
    running: !!reply || !!current?.running,
  }
}
export type Chats = ReturnType<typeof useChats>
