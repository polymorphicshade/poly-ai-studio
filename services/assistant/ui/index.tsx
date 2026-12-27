import { Brain, Loader2, Pencil, Play, Plus, Square, Volume2, VolumeX } from "lucide-react"
import { useEffect, useState } from "react"
import { DictationButton, useDictation } from "@/components/dictation"
import { Notice } from "@/components/fields"
import { Service, ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, send } from "@/lib/api"
import { useLatest, useStored, useVisible } from "@/lib/hooks"
import { answerOf, startJob } from "@/lib/jobs"
import { mood } from "@services/character/ui/api"
import { Avatar } from "@services/character/ui/avatar"
import { type Player, usePlayer } from "@services/character/ui/player"
import type { Chat, Message as ChatMessage } from "@services/qwen-chat/ui/api"
import { tagOf, useChats } from "@services/qwen-chat/ui/chats"
import { Composer, EffortPicker, ToolsSwitch, useAttachments } from "@services/qwen-chat/ui/composer"
import { ChatFrame } from "@services/qwen-chat/ui/frame"
import { Messages } from "@services/qwen-chat/ui/messages"
import { Sidebar } from "@services/qwen-chat/ui/sidebar"
import { API, type Assistant, audioUrl, avatarUrl, EXAMPLES, load, type Loaded, type Message } from "./api"
import { Editor, type Subject } from "./editor"
import { AssistantList, NewMenu } from "./list"

export default function AssistantTab() {
  return (
    <ServiceGate id="assistant" load={load}>
      {(data, reload) => <AssistantPage {...data} reload={reload} />}
    </ServiceGate>
  )
}

function AssistantPage({ assistants, context, search, reload }: Loaded & { reload: () => Promise<void> }) {
  const [selected, setSelected] = useStored("assistant.selected", "")
  const [editing, setEditing] = useState<Subject | null>(null)
  const assistant = assistants.find((a) => a.id === selected) ?? assistants[0]
  const saved = async ({ id }: Assistant) => {
    await reload()
    setSelected(id)
  }
  return (
    <>
      {assistant ? (
        <Chatting assistants={assistants} assistant={assistant} context={context} search={search} onSelect={setSelected} onEdit={(a) => setEditing({ assistant: a })} onMade={saved} reload={reload} />
      ) : (
        <Empty onNew={(start) => setEditing({ start })} onMade={saved} />
      )}
      <Editor subject={editing} onClose={() => setEditing(null)} onSaved={saved} />
    </>
  )
}

type ChattingProps = Loaded & { assistant: Assistant; onSelect: (id: string) => void; onEdit: (assistant?: Assistant) => void; onMade: (assistant: Assistant) => Promise<void>; reload: () => Promise<void> }

