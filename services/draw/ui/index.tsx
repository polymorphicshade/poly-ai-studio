import { cn } from "cn"
import { Eraser, ExternalLink, Eye, LayoutGrid, Loader2, Pencil, PenTool, Plus, RotateCw, Trash2, Undo2 } from "lucide-react"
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
import { API, type Drawing, drawingAt, drawingUrl, type Entry, load, nameFor, pageOf, type Row } from "./api"

const HASH = "#draw"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)
const IDLE: AgentRun = { state: "idle", message: "", text: "", progress: { step: 0, total: 0 }, steps: [], error: null }
const USUAL: AgentSettings = { provider: "local", model: "", effort: "medium", sees: true, steps: 40 }
const EXAMPLES = ["A wireframe of a mobile app for recipes: three screens, with the list, one recipe and the shopping list", "A flowchart of how an online order gets to the customer", "A mind map for planning a move to another city"]
const WORDS: ModelWords = {
  title: "Who draws",
  description: "For this drawing, from the next request on.",
  local: "Large drawings are hard for it: ask for one part at a time",
  sent: "What is in the drawing is sent there",
  effort: "More of it makes better drawings, and takes longer",
  sees: "It then looks at the drawing while it works.",
  steps: "What was drawn is kept",
}

export default function Draw() {
  return (
    <ServiceGate id="draw" load={async () => ({ url: await embedUrl("draw"), rows: await load() })}>
      {({ url, rows }) => <DrawPage url={url} first={rows} />}
    </ServiceGate>
  )
}

