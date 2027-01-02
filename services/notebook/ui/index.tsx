import { cn } from "cn"
import { Eraser, FileText, MessageSquareText, NotebookPen, Plus, Search, ShieldCheck, TextSelect, Undo2, X } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { AgentChat, AskBox, WorkerButton } from "@/components/agent-chat"
import { ask, confirm } from "@/components/dialogs"
import { ModelSettingsDialog, type ModelWords } from "@/components/model-settings"
import { PaneSwitch, PANES, pane } from "@/components/panes"
import { Empty, ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { attempt, form } from "@/lib/api"
import { useLatest, usePolling, useStored, useVisible } from "@/lib/hooks"
import { API, type Chat, type Entry, find, type Found, getJson, load, type Page, pageUrl, remove as erase, type Row, send } from "./api"
import { Editor, type Handle } from "./editor"
import { HistoryDialog } from "./history"

const HASH = "#notebook"
function nameInHash() {
  try {
    return location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) || null : null
  } catch {
    return null // somebody typed it
  }
}
const EXAMPLES = ["Put this page in order, with headings and lists", "Summarize this page in five sentences at its top", "Make a new page with a packing list for a week in the mountains, and link to it from here"]
const WORDS: ModelWords = {
  title: "Who writes",
  description: "From the next request on.",
  local: "Long pages are hard for it: ask for one part at a time",
  sent: "The open page, and what is read in others, is sent there",
  effort: "More of it makes better texts, and takes longer",
  sees: "Then you can attach pictures.",
  steps: "What was written is kept",
}

export default function Notebook() {
  return (
    <ServiceGate id="notebook" load={async () => ({ rows: await load(), chat: await getJson<Chat>(`${API}/chat`) })}>
      {({ rows, chat }) => <NotebookPage first={rows} firstChat={chat} />}
    </ServiceGate>
  )
}