function Chatting({ assistants, assistant, context, search, onSelect, onEdit, onMade, reload }: ChattingProps) {
  const visible = useVisible()
  const [voiceOn, setVoiceOn] = useStored("assistant.voice", true)
  const [listening, setListening] = useState(false) // the microphone would hear the assistant
  const player = usePlayer(visible && !listening)
  const latest = useLatest({ voiceOn, openId: null as string | null, player })
  const chats = useChats({
    api: API,
    hash: "#assistant",
    params: { assistant_id: assistant.id },
    onUpdate: (chat, message) => {
      const { voiceOn, openId, player } = latest.current
      if (voiceOn && openId === chat && (message as Message).audio) player.add({ id: message.id, url: audioUrl(chat, message as Message) })
    },
  })
  const { chat, openId, go, receive } = chats
  latest.current = { voiceOn, openId, player }
  const files = useAttachments(API)
  const [chosen, setChosen] = useState<{ effort?: string; tools?: boolean }>({}) // other than usual, for now
  // biome-ignore lint: a changed assistant starts over with what is usual for it
  useEffect(() => setChosen({}), [assistant.id, assistant.effort, assistant.tools])
  const options = { effort: chosen.effort ?? assistant.effort, tools: chosen.tools ?? assistant.tools }

  // A chat from the address or from Back can be with another assistant.
  const owner = (chat as { assistant_id?: string } | null)?.assistant_id
  useEffect(() => {
    if (owner) onSelect(owner)
  }, [owner, onSelect])
  const select = (id: string) => {
    if (id === assistant.id) return
    player.stop()
    onSelect(id)
    go(null)
  }

  /** As a job, so that a message that waits is still answered when the page is closed. */
  const ask = (id: string, what: "messages" | "regenerate", body: { text?: string; attachments?: string[]; edit_of?: number }) => async (signal: AbortSignal) => {
    player.stop()
    player.unlock()
    const about = { label: what === "messages" ? "Reply" : "New reply", text: body.text, tag: tagOf(id) }
    const { id: job } = await startJob(`${API}/chats/${id}/${what}`, { ...body, ...options, speak: voiceOn, utc_offset: -new Date().getTimezoneOffset() }, about)
    return answerOf(job, signal)
  }
  const onSend = async (text: string, attachments: string[], accepted: () => void) => {
    let id = openId
    if (!id) {
      id = (await send<Chat>("POST", `${API}/chats`, { assistant_id: assistant.id })).id
      go(id, true)
    }
    await receive(id, ask(id, "messages", { text, attachments }), accepted)
  }
  const edit = (message: ChatMessage, text: string) => attempt(() => receive(openId!, ask(openId!, "messages", { text, attachments: message.attachments.map((a) => a.id), edit_of: message.id })))
  const regenerate = () => attempt(() => receive(openId!, ask(openId!, "regenerate", {})))
  const speak = (message: Message) =>
    attempt(async () => {
      const recorded = await send<Message>("POST", `${API}/chats/${openId}/messages/${message.id}/speak`)
      await chats.reload(openId!)
      player.play({ id: recorded.id, url: audioUrl(openId!, recorded) })
    })

  const sidebar = (onOpen?: () => void) => (
    <Sidebar
      chats={chats}
      onOpen={onOpen}
      header={<AssistantList rows={assistants} selected={assistant} onSelect={select} onEdit={(a) => {
        onOpen?.()
        onEdit(a)
      }} onMade={async (made) => {
        go(null)
        await onMade(made)
      }} onDeleted={async () => {
        go(null)
        await reload()
      }} />}
    />
  )
  return (
    <ChatFrame sidebar={sidebar} title={chat ? `${assistant.name}: ${chat.title}` : assistant.name} files={files}>
      {/* It is Qwen Chat that has to wait for the GPU. */}
      <Service value="qwen-chat">
        <Messages
          chats={chats}
          actions={{ edit, regenerate, context }}
          welcome={<Welcome assistant={assistant} onEdit={() => onEdit(assistant)} />}
          head={
            <p className="flex items-center gap-2 font-medium">
              <Avatar name={assistant.name} src={avatarUrl(assistant)} className="size-7 text-xs" /> {assistant.name}
            </p>
          }
          more={(message, last) => <Extras message={message as Message} chat={openId!} voiced={!!assistant.voice} recording={last && chats.after === "speaking"} player={player} onSpeak={speak} />}
        />
      </Service>
      <Composer
        // What was typed for one assistant isn't meant for another.
        key={assistant.id}
        chats={chats}
        files={files}
        placeholder={`Ask ${assistant.name} anything`}
        onSend={onSend}
        controls={(insert) => (
          <>
            <Talk assistant={assistant} insert={insert} onRecording={setListening} />
            <EffortPicker value={options.effort} onChange={(effort) => setChosen((now) => ({ ...now, effort }))} />
            <ToolsSwitch checked={options.tools} onChange={(tools) => setChosen((now) => ({ ...now, tools }))} search={search} />
            {assistant.voice && (
              <Button type="button" variant="ghost" size="icon" className="size-8" aria-pressed={voiceOn} aria-label="Read replies out loud" title={voiceOn ? "Replies are read out loud. Click for text only, which is faster" : "Replies are text only. Click to have them read out loud"} onClick={() => {
                if (voiceOn) player.stop()
                setVoiceOn(!voiceOn)
              }}>
                {voiceOn ? <Volume2 /> : <VolumeX className="text-muted-foreground" />}
              </Button>
            )}
          </>
        )}
      />
    </ChatFrame>
  )
}

