import { cn } from "cn"
import { Archive, Eraser, ExternalLink, Eye, KeyRound, LayoutGrid, Loader2, Pencil, Plus, RotateCw, Undo2, Workflow } from "lucide-react"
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
import { API, type Chat, type Entry, load, nameFor, pageOf, type Row, workflowAt, workflowUrl } from "./api"

const HASH = "#n8n"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)
const IDLE: AgentRun = { state: "idle", message: "", text: "", progress: { step: 0, total: 0 }, steps: [], error: null }
const USUAL: AgentSettings = { provider: "local", model: "", effort: "medium", sees: true, steps: 60 }
const EXAMPLES = [
  "Every morning at 7, read the headlines of a news feed, let AI Studio write a summary of five lines, and add it to the page News in my notebook",
  "A form where somebody describes a picture. AI Studio makes it, and the form shows it",
  "A chat with an AI agent that can look things up on Wikipedia and make pictures with AI Studio",
]
const WORDS: ModelWords = {
  title: "Who builds",
  description: "For this workflow, from the next request on.",
  local: "Large workflows are hard for it: ask for one part at a time",
  sent: "What is in the workflow, and what came out when it ran, is sent there",
  effort: "More of it makes fewer mistakes, and takes longer",
  sees: "It then looks at the pictures that you attach.",
  steps: "What was built is kept",
}

export default function N8n() {
  return (
    <ServiceGate id="n8n" load={async () => ({ url: await embedUrl("n8n"), rows: await load() })}>
      {({ url, rows }) => <WorkflowsPage url={url} first={rows} />}
    </ServiceGate>
  )
}

function WorkflowsPage({ url, first }: { url: string; first: Row[] }) {
  const [shown, setShown] = useState<"chat" | "page">("chat") // on a narrow screen
  const [rows, setRows] = useState(first)
  const [openId, setOpenId] = useState<string | null>(() => idInHash() ?? first[0]?.id ?? null)
  // What n8n is told to show. It goes to other pages by itself, too, and says so: see server/page.js.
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

  const chat = useChat(openId)
  const open = rows.find((r) => r.id === openId)
  const [settings, setSettings] = useState<AgentSettings>(() => readStored("n8n.settings", USUAL)) // for the next new one
  const create = async (name: string) => {
    const made = await send<Row>("POST", `${API}/workflows`, { name, chat: settings })
    await refresh()
    show(made.id)
    return made.id
  }
  const add = async () => {
    const name = await ask({ title: "New workflow", description: "What is it called?", value: `Workflow ${rows.length + 1}`, action: "Create" })
    if (name) await attempt(() => create(name))
  }
  const rename = async () => {
    const name = open && (await ask({ title: "Rename the workflow", value: open.name, action: "Rename" }))
    if (name) await attempt(async () => {
      await send("PATCH", workflowUrl(open.id), { name })
      await refresh()
    })
  }
  const remove = async () => {
    if (!open || !(await confirm({ title: `Archive ${open.name}?`, description: "It is switched off. You can get it back in n8n, where the list of workflows can show the archived ones. The chat about it is deleted.", action: "Archive", destructive: true }))) return
    await attempt(async () => {
      await request(workflowUrl(open.id), { method: "DELETE" })
      show(rows.find((r) => r.id !== open.id)?.id ?? null)
      await refresh()
    })
  }

  return (
    <div className={cn(PANES, "lg:grid-cols-[22rem_1fr]")}>
      <PaneSwitch value={shown} onChange={setShown} options={[{ value: "chat", label: "Chat" }, { value: "page", label: "Workflow" }]} />
      <div className={pane(shown === "chat", "flex flex-col lg:border-r")}>
        <div className="flex items-center gap-1.5 border-b p-3">
          <Picker aria-label="Workflow" className="flex-1" value={openId ?? ""} onChange={(id) => show(id || null)} options={[...(openId && open ? [] : [{ value: openId ?? "", label: openId ? "…" : "No workflow is open" }]), ...rows.map((r) => ({ value: r.id, label: [r.name, r.state !== "idle" ? "(working)" : r.on ? "(on)" : ""].filter(Boolean).join(" ") }))]} />
          <Button type="button" variant="outline" size="icon" aria-label="New workflow" title="New workflow" onClick={add}>
            <Plus />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label="Rename the workflow" title="Rename" disabled={!open} onClick={rename}>
            <Pencil />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label="Archive the workflow" title="Archive" disabled={!open} onClick={remove}>
            <Archive />
          </Button>
        </div>
        <Panel live={chat} openId={openId} settings={settings} onSettings={setSettings} create={create} onOpen={show} onChange={refresh} />
      </div>
      <Page shown={shown === "page"} url={url} page={page} onReload={() => setPage((now) => ({ path: pageOf(openId), round: now.round + 1 }))} onAll={() => show(null)} onKeys={() => setPage(({ round }) => ({ path: "home/credentials", round: round + 1 }))} onMove={(path) => {
        const id = workflowAt(path)
        setOpenId(id)
        if (id && !rows.some((r) => r.id === id)) void refresh().catch(() => {})
      }} />
    </div>
  )
}

type Live = ReturnType<typeof useChat>

/** The chat about the open workflow, kept up to date. */
function useChat(id: string | null) {
  const [found, setFound] = useState<Chat | null>(null)
  const turn = useRef(0) // answers can overtake each other
  const visible = useVisible()
  const chat = found?.id === id ? found : null
  const put = useCallback(async (asked: Promise<Chat>) => {
    const mine = ++turn.current
    const next = await asked
    if (mine === turn.current) setFound(next)
  }, [])
  const refresh = useCallback(async () => {
    if (id) await put(getJson<Chat>(`${workflowUrl(id)}/chat`))
  }, [id, put])
  const busy = !!chat && chat.run.state !== "idle"
  usePolling(refresh, busy ? 1000 : 10_000, !!id && (visible || busy))
  useEffect(() => {
    if (id) void refresh().catch(() => {})
  }, [id, refresh])
  return { chat, put, busy }
}

