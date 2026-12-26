import { cn } from "cn"
import { Loader2, Plus, X } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { attempt } from "../lib/api"
import { uid } from "../lib/format"
import { useStored, useVisible, Visible, writeStored } from "../lib/hooks"
import { jobsChanged, removeJobs } from "../lib/jobs"
import { tagOf } from "../lib/queue"
import { confirm } from "./dialogs"
import { Button } from "./ui/button"

type Workspace = { id: string; name: string }

export type WorkspaceProps = {
  /** Where this workspace keeps its settings (with useSettings or useStored). */
  storageKey: string
  /** Tell the tab what is going on: work in progress, or results that closing would lose. */
  report: (state: { busy?: boolean; unsaved?: boolean }) => void
  /** Opens another workspace, which gets ``initial`` as its own. */
  openWith: (initial: unknown) => void
  initial?: unknown
}

/**
 * A tool's work, in tabs. Every tab keeps its own settings and results, and goes on working while another one is shown.
 * Alt+N opens one, Alt+W closes it, a double click renames it.
 */
export function Workspaces({ storageKey, render: Render }: { storageKey: string; render: React.ComponentType<WorkspaceProps> }) {
  const visible = useVisible()
  const [{ tabs, active }, setState] = useStored<{ tabs: Workspace[]; active: string }>(`${storageKey}.tabs`, { tabs: [{ id: "first", name: "Workspace 1" }], active: "first" })
  const [reports, setReports] = useState<Record<string, { busy?: boolean; unsaved?: boolean }>>({})
  const [renaming, setRenaming] = useState<string | null>(null)
  const settingsKey = (id: string) => `${storageKey}.${id}`

  const initials = useRef(new Map<string, unknown>())

  const add = useCallback((initial?: unknown) => {
    const id = uid()
    if (initial !== undefined) initials.current.set(id, initial)
    setState(({ tabs }) => {
      const numbers = tabs.map((t) => Number(/^Workspace (\d+)$/.exec(t.name)?.[1] ?? 0))
      const tab = { id, name: `Workspace ${Math.max(0, ...numbers) + 1}` }
      return { tabs: [...tabs, tab], active: tab.id }
    })
  }, [setState])

  const close = useCallback(
    async (id: string) => {
      const tab = tabs.find((t) => t.id === id)
      if (!tab) return
      const { busy, unsaved } = reports[id] ?? {}
      if ((busy || unsaved) && !(await confirm({ title: `Close ${tab.name}?`, description: busy ? "Its work isn't finished yet and is cancelled. The results shown in it are discarded." : "The results shown in it are discarded.", action: "Close", destructive: true }))) return
      writeStored(settingsKey(id), undefined)
      attempt(async () => {
        await removeJobs(tagOf(settingsKey(id)), "all")
        jobsChanged()
      })
      setState(({ tabs, active }) => {
        const index = tabs.findIndex((t) => t.id === id)
        const left = tabs.filter((t) => t.id !== id)
        if (!left.length) left.push({ id: uid(), name: "Workspace 1" })
        return { tabs: left, active: active === id ? left[Math.min(index, left.length - 1)].id : active }
      })
    },
    // settingsKey only depends on storageKey
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [tabs, reports, setState, storageKey],
  )

  useEffect(() => {
    if (!visible) return
    const onKey = (e: KeyboardEvent) => {
      if (!e.altKey || e.ctrlKey || e.metaKey) return
      if (e.code === "KeyN") add()
      else if (e.code === "KeyW") close(active)
      else return
      e.preventDefault()
    }
    addEventListener("keydown", onKey)
    return () => removeEventListener("keydown", onKey)
  }, [visible, active, add, close])

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-1 overflow-x-auto border-b px-4 py-1.5" role="tablist" aria-label="Workspaces">
        {tabs.map((tab) => (
          <div
            key={tab.id}
            className={cn("group flex shrink-0 items-center rounded-md text-xs", tab.id === active ? "bg-accent" : "text-muted-foreground hover:bg-muted")}
            onAuxClick={(e) => e.button === 1 && close(tab.id)}
          >
            {renaming === tab.id ? (
              <Rename
                name={tab.name}
                done={(name) => {
                  setRenaming(null)
                  if (name) setState((s) => ({ ...s, tabs: s.tabs.map((t) => (t.id === tab.id ? { ...t, name } : t)) }))
                }}
              />
            ) : (
              <button
                type="button"
                role="tab"
                aria-selected={tab.id === active}
                title="Double-click to rename, middle-click to close"
                className="focus-visible:ring-ring/50 flex items-center gap-1.5 rounded-md py-1.5 pl-2.5 outline-none focus-visible:ring-[3px]"
                onClick={() => setState((s) => ({ ...s, active: tab.id }))}
                onDoubleClick={() => setRenaming(tab.id)}
              >
                {reports[tab.id]?.busy && <Loader2 className="text-primary size-3 animate-spin" />}
                {tab.name}
              </button>
            )}
            <button type="button" aria-label={`Close ${tab.name}`} onClick={() => close(tab.id)} className="hover:text-foreground focus-visible:ring-ring/50 mx-1 rounded p-0.5 opacity-50 outline-none hover:opacity-100 focus-visible:ring-[3px]">
              <X className="size-3" />
            </button>
          </div>
        ))}
        <Button variant="ghost" size="icon" className="size-7" aria-label="New workspace" title="New workspace (Alt+N)" onClick={() => add()}>
          <Plus />
        </Button>
      </div>
      {tabs.map((tab) => (
        <Pane key={tab.id} id={tab.id} shown={tab.id === active} visible={visible} storageKey={settingsKey(tab.id)} setReports={setReports} Render={Render} openWith={add} initial={initials.current.get(tab.id)} />
      ))}
    </div>
  )
}

function Pane({ id, shown, visible, storageKey, setReports, Render, openWith, initial }: { openWith: (initial: unknown) => void; initial: unknown; id: string; shown: boolean; visible: boolean; storageKey: string; setReports: React.Dispatch<React.SetStateAction<Record<string, { busy?: boolean; unsaved?: boolean }>>>; Render: React.ComponentType<WorkspaceProps> }) {
  const report = useCallback(
    (state: { busy?: boolean; unsaved?: boolean }) =>
      setReports((now) => (now[id]?.busy === state.busy && now[id]?.unsaved === state.unsaved ? now : { ...now, [id]: state })),
    [id, setReports],
  )
  return (
    <div hidden={!shown} role="tabpanel" className="min-h-0 flex-1">
      <Visible value={visible && shown}>
        <Render storageKey={storageKey} report={report} openWith={openWith} initial={initial} />
      </Visible>
    </div>
  )
}

function Rename({ name, done }: { name: string; done: (name: string | null) => void }) {
  const [text, setText] = useState(name)
  const finished = useRef(false) // Enter also blurs the box
  const finish = (value: string | null) => {
    if (!finished.current) done(value)
    finished.current = true
  }
  return (
    <input
      autoFocus
      aria-label="Workspace name"
      className="bg-background ml-1 w-32 rounded border px-1.5 py-1 outline-none"
      value={text}
      onChange={(e) => setText(e.target.value)}
      onFocus={(e) => e.target.select()}
      onBlur={() => finish(text.trim())}
      onKeyDown={(e) => {
        if (e.key === "Enter") finish(text.trim())
        if (e.key === "Escape") finish(null)
      }}
    />
  )
}
