import { CornerDownLeft, FolderCode, Loader2, Play, RotateCw, Settings, Square, SquareTerminal, Trash2 } from "lucide-react"
import { useState } from "react"
import { confirm } from "@/components/dialogs"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { attempt, request, send } from "@/lib/api"
import { type Instance, instanceUrl, summary } from "./api"
import { Terminal } from "./terminal"

/** An agent at work. The Godot tab shows those of its games with this, too. */
export function InstanceView({ instance, refresh, onSettings }: { instance: Instance; refresh: () => Promise<void>; onSettings: () => void }) {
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
    <div className="flex h-full min-h-0 min-w-0 flex-col">
      <div className="bg-card flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-3 py-1.5">
        {instance.game ? (
          <span className="text-muted-foreground truncate text-xs">{summary(instance.setup)}</span>
        ) : (
          <>
            <h1 className="truncate font-medium">{instance.name}</h1>
            <span className="text-muted-foreground flex min-w-0 items-center gap-1.5 text-xs" title="The folder it works in">
              <FolderCode className="size-3.5 shrink-0" /> <span className="truncate">{instance.work}</span>
            </span>
          </>
        )}
        {instance.setup.auto_approve && instance.setup.cli !== "shell" && <span className="text-warning text-xs">Works without asking</span>}
        <div className="ml-auto flex items-center gap-0.5">
          {busy && <Loader2 className="text-muted-foreground mr-1 size-4 animate-spin" />}
          {state !== "stopped" && tool("Start it again", RotateCw, restart)}
          {state !== "stopped" && tool("Stop", Square, () => act("stop"))}
          {tool(instance.game ? "Settings of this agent" : "Settings of this instance", Settings, onSettings)}
          {!instance.game && tool("Delete", Trash2, remove)}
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