function NotebookPage({ first, firstChat }: { first: Row[]; firstChat: Chat }) {
  const [rows, setRows] = useState(first)
  const [last, setLast] = useStored<string | null>("notebook.page", null)
  const [open, setOpen] = useState<string | null>(() => nameInHash() ?? (last && find(first, last)) ?? first[0]?.name ?? null)
  const [jump, setJump] = useState<{ heading: string } | null>(null)
  const [part, setPart] = useState<"pages" | "page" | "chat">("page") // on a narrow screen
  const [selected, setSelected] = useState("")
  const [asking, setAsking] = useStored("notebook.chat", true)
  const [history, setHistory] = useState<{ version?: string } | null>(null)
  const editor = useRef<Handle>(null)
  const visible = useVisible()
  const { talk, put, busy } = useChat(firstChat, visible)

  const refresh = useCallback(async () => {
    const [next] = await Promise.all([load(), editor.current?.refresh()])
    setRows(next)
    return next
  }, [])
  usePolling(refresh, busy ? 2000 : 6000, visible)

  /** Shows a page, but not before what was written in the other one is stored. */
  const show = useCallback(async (name: string | null, heading = "") => {
    if (name !== open) {
      if (editor.current && !(await editor.current.flush()) && !(await confirm({ title: "Leave this page?", description: "What you wrote last in it couldn't be saved, and will be lost.", action: "Leave it", destructive: true }))) return false
      setSelected("")
      setOpen(name)
    }
    setPart("page")
    setLast(name)
    setJump(heading ? { heading } : null)
    return true
  }, [open, setLast])
  const create = async (name: string, text = "") => {
    await attempt(async () => {
      const made = await send<Page>("POST", `${API}/pages`, { name, text })
      setRows(await load())
      if (made.name === open) await editor.current?.refresh()
      else await show(made.name)
    })
  }
  const follow = (name: string, heading?: string) => {
    const there = find(rows, name)
    if (there) void show(there, heading)
    else void create(name)
  }
  useEffect(() => {
    const read = () => {
      const name = nameInHash()
      if (name && name !== open) void show(find(rows, name) ?? name)
    }
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [open, rows, show])
  useEffect(() => {
    const hash = open ? `${HASH}/${encodeURIComponent(open)}` : HASH
    if (visible && location.hash.startsWith(HASH) && location.hash !== hash) window.history.replaceState(null, "", hash)
  }, [visible, open])

  // When the model is done, its pages are there. The one that is open may have another name.
  const ended = useLatest(async () => {
    const entry = talk.chat.at(-1)
    const next = open && entry?.renamed?.[open]
    if (next) await show(next)
    await refresh()
  })
  const wasBusy = useRef(busy)
  useEffect(() => {
    if (wasBusy.current && !busy) void ended.current().catch(() => {})
    wasBusy.current = busy
  }, [busy, ended])

  const add = async () => {
    const name = await ask({ title: "New page", description: "What is it called?", action: "Create" })
    if (name) await create(name)
  }
  const rename = async () => {
    const name = open && (await ask({ title: "Rename the page", description: "Links to it in other pages are changed, too.", value: open, action: "Rename" }))
    if (!name || name === open || !(await editor.current?.flush())) return
    await attempt(async () => {
      const page = await send<Page>("POST", `${pageUrl(open)}/rename`, { name })
      setRows(await load())
      await show(page.name)
    })
  }
  const setPrivate = async (on: boolean) => {
    if (!open || (!on && !(await confirm({ title: `Let AI see ${open}?`, description: "Models can read, find and change it then, and what they read goes to the provider that you chose.", action: "Let it" })))) return
    await attempt(async () => {
      await send("PUT", `${pageUrl(open)}/private`, { private: on })
      setSelected("")
      await Promise.all([load().then(setRows), put(getJson<Chat>(`${API}/chat`))])
      if (!on) return
      toast.success(`AI can't see ${open} any more`, { description: talk.chat.length ? "It isn't told again what was said in the conversation until now, either." : undefined })
      // Programs that reach AI Studio's own port without a password can do all that a person can.
      if (!(await getJson<{ password: boolean }>("/api/settings")).password) toast.warning("Set a password for AI Studio, too", { description: "Without one, coding agents and n8n's workflows can open this page like you do. It is in the settings at the top right.", duration: 15_000 })
    })
  }
  const remove = async () => {
    if (!open || !(await confirm({ title: `Delete ${open}?`, description: "It stays in the history of all pages: undo its deletion there to get it back.", action: "Delete", destructive: true }))) return
    await editor.current?.flush()
    await attempt(async () => {
      await erase(pageUrl(open))
      const next = await load()
      const at = rows.findIndex((r) => r.name === open)
      setSelected("")
      setOpen(next[Math.min(Math.max(at, 0), next.length - 1)]?.name ?? null)
      setRows(next)
    })
  }

  return (
    <div className={cn(PANES, asking ? "lg:grid-cols-[14rem_1fr_21rem]" : "lg:grid-cols-[14rem_1fr]")}>
      <PaneSwitch value={part} onChange={(next) => {
        if (next === "chat") setAsking(true)
        setPart(next)
      }} options={[{ value: "pages", label: "Pages" }, { value: "page", label: <span className="truncate">{open ?? "Page"}</span> }, { value: "chat", label: "Ask" }]} />
      <Pages shown={part === "pages"} rows={rows} open={open} onOpen={(name) => void show(name)} onAdd={add} />
      <main className={pane(part === "page", "flex flex-col")}>
        {open ? (
          <Editor
            key={open}
            ref={editor}
            name={open}
            rows={rows}
            jump={jump}
            busy={busy}
            onOpen={follow}
            onCreate={create}
            onSaved={() => void load().then(setRows, () => {})}
            onSelect={setSelected}
            onRename={rename}
            onPrivate={setPrivate}
            onDelete={remove}
            onHistory={() => setHistory({})}
            extra={
              <Button type="button" variant={asking ? "secondary" : "ghost"} size="icon-sm" className="max-lg:hidden" aria-label="Ask a model" aria-pressed={asking} title={asking ? "Hide the conversation" : "Ask a model"} onClick={() => setAsking(!asking)}>
                <MessageSquareText />
              </Button>
            }
          />
        ) : (
          <Empty icon={NotebookPen}>
            <p className="mb-4">There are no pages. Deleted ones are in the history.</p>
            <div className="flex justify-center gap-2">
              <Button type="button" onClick={add}>
                <Plus /> New page
              </Button>
              <Button type="button" variant="outline" onClick={() => setHistory({})}>
                History
              </Button>
            </div>
          </Empty>
        )}
      </main>
      {asking && (
        <aside className={pane(part === "chat", "flex flex-col lg:border-l")}>
          <Panel
            talk={talk}
            busy={busy}
            put={put}
            rows={rows}
            open={open}
            selected={selected}
            onSelect={setSelected}
            flush={async () => {
              if (editor.current && !(await editor.current.flush())) throw new Error("The page isn't saved yet. See what it says at its top")
            }}
            onOpen={(name) => void show(name)}
            onHistory={(version) => setHistory({ version })}
            onChanged={refresh}
          />
        </aside>
      )}
      {history && (
        <HistoryDialog page={open} first={history.version} busy={busy} onClose={() => setHistory(null)} onChanged={() => Promise.all([refresh(), put(getJson<Chat>(`${API}/chat`))])} />
      )}
    </div>
  )
}

/** The conversation, kept up to date. */
function useChat(first: Chat, visible: boolean) {
  const [talk, setTalk] = useState(first)
  const turn = useRef(0) // answers can overtake each other
  const put = useCallback(async (asked: Promise<Chat>) => {
    const mine = ++turn.current
    const next = await asked
    if (mine === turn.current) setTalk(next)
  }, [])
  const busy = talk.run.state !== "idle"
  usePolling(() => put(getJson<Chat>(`${API}/chat`)), busy ? 1000 : 10_000, visible || busy)
  return { talk, put, busy }
}

/** The list of the pages, and what is found in them. */
function Pages({ shown: seen, rows, open, onOpen, onAdd }: { shown: boolean; rows: Row[]; open: string | null; onOpen: (name: string) => void; onAdd: () => void }) {
  const [words, setWords] = useState("")
  const [found, setFound] = useState<Found[] | null>(null)
  useEffect(() => {
    setFound(null)
    if (!words.trim()) return
    let gone = false
    const timer = setTimeout(() => getJson<Found[]>(`${API}/search?q=${encodeURIComponent(words.trim())}`).then((next) => gone || setFound(next), () => gone || setFound([])), 250)
    return () => {
      gone = true
      clearTimeout(timer)
    }
  }, [words])
  const hidden = new Set(rows.filter((r) => r.private).map((r) => r.name))
  const wanted = words.trim().toLowerCase()
  const shown: Found[] = found ?? rows.filter((r) => r.name.toLowerCase().includes(wanted)).map((r) => ({ name: r.name, lines: [], more: 0 }))
  return (
    <nav aria-label="Pages" className={pane(seen, "flex flex-col lg:border-r")}>
      <div className="flex items-center gap-1.5 border-b p-2">
        <div className="relative flex-1">
          <Search className="text-muted-foreground absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2" />
          <Input type="search" aria-label="Search in all pages" placeholder="Search" maxLength={200} className="h-8 pl-8" value={words} onChange={(e) => setWords(e.target.value)} />
        </div>
        <Button type="button" variant="outline" size="icon-sm" aria-label="New page" title="New page" onClick={onAdd}>
          <Plus />
        </Button>
      </div>
      <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto p-2">
        {shown.map((row) => (
          <button key={row.name} type="button" aria-current={row.name === open} onClick={() => onOpen(row.name)} className={cn("focus-visible:ring-ring/50 block w-full rounded-md px-2.5 py-1.5 text-left text-sm outline-none focus-visible:ring-[3px]", row.name === open ? "bg-accent text-accent-foreground font-medium" : "hover:bg-muted")}>
            <span className="flex items-center gap-1.5">
              <span className="min-w-0 flex-1 truncate" title={row.name}>
                {row.name}
              </span>
              {hidden.has(row.name) && <ShieldCheck className="text-muted-foreground size-3.5 shrink-0" aria-label="AI can't see it" />}
            </span>
            {row.lines.slice(0, 2).map((line) => (
              <span key={line.line} className="text-muted-foreground block truncate text-xs font-normal">
                {line.text}
              </span>
            ))}
          </button>
        ))}
        {found && !found.length && <p className="text-muted-foreground p-2 text-sm">Nothing was found.</p>}
      </div>
    </nav>
  )
}

function Panel({ talk, busy, put, rows, open, selected, onSelect, flush, onOpen, onHistory, onChanged }: {
  talk: Chat
  busy: boolean
  put: (asked: Promise<Chat>) => Promise<void>
  rows: Row[]
  open: string | null
  selected: string
  onSelect: (text: string) => void
  /** Throws if something can't be saved */
  flush: () => Promise<void>
  onOpen: (name: string) => void
  onHistory: (version: string) => void
  onChanged: () => Promise<unknown>
}) {
  const [choosing, setChoosing] = useState(false)
  const isPrivate = rows.some((r) => r.name === open && r.private)
  const askFor = async (prompt: string, files: File[]) => {
    await flush()
    await put(send<Chat>("POST", `${API}/run`, form({ prompt, files, page: open, selection: isPrivate ? "" : selected.slice(0, 100_000) })))
    onSelect("")
  }
  const undo = async (entry: Entry) => {
    if (!(await confirm({ title: "Take this back?", description: "Only what the model changed for this request is taken back. What was written later stays.", action: "Take it back" }))) return
    await attempt(async () => {
      await flush()
      await send("POST", `${API}/history/${entry.version}/undo`)
      await Promise.all([put(getJson<Chat>(`${API}/chat`)), onChanged()])
    })
  }
  const forget = async () => {
    if (await confirm({ title: "Begin a new conversation?", description: "What was said here is deleted. The pages and their history stay.", action: "Begin", destructive: true })) await attempt(() => put(send<Chat>("DELETE", `${API}/chat`)))
  }
  return (
    <>
      <AgentChat
        chat={talk.chat}
        run={talk.run}
        imageUrl={(name) => `${API}/images/${name}`}
        actions={(entry) => (
          <>
            {entry.pages?.filter((name) => name !== open && rows.some((r) => r.name === name)).map((name) => (
              <Button key={name} type="button" variant="outline" size="xs" onClick={() => onOpen(name)}>
                <FileText /> <span className="max-w-40 truncate">{name}</span>
              </Button>
            ))}
            {entry.version && (
              <Button type="button" variant="outline" size="xs" onClick={() => onHistory(entry.version!)}>
                What changed
              </Button>
            )}
            {entry.version && !entry.undone && (
              <Button type="button" variant="outline" size="xs" disabled={busy} onClick={() => undo(entry)}>
                <Undo2 /> Take it back
              </Button>
            )}
            {entry.undone && <span className="text-muted-foreground text-xs">Taken back</span>}
          </>
        )}
      >
        <div className="text-muted-foreground space-y-3 pt-4 text-center">
          <NotebookPen className="mx-auto size-8 opacity-50" />
          <p>Ask for something to be written, put in order, or looked up. It is about the open page unless you say something else. Select a part of the page if you mean only that.</p>
        </div>
      </AgentChat>
      <div className="flex items-center justify-between gap-1 border-t px-3 py-1">
        <WorkerButton settings={talk.settings} onClick={() => setChoosing(true)} />
        <Button type="button" variant="ghost" size="icon-sm" aria-label="Begin a new conversation" title="Begin a new conversation" disabled={busy || !talk.chat.length} onClick={forget}>
          <Eraser />
        </Button>
      </div>
      <AskBox
        sees={talk.settings.sees}
        busy={busy}
        placeholder={open && !isPrivate ? `About ${open}, or anything else` : "What should be written?"}
        examples={talk.chat.length ? undefined : EXAMPLES}
        context={
          isPrivate ? (
            <p className="bg-muted flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs">
              <ShieldCheck className="text-muted-foreground size-3.5 shrink-0" />
              AI can't see the open page
            </p>
          ) : selected.trim() && (
            <p className="bg-muted flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs">
              <TextSelect className="text-muted-foreground size-3.5 shrink-0" />
              <span className="min-w-0 flex-1 truncate" title={selected.slice(0, 1000)}>
                Only about: {selected.trim().slice(0, 200)}
              </span>
              <button type="button" aria-label="About the whole page" title="About the whole page" onClick={() => onSelect("")} className="text-muted-foreground hover:text-foreground">
                <X className="size-3.5" />
              </button>
            </p>
          )
        }
        onSend={askFor}
        onStop={() => put(send<Chat>("POST", `${API}/stop`))}
      />
      {choosing && <ModelSettingsDialog words={WORDS} settings={talk.settings} onClose={() => setChoosing(false)} onSave={(settings) => put(send<Chat>("PATCH", `${API}/chat`, { settings }))} />}
    </>
  )
}
