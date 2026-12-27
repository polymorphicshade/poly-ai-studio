import { Settings2 } from "lucide-react"
import { useState } from "react"
import { Picker } from "@/components/fields"
import { ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, send } from "@/lib/api"
import { useSettings } from "@/lib/hooks"
import { answerOf, startJob } from "@/lib/jobs"
import { API, type Chat, type Loaded, load, type Message } from "./api"
import { tagOf, useChats } from "./chats"
import { Composer, EffortPicker, ModelPicker, ToolsSwitch, useAttachments } from "./composer"
import { ChatFrame } from "./frame"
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

  const sidebar = (onOpen?: () => void) => (
    <Sidebar
      chats={chats}
      onOpen={onOpen}
      footer={
        <Button
          variant="ghost"
          className="w-full justify-start"
          onClick={() => {
            onOpen?.()
            setSettingsOpen(true)
          }}
        >
          <Settings2 /> Chat settings
        </Button>
      }
    />
  )
  return (
    <ChatFrame sidebar={sidebar} title={chat?.title ?? "New chat"} files={files}>
      <Messages chats={chats} actions={{ edit, regenerate, context: health.context }} />
      <Composer
        chats={chats}
        files={files}
        onSend={onSend}
        controls={() => (
          <>
            <ModelPicker value={model} onChange={chooseModel} />
            <EffortPicker value={options.effort} onChange={(effort) => setOptions({ effort })} />
            <Picker aria-label="Instructions for this chat" size="sm" className="w-40" value={preset === null ? "" : String(preset)} onChange={(id) => choosePreset(Number(id) || null)} options={[{ value: "", label: "No instructions" }, ...presets.map((p) => ({ value: String(p.id), label: p.name }))]} />
            <ToolsSwitch checked={options.tools} onChange={(tools) => setOptions({ tools })} search={!!settings.searxng_url} />
          </>
        )}
      />
      <SettingsDialog open={settingsOpen} onOpenChange={setSettingsOpen} settings={settings} presets={presets} reload={reload} />
    </ChatFrame>
  )
}
