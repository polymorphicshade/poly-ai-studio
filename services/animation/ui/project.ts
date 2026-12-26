import { useCallback, useEffect, useRef, useState } from "react"
import { attempt, getJson, send } from "@/lib/api"
import { useLatest, usePolling, useVisible } from "@/lib/hooks"
import { load, type Project, projectUrl, type Row, type Settings } from "./api"

const HASH = "#animation"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)

/** The projects, and which one is open. The address has it, so that it survives a reload and Back works. */
export function useProjects(first: Row[]) {
  const [rows, setRows] = useState(first)
  const [openId, setOpenId] = useState<string | null>(() => idInHash() ?? first[0]?.id ?? null)
  const visible = useVisible()
  const refresh = useCallback(async () => setRows(await load()), [])
  usePolling(refresh, 3000, visible && rows.some((r) => r.state !== "idle"))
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

/** The open project. Settings are saved a moment after they were changed. */
export function useProject(id: string, onChange: () => void) {
  const [project, setProject] = useState<Project | null>(null)
  const [unsaved, setUnsaved] = useState<Partial<Settings>>({})
  const pending = useRef<Partial<Settings>>({})
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const turn = useRef(0) // answers can overtake each other
  const visible = useVisible()
  const latest = useLatest(onChange)
  const url = projectUrl(id)

  const show = useCallback((next: Project) => {
    setProject((now) => {
      if (now && (now.run.state !== next.run.state || now.name !== next.name || now.avatar?.version !== next.avatar?.version)) latest.current()
      return next
    })
  }, [latest])

  const refresh = useCallback(async () => {
    const mine = ++turn.current
    const next = await getJson<Project>(url)
    if (mine === turn.current) show(next)
  }, [url, show])

  const flush = useCallback(async () => {
    clearTimeout(timer.current)
    const settings = pending.current
    if (!Object.keys(settings).length) return
    pending.current = {}
    const mine = ++turn.current
    try {
      const next = await send<Project>("PATCH", url, { settings })
      if (mine === turn.current) show(next)
    } finally {
      setUnsaved(pending.current)
    }
  }, [url, show])

  const change = useCallback((settings: Partial<Settings>) => {
    pending.current = { ...pending.current, ...settings }
    setUnsaved((now) => ({ ...now, ...settings }))
    clearTimeout(timer.current)
    timer.current = setTimeout(() => void attempt(flush), 400)
  }, [flush])

  /** Sends a change, after the settings, and shows the project as it is then. ``path`` begins with "/". */
  const act = useCallback(async (method: string, path: string, body?: unknown) => {
    await flush()
    const mine = ++turn.current
    const next = await send<Project>(method, url + path, body)
    // Something else was asked for in the meantime, and its answer may not know of this yet, such as of a large upload.
    if (mine === turn.current) show(next)
    else await refresh()
    return next
  }, [url, flush, show, refresh])

  useEffect(() => () => void flush().catch(() => {}), [flush]) // another project is opened, or the page
  const busy = !!project && project.run.state !== "idle"
  usePolling(refresh, busy ? 1000 : 10_000, visible || busy)
  return { project: project && { ...project, settings: { ...project.settings, ...unsaved } }, change, act, refresh, busy }
}
export type Act = ReturnType<typeof useProject>["act"]