function Panel({ live: { chat, put, busy }, openId, settings, onSettings, create, onOpen, onChange }: {
  live: Live
  openId: string | null
  settings: AgentSettings
  onSettings: (settings: AgentSettings) => void
  create: (name: string) => Promise<string>
  onOpen: (id: string) => void
  onChange: () => Promise<void>
}) {
  const [choosing, setChoosing] = useState(false)
  const now = chat?.settings ?? settings
  const ask = async (prompt: string, files: File[]) => {
    const id = openId ?? (await create(nameFor(prompt)))
    await put(send<Chat>("POST", `${workflowUrl(id)}/ask`, form({ prompt, files })))
    await onChange()
  }
  const undo = async (entry: Entry) => {
    if (!(await confirm({ title: "Take this back?", description: "The workflow becomes what it was before this request, and on or off as it was. What was changed after it goes, too: it stays in the workflow's history in n8n.", action: "Take it back" }))) return
    await attempt(() => put(send<Chat>("POST", `${workflowUrl(openId!)}/undo/${entry.undo}`)))
  }
  const forget = async () => {
    if (await confirm({ title: "Begin a new conversation?", description: "What was said about this workflow is deleted. The workflow stays.", action: "Begin", destructive: true })) await attempt(() => put(send<Chat>("DELETE", `${workflowUrl(openId!)}/chat`)))
  }
  return (
    <>
      <AgentChat
        key={openId ?? ""}
        chat={chat?.chat ?? []}
        run={chat?.run ?? IDLE}
        imageUrl={(name) => `${workflowUrl(openId ?? "")}/images/${name}`}
        actions={(entry) => (
          <>
            {entry.workflows?.filter((d) => d.id !== openId).map((d) => (
              <Button key={d.id} type="button" variant="outline" size="xs" onClick={() => onOpen(d.id)}>
                <Eye /> <span className="max-w-40 truncate">{d.name}</span>
              </Button>
            ))}
            {entry.undo && (
              <Button type="button" variant="outline" size="xs" title="The workflow becomes what it was before" disabled={busy} onClick={() => undo(entry)}>
                <Undo2 /> Take it back
              </Button>
            )}
            {entry.undone && <span className="text-muted-foreground text-xs">Taken back</span>}
          </>
        )}
      >
        {openId && !chat ? (
          <Loader2 className="text-muted-foreground mx-auto mt-8 size-6 animate-spin" />
        ) : (
          <div className="text-muted-foreground space-y-3 pt-4 text-center">
            <Workflow className="mx-auto size-8 opacity-50" />
            <p>Say what should happen, and watch the workflow appear. Or build by hand: the model sees that, too, and can go on from there. The node AI Studio has all of your models in it.</p>
          </div>
        )}
      </AgentChat>
      <div className="flex items-center justify-between gap-1 border-t px-3 py-1">
        <WorkerButton settings={now} onClick={() => setChoosing(true)} />
        <Button type="button" variant="ghost" size="icon-sm" aria-label="Begin a new conversation" title="Begin a new conversation" disabled={busy || !chat?.chat.length} onClick={forget}>
          <Eraser />
        </Button>
      </div>
      <AskBox sees={now.sees} busy={busy} placeholder={chat?.chat.length ? "What should be different?" : "What should happen?"} examples={chat?.chat.length ? undefined : EXAMPLES} onSend={ask} onStop={() => put(send<Chat>("POST", `${workflowUrl(openId!)}/stop`))} />
      {choosing && (
        <ModelSettingsDialog words={WORDS} settings={now} onClose={() => setChoosing(false)} onSave={async (next) => {
          if (chat) {
            await send("PATCH", workflowUrl(chat.id), { chat: next })
            await put(getJson<Chat>(`${workflowUrl(chat.id)}/chat`))
          }
          onSettings(next)
          writeStored("n8n.settings", next)
        }} />
      )}
    </>
  )
}

/** n8n's own page. */
function Page({ shown, url, page, onReload, onAll, onKeys, onMove }: { shown: boolean; url: string; page: { path: string; round: number }; onReload: () => void; onAll: () => void; onKeys: () => void; onMove: (path: string) => void }) {
  const frame = useRef<HTMLIFrameElement>(null)
  const [answered, setAnswered] = useState(false)
  const [late, setLate] = useState(false)
  useEffect(() => {
    const listen = (e: MessageEvent) => {
      if (e.source !== frame.current?.contentWindow || e.data?.type !== "ai-studio-n8n" || typeof e.data.path !== "string") return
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
        <Button type="button" variant="ghost" size="sm" title="n8n's page with all workflows, runs and credentials" onClick={onAll}>
          <LayoutGrid /> <span className="max-sm:sr-only">All workflows</span>
        </Button>
        <Button type="button" variant="ghost" size="sm" className="mr-auto" title="The accounts and keys that workflows use. Models only see their names" onClick={onKeys}>
          <KeyRound /> <span className="max-sm:sr-only">Credentials</span>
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
      <iframe key={page.round} ref={frame} src={url + page.path} title="n8n" allow="clipboard-read; clipboard-write; fullscreen" className="min-h-0 w-full flex-1 bg-white" />
    </div>
  )
}
