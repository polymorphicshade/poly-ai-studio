import { CornerDownLeft, FolderCode, Loader2, Play, RotateCw, Settings, Square, SquareTerminal, Trash2 } from "lucide-react"
import { useState } from "react"
import { AttachButton, AttachedFiles, useAttachedFiles } from "@/components/attachments"
import { confirm } from "@/components/dialogs"
import { useDrop, usePastedImages } from "@/components/images"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { attempt, request, send } from "@/lib/api"
import { attach, FILES, type Instance, instanceUrl, isElsewhere, isOffline, summary } from "./api"
import { Terminal } from "./terminal"

/** An agent at work. The Godot and the Reverse Engineer tab show theirs with this, too. */
export function InstanceView({ instance, refresh, onSettings }: { instance: Instance; refresh: () => Promise<void>; onSettings: () => void }) {
  const [busy, setBusy] = useState<"start" | "stop" | "delete" | null>(null)
  const { state } = instance
  const elsewhere = isElsewhere(instance) // where it has its name, and is deleted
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
    <div className="flex h-full min-h-0 min-w-0 flex-col">
      <div className="bg-card flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-1.5">
        {elsewhere ? (
          <span className="text-muted-foreground truncate text-xs">{summary(instance.setup)}</span>
        ) : (
          <>
            <h1 className="truncate font-medium max-md:hidden">{instance.name}</h1>
            <span className="text-muted-foreground flex min-w-0 items-center gap-1.5 text-xs" title="The folder it works in">
              <FolderCode className="size-3.5 shrink-0" /> <span className="truncate">{instance.work}</span>
            </span>
          </>
        )}
        {instance.setup.auto_approve && instance.setup.cli !== "shell" && <span className="text-warning text-xs">Works without asking</span>}
        {isOffline(instance.setup) && <span className="text-muted-foreground text-xs">Offline</span>}
        <div className="ml-auto flex items-center gap-0.5">
          {busy && <Loader2 className="text-muted-foreground mr-1 size-4 animate-spin" />}
          {state !== "stopped" && tool("Start it again", RotateCw, restart)}
          {state !== "stopped" && tool("Stop", Square, () => act("stop"))}
          {tool(elsewhere ? "Settings of this agent" : "Settings of this instance", Settings, onSettings)}
          {!elsewhere && tool("Delete", Trash2, remove)}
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
        <Running instance={instance} />
      )}
    </div>
  )
}

/** Files can be dropped anywhere on it. They go to the agent with the next message. */
function Running({ instance }: { instance: Instance }) {
  const attached = useAttachedFiles(FILES)
  const { over, props } = useDrop(attached.add, () => true)
  usePastedImages(attached.add)
  return (
    <div {...props} className="relative flex min-h-0 min-w-0 flex-1 flex-col">
      <Terminal id={instance.id} />
      <Prompt id={instance.id} attached={attached} />
      {over && <div className="bg-background/80 border-primary pointer-events-none absolute inset-2 z-10 grid place-items-center rounded-lg border-2 border-dashed font-medium">Drop files here to give them to {instance.setup.cli === "shell" ? "the shell" : "the agent"}</div>}
    </div>
  )
}

/** For files and longer texts, and for phones, whose keyboards have none of a terminal's keys. */
function Prompt({ id, attached }: { id: string; attached: ReturnType<typeof useAttachedFiles> }) {
  const [text, setText] = useState("")
  const [sending, setSending] = useState(false)
  const { files, add, remove, clear } = attached
  const type = (body: { text?: string; key?: string; attachments?: string[] }) => attempt(() => send("POST", `${instanceUrl(id)}/input`, body))
  const submit = async () => {
    if ((!text.trim() && !files.length) || sending) return
    setSending(true)
    await attempt(async () => {
      const attachments = await attach(id, files)
      if (!(await type({ text: text.trimEnd(), attachments }))) return
      setText("")
      clear()
    })
    setSending(false)
  }
  return (
    <form
      className="bg-card flex flex-wrap items-end gap-2 border-t p-2 max-sm:gap-1.5"
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      {files.length > 0 && (
        <div className="w-full">
          <AttachedFiles files={files} onRemove={remove} />
        </div>
      )}
      <AttachButton title="Attach files. The agent finds them in /attachments" disabled={files.length >= FILES.most} onFiles={add} />
      <Textarea
        aria-label="Prompt"
        placeholder="Write here or in the terminal. Enter sends, Shift+Enter starts a new line"
        className="max-h-40 min-h-9 min-w-32 flex-1 resize-none py-1.5"
        rows={1}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return
          e.preventDefault()
          void submit()
        }}
      />
      <Button type="submit" disabled={(!text.trim() && !files.length) || sending}>
        {sending ? <Loader2 className="animate-spin" /> : <CornerDownLeft />} Send
      </Button>
      <div className="flex max-w-full gap-1 overflow-x-auto">
        {[["Esc", "Escape"], ["Tab", "Tab"], ["⇧Tab", "BTab"], ["↑", "Up"], ["↓", "Down"], ["⏎", "Enter"], ["Ctrl+C", "C-c"]].map(([label, key]) => (
          <Button key={key} type="button" variant="outline" size="sm" className="h-9 px-2 font-mono text-xs" aria-label={`Press ${key}`} onClick={() => type({ key })}>
            {label}
          </Button>
        ))}
      </div>
    </form>
  )
}