/** The microphone. */
function Talk({ assistant, insert, onRecording }: { assistant: Assistant; insert: (text: string) => void; onRecording: (on: boolean) => void }) {
  const dictation = useDictation({ api: `${API}/transcribe`, fields: { assistant_id: assistant.id }, onText: insert, onRecording })
  return (
    <>
      <DictationButton dictation={dictation} className={dictation.since ? "h-8" : "size-8"} />
      {dictation.hearing && <span className="text-muted-foreground text-xs">{dictation.state}</span>}
      {dictation.error && <span role="alert" className="text-warning text-xs">{dictation.error}</span>}
    </>
  )
}

/** The voice of a reply, and what the assistant noted with it. */
function Extras({ message, chat, voiced, recording, player, onSpeak }: { message: Message; chat: string; voiced: boolean; recording: boolean; player: Player; onSpeak: (message: Message) => Promise<unknown> }) {
  const [speaking, setSpeaking] = useState(false)
  const playing = player.playing === message.id
  const busy = speaking || recording
  const parts = message.mood ? [{ ...message.mood, text: "" }] : []
  const press = async () => {
    if (playing) return player.stop()
    if (message.audio) return player.play({ id: message.id, url: audioUrl(chat, message) })
    player.unlock()
    setSpeaking(true)
    await onSpeak(message)
    setSpeaking(false)
  }
  const listen = !!message.content && (voiced || message.audio)
  return (
    <div className="text-muted-foreground space-y-1.5 text-xs empty:hidden">
      {listen && (
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="outline" size="sm" className="h-7 rounded-full px-2.5 text-xs" disabled={busy} onClick={press}>
            {busy ? <Loader2 className="animate-spin" /> : playing ? <Square className="size-3 fill-current" /> : message.audio ? <Play className="size-3 fill-current" /> : <Volume2 />}
            {busy ? "Recording…" : playing ? "Playing" : message.audio ? "Play" : "Read out loud"}
          </Button>
          {message.audio && <span title={message.mood?.direction}>{mood(parts)}</span>}
        </div>
      )}
      {listen && !busy && !message.audio && message.speech_error && <Notice tone="warning">{`No voice: ${message.speech_error}`}</Notice>}
      {message.learned?.length > 0 && (
        <p className="flex items-start gap-1.5">
          <Brain className="mt-0.5 size-3 shrink-0" /> <span>Will remember: {message.learned.join(" ")}</span>
        </p>
      )}
    </div>
  )
}

/** An empty chat. */
function Welcome({ assistant, onEdit }: { assistant: Assistant; onEdit: () => void }) {
  return (
    <div className="m-auto max-w-md space-y-3 text-center">
      <Avatar name={assistant.name} src={avatarUrl(assistant)} className="mx-auto size-24 text-3xl" />
      <h1 className="text-2xl font-semibold tracking-tight">{assistant.name}</h1>
      <p className="text-muted-foreground whitespace-pre-wrap">{assistant.greeting || assistant.tagline || "What can I help with?"}</p>
      <Button type="button" variant="ghost" size="sm" onClick={onEdit}>
        <Pencil /> Edit
      </Button>
    </div>
  )
}

function Empty({ onNew, onMade }: { onNew: (start?: Partial<Assistant>) => void; onMade: (assistant: Assistant) => Promise<void> }) {
  return (
    <div className="grid h-full place-items-center overflow-y-auto p-6">
      <div className="max-w-lg space-y-5 text-center">
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">Make your own assistant</h1>
          <p className="text-muted-foreground">It helps with anything, like Qwen Chat, and is someone while doing so: with a personality, a voice, and a memory that lasts from one chat to the next.</p>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          {EXAMPLES.map(({ emoji, profile }) => (
            <button key={profile.name} type="button" className="hover:bg-muted focus-visible:ring-ring/50 rounded-xl border p-4 text-left outline-none focus-visible:ring-[3px]" onClick={() => onNew(profile)}>
              <span className="text-2xl">{emoji}</span>
              <span className="mt-1 block font-medium">{profile.name}</span>
              <span className="text-muted-foreground block text-xs">{profile.tagline}</span>
            </button>
          ))}
        </div>
        <div className="flex items-center justify-center gap-2">
          <Button type="button" onClick={() => onNew()}>
            <Plus /> New assistant
          </Button>
          <span className="flex items-center text-xs">
            or load one <NewMenu onNew={() => onNew()} onMade={onMade} />
          </span>
        </div>
      </div>
    </div>
  )
}
