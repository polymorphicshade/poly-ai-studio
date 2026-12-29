import { useCallback, useEffect, useRef, useState } from "react"
import { attempt, getJson, send } from "@/lib/api"
import { useLatest, usePolling, useVisible } from "@/lib/hooks"
import { isActive, type ServerJob, waitingJobs } from "@/lib/jobs"
import type { Clock } from "./clock"
import { isWorking, load, type Project, projectUrl, type Row } from "./api"
import type { Timeline } from "./timeline"

const HASH = "#edit"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)

/** The projects, and which one is open. The address has it, so that it survives a reload and Back works. */
export function useProjects(first: Row[]) {
  const [rows, setRows] = useState(first)
  const [openId, setOpenId] = useState<string | null>(() => idInHash() ?? first[0]?.id ?? null)
  const visible = useVisible()
  const refresh = useCallback(async () => setRows(await load()), [])
  usePolling(refresh, 3000, visible && rows.some((r) => r.working))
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

const MOST_UNDO = 200

/** The open project. The timeline belongs to this page, which saves it a moment after each change and can take changes back. */
export function useProject(id: string, onChange: () => void) {
  const [project, setProject] = useState<Project | null>(null)
  const [timeline, setTimeline] = useState<Timeline | null>(null)
  const [waiting, setWaiting] = useState<ServerJob[]>([]) // for the GPU; the service doesn't know them yet
  const [steps, setSteps] = useState({ undo: 0, redo: 0 })
  const history = useRef<{ undo: Timeline[]; redo: Timeline[] }>({ undo: [], redo: [] })
  const now = useRef<Timeline | null>(null)
  const last = useRef({ what: "", at: 0 })
  const unsaved = useRef(false)
  const saving = useRef<Promise<unknown>>(Promise.resolve())
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const turn = useRef(0) // answers can overtake each other
  const visible = useVisible()
  const latest = useLatest(onChange)
  const url = projectUrl(id)

  const show = useCallback((next: Project) => {
    if (!now.current) {
      now.current = next.timeline
      setTimeline(next.timeline)
    }
    setProject((before) => {
      if (before && (before.jobs.some(isWorking) !== next.jobs.some(isWorking) || before.exports.length !== next.exports.length)) latest.current()
      return next
    })
  }, [latest])

  const refresh = useCallback(async () => {
    const mine = ++turn.current
    const waiting = await waitingJobs("edit") // first, so that none is missing in between
    const next = await getJson<Project>(url)
    if (mine !== turn.current) return
    setWaiting(waiting.filter((j) => j.path.includes(id)))
    show(next)
  }, [id, url, show])

  /** Saves what isn't saved yet. One after the other, so that the last one counts. */
  const flush = useCallback(() => {
    clearTimeout(timer.current)
    if (!unsaved.current) return saving.current
    unsaved.current = false
    const mine = ++turn.current
    const body = now.current
    saving.current = saving.current.catch(() => {}).then(async () => {
      // A title without a text is one that is being written.
      const next = await send<Project>("PUT", `${url}/timeline`, { ...body, titles: body?.titles.filter((t) => t.text) })
      if (mine === turn.current) show(next)
    })
    return saving.current
  }, [url, show])

  const put = useCallback((next: Timeline) => {
    now.current = next
    setTimeline(next)
    setSteps({ undo: history.current.undo.length, redo: history.current.redo.length })
    unsaved.current = true
    clearTimeout(timer.current)
    timer.current = setTimeout(() => void attempt(flush), 500)
  }, [flush])

  /** ``what``: changes of the same thing in quick succession, such as while dragging or typing, are taken back at once. */
  const edit = useCallback((change: (timeline: Timeline) => Timeline, what = "") => {
    const before = now.current
    if (!before) return
    const next = change(before)
    if (next === before) return
    const again = what !== "" && last.current.what === what && Date.now() - last.current.at < 1000
    last.current = { what, at: Date.now() }
    if (!again) history.current.undo = [...history.current.undo, before].slice(-MOST_UNDO)
    history.current.redo = []
    put(next)
  }, [put])

  const back = useCallback((from: "undo" | "redo", to: "undo" | "redo") => {
    const next = history.current[from].pop()
    if (!next || !now.current) return
    history.current[to].push(now.current)
    last.current = { what: "", at: 0 }
    put(next)
  }, [put])
  const undo = useCallback(() => back("undo", "redo"), [back])
  const redo = useCallback(() => back("redo", "undo"), [back])

  /** Deletes a file. What is taken back afterwards can't have it any more. */
  const forget = useCallback(async (media: string) => {
    await flush()
    await send("DELETE", `${url}/media/${media}`)
    const without = (t: Timeline) => ({ ...t, clips: t.clips.filter((c) => c.media !== media), sounds: t.sounds.filter((s) => s.media !== media) })
    history.current = { undo: history.current.undo.map(without), redo: history.current.redo.map(without) }
    await refresh()
  }, [url, flush, refresh])

  useEffect(() => {
    // The page can be closed before it is saved. Only such a request outlives it.
    const leave = () => {
      if (unsaved.current) void fetch(`${url}/timeline`, { method: "PUT", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...now.current, titles: now.current?.titles.filter((t) => t.text) }) }).catch(() => {})
      unsaved.current = false
    }
    addEventListener("pagehide", leave)
    return () => {
      removeEventListener("pagehide", leave)
      void flush().catch(() => {}) // another project is opened
    }
  }, [url, flush])

  const busy = waiting.some(isActive) || !!project?.jobs.some(isWorking)
  usePolling(refresh, busy ? 1000 : 10_000, visible || busy)
  return { project, timeline, waiting, edit, undo, redo, steps, flush, refresh, forget }
}
export type Editor = ReturnType<typeof useProject>

/** What the parts of the page share. ``selected``: the id of a clip, a title or a sound. */
export type Shared = { project: Project; timeline: Timeline; editor: Editor; clock: Clock; selected: string | null; select: (id: string | null) => void }
