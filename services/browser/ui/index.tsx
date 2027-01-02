import { Download as DownloadIcon, Eraser, FolderDown, Globe, Keyboard, Loader2, Maximize, Puzzle, Trash2, Upload, X } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { AgentChat, AskBox, WorkerButton } from "@/components/agent-chat"
import { confirm } from "@/components/dialogs"
import { Notice } from "@/components/fields"
import { ModelSettingsDialog, type ModelWords } from "@/components/model-settings"
import { PaneSwitch, PANES, pane } from "@/components/panes"
import { Empty, ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { attempt, form, getJson, request, send } from "@/lib/api"
import { secureUrl } from "@/lib/embed"
import { bytes } from "@/lib/format"
import { useNarrow, usePolling, useVisible } from "@/lib/hooks"
import { API, arrived, type Chat, type Download, fileUrl, load, type State, viewOf } from "./api"

const EXAMPLES = [
  "Find the three best-rated hiking backpacks under 150 euros, and compare them in a table",
  "Summarize the page that is open",
  "Download the newest manual of my printer, an HP LaserJet M110w, as a PDF",
]
const WORDS: ModelWords = {
  title: "Who uses the browser",
  description: "From the next request on.",
  local: "Long tasks on many pages are hard for it: ask for one thing at a time",
  sent: "What is on the pages that it opens is sent there",
  effort: "More of it makes fewer mistakes, and takes longer",
  sees: "It then looks at pages whose text isn't enough.",
  steps: "The browser stays as it is, and it can go on from there",
}

export default function Browser() {
  return (
    <ServiceGate id="browser" load={async () => ({ state: await load(), chat: await getJson<Chat>(`${API}/chat`) })}>
      {({ state, chat }) => <BrowserPage first={state} firstChat={chat} />}
    </ServiceGate>
  )
}

function BrowserPage({ first, firstChat }: { first: State; firstChat: Chat }) {
  const [shown, setShown] = useState<"chat" | "page">("chat") // on a narrow screen
  const [state, setState] = useState(first)
  const [chat, setChat] = useState(firstChat)
  const visible = useVisible()
  const busy = chat.run.state !== "idle"
  const refresh = useCallback(async () => setState(await load()), [])
  const turn = useRef(0) // answers can overtake each other
  const put = useCallback(async (asked: Promise<Chat>) => {
    const mine = ++turn.current
    const next = await asked
    if (mine === turn.current) setChat(next)
  }, [])
  usePolling(refresh, busy || !state.running ? 2000 : 6000, visible)
  usePolling(useCallback(() => put(getJson<Chat>(`${API}/chat`)), [put]), busy ? 1000 : 10_000, visible || busy)
  return (
    <div className={`${PANES} lg:grid-cols-[22rem_1fr]`}>
      <PaneSwitch value={shown} onChange={setShown} options={[{ value: "chat", label: "Chat" }, { value: "page", label: "Browser" }]} />
      <div className={pane(shown === "chat", "flex flex-col lg:border-r")}>
        <Panel chat={chat} put={put} busy={busy} />
      </div>
      <View shown={shown === "page"} state={state} refresh={refresh} busy={busy} />
    </div>
  )
}

function Panel({ chat, put, busy }: { chat: Chat; put: (asked: Promise<Chat>) => Promise<void>; busy: boolean }) {
  const [choosing, setChoosing] = useState(false)
  const forget = async () => {
    if (await confirm({ title: "Begin a new conversation?", description: "What was said is deleted. The browser stays as it is.", action: "Begin", destructive: true })) await attempt(() => put(send<Chat>("DELETE", `${API}/chat`)))
  }
  return (
    <>
      <AgentChat chat={chat.chat} run={chat.run} imageUrl={(name) => `${API}/chat/images/${name}`}>
        <div className="text-muted-foreground space-y-3 pt-4 text-center">
          <Globe className="mx-auto size-8 opacity-50" />
          <p>Say what you want to know, or what should be done on the web. The model uses the same browser as you, begins with the page that is open, and you can watch it.</p>
          <p className="text-xs">Sign in by hand where it needs that. It never gets to see or fill in passwords. Don't let it read pages that you don't trust while you are signed in to something important: a page can try to give it orders.</p>
        </div>
      </AgentChat>
      <div className="flex items-center justify-between gap-1 border-t px-3 py-1">
        <WorkerButton settings={chat.settings} onClick={() => setChoosing(true)} />
        <Button type="button" variant="ghost" size="icon-sm" aria-label="Begin a new conversation" title="Begin a new conversation" disabled={busy || !chat.chat.length} onClick={forget}>
          <Eraser />
        </Button>
      </div>
      <AskBox sees={chat.settings.sees} busy={busy} placeholder="What do you want to know or do?" examples={chat.chat.length ? undefined : EXAMPLES} onSend={(prompt, files) => put(send<Chat>("POST", `${API}/ask`, form({ prompt, files })))} onStop={() => put(send<Chat>("POST", `${API}/stop`))} />
      {choosing && <ModelSettingsDialog words={WORDS} settings={chat.settings} onClose={() => setChoosing(false)} onSave={(next) => put(send<Chat>("PATCH", `${API}/chat`, next))} />}
    </>
  )
}

/** The browser itself. */
function View({ shown, state, refresh, busy }: { shown: boolean; state: State; refresh: () => Promise<void>; busy: boolean }) {
  const visible = useVisible()
  const narrow = useNarrow()
  const frame = useRef<HTMLIFrameElement>(null)
  const [doing, setDoing] = useState<"" | "open" | "close">("")
  const [files, setFiles] = useState(false)
  const downloads = useDownloads(visible && (state.running || files))
  const what = viewOf(state, isSecureContext)
  const run = async (next: "open" | "close") => {
    setDoing(next)
    await attempt(async () => {
      await send("POST", `${API}/${next}`)
      await refresh()
    })
    setDoing("")
  }
  // On a narrow screen, one point of the browser is one of the page, so that text has a size to read. It isn't heard before the picture is there.
  const fit = useCallback(() => tell(frame.current, { type: "setUseCssScaling", value: narrow, persist: false }), [narrow])
  useEffect(() => {
    if (what !== "open" || !visible) return
    fit()
    const timers = [1500, 4000, 9000].map((ms) => setTimeout(fit, ms))
    return () => timers.forEach(clearTimeout)
  }, [what, visible, fit])

  return (
    <div className={pane(shown, "flex flex-col")}>
      <div className="flex items-center gap-1 border-b px-3 py-1.5">
        <Button type="button" variant="ghost" size="sm" title="What was downloaded, and files for web pages" onClick={() => setFiles(true)}>
          <FolderDown /> <span className="max-sm:sr-only">Files</span>
          {downloads.files?.some((f) => !f.done) && <Loader2 className="animate-spin" />}
        </Button>
        <Button type="button" variant="ghost" size="sm" className="mr-auto" disabled={!!state.problem || state.starting} title="Open the Chrome Web Store in a new tab" onClick={() => attempt(() => send("POST", `${API}/open`, { url: "add-ons" }))}>
          <Puzzle /> <span className="max-sm:sr-only">Add-ons</span>
        </Button>
        {what === "open" && (
          <>
            <Button type="button" variant="ghost" size="sm" className="hidden pointer-coarse:inline-flex" onClick={() => tell(frame.current, { type: "showVirtualKeyboard" })}>
              <Keyboard /> <span className="max-sm:sr-only">Keyboard</span>
            </Button>
            {document.fullscreenEnabled && ( // not on an iPhone
              <Button type="button" variant="ghost" size="sm" title="Full screen. Esc leaves it" onClick={() => attempt(() => goFull(frame.current))}>
                <Maximize /> <span className="max-sm:sr-only">Full screen</span>
              </Button>
            )}
          </>
        )}
        {state.running && (
          <Button type="button" variant="ghost" size="sm" disabled={busy || !!doing} title="Frees its memory. Tabs, logins and add-ons are there again the next time" onClick={() => run("close")}>
            {doing === "close" ? <Loader2 className="animate-spin" /> : <X />} <span className="max-sm:sr-only">Close the browser</span>
          </Button>
        )}
      </div>
      {what === "open" ? (
        <div className="min-h-0 flex-1 bg-black">
          {visible && ( // on another tab, it would go on sending its picture
            <iframe ref={frame} title="Browser" src={`${API}/view/`} allow="autoplay; fullscreen; keyboard-map; clipboard-read; clipboard-write; microphone 'none'; camera 'none'; geolocation 'none'" className="size-full" />
          )}
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto p-4">
          {what === "insecure" ? <Insecure port={state.https_port} /> : (
            <Empty icon={Globe}>
              <p className="mb-4">A Chromium browser with uBlock Origin that runs on this machine. Use it right here, or ask the model on the {narrow ? "other page" : "left"} to do something in it. Tabs, logins and add-ons are kept.</p>
              <Notice tone="warning">{state.problem}</Notice>
              <Button className="my-4" disabled={!!state.problem || !!doing || state.starting} onClick={() => run("open")}>
                {doing === "open" || state.starting ? <Loader2 className="animate-spin" /> : <Globe />} {doing === "open" || state.starting ? "The browser is opening" : "Open the browser"}
              </Button>
              <p className="text-xs">On the first start, it asks a few questions. To install add-ons such as Bitwarden, allow Helium's services there.</p>
            </Empty>
          )}
        </div>
      )}
      <FilesDialog open={files} onClose={() => setFiles(false)} {...downloads} />
    </div>
  )
}

function Insecure({ port }: { port: number }) {
  return (
    <Empty icon={Globe}>
      <p>Your browser only shows this one on a page that came over https. The model can use it in any case.</p>
      {port ? (
        <>
          <p className="my-3">The first time, your browser warns that it doesn't know the certificate. That is because this machine made it itself. Continue anyway.</p>
          <Button asChild>
            <a href={secureUrl(location, port)}>Open AI Studio over https</a>
          </Button>
        </>
      ) : (
        <p className="mt-3">Set HTTPS=1 in the .env file, run docker compose up -d, and open AI Studio with https and the port in HTTPS_PORT.</p>
      )}
    </Empty>
  )
}

/** What was downloaded. Says so when something new has arrived. */
function useDownloads(active: boolean) {
  const [files, setFiles] = useState<Download[] | null>(null)
  const before = useRef<Download[] | null>(null)
  const refresh = useCallback(async () => {
    const now = await getJson<Download[]>(`${API}/files`)
    const [name, ...more] = arrived(before.current, now).map((f) => f.name)
    before.current = now
    setFiles(now)
    if (name) toast.success(more.length ? `${name} and ${more.length} more are in Files` : `${name} is in Files`, more.length ? undefined : { action: { label: "Download", onClick: () => save(name) } })
  }, [])
  usePolling(refresh, files?.some((f) => !f.done) ? 1500 : 4000, active)
  return { files, refresh }
}

function FilesDialog({ open, onClose, files, refresh }: { open: boolean; onClose: () => void; files: Download[] | null; refresh: () => Promise<void> }) {
  const input = useRef<HTMLInputElement>(null)
  const [adding, setAdding] = useState(false)
  const add = async (chosen: File[]) => {
    setAdding(true)
    for (const file of chosen) await attempt(() => send("POST", `${API}/files`, form({ file })))
    setAdding(false)
    await attempt(refresh)
  }
  const remove = async (name: string) => {
    if (!(await confirm({ title: `Delete ${name}?`, action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(fileUrl(name), { method: "DELETE" })
      await refresh()
    })
  }
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Files</DialogTitle>
          <DialogDescription>What the browser has downloaded. It is in the file manager of AI Studio, too. Files that you add here can be chosen when a web page asks for one.</DialogDescription>
        </DialogHeader>
        {!files ? (
          <Loader2 className="text-muted-foreground mx-auto size-6 animate-spin" />
        ) : files.length ? (
          <ul className="divide-y">
            {files.map((file) => (
              <li key={file.name} className="flex items-center gap-2 py-1.5">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm" title={file.name}>{file.name}</p>
                  <p className="text-muted-foreground text-xs">
                    {bytes(file.size)}
                    {file.done ? `, ${new Date(file.time * 1000).toLocaleString()}` : ", still downloading"}
                  </p>
                </div>
                {file.done && (
                  <Button type="button" variant="ghost" size="icon-sm" aria-label={`Download ${file.name}`} title="Download" onClick={() => save(file.name)}>
                    <DownloadIcon />
                  </Button>
                )}
                <Button type="button" variant="ghost" size="icon-sm" aria-label={`Delete ${file.name}`} title="Delete" onClick={() => remove(file.name)}>
                  <Trash2 />
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted-foreground py-4 text-center text-sm">There are no files yet</p>
        )}
        <input ref={input} type="file" multiple hidden onChange={(e) => {
          const chosen = [...(e.target.files ?? [])]
          e.target.value = ""
          if (chosen.length) void add(chosen)
        }} />
        <Button type="button" variant="outline" disabled={adding} onClick={() => input.current?.click()}>
          {adding ? <Loader2 className="animate-spin" /> : <Upload />} Add files for web pages
        </Button>
      </DialogContent>
    </Dialog>
  )
}

/** Has this device download a file. */
function save(name: string) {
  const link = document.createElement("a")
  link.href = fileUrl(name)
  link.download = name
  link.click()
}

/** Selkies' page, which shows the browser, comes from AI Studio's own address and takes messages from there. */
const tell = (frame: HTMLIFrameElement | null, message: object) => frame?.contentWindow?.postMessage(message, location.origin)

async function goFull(frame: HTMLIFrameElement | null) {
  await frame?.requestFullscreen()
  frame?.contentWindow?.focus()
}
