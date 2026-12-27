import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { getJson, message as reason, request, send } from "@/lib/api"
import { useLatest, useVisible } from "@/lib/hooks"
import { answerOf, type JobList } from "@/lib/jobs"
import { API, advance, type Chat, type ChatRow, events, type Message } from "./api"

/** Where chats are. Other services have the same ones, with the same API. params: which of them. onUpdate: a reply has changed after it was done. */
export type Place = { api: string; hash: string; params?: Record<string, string>; onUpdate?: (chat: string, message: Message) => void }
const HERE: Place = { api: API, hash: "#qwen-chat" }
const NEW = "new"

/** Marks the jobs that are about a chat. */
export const tagOf = (chat: string) => `chat/${chat}`

/** A reply that is being received. ``message`` is null until the server starts on it, e.g. while the GPU is busy. */
export type Live = { message: Message | null; status: string }

/** The list of chats, the open one, and the replies being written, which go on whichever chat is open. */
export function useChats({ api, hash: HASH, params, onUpdate }: Place = HERE) {
  const only = new URLSearchParams(params).toString()
  const [query, setQuery] = useState("")
  const [chats, setChats] = useState<ChatRow[] | null>(null)
  const [openId, setOpenId] = useState<string | null>(null)
  const [chat, setChat] = useState<Chat | null>(null)
  const [live, setLive] = useState<Record<string, Live>>({})
  const [jump, setJump] = useState<number | null>(null)
  const visible = useVisible()
  const [after, setAfter] = useState<Record<string, string>>({}) // what goes on in a chat after the text of its last reply
  const latest = useLatest({ query, only, openId, live, onUpdate })
  const waiting = useRef(new Map<string, AbortController>()) // the requests that have no answer yet
  const newest = useRef(new Map<string, symbol>()) // the reply that a chat got last

  const refreshList = useCallback(async () => {
    const { query, only } = latest.current
    const { chats } = await getJson<{ chats: ChatRow[] }>(`${api}/chats?${new URLSearchParams({ q: query.trim() })}&${only}`)
    if (query === latest.current.query && only === latest.current.only) setChats(chats)
  }, [api, latest])
  // biome-ignore lint: also when other chats are wanted
  useEffect(() => {
    const timer = setTimeout(() => refreshList().catch((e) => toast.error(reason(e))), query ? 200 : 0)
    return () => clearTimeout(timer)
  }, [query, only, refreshList])

  // The address has the open chat, so that it survives a reload and Back works.
  const go = useCallback((id: string | null, replace = false) => {
    const hash = `${HASH}/${id ?? NEW}`
    if (replace) history.replaceState(null, "", hash)
    else if (location.hash !== hash) location.hash = hash
    setOpenId(id)
  }, [HASH])
  useEffect(() => {
    const read = () => {
      const id = location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null
      if (id) setOpenId(id === NEW ? null : id)
    }
    read()
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [HASH])
  useEffect(() => {
    if (visible && location.hash === HASH) history.replaceState(null, "", `${HASH}/${openId ?? NEW}`)
  }, [HASH, visible, openId])

  const reload = useCallback(
    async (id: string) => {
      if (latest.current.openId === id) {
        const fresh = await getJson<Chat>(`${api}/chats/${encodeURIComponent(id)}`)
        if (latest.current.openId === id) setChat(fresh)
      }
      await refreshList()
    },
    [api, latest, refreshList],
  )

  /** Shows a reply as it arrives, and then what becomes of it. ``accepted`` runs once the server has taken the message. */
  const receive = useCallback(
    async (id: string, ask: (signal: AbortSignal) => Promise<Response>, accepted?: () => void) => {
      let now: Live = { message: null, status: "" }
      let done = false
      const mine = Symbol(id)
      const goesOn = (state: string) => {
        if (newest.current.get(id) === mine) setAfter(({ [id]: _, ...rest }) => (state ? { ...rest, [id]: state } : rest))
      }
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
      newest.current.set(id, mine)
      goesOn("")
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
          if (event.type === "state") {
            goesOn(event.state)
            continue
          }
          if (event.type === "update") {
            const { message } = event
            setChat((chat) => (chat?.id === id ? { ...chat, messages: chat.messages.map((m) => (m.id === message.id ? message : m)) } : chat))
            goesOn("")
            latest.current.onUpdate?.(id, message)
            continue
          }
          if (event.type === "status") now = { ...now, status: event.text }
          else if (event.type === "start") now = { message: event.message, status: event.status }
          else if (now.message) now = { ...now, message: advance(now.message, event) }
          if (event.type === "start") {
            show()
            await reload(id) // your message, the title and the order of the list
          } else if (event.type === "done") {
            // You can go on now, whatever else this has to say.
            done = true
            show()
            await reload(id)
            forget()
          } else {
            timer ??= setTimeout(show, 50) // rendering Markdown for every token would be a waste
          }
        }
      } catch {
        // The connection broke. The server goes on writing, so pick it up again below.
      }
      goesOn("")
      if (done) return
      if (now.message?.status === "running") {
        await new Promise((r) => setTimeout(r, 2000))
        try {
          return await receive(id, (signal) => request(`${api}/chats/${id}/stream`, { signal }))
        } catch (e) {
          toast.error(`The connection was lost. Reload the page to see the rest of the reply. (${reason(e)})`)
        }
      }
      await reload(id).catch((e) => toast.error(reason(e)))
      forget()
    },
    [api, latest, reload],
  )

  useEffect(() => {
    if (!openId) return setChat(null)
    let left = false
    getJson<Chat>(`${api}/chats/${encodeURIComponent(openId)}`).then(
      async (opened) => {
        if (left) return
        setChat(opened)
        const pickUp = (ask: (signal: AbortSignal) => Promise<Response>) => {
          if (!left && !latest.current.live[openId]) receive(openId, ask).catch((e) => toast.error(reason(e)))
        }
        if (opened.running || (opened.state ?? "idle") !== "idle") return pickUp((signal) => request(`${api}/chats/${openId}/stream`, { signal }))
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
  }, [api, openId, go, latest, receive])

  /** Stops the reply of a chat. A message that still waits for its turn on the GPU is taken back. */
  const stop = useCallback(
    async (id: string) => {
      const control = waiting.current.get(id)
      control?.abort()
      // Also then: the server may have taken the message just now.
      const { stopped } = await send<{ stopped: Message | null }>("POST", `${api}/chats/${id}/stop`)
      if (control && stopped) await reload(id)
    },
    [api, reload],
  )

  const showVersion = useCallback(
    async (messageId: number) => {
      const id = latest.current.openId
      if (!id) return
      const other = await send<Chat>("POST", `${api}/chats/${id}/version`, { message_id: messageId })
      if (latest.current.openId === id) setChat(other)
    },
    [api, latest],
  )

  const current = chat?.id === openId ? chat : null
  const reply = openId ? live[openId] : undefined
  return {
    api, query, setQuery, chats, refreshList, openId, go, live, jump, setJump, receive, stop, reload, showVersion,
    /** The open chat with the reply being written in it; null for a new one, or while it loads. */
    chat: current && reply?.message ? { ...current, messages: current.messages.map((m) => (m.id === reply.message!.id ? reply.message! : m)) } : current,
    reply,
    loading: !!openId && !current,
    running: !!reply || !!current?.running,
    /** What goes on in the open chat after its last reply was done. */
    after: openId ? after[openId] : undefined,
  }
}
export type Chats = ReturnType<typeof useChats>
