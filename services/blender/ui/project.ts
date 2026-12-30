import { useCallback, useEffect, useRef, useState } from "react"
import { confirm } from "@/components/dialogs"
import { getJson, send } from "@/lib/api"
import { usePolling, useVisible } from "@/lib/hooks"
import { isBlend, load, type Project, projectUrl, type Row } from "./api"

const HASH = "#blender"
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

/** Asks before a .blend among the files takes the place of a scene. */
export async function mayReplace(project: Project, files: File[]) {
  const blend = files.find(isBlend)
  return !blend || !project.versions.length || confirm({ title: `Replace the scene with ${blend.name}?`, description: "It becomes a new version. You can go back to this one in the history.", action: "Replace" })
}

/** The open project, kept up to date. ``act`` sends a change to it: ``path`` begins with "/", or is empty. */
export function useProject(id: string) {
  const [project, setProject] = useState<Project | null>(null)
  const turn = useRef(0) // answers can overtake each other
  const visible = useVisible()
  const url = projectUrl(id)
  const refresh = useCallback(async () => {
    const mine = ++turn.current
    const next = await getJson<Project>(url)
    if (mine === turn.current) setProject(next)
  }, [url])
  const act = useCallback(async (method: string, path: string, body?: unknown) => {
    const mine = ++turn.current
    const next = await send<Project>(method, url + path, body)
    if (mine === turn.current) setProject(next)
    else await refresh()
  }, [url, refresh])
  const busy = !!project && project.run.state !== "idle"
  usePolling(refresh, busy ? 1000 : 10_000, visible || busy)
  return { project, act, busy }
}
export type Act = ReturnType<typeof useProject>["act"]
