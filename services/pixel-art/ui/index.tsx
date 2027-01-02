import { cn } from "cn"
import { Eraser, ExternalLink, Eye, Gamepad2, Loader2, Pencil, Plus, RotateCw, Trash2 } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { AgentChat, AskBox, WorkerButton } from "@/components/agent-chat"
import { ask, confirm } from "@/components/dialogs"
import { Notice, Picker } from "@/components/fields"
import { ModelSettingsDialog, type ModelWords } from "@/components/model-settings"
import { PaneSwitch, PANES, pane } from "@/components/panes"
import { ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import type { AgentRun, AgentSettings } from "@/lib/agent"
import { attempt, form, getJson, request, send } from "@/lib/api"
import { embedUrl } from "@/lib/embed"
import { readStored, usePolling, useVisible, writeStored } from "@/lib/hooks"
import { API, load, nameFor, type Project, projectUrl, type Row } from "./api"

const HASH = "#pixel-art"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)
const IDLE: AgentRun = { state: "idle", message: "", text: "", progress: { step: 0, total: 0 }, steps: [], error: null }
const USUAL: AgentSettings = { provider: "local", model: "", effort: "medium", sees: true, steps: 40 }
const EXAMPLES = ["A knight, a wizard and an archer as 48×48 sprites in the same style", "Make the selected sprite swing its sword", "Six 32×32 potions in different colours for a dungeon crawler"]
const WORDS: ModelWords = {
  title: "Who makes it",
  description: "For this conversation, from the next request on. SpriteKiln's own models make the pictures, on this machine.",
  local: "It takes turns with SpriteKiln's models on the GPU, so each step takes a little longer",
  sent: "The pictures that it looks at are sent there",
  effort: "More of it chooses tools and settings better, and takes longer",
  sees: "It then looks at every result, and corrects it.",
  steps: "What was made is kept",
}

export default function PixelArt() {
  return (
    <ServiceGate id="pixel-art" load={async () => ({ url: await embedUrl("pixel-art"), rows: await load() })}>
      {({ url, rows }) => <PixelPage url={url} first={rows} />}
    </ServiceGate>
  )
}

