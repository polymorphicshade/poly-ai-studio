import { cn } from "cn"
import { PanelLeft } from "lucide-react"
import { useState } from "react"
import { ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { attempt, send } from "@/lib/api"
import { useSettings } from "@/lib/hooks"
import { answerOf, startJob } from "@/lib/jobs"
import { API, type Chat, type Loaded, load, type Message } from "./api"
import { tagOf, useChats } from "./chats"
import { Composer, useAttachments } from "./composer"
import { Messages } from "./messages"
import { SettingsDialog } from "./settings"
import { Sidebar } from "./sidebar"

export default function QwenChat() {
  return (
    <ServiceGate id="qwen-chat" load={load}>
      {(data, reload) => <ChatPage {...data} reload={reload} />}
    </ServiceGate>
  )
}

function ChatPage({ health, presets, settings, reload }: Loaded & { reload: () => Promise<void> }) {
  const chats = useChats()
  const files = useAttachments()
  const [options, setOptions] = useSettings("qwen-chat.options", { effort: "high", tools: true })
  const [last, setLast] = useSettings("qwen-chat.model", { model: "" }) // chosen last, for new chats
  const [newPreset, setNewPreset] = useState<number | null | undefined>() // chosen for the new chat; undefined: the default one
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const [dropping, setDropping] = useState(false)
  const { chat, openId, go, receive } = chats

  const wanted = openId ? chat?.preset_id : newPreset === undefined ? presets.find((p) => p.default)?.id : newPreset
  const preset = presets.some((p) => p.id === wanted) ? wanted! : null
  const choosePreset = async (id: number | null) => {
    if (!openId) return setNewPreset(id)
    await attempt(async () => {
      await send("PATCH", `${API}/chats/${openId}`, { preset_id: id })
      await chats.reload(openId)
    })
  }

  const model = openId ? (chat?.model ?? "") : last.model
  const chooseModel = (model: string) =>
    attempt(async () => {
      if (openId) {
        await send("PATCH", `${API}/chats/${openId}`, { model })
        await chats.reload(openId)
      }
      setLast({ model })
    })

  /** As a job, so that a message that waits for the GPU is still answered when the page is closed. */
  const ask = (id: string, what: "messages" | "regenerate", body: { text?: string; attachments?: string[]; edit_of?: number }) => async (signal: AbortSignal) => {
    const about = { label: what === "messages" ? "Reply" : "New reply", text: body.text, tag: tagOf(id) }
    const { id: job } = await startJob(`${API}/chats/${id}/${what}`, { ...body, ...options, utc_offset: -new Date().getTimezoneOffset() }, about)
    return answerOf(job, signal)
  }

  const onSend = async (text: string, attachments: string[], accepted: () => void) => {
    let id = openId
    if (!id) {
      id = (await send<Chat>("POST", `${API}/chats`, { preset_id: preset, model })).id
      setNewPreset(undefined)
      go(id, true)
    }
    await receive(id, ask(id, "messages", { text, attachments }), accepted)
  }
  const edit = (message: Message, text: string) => attempt(() => receive(openId!, ask(openId!, "messages", { text, attachments: message.attachments.map((a) => a.id), edit_of: message.id })))
  const regenerate = () => attempt(() => receive(openId!, ask(openId!, "regenerate", {})))

  const sidebar = (onOpen?: () => void) => <Sidebar chats={chats} onOpen={onOpen} onSettings={() => {
    onOpen?.()
    setSettingsOpen(true)
  }} />
  return (
    <div className="flex h-full">
      <aside className="bg-card hidden w-72 shrink-0 border-r md:block">{sidebar()}</aside>
      <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
        <SheetContent side="left" className="w-80 gap-0 p-0">
          <SheetHeader className="sr-only">
            <SheetTitle>Chats</SheetTitle>
            <SheetDescription>Your chats and the chat settings</SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 pt-8">{sidebar(() => setMenuOpen(false))}</div>
        </SheetContent>
      </Sheet>
      <div
        className={cn("relative flex min-w-0 flex-1 flex-col", dropping && "ring-primary ring-2 ring-inset")}
        onDragOver={(e) => {
          if (!e.dataTransfer.types.includes("Files")) return
          e.preventDefault()
          setDropping(true)
        }}
        onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node) && setDropping(false)}
        onDrop={(e) => {
          setDropping(false)
          if (!e.dataTransfer.files.length) return
          e.preventDefault()
          files.add([...e.dataTransfer.files])
        }}
      >
        <div className="flex items-center gap-2 border-b px-2 py-1 md:hidden">
          <Button variant="ghost" size="icon" aria-label="Show the chats" onClick={() => setMenuOpen(true)}>
            <PanelLeft />
          </Button>
          <span className="truncate">{chat?.title ?? "New chat"}</span>
        </div>
        <Messages chats={chats} actions={{ edit, regenerate, context: health.context }} />
        <Composer chats={chats} files={files} presets={presets} settings={settings} model={model} onModel={chooseModel} preset={preset} onPreset={choosePreset} options={options} setOptions={setOptions} onSend={onSend} />
      </div>
      <SettingsDialog open={settingsOpen} onOpenChange={setSettingsOpen} settings={settings} presets={presets} reload={reload} />
    </div>
  )
}