function DrawPage({ url, first }: { url: string; first: Row[] }) {
  const [shown, setShown] = useState<"chat" | "page">("chat") // on a narrow screen
  const [rows, setRows] = useState(first)
  const [openId, setOpenId] = useState<string | null>(() => idInHash() ?? first[0]?.id ?? null)
  // What ExcaliDash is told to show. It goes to other pages by itself, too, and says so: see web/studio.js.
  const [page, setPage] = useState({ path: pageOf(openId), round: 0 })
  const visible = useVisible()
  const refresh = useCallback(async () => setRows(await load()), [])
  usePolling(refresh, rows.some((r) => r.state !== "idle") ? 3000 : 15_000, visible)
  const show = useCallback((id: string | null) => {
    setOpenId(id)
    setPage(({ round }) => ({ path: pageOf(id), round: round + 1 }))
  }, [])
  useEffect(() => {
    const read = () => {
      const id = idInHash()
      if (id && id !== openId) show(id)
    }
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [openId, show])
  useEffect(() => {
    const hash = openId ? `${HASH}/${openId}` : HASH
    if (visible && location.hash.startsWith(HASH) && location.hash !== hash) history.replaceState(null, "", hash)
  }, [visible, openId])

  const drawing = useDrawing(openId)
  const open = rows.find((r) => r.id === openId)
  const [settings, setSettings] = useState<AgentSettings>(() => readStored("draw.settings", USUAL)) // for the next new one
  const create = async (name: string) => {
    const made = await send<Drawing>("POST", `${API}/drawings`, { name, settings })
    await refresh()
    show(made.id)
    return made.id
  }
  const add = async () => {
    const name = await ask({ title: "New drawing", description: "What is it called?", value: `Drawing ${rows.length + 1}`, action: "Create" })
    if (name) await attempt(() => create(name))
  }
  const rename = async () => {
    const name = open && (await ask({ title: "Rename the drawing", value: open.name, action: "Rename" }))
    if (name) await attempt(async () => {
      await send("PATCH", drawingUrl(open.id), { name })
      await refresh()
    })
  }
  const remove = async () => {
    if (!open || !(await confirm({ title: `Move ${open.name} to the trash?`, description: "You can take it out again on ExcaliDash's page with all drawings. The chat about it is deleted.", action: "Move to the trash", destructive: true }))) return
    await attempt(async () => {
      await request(drawingUrl(open.id), { method: "DELETE" })
      show(rows.find((r) => r.id !== open.id)?.id ?? null)
      await refresh()
    })
  }

  return (
    <div className={cn(PANES, "lg:grid-cols-[22rem_1fr]")}>
      <PaneSwitch value={shown} onChange={setShown} options={[{ value: "chat", label: "Chat" }, { value: "page", label: "Drawing" }]} />
      <div className={pane(shown === "chat", "flex flex-col lg:border-r")}>
        <div className="flex items-center gap-1.5 border-b p-3">
          <Picker aria-label="Drawing" className="flex-1" value={openId ?? ""} onChange={(id) => show(id || null)} options={[...(openId && open ? [] : [{ value: openId ?? "", label: openId ? "…" : "No drawing is open" }]), ...rows.map((r) => ({ value: r.id, label: r.state === "idle" ? r.name : `${r.name} (working)` }))]} />
          <Button type="button" variant="outline" size="icon" aria-label="New drawing" title="New drawing" onClick={add}>
            <Plus />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label="Rename the drawing" title="Rename" disabled={!open} onClick={rename}>
            <Pencil />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label="Move the drawing to the trash" title="Move to the trash" disabled={!open} onClick={remove}>
            <Trash2 />
          </Button>
        </div>
        <Panel drawing={drawing} openId={openId} settings={settings} onSettings={setSettings} create={create} onOpen={show} onChange={refresh} />
      </div>
      <Dash shown={shown === "page"} url={url} page={page} onReload={() => setPage((now) => ({ path: pageOf(openId), round: now.round + 1 }))} onAll={() => show(null)} onMove={(path) => {
        const id = drawingAt(path)
        setOpenId(id)
        if (id && !rows.some((r) => r.id === id)) void refresh().catch(() => {})
      }} />
    </div>
  )
}

type Live = ReturnType<typeof useDrawing>

/** The open drawing, as far as the chat is concerned, kept up to date. */
function useDrawing(id: string | null) {
  const [found, setFound] = useState<Drawing | null>(null)
  const turn = useRef(0) // answers can overtake each other
  const visible = useVisible()
  const drawing = found?.id === id ? found : null
  const put = useCallback(async (asked: Promise<Drawing>) => {
    const mine = ++turn.current
    const next = await asked
    if (mine === turn.current) setFound(next)
  }, [])
  const refresh = useCallback(async () => {
    if (id) await put(getJson<Drawing>(drawingUrl(id)))
  }, [id, put])
  const busy = !!drawing && drawing.run.state !== "idle"
  usePolling(refresh, busy ? 1000 : 10_000, !!id && (visible || busy))
  useEffect(() => {
    if (id) void refresh().catch(() => {})
  }, [id, refresh])
  return { drawing, put, busy }
}

function Panel({ drawing: { drawing, put, busy }, openId, settings, onSettings, create, onOpen, onChange }: {
  drawing: Live
  openId: string | null
  settings: AgentSettings
  onSettings: (settings: AgentSettings) => void
  create: (name: string) => Promise<string>
  onOpen: (id: string) => void
  onChange: () => Promise<void>
}) {
  const [choosing, setChoosing] = useState(false)
  const now = drawing?.settings ?? settings
  const ask = async (prompt: string, files: File[]) => {
    const id = openId ?? (await create(nameFor(prompt)))
    await put(send<Drawing>("POST", `${drawingUrl(id)}/run`, form({ prompt, files })))
    await onChange()
  }
  const undo = async (entry: Entry) => {
    if (!(await confirm({ title: "Take this back?", description: "The drawing becomes what it was before this request. What was drawn after it goes, too: it stays in the drawing's history in ExcaliDash.", action: "Take it back" }))) return
    await attempt(() => put(send<Drawing>("POST", `${drawingUrl(openId!)}/undo/${entry.undo}`)))
  }
  const forget = async () => {
    if (await confirm({ title: "Begin a new conversation?", description: "What was said about this drawing is deleted. The drawing stays.", action: "Begin", destructive: true })) await attempt(() => put(send<Drawing>("DELETE", `${drawingUrl(openId!)}/chat`)))
  }
  return (
    <>
      <AgentChat
        key={openId ?? ""}
        chat={drawing?.chat ?? []}
        run={drawing?.run ?? IDLE}
        imageUrl={(name) => `${drawingUrl(openId ?? "")}/images/${name}`}
        actions={(entry) => (
          <>
            {entry.drawings?.filter((d) => d.id !== openId).map((d) => (
              <Button key={d.id} type="button" variant="outline" size="xs" onClick={() => onOpen(d.id)}>
                <Eye /> <span className="max-w-40 truncate">{d.name}</span>
              </Button>
            ))}
            {entry.undo && (
              <Button type="button" variant="outline" size="xs" title="The drawing becomes what it was before" disabled={busy} onClick={() => undo(entry)}>
                <Undo2 /> Take it back
              </Button>
            )}
            {entry.undone && <span className="text-muted-foreground text-xs">Taken back</span>}
          </>
        )}
      >
        {openId && !drawing ? (
          <Loader2 className="text-muted-foreground mx-auto mt-8 size-6 animate-spin" />
        ) : (
          <div className="text-muted-foreground space-y-3 pt-4 text-center">
            <PenTool className="mx-auto size-8 opacity-50" />
            <p>Say what to draw, and watch it appear. Or draw by hand: the model sees that, too, and can go on from there.</p>
          </div>
        )}
      </AgentChat>
      <div className="flex items-center justify-between gap-1 border-t px-3 py-1">
        <WorkerButton settings={now} onClick={() => setChoosing(true)} />
        <Button type="button" variant="ghost" size="icon-sm" aria-label="Begin a new conversation" title="Begin a new conversation" disabled={busy || !drawing?.chat.length} onClick={forget}>
          <Eraser />
        </Button>
      </div>
      <AskBox sees={now.sees} busy={busy} placeholder={drawing?.chat.length ? "What should be different?" : "What should be drawn?"} examples={drawing?.chat.length ? undefined : EXAMPLES} onSend={ask} onStop={() => put(send<Drawing>("POST", `${drawingUrl(openId!)}/stop`))} />
      {choosing && (
        <ModelSettingsDialog words={WORDS} settings={now} onClose={() => setChoosing(false)} onSave={async (next) => {
          if (drawing) await put(send<Drawing>("PATCH", drawingUrl(drawing.id), { settings: next }))
          onSettings(next)
          writeStored("draw.settings", next)
        }} />
      )}
    </>
  )
}

/** ExcaliDash's own page. */
function Dash({ shown, url, page, onReload, onAll, onMove }: { shown: boolean; url: string; page: { path: string; round: number }; onReload: () => void; onAll: () => void; onMove: (path: string) => void }) {
  const frame = useRef<HTMLIFrameElement>(null)
  const [answered, setAnswered] = useState(false)
  const [late, setLate] = useState(false)
  useEffect(() => {
    const listen = (e: MessageEvent) => {
      if (e.source !== frame.current?.contentWindow || e.data?.type !== "ai-studio-draw" || typeof e.data.path !== "string") return
      setAnswered(true)
      onMove(e.data.path)
    }
    addEventListener("message", listen)
    return () => removeEventListener("message", listen)
  }, [onMove])
  useEffect(() => {
    if (answered) return setLate(false)
    const timer = setTimeout(() => setLate(true), 8000)
    return () => clearTimeout(timer)
  }, [answered])
  return (
    <div className={pane(shown, "flex flex-col")}>
      <div className="flex items-center gap-1 border-b px-3 py-1.5">
        <Button type="button" variant="ghost" size="sm" className="mr-auto" title="ExcaliDash's page with all drawings, collections and the trash" onClick={onAll}>
          <LayoutGrid /> <span className="max-sm:sr-only">All drawings</span>
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={onReload}>
          <RotateCw /> <span className="max-sm:sr-only">Reload</span>
        </Button>
        <Button asChild variant="ghost" size="sm">
          <a href={url + page.path} target="_blank" rel="noreferrer">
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
      <iframe key={page.round} ref={frame} src={url + page.path} title="ExcaliDash" allow="clipboard-read; clipboard-write; fullscreen" className="min-h-0 w-full flex-1 bg-white" />
    </div>
  )
}