function PixelPage({ url, first }: { url: string; first: Row[] }) {
  const [shown, setShown] = useState<"chat" | "page">("chat") // on a narrow screen
  const [rows, setRows] = useState(first)
  const [openId, setOpenId] = useState<string | null>(() => idInHash() ?? first[0]?.id ?? null)
  const visible = useVisible()
  const refresh = useCallback(async () => setRows(await load()), [])
  usePolling(refresh, rows.some((r) => r.state !== "idle") ? 3000 : 15_000, visible)
  useEffect(() => {
    const read = () => {
      const id = idInHash()
      if (id) setOpenId(id)
    }
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [])
  useEffect(() => {
    const hash = openId ? `${HASH}/${openId}` : HASH
    if (visible && location.hash.startsWith(HASH) && location.hash !== hash) history.replaceState(null, "", hash)
  }, [visible, openId])

  const project = useProject(openId)
  const open = rows.find((r) => r.id === openId)
  const [settings, setSettings] = useState<AgentSettings>(() => readStored("pixel-art.settings", USUAL)) // for the next new one
  const create = async (name: string) => {
    const made = await send<Project>("POST", `${API}/projects`, { name, settings })
    await refresh()
    setOpenId(made.id)
    return made.id
  }
  const add = async () => {
    const name = await ask({ title: "New project", description: "What is it called?", value: `Project ${rows.length + 1}`, action: "Create" })
    if (name) await attempt(() => create(name))
  }
  const rename = async () => {
    const name = open && (await ask({ title: "Rename the project", value: open.name, action: "Rename" }))
    if (name) await attempt(async () => {
      await send("PATCH", projectUrl(open.id), { name })
      await refresh()
    })
  }
  const remove = async () => {
    if (!open || !(await confirm({ title: `Delete ${open.name}?`, description: "The conversation is deleted. What was made in it stays, in SpriteKiln's history and with the files.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(projectUrl(open.id), { method: "DELETE" })
      setOpenId(rows.find((r) => r.id !== open.id)?.id ?? null)
      await refresh()
    })
  }

  return (
    <div className={cn(PANES, "lg:grid-cols-[20rem_1fr]")}>
      <PaneSwitch value={shown} onChange={setShown} options={[{ value: "chat", label: "Chat" }, { value: "page", label: "SpriteKiln" }]} />
      <div className={pane(shown === "chat", "flex flex-col lg:border-r")}>
        <div className="flex items-center gap-1.5 border-b p-3">
          <Picker aria-label="Project" className="flex-1" value={openId ?? ""} onChange={(id) => setOpenId(id || null)} options={[...(openId && open ? [] : [{ value: openId ?? "", label: openId ? "…" : "No project is open" }]), ...rows.map((r) => ({ value: r.id, label: r.state === "idle" ? r.name : `${r.name} (working)` }))]} />
          <Button type="button" variant="outline" size="icon" aria-label="New project" title="New project" onClick={add}>
            <Plus />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label="Rename the project" title="Rename" disabled={!open} onClick={rename}>
            <Pencil />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label="Delete the project" title="Delete" disabled={!open} onClick={remove}>
            <Trash2 />
          </Button>
        </div>
        <Panel project={project} openId={openId} settings={settings} onSettings={setSettings} create={create} onChange={refresh} />
      </div>
      <Kiln shown={shown === "page"} url={url} />
    </div>
  )
}

type Live = ReturnType<typeof useProject>

/** The open project, kept up to date. */
function useProject(id: string | null) {
  const [found, setFound] = useState<Project | null>(null)
  const turn = useRef(0) // answers can overtake each other
  const visible = useVisible()
  const project = found?.id === id ? found : null
  const put = useCallback(async (asked: Promise<Project>) => {
    const mine = ++turn.current
    const next = await asked
    if (mine === turn.current) setFound(next)
  }, [])
  const refresh = useCallback(async () => {
    if (id) await put(getJson<Project>(projectUrl(id)))
  }, [id, put])
  const busy = !!project && project.run.state !== "idle"
  usePolling(refresh, busy ? 1000 : 10_000, !!id && (visible || busy))
  useEffect(() => {
    if (id) void refresh().catch(() => {})
  }, [id, refresh])
  return { project, put, busy }
}

function Panel({ project: { project, put, busy }, openId, settings, onSettings, create, onChange }: {
  project: Live
  openId: string | null
  settings: AgentSettings
  onSettings: (settings: AgentSettings) => void
  create: (name: string) => Promise<string>
  onChange: () => Promise<void>
}) {
  const [choosing, setChoosing] = useState(false)
  const now = project?.settings ?? settings
  const ask = async (prompt: string, files: File[]) => {
    const id = openId ?? (await create(nameFor(prompt)))
    await put(send<Project>("POST", `${projectUrl(id)}/run`, form({ prompt, files })))
    await onChange()
  }
  const forget = async () => {
    if (await confirm({ title: "Begin a new conversation?", description: "What was said in this project is deleted. What was made stays.", action: "Begin", destructive: true })) await attempt(() => put(send<Project>("DELETE", `${projectUrl(openId!)}/chat`)))
  }
  return (
    <>
      <AgentChat
        key={openId ?? ""}
        chat={project?.chat ?? []}
        run={project?.run ?? IDLE}
        imageUrl={(name) => `${projectUrl(openId ?? "")}/images/${name}`}
        actions={(entry) =>
          entry.runs?.map((run) => (
            <Button key={run.id} type="button" variant="outline" size="xs" title="Show it in SpriteKiln" onClick={() => attempt(() => send("POST", `${API}/show`, { picture: run.name.split(" ")[0] }))}>
              <Eye /> <span className="max-w-40 truncate">{run.name}</span>
            </Button>
          ))
        }
      >
        {openId && !project ? (
          <Loader2 className="text-muted-foreground mx-auto mt-8 size-6 animate-spin" />
        ) : (
          <div className="text-muted-foreground space-y-3 pt-4 text-center">
            <Gamepad2 className="mx-auto size-8 opacity-50" />
            <p>Say what you want, and the model uses SpriteKiln for you. Or use the tools yourself: it sees what you have open and what you made, and can go on from there.</p>
          </div>
        )}
      </AgentChat>
      <div className="flex items-center justify-between gap-1 border-t px-3 py-1">
        <WorkerButton settings={now} onClick={() => setChoosing(true)} />
        <Button type="button" variant="ghost" size="icon-sm" aria-label="Begin a new conversation" title="Begin a new conversation" disabled={busy || !project?.chat.length} onClick={forget}>
          <Eraser />
        </Button>
      </div>
      <AskBox sees={now.sees} busy={busy} placeholder={project?.chat.length ? "What should be different?" : "What do you want to make?"} examples={project?.chat.length ? undefined : EXAMPLES} onSend={ask} onStop={() => put(send<Project>("POST", `${projectUrl(openId!)}/stop`))} />
      {choosing && (
        <ModelSettingsDialog words={WORDS} settings={now} onClose={() => setChoosing(false)} onSave={async (next) => {
          if (project) await put(send<Project>("PATCH", projectUrl(project.id), { settings: next }))
          onSettings(next)
          writeStored("pixel-art.settings", next)
        }} />
      )}
    </>
  )
}

/** SpriteKiln's own page. */
function Kiln({ shown, url }: { shown: boolean; url: string }) {
  const frame = useRef<HTMLIFrameElement>(null)
  const [round, setRound] = useState(0)
  const [answered, setAnswered] = useState(false)
  const [late, setLate] = useState(false)
  useEffect(() => {
    const listen = (e: MessageEvent) => {
      if (e.source === frame.current?.contentWindow && e.data?.type === "ai-studio-pixel-art") setAnswered(true)
    }
    addEventListener("message", listen)
    return () => removeEventListener("message", listen)
  }, [])
  useEffect(() => {
    if (answered) return setLate(false)
    const timer = setTimeout(() => setLate(true), 8000)
    return () => clearTimeout(timer)
  }, [answered])
  return (
    <div className={pane(shown, "flex flex-col")}>
      <div className="flex items-center gap-1 border-b px-3 py-1.5">
        <p className="text-muted-foreground mr-auto truncate text-xs">You and the model share these tools and this history.</p>
        <Button type="button" variant="ghost" size="sm" onClick={() => setRound((n) => n + 1)}>
          <RotateCw /> <span className="max-sm:sr-only">Reload</span>
        </Button>
        <Button asChild variant="ghost" size="sm">
          <a href={url} target="_blank" rel="noreferrer">
            <ExternalLink /> <span className="max-sm:sr-only">Open in a new tab</span>
          </a>
        </Button>
      </div>
      {late && (
        <Notice tone="warning" className="rounded-none border-x-0 border-t-0">
          If there is nothing to see below, your browser may want you to accept the certificate of this address, too.{" "}
          <a href={url} target="_blank" rel="noreferrer" className="underline">
            Open it once
          </a>
          , accept it, and come back to reload.
        </Notice>
      )}
      <iframe key={round} ref={frame} src={url} title="SpriteKiln" allow="clipboard-read; clipboard-write; fullscreen" className="min-h-0 w-full flex-1" />
    </div>
  )
}
