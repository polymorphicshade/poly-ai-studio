import { cn } from "cn"
import { CornerDownLeft, FolderCode, Loader2, Play, Plus, RotateCw, Settings, Square, SquareTerminal, Trash2 } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { toast } from "sonner"
import { confirm } from "@/components/dialogs"
import { Notice } from "@/components/fields"
import { Empty, ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { attempt, getJson, request, send } from "@/lib/api"
import { usePolling, useVisible } from "@/lib/hooks"
import { API, type Instance, instanceUrl, load, type Options, summary } from "./api"
import { CreateDialog, SetupDialog } from "./form"
import { Terminal } from "./terminal"

const HASH = "#code"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)

export default function Code() {
  return (
    <ServiceGate id="code" load={load}>
      {(instances) => <CodePage first={instances} />}
    </ServiceGate>
  )
}

function CodePage({ first }: { first: Instance[] }) {
  const [instances, setInstances] = useState(first)
  const [openId, setOpenId] = useState(() => idInHash() ?? first[0]?.id ?? null)
  const [dialog, setDialog] = useState<{ options: Options; change?: Instance } | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [unprotected, setUnprotected] = useState(false)
  const visible = useVisible()
  const refresh = useCallback(async () => setInstances(await load()), [])
  usePolling(refresh, 3000, visible)

  useEffect(() => {
    if (!visible) return
    getJson<Options>(`${API}/options`).then((o) => setProblem(o.problem), () => {})
    getJson<{ password: boolean }>("/api/settings").then((s) => setUnprotected(!s.password), () => {})
  }, [visible])
  useEffect(() => {
    const read = () => {
      if (location.hash.startsWith(HASH)) setOpenId((now) => idInHash() ?? now)
    }
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [])
  const open = instances.find((i) => i.id === openId) ?? instances[0]
  useEffect(() => {
    if (visible && open && location.hash.startsWith(HASH) && idInHash() !== open.id) history.replaceState(null, "", `${HASH}/${open.id}`)
  }, [visible, open])

  const show = (change?: Instance) => attempt(async () => setDialog({ options: await getJson<Options>(`${API}/options`), change }))
  const go = (id: string) => {
    location.hash = `${HASH}/${id}`
    setOpenId(id)
  }

  return (
    <div className="grid h-full grid-cols-1 grid-rows-[auto_1fr] md:grid-cols-[17rem_1fr] md:grid-rows-1">
      <aside className="flex min-h-0 flex-col border-b max-md:max-h-56 md:border-r md:border-b-0">
        <div className="space-y-2 p-3">
          <Button className="w-full" onClick={() => show()}>
            <Plus /> New instance
          </Button>
          <Notice tone="warning">{problem}</Notice>
          {unprotected && <Notice tone="warning">AI Studio has no password. Anyone who can reach it can use these terminals, and so can the agents in them. Set one in the settings at the top right.</Notice>}
        </div>
        <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-3">
          {instances.map((i) => (
            <li key={i.id}>
              <button
                type="button"
                aria-current={i === open ? "true" : undefined}
                onClick={() => go(i.id)}
                className={cn("focus-visible:ring-ring/50 flex w-full items-start gap-2.5 rounded-md px-2.5 py-2 text-left outline-none focus-visible:ring-[3px]", i === open ? "bg-accent text-accent-foreground" : "hover:bg-accent/50")}
              >
                <span role="img" aria-label={i.state} title={i.state} className={cn("mt-1.5 size-2 shrink-0 rounded-full", i.state === "running" ? "bg-success" : i.state === "restarting" ? "bg-warning" : "border-muted-foreground border")} />
                <span className="min-w-0">
                  <span className="block truncate font-medium">{i.name}</span>
                  <span className="text-muted-foreground block truncate text-xs">{summary(i.setup)}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </aside>
      {open ? (
        <InstanceView key={open.id} instance={open} refresh={refresh} onSettings={() => show(open)} />
      ) : (
        <Empty icon={SquareTerminal}>Start Claude Code or OpenCode in a container of its own. It works with the model on this machine, with your Anthropic or OpenRouter key, or with a sign-in of its own, and goes on when you close the page.</Empty>
      )}
      {dialog &&
        (dialog.change ? (
          <SetupDialog instance={dialog.change} options={dialog.options} onClose={() => setDialog(null)} onDone={async () => {
            setDialog(null)
            await refresh()
          }} />
        ) : (
          <CreateDialog instances={instances} options={dialog.options} onClose={() => setDialog(null)} onDone={async (made) => {
            setDialog(null)
            if (made.error) toast.error(made.error)
            await refresh()
            go(made.id)
          }} />
        ))}
    </div>
  )
}

function InstanceView({ instance, refresh, onSettings }: { instance: Instance; refresh: () => Promise<void>; onSettings: () => void }) {
  const [busy, setBusy] = useState<"start" | "stop" | "delete" | null>(null)
  const { state } = instance
  const act = async (what: "start" | "stop" | "delete") => {
    setBusy(what)
    await attempt(async () => {
      if (what === "delete") await request(instanceUrl(instance.id), { method: "DELETE" })
      else await send("POST", `${instanceUrl(instance.id)}/${what}`)
      await refresh()
    })
    setBusy(null)
  }
  const restart = async () => {
    if (await confirm({ title: `Start ${instance.name} again?`, description: "What it is doing right now is interrupted. It goes on with its last conversation, in a new container.", action: "Start again" })) await act("start")
  }
  const remove = async () => {
    const description = `Its container is removed. The folders stay on the server: work/${instance.work} and homes/${instance.home}.`
    if (await confirm({ title: `Delete ${instance.name}?`, description, action: "Delete", destructive: true })) await act("delete")
  }
  const tool = (label: string, Icon: typeof Play, onClick: () => void) => (
    <Button type="button" variant="ghost" size="icon-sm" aria-label={label} title={label} disabled={!!busy} onClick={onClick}>
      <Icon />
    </Button>
  )
  return (
    <div className="flex min-h-0 min-w-0 flex-col">
      <div className="bg-card flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-1.5">
        <h1 className="truncate font-medium">{instance.name}</h1>
        <span className="text-muted-foreground flex min-w-0 items-center gap-1.5 text-xs" title="The folder it works in">
          <FolderCode className="size-3.5 shrink-0" /> <span className="truncate">{instance.work}</span>
        </span>
        {instance.setup.auto_approve && instance.setup.cli !== "shell" && <span className="text-warning text-xs">Works without asking</span>}
        <div className="ml-auto flex items-center gap-0.5">
          {busy && <Loader2 className="text-muted-foreground mr-1 size-4 animate-spin" />}
          {state !== "stopped" && tool("Start it again", RotateCw, restart)}
          {state !== "stopped" && tool("Stop", Square, () => act("stop"))}
          {tool("Settings of this instance", Settings, onSettings)}
          {tool("Delete", Trash2, remove)}
        </div>
      </div>
      {state === "stopped" ? (
        <Empty icon={SquareTerminal}>
          <p className="mb-4">{busy === "start" ? "It is being started." : "It is stopped. When it starts, it goes on with its last conversation."}</p>
          <Button disabled={!!busy} onClick={() => act("start")}>
            {busy === "start" ? <Loader2 className="animate-spin" /> : <Play />} Start
          </Button>
        </Empty>
      ) : (
        <>
          <Terminal id={instance.id} />
          <Prompt id={instance.id} />
        </>
      )}
    </div>
  )
}

/** For longer texts, and for phones, whose keyboards have none of a terminal's keys. */
function Prompt({ id }: { id: string }) {
  const [text, setText] = useState("")
  const type = (body: { text?: string; key?: string }) => attempt(() => send("POST", `${instanceUrl(id)}/input`, body))
  const submit = async () => {
    if (text.trim() && (await type({ text: text.trimEnd() }))) setText("")
  }
  return (
    <form
      className="bg-card flex flex-wrap items-end gap-2 border-t p-2"
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      <Textarea
        aria-label="Prompt"
        placeholder="Write here or in the terminal. Enter sends, Shift+Enter starts a new line"
        className="max-h-40 min-h-9 min-w-48 flex-1 resize-none py-1.5"
        rows={1}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return
          e.preventDefault()
          void submit()
        }}
      />
      <Button type="submit" disabled={!text.trim()}>
        <CornerDownLeft /> Send
      </Button>
      <div className="flex gap-1">
        {[["Esc", "Escape"], ["Tab", "Tab"], ["⇧Tab", "BTab"], ["↑", "Up"], ["↓", "Down"], ["⏎", "Enter"], ["Ctrl+C", "C-c"]].map(([label, key]) => (
          <Button key={key} type="button" variant="outline" size="sm" className="h-9 px-2 font-mono text-xs" aria-label={`Press ${key}`} onClick={() => type({ key })}>
            {label}
          </Button>
        ))}
      </div>
    </form>
  )
}
