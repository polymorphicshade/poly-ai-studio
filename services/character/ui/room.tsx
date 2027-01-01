import { cn } from "cn"
import { ArrowUp, AudioLines, Brain, Clapperboard, Download, Loader2, MapPin, MessageSquarePlus, MoreHorizontal, PanelLeft, Pencil, PersonStanding, Play, Sparkles, RotateCcw, RotateCw, Square, Trash2, Users, Volume2, VolumeX, X } from "lucide-react"
import { useEffect, useLayoutEffect, useRef, useState } from "react"
import { CopyButton } from "@/components/common"
import { confirm } from "@/components/dialogs"
import { AttachButton } from "@/components/attachments"
import { DictationButton, useDictation } from "@/components/dictation"
import { Notice, Picker } from "@/components/fields"
import { StartedJobs } from "@/components/jobs"
import { useDrop } from "@/components/images"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Textarea } from "@/components/ui/textarea"
import { attempt, getJson, request, send } from "@/lib/api"
import { usePolling, useStored, useVisible } from "@/lib/hooks"
import { type ServiceStatus, useStatus } from "@/lib/status"
import { jobsOf } from "@/lib/studio-tools"
import { type Attachments, PendingFiles, uploaded, useAttachments } from "@services/qwen-chat/ui/composer"
import { Media } from "@services/qwen-chat/ui/messages"
import { ToolList } from "./agent"
import { type Actions, API, audioUrl, avatarUrl, castOf, type Character, type Conversation, type Chat, chatName, DIRECTOR, directions, EMPTY_PROFILE, type Me, type Message, mood, NARRATOR, names, narration, newActions, toolText, YOU } from "./api"
import { Avatar, Avatars } from "./avatar"
import { usePlayer } from "./player"
import { useConversation } from "./rooms"
import { characterFile, scenarioFile } from "./saved"
import type { SceneTab } from "./scene"
import { SpeechEditor } from "./speech"

const TIME: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit" }
const dayOf = (seconds: number) => new Date(seconds * 1000).toDateString()
function dayName(seconds: number): string {
  const day = dayOf(seconds)
  if (day === new Date().toDateString()) return "Today"
  if (day === new Date(Date.now() - 86_400_000).toDateString()) return "Yesterday"
  return new Date(seconds * 1000).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" })
}

/** Why it takes longer than writing or speaking does, if it does. */
function delay(row: ServiceStatus | undefined, what: string): string | null {
  if (!row) return null
  if (row.waiting && !row.running) return "Waiting for the GPU"
  return row.running && row.loaded?.length === 0 ? `Loading the ${what} model` : null
}

/** Whether two messages are by the same speaker. */
const sameSpeaker = (a: Message, b: Message) => a.role === b.role && a.character_id === b.character_id

/** character: the first one in the chat. people: everyone there is. */
type RoomProps = { character: Character; people: Character[]; room: Chat; me: Me; /** To choose your own voice. */ onVoice: () => void; onEdit: (character: Character) => void; onScene: (tab?: SceneTab) => void; /** Another one like this. */ onNewChat: () => void; onDeleteChat: () => void; onMenu: () => void; onChange: () => void }

/** One chat with a character, or with several. Mounted anew for each. */
export function Room({ character, people, room, me, onVoice, onEdit, onScene, onNewChat, onDeleteChat, onMenu, onChange }: RoomProps) {
  const visible = useVisible()
  const { status } = useStatus()
  const [voiceOn, setVoiceOn] = useStored("character.voice", true)
  const [recording, setRecording] = useState(false) // the microphone would hear the character
  const player = usePlayer(visible && !recording)
  const { chat, refresh, more, heardIt } = useConversation(room.id, player, voiceOn, onChange)
  const cast = castOf(room, people)
  const group = cast.length > 1
  const everyone = names(cast)
  /** Who says a message. Someone who was deleted still has a name. */
  const speakerOf = (m: Message): Character => people.find((p) => p.id === m.character_id) ?? (!m.character_id ? character : { ...EMPTY_PROFILE, id: m.character_id ?? "", name: m.name ?? "", avatar: null, created: 0, chats: [] })
  const how = { speak: voiceOn, utc_offset: -new Date().getTimezoneOffset() }
  const base = `${API}/chats/${room.id}`
  const [tuning, setTuning] = useState<number | null>(null) // the message whose voice settings are open

  const files = useAttachments(API) // of the message being written
  const drop = useDrop(files.add, () => true)

  const say = (text: string, attachments: string[], answer: Answer) => {
    player.unlock()
    return attempt(() => refresh(() => send("POST", `${base}/messages`, { text, attachments, ...answer, ...how })))
  }
  /** Lets a character speak next, without a message from you. */
  const turn = (id: string) => {
    player.unlock()
    return attempt(() => refresh(() => send("POST", `${base}/turn`, { character_id: id, ...how })))
  }
  /** Lets the characters play out a story by themselves. Without a text, the last one goes on. */
  const generate = (text: string, length: number) => {
    player.unlock()
    return attempt(() => refresh(() => send("POST", `${base}/generate`, { text, length, ...how })))
  }
  const act = (who: string, action: string) => attempt(() => refresh(() => send("PUT", `${base}/action`, { character_id: who === YOU ? null : who, action })))
  const happen = (context: string) => attempt(() => refresh(() => send("PUT", `${base}/context`, { context })))
  const [acting, setActing] = useState<string[]>([]) // the characters for whom an action is being thought up
  const makeAction = async (id: string) => {
    setActing((now) => [...now, id])
    await attempt(() => refresh(() => send("POST", `${base}/action`, { character_id: id })))
    setActing((now) => now.filter((other) => other !== id))
  }
  const again = () => {
    player.stop()
    player.unlock()
    return attempt(() => refresh(() => send("POST", `${base}/reply`, how)))
  }
  const stop = () => attempt(() => refresh(() => send("POST", `${base}/stop`)))
  /** Other words for a message. A recording of the old ones is made again. */
  const reword = async (message: Message, text: string) => {
    if (player.playing === message.id) player.stop()
    const done = await attempt(() => refresh(() => send("PATCH", `${base}/messages/${message.id}`, { text })))
    if (done && message.audio && voiceOn) void speak(message)
    if (done && message === last) onChange() // the list shows it
    return done
  }
  const remove = (message: Message) => attempt(() => refresh(() => request(`${base}/messages/${message.id}`, { method: "DELETE" })))
  const play = (message: Message) => (player.playing === message.id ? player.stop() : player.play({ id: message.id, url: audioUrl(room.id, message) }))
  const speak = (message: Message) =>
    attempt(async () => {
      player.unlock()
      heardIt(message.id)
      let spoken = message
      await refresh(async () => {
        spoken = await send<Message>("POST", `${base}/messages/${message.id}/speak`)
      })
      player.add({ id: message.id, url: audioUrl(room.id, spoken) })
    })
  const startOver = async (memories: boolean) => {
    const description = memories ? `The messages are deleted, and what ${everyone} learned from this chat is forgotten, also in the general memories. The memories you wrote stay, and so does what was learned in other chats.` : `The messages of this chat are deleted. What ${everyone} learned stays.`
    if (!(await confirm({ title: "Start the conversation over?", description, action: "Start over", destructive: true }))) return
    player.stop()
    await attempt(() => refresh(() => request(`${base}/messages?memories=${memories}`, { method: "DELETE" })))
  }

  const messages = chat?.messages ?? []
  const tuned = messages.find((m) => m.id === tuning)
  const last = messages.at(-1)
  const actions = newActions(messages)
  // null: it is still to be found out who answers
  const writer = cast.find((c) => c.id === chat?.speaker) ?? (group ? null : (cast[0] ?? character))
  const waiting = cast.filter((c) => chat?.next.includes(c.id)).sort((a, b) => (chat ? chat.next.indexOf(a.id) - chat.next.indexOf(b.id) : 0))
  const then = chat?.state !== "idle" && waiting.length ? ` Then ${names(waiting)}` : ""
  const newest = new Map(messages.map((m) => [m.character_id, m.id])) // the last message of each character
  const feeling = group ? null : mood(messages.findLast((m) => m.role === "character")?.parts.slice(-1) ?? [])
  const story = chat?.story ?? null
  const playing = chat !== null && chat.state !== "idle" && story !== null // the characters go on by themselves
  const finding = story ? "Deciding what happens next" : "Finding out who you are talking to"
  /** What failed, once more: the story, another reply, one to you, or a character's turn. */
  const retry = () => (story || last?.role === "director" ? generate("", Math.max(1, story?.left ?? STORY_LENGTH)) : chat?.speaker && !chat.replacing && !last?.yours ? turn(chat.speaker) : again())
  const box = useRef<HTMLDivElement>(null)
  const following = useRef(true)
  // biome-ignore lint: follows your own message, wherever you were reading
  useLayoutEffect(() => {
    if (last?.yours) following.current = true
  }, [last?.id])
  useLayoutEffect(() => {
    if (following.current && box.current) box.current.scrollTop = box.current.scrollHeight
  })

  // Qwen Chat says how far a download is, which can take long when a character has a model of its own.
  const [engine, setEngine] = useState("")
  usePolling(async () => setEngine((await getJson<{ status?: string }>("/api/qwen-chat/health")).status ?? ""), 1500, chat?.state === "thinking")
  const chatWait = (chat?.using && toolText(chat.using, true).text) || engine.replace(/…$/, "") || delay(status?.services.find((s) => s.id === "qwen-chat"), "chat")
  const recorded = messages.find((m) => m.id === chat?.recording)
  const recorder = recorded && (recorded.role === "user" ? me.voice : speakerOf(recorded).voice)?.engine
  const speechWait = recorder && delay(status?.services.find((s) => s.id === recorder), "speech")
  return (
    <div className={cn("flex h-full min-w-0 flex-col", drop.over && "ring-primary ring-2 ring-inset")} {...drop.props}>
      <header className="flex items-center gap-3 border-b px-3 py-2">
        <Button variant="ghost" size="icon" className="md:hidden" aria-label="Show the chats" onClick={onMenu}>
          <PanelLeft />
        </Button>
        <Avatars cast={cast} className="size-10" />
        <div className="min-w-0 flex-1">
          <h1 className="flex items-baseline gap-2 font-medium">
            <span className="shrink truncate">{room.title || everyone}</span>
            {feeling && (
              <span className="text-muted-foreground shrink-[9] truncate text-xs font-normal" title={`${everyone}'s mood`}>
                {feeling}
              </span>
            )}
          </h1>
          <p className="text-muted-foreground truncate text-xs">{chat?.state === "thinking" ? writer ? `${group ? `${writer.name} is ` : ""}typing…${then}` : story ? `${finding}…` : "Someone is about to answer…" : recorded?.role === "character" ? `${group ? `${recorded.name} is ` : ""}recording a voice message…${then}` : [room.title && everyone, group ? !room.title && chatName(room) : character.tagline].filter(Boolean).join(" · ") || "Online"}</p>
        </div>
        {(cast.some((c) => c.voice) || (me.voice && me.speak)) && (
          <Button variant="ghost" size="icon" aria-pressed={voiceOn} aria-label={voiceOn ? "Turn the voice off" : "Turn the voice on"} title={voiceOn ? "Messages are spoken. Click for text only, which is faster." : "Messages are text only. Click to have them spoken."} onClick={() => {
            if (voiceOn) player.stop()
            setVoiceOn(!voiceOn)
          }}>
            {voiceOn ? <Volume2 /> : <VolumeX className="text-muted-foreground" />}
          </Button>
        )}
        <Button variant="ghost" size="icon" className="hidden sm:inline-flex" aria-label="Edit the scene" title="This chat: scene, characters and its own memories" onClick={() => onScene()}>
          <Clapperboard />
        </Button>
        {!group && (
          <Button variant="ghost" size="icon" aria-label={`Edit ${character.name}`} title={`${character.name}: personality, temperament, voice, memories, picture`} onClick={() => onEdit(character)}>
            <Pencil />
          </Button>
        )}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" aria-label="More for this chat">
              <MoreHorizontal />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem className="sm:hidden" onSelect={() => onScene()}>
              <Clapperboard /> Scene and memories of this chat
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => onScene("cast")}>
              <Users /> {group ? "Characters in this chat" : "Add a character"}
            </DropdownMenuItem>
            {group &&
              cast.map((c) => (
                <DropdownMenuItem key={c.id} onSelect={() => onEdit(c)}>
                  <Pencil /> Edit {c.name}
                </DropdownMenuItem>
              ))}
            <DropdownMenuItem onSelect={onNewChat}>
              <MessageSquarePlus /> New chat like this one
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => startOver(false)}>
              <RotateCcw /> Start over
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => startOver(true)}>
              <Brain /> Start over and forget
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild>
              <a href={scenarioFile(room.id)} download title="The settings of this chat, without the messages">
                <Download /> Save this scenario
              </a>
            </DropdownMenuItem>
            {cast.map((c) => (
              <DropdownMenuItem key={c.id} asChild>
                <a href={characterFile(c.id)} download title="The settings, the picture and the general memories">
                  <Download /> Save {c.name}
                </a>
              </DropdownMenuItem>
            ))}
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="destructive" onSelect={onDeleteChat}>
              <Trash2 /> Delete this chat
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </header>

      <div
        ref={box}
        className="min-h-0 flex-1 overflow-y-auto"
        onScroll={(e) => {
          const at = e.currentTarget
          following.current = at.scrollHeight - at.scrollTop - at.clientHeight < 60
        }}
      >
        <div role="log" aria-label={`Chat with ${everyone}`} className="mx-auto flex min-h-full max-w-3xl flex-col justify-end gap-1 px-4 py-6">
          {!chat && <Loader2 className="text-muted-foreground m-auto size-6 animate-spin" />}
          {chat && !messages.length && (
            <div className="m-auto max-w-sm space-y-3 text-center">
              <Avatars cast={cast} className="mx-auto size-24 text-3xl" />
              <p className="text-lg font-medium">{everyone}</p>
              <p className="text-muted-foreground">{group ? "Say something, let one of them begin, or choose “Generate” below and write what should happen between them." : character.tagline || `Say something to ${everyone}.`}</p>
            </div>
          )}
          {chat && chat.total > messages.length && (
            <Button variant="ghost" size="sm" className="mx-auto" onClick={() => {
              following.current = false
              more()
            }}>
              Show earlier messages
            </Button>
          )}
          {messages.map((m, i) => (
            // While another reply is written, the one it will replace is faded.
            <div key={m.id} className={cn("space-y-3 transition-opacity", i > 0 && !sameSpeaker(messages[i - 1], m) && "mt-4", chat?.state === "thinking" && m.id === chat.replacing && "opacity-50")}>
              {(i === 0 || dayOf(messages[i - 1].created) !== dayOf(m.created)) && <p className="text-muted-foreground py-2 text-center text-xs">{dayName(m.created)}</p>}
              {m.context && (
                <p className="text-muted-foreground mx-auto flex max-w-[85%] items-start justify-center gap-1.5 py-2 text-xs">
                  <MapPin className="mt-0.5 size-3 shrink-0" aria-label="What is happening" /> <span className="line-clamp-4 min-w-0 break-words whitespace-pre-wrap" title={m.context}>{m.context}</span>
                </p>
              )}
              {m.role === "narrator" || m.role === "director" ? <Narration message={m} onReword={(text) => reword(m, text)} onRemove={() => remove(m)} /> : <Bubble
                message={m}
                character={speakerOf(m)}
                named={m.role === "character" && (group || m.character_id !== character.id)}
                action={actions[i]}
                // Under the last message of a character is what it does now, and the button for something else.
                doing={m.character_id && newest.get(m.character_id) === m.id && cast.some((c) => c.id === m.character_id) ? {
                  now: chat?.actions[m.character_id] !== m.action ? (chat?.actions[m.character_id] ?? "") : "",
                  busy: acting.includes(m.character_id),
                  disabled: chat?.state === "thinking",
                  onNew: () => makeAction(m.character_id as string),
                } : undefined}
                voiced={!!(m.role === "user" ? me.voice : speakerOf(m).voice)}
                first={i === 0 || !sameSpeaker(messages[i - 1], m)}
                playing={player.playing === m.id}
                recording={m === recorded ? (speechWait || "Recording") : null}
                onPlay={() => play(m)}
                onSpeak={() => (m.role === "user" && !me.voice && !m.voice ? Promise.resolve(onVoice()) : speak(m))}
                onTune={() => {
                  player.stop()
                  setTuning(m.id)
                }}
                onAgain={m === last && !m.yours && !(chat?.total === 1 && m.text === room.greeting) ? again : undefined}
                onReword={(text) => reword(m, text)}
                onRemove={() => remove(m)}
              />}
            </div>
          ))}
          {chat?.state === "thinking" && (
            <div className="mt-4 flex items-end gap-2.5">
              {writer ? <Avatar name={writer.name} src={avatarUrl(writer)} className="size-8 text-xs" /> : <Avatars cast={cast} className="size-8" />}
              <div role="status" className="bg-card flex h-10 items-center gap-1 rounded-2xl rounded-bl-md border px-4">
                <span className="sr-only">{writer ? `${writer.name} is typing` : story ? finding : "Someone is about to answer"}</span>
                {[0, 150, 300].map((ms) => (
                  <span key={ms} className="bg-muted-foreground size-1.5 animate-bounce rounded-full" style={{ animationDelay: `${ms}ms` }} />
                ))}
              </div>
              {(chatWait || !writer) && <span className="text-muted-foreground min-w-0 self-center text-xs">{chatWait || finding}…</span>}
            </div>
          )}
          {chat?.state === "idle" && (chat.error || (last?.yours && !last.character_id && (!group || last.role === "director"))) && (
            <div className="mt-4 space-y-2">
              <Notice>{chat.error}</Notice>
              <Button variant="outline" size="sm" onClick={retry}>
                <RotateCw /> {chat.error ? "Try again" : last?.role === "director" ? "Play this story" : `Let ${everyone} answer`}
              </Button>
            </div>
          )}
        </div>
      </div>
      <SpeechEditor chat={room.id} character={tuned ? speakerOf(tuned) : character} me={me} message={tuned ?? null} onClose={() => setTuning(null)} onRecorded={() => {
        if (tuning) heardIt(tuning)
        return refresh()
      }} />
      <Composer cast={cast} chat={room.id} files={files} actions={chat?.actions ?? room.actions} context={chat?.context ?? room.context} busy={chat !== null && chat.state !== "idle"} thinking={chat?.state === "thinking"} story={playing ? story : null} onSend={say} onGenerate={generate} onAct={act} onHappen={happen} onTurn={turn} onStop={stop} onRecording={(on) => {
        if (on) player.stop()
        setRecording(on)
      }} />
    </div>
  )
}

/** *This* and **this** the way it is meant. */
const emphasized = (text: string) => text.split(/(\*\*[^*\n]+\*\*|\*[^*\n]+\*)/).map((part, i) => {
  // biome-ignore lint: the parts of one text never change places
  if (i % 2) return part.startsWith("**") ? <strong key={i}>{part.slice(2, -2)}</strong> : <em key={i}>{part.slice(1, -1)}</em>
  return part
})

/** A message to be put right. Enter saves, except on a phone. */
function Rewrite({ text, onSave, onClose }: { text: string; onSave: (text: string) => Promise<boolean>; onClose: () => void }) {
  const [draft, setDraft] = useState(text)
  const [saving, setSaving] = useState(false)
  const save = async () => {
    if (!draft.trim() || saving) return
    setSaving(true)
    if (draft.trim() === text || (await onSave(draft.trim()))) onClose()
    else setSaving(false)
  }
  return (
    <form
      className="w-full min-w-0 space-y-2"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      <Textarea
        autoFocus
        aria-label="The words of this message"
        maxLength={8000}
        className="bg-card max-h-[50dvh] rounded-2xl px-4 py-2.5 leading-relaxed"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onFocus={(e) => e.currentTarget.setSelectionRange(draft.length, draft.length)}
        onKeyDown={(e) => {
          if (e.key === "Escape") return onClose()
          if (!isSend(e)) return
          e.preventDefault()
          void save()
        }}
      />
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" size="sm" disabled={!draft.trim() || saving}>
          {saving && <Loader2 className="animate-spin" />} Save
        </Button>
      </div>
    </form>
  )
}

/** What came with a message. */
function Files({ message, className }: { message: Message; className?: string }) {
  if (!message.attachments.length) return null
  return (
    <div className={cn("flex flex-wrap gap-2", className)}>
      {message.attachments.map((a) => (
        <Media key={a.id} url={`${API}/files/${a.id}`} attachment={a} />
      ))}
    </div>
  )
}

/** What happens, told by nobody, or what you want to happen in a story. */
function Narration({ message, onReword, onRemove }: { message: Message; onReword: (text: string) => Promise<boolean>; onRemove: () => void }) {
  const [editing, setEditing] = useState(false)
  const wanted = message.role === "director"
  const tools = "size-7 opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
  if (editing) return <Rewrite text={message.text} onSave={onReword} onClose={() => setEditing(false)} />
  return (
    <div className="group flex items-start justify-center gap-1 pl-14">
      <div className="max-w-[85%] min-w-0 space-y-2">
        <Files message={message} className="justify-center" />
        <p className={cn("text-muted-foreground px-3 py-2 text-center leading-relaxed break-words whitespace-pre-wrap", wanted ? "rounded-2xl border border-dashed text-sm" : "border-y italic")} title={wanted ? "What should happen. The characters don't know it" : undefined}>
          {wanted ? <Sparkles className="mr-1.5 inline size-3.5" aria-label="Story:" /> : <span className="sr-only">Narrator: </span>}
          {message.text}
        </p>
      </div>
      <span className="flex pt-1.5">
        <Button variant="ghost" size="icon" className={tools} aria-label="Edit this message" title="Edit this message" onClick={() => setEditing(true)}>
          <Pencil />
        </Button>
        <CopyButton text={message.text} label="" variant="ghost" size="icon" className={tools} aria-label="Copy" title="Copy" />
        <Button variant="ghost" size="icon" className={tools} aria-label="Delete this message" title="Delete this message" onClick={onRemove}>
          <Trash2 />
        </Button>
      </span>
    </div>
  )
}

/** character: who says it, if it isn't you. named: show the name. action: what the speaker does from here on. doing: what the
 * character does now, if that is something else, and how to find another action. voiced: whoever says it has a voice. */
type BubbleProps = { message: Message; character: Character; named: boolean; action: string; doing?: { now: string; busy: boolean; disabled: boolean; onNew: () => void }; voiced: boolean; first: boolean; playing: boolean; recording: string | null; onPlay: () => void; onSpeak: () => Promise<unknown>; onTune: () => void; onAgain?: () => void; onReword: (text: string) => Promise<boolean>; onRemove: () => void }

function Bubble({ message, character, named, action, doing, voiced, first, playing, recording, onPlay, onSpeak, onTune, onAgain, onReword, onRemove }: BubbleProps) {
  const [editing, setEditing] = useState(false)
  const [speaking, setSpeaking] = useState(false)
  const mine = message.role === "user"
  const feeling = mood(message.parts)
  const time = new Date(message.created * 1000).toLocaleTimeString(undefined, TIME)
  const busy = recording ?? (speaking ? "Recording" : null)
  const speak = async () => {
    setSpeaking(true)
    await onSpeak()
    setSpeaking(false)
  }
  const tools = "size-7 opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
  return (
    <div className={cn("group flex items-start gap-2.5", mine && "flex-row-reverse")}>
      {!mine && (first ? <Avatar name={character.name} src={avatarUrl(character)} className="size-8 text-xs" /> : <span className="w-8 shrink-0" />)}
      <div className={cn("flex max-w-[85%] min-w-0 flex-col gap-1", editing && "flex-1", mine ? "items-end" : "items-start")}>
        {((named && first) || action) && (
          <p className="text-muted-foreground px-1 text-xs break-words">
            {named && first && <span className="text-foreground font-medium">{character.name}</span>}
            {named && first && action && " · "}
            {action && <em>{action}</em>}
          </p>
        )}
        <Files message={message} className={mine ? "justify-end" : undefined} />
        {editing ? (
          <Rewrite text={message.text} onSave={onReword} onClose={() => setEditing(false)} />
        ) : message.text && (
          <div className={cn("rounded-2xl px-4 py-2.5 leading-relaxed break-words whitespace-pre-wrap", mine ? "bg-accent rounded-tr-md" : "bg-card rounded-tl-md border", playing && "border-primary")}>{emphasized(message.text)}</div>
        )}
        <div className="text-muted-foreground flex min-h-7 flex-wrap items-center gap-x-2 text-xs">
          {(mine || voiced) && (message.audio || busy) && (
            <Button variant="outline" size="sm" className="h-7 rounded-full px-2.5 text-xs" disabled={!!busy} aria-label={busy ? undefined : playing ? "Stop playing" : "Play"} onClick={onPlay}>
              {busy ? <Loader2 className="animate-spin" /> : playing ? <Square className="size-3 fill-current" /> : <Play className="size-3 fill-current" />}
              {busy ? `${busy}…` : playing ? "Playing" : "Play"}
            </Button>
          )}
          <time dateTime={new Date(message.created * 1000).toISOString()}>{time}</time>
          {feeling && (
            <span title={[message.yours && !mine && "You wrote this", message.thought && `Thinks: ${message.thought}`, directions(message.parts)].filter(Boolean).join("\n\n")}>{feeling}</span>
          )}
          <span className={cn("flex items-center", mine && "order-first")}>
            {message.text && (mine || voiced) && !message.audio && !busy && (
              <Button variant="ghost" size="icon" className={tools} aria-label="Speak this message" title={voiced ? "Speak this message" : "Choose a voice for your messages"} onClick={speak}>
                <Volume2 />
              </Button>
            )}
            {message.text && (voiced || (mine && message.voice)) && !busy && (
              <Button variant="ghost" size="icon" className={tools} aria-label="How this message sounds" title="See and change how this message sounds" onClick={onTune}>
                <AudioLines />
              </Button>
            )}
            {doing && (
              <Button variant="ghost" size="icon" className="size-7" disabled={doing.busy || doing.disabled} aria-label={`New action for ${character.name}`} title={`Think up what ${character.name} is doing now. Click again for something else.`} onClick={doing.onNew}>
                {doing.busy ? <Loader2 className="animate-spin" /> : <Sparkles />}
              </Button>
            )}
            {onAgain && (
              <Button variant="ghost" size="icon" className={tools} aria-label="Another reply" title="Another reply" onClick={onAgain}>
                <RotateCw />
              </Button>
            )}
            {!editing && !recording && (
              <Button variant="ghost" size="icon" className={tools} aria-label="Edit this message" title="Edit this message. The conversation goes on as if it had been said this way" onClick={() => setEditing(true)}>
                <Pencil />
              </Button>
            )}
            {message.text && <CopyButton text={message.text} label="" variant="ghost" size="icon" className={tools} aria-label="Copy" title="Copy" />}
            <Button variant="ghost" size="icon" className={tools} aria-label="Delete this message" title="Delete this message" onClick={onRemove}>
              <Trash2 />
            </Button>
          </span>
        </div>
        {doing?.now && (
          <p role="status" className="text-muted-foreground flex items-start gap-1.5 px-1 text-xs break-words">
            <PersonStanding className="mt-0.5 size-3 shrink-0" aria-label={`${character.name} now`} /> <em className="min-w-0">{doing.now}</em>
          </p>
        )}
        {message.tools.length > 0 && <ToolList tools={message.tools} />}
        <StartedJobs ids={jobsOf(message.tools)} />
        {message.learned.length > 0 && (
          <p className="text-muted-foreground flex items-start gap-1.5 text-xs">
            <Brain className="mt-0.5 size-3 shrink-0" /> <span>Will remember: {message.learned.join(" ")}</span>
          </p>
        )}
        {!message.audio && !busy && message.speech_error && <Notice tone="warning">{`No voice: ${message.speech_error}`}</Notice>}
      </div>
    </div>
  )
}

/** Enter sends, but on a phone it is the only way to start a new line. */
const isSend = (e: React.KeyboardEvent) => e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && matchMedia("(hover: hover)").matches

/** Who says a message that you write, and who answers it. Without a character, it is found out whom you mean. In a chat with one character there is nothing to choose. */
type Answer = { sender: string; character_id?: string; everyone?: boolean; reply?: boolean }
const AUTO = "auto"
const ALL = "all"
const NOBODY = "nobody"

/** How many messages a story has at most. */
const STORY_LENGTH = 12
const STORY_LENGTHS = [6, 12, 24, 50, 100]

/** A line that is stored when you leave it, and with the next message. ``stored``: as it is in the chat. */
function useLine(stored: string, onStore: (text: string) => Promise<boolean>) {
  const [draft, setDraft] = useState<string | null>(null) // as you type it. null: as it is stored
  const storing = useRef<Promise<boolean> | null>(null)
  /** Whether all is well. It counts from the next reply on. */
  const store = async (text = draft) => {
    if (text === null) return true
    // Leaving the box stores it, and so does the button you left it for: one after the other, so that the newest counts.
    const before = storing.current
    await before
    if (before || text.trim() !== stored) {
      const work = onStore(text.trim())
      storing.current = work
      const done = await work
      if (storing.current === work) storing.current = null
      if (!done) return false
    }
    setDraft((now) => (now === text ? null : now))
    return true
  }
  const clear = () => {
    setDraft("")
    store("")
  }
  return { value: draft ?? stored, onChange: setDraft, store, clear }
}

type ComposerProps = { cast: Character[]; chat: string; files: Attachments; actions: Actions; context: string; busy: boolean; thinking: boolean; /** The one that is going on. */ story: Conversation["story"]; onSend: (text: string, attachments: string[], answer: Answer) => Promise<boolean>; onGenerate: (text: string, length: number) => Promise<boolean>; onAct: (who: string, action: string) => Promise<boolean>; onHappen: (context: string) => Promise<boolean>; onTurn: (character: string) => Promise<unknown>; onStop: () => Promise<unknown>; onRecording: (on: boolean) => void }

/** What you say, what is happening, what everyone is doing, and who speaks next. */
function Composer({ cast, chat, files, actions, context, busy, thinking, story, onSend, onGenerate, onAct, onHappen, onTurn, onStop, onRecording }: ComposerProps) {
  const group = cast.length > 1
  const [text, setText] = useStored(`character.draft.${chat}`, "")
  const [chosen, setChosen] = useStored(`character.answers.${chat}`, AUTO)
  const answers = chosen === ALL || chosen === NOBODY || cast.some((c) => c.id === chosen) ? chosen : AUTO
  const [as, setAs] = useState(YOU)
  const [length, setLength] = useStored("character.story", STORY_LENGTH)
  const sender = as === NARRATOR || as === DIRECTOR || cast.some((c) => c.id === as) ? as : YOU // whom you write for
  const [picked, setPicked] = useState(YOU)
  const who = cast.some((c) => c.id === picked) ? picked : YOU // whose action is shown
  const doing = useLine(actions[who] ?? "", (action) => onAct(who, action))
  const happening = useLine(context, onHappen)
  const [sending, setSending] = useState(false)
  const box = useRef<HTMLTextAreaElement>(null)
  const visible = useVisible()
  useEffect(() => {
    if (visible && matchMedia("(hover: hover)").matches) box.current?.focus({ preventScroll: true })
  }, [visible])

  const generating = sender === DIRECTOR // nobody says it: the characters play it out
  const told = sender === NARRATOR || generating ? [] : narration(text)
  const ready = !!text.trim() || (sender === YOU && files.items.length > 0) || (generating && !busy) // only your own files can do without words, and a story that goes on

  /** Stores what you changed about the moment. */
  const settle = async () => (await happening.store()) && (await doing.store())
  const submit = async () => {
    const said = text.trim()
    const sent = generating ? [] : files.items // those wait for a message that somebody says
    if (!ready || sending || (!generating && !uploaded(files))) return
    setSending(true)
    if (await settle()) {
      setText("")
      if (await (generating ? onGenerate(said, length) : onSend(said, sent.map((a) => a.id!), { sender, ...(!group || answers === AUTO || answers === sender ? {} : answers === ALL ? { everyone: true } : answers === NOBODY ? { reply: false } : { character_id: answers }) }))) files.remove(sent.map((a) => a.key))
      else setText((now) => now || said)
    }
    setSending(false)
  }
  const show = async (other: string) => {
    if (await doing.store()) setPicked(other)
  }
  /** Writes for someone else, whose action is then the one to change. */
  const speakAs = async (other: string) => {
    setAs(other)
    if (other !== NARRATOR && other !== DIRECTOR) await show(other)
    box.current?.focus({ preventScroll: true })
  }
  const nameOf = (id: string) => (id === YOU ? "You" : cast.find((c) => c.id === id)?.name)
  const others = [YOU, ...cast.map((c) => c.id)].filter((id) => id !== who && actions[id])
  const dictation = useDictation({
    api: `${API}/transcribe`,
    fields: { character_id: cast[0]?.id },
    onRecording,
    onText: (heard) => {
      setText((now) => [now.trim(), heard].filter(Boolean).join(" "))
      box.current?.focus({ preventScroll: true })
    },
  })

  return (
    <form
      className="mx-auto w-full max-w-3xl space-y-2 px-4 pb-4"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      <Notice tone="warning">{dictation.error}</Notice>
      <div className="flex items-start gap-1.5">
        <MapPin className="text-muted-foreground mt-1.5 size-4 shrink-0" aria-hidden />
        <Textarea
          aria-label="Current context"
          title="What is happening around all of you. Counts for everything that follows, until you change or clear it"
          placeholder="Current context: what is happening now, such as the lights going out"
          rows={1}
          maxLength={4000}
          className="hover:border-input focus-visible:border-ring max-h-24 min-h-7 flex-1 resize-none rounded-none border-0 border-b border-transparent bg-transparent px-1 py-1.5 text-xs leading-4 shadow-none focus-visible:ring-0 md:text-xs dark:bg-transparent"
          value={happening.value}
          onChange={(e) => happening.onChange(e.target.value)}
          onBlur={() => happening.store()}
          onKeyDown={async (e) => {
            if (!isSend(e)) return
            e.preventDefault()
            if (await happening.store()) box.current?.focus({ preventScroll: true })
          }}
        />
        {happening.value && (
          <Button type="button" variant="ghost" size="icon-xs" className="mt-0.5" aria-label="Clear the current context" title="Not happening any more" onClick={happening.clear}>
            <X />
          </Button>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
        <PersonStanding className="text-muted-foreground size-4 shrink-0" aria-hidden />
        <Picker size="sm" className="h-7 w-auto max-w-36 text-xs" aria-label="Whose action" value={who} onChange={show} options={[{ value: YOU, label: "You" }, ...cast.map((c) => ({ value: c.id, label: c.name }))]} />
        <input
          aria-label={who === YOU ? "What you are doing" : `What ${nameOf(who)} is doing`}
          title="Counts for everything that follows, until you change or clear it"
          placeholder={who === YOU ? "What you are doing, such as leaning on the bar" : `What ${nameOf(who)} is doing`}
          maxLength={500}
          className="placeholder:text-muted-foreground focus-visible:border-ring h-7 min-w-32 flex-1 border-b border-transparent bg-transparent px-1 text-xs italic outline-none"
          value={doing.value}
          onChange={(e) => doing.onChange(e.target.value)}
          onBlur={() => doing.store()}
          onKeyDown={async (e) => {
            if (e.key !== "Enter" || e.nativeEvent.isComposing) return
            e.preventDefault()
            if (await doing.store()) box.current?.focus({ preventScroll: true })
          }}
        />
        {doing.value && (
          <Button type="button" variant="ghost" size="icon-xs" aria-label="Clear this action" title="Not doing this any more" onClick={doing.clear}>
            <X />
          </Button>
        )}
        {others.map((id) => (
          <button key={id} type="button" title={`${nameOf(id)}: ${actions[id]}`} onClick={() => show(id)} className="bg-muted text-muted-foreground hover:text-foreground focus-visible:ring-ring/50 max-w-56 truncate rounded-full px-2.5 py-1 text-xs outline-none focus-visible:ring-[3px]">
            {nameOf(id)}: <em>{actions[id]}</em>
          </button>
        ))}
      </div>
      <PendingFiles files={files} />
      {generating && files.items.length > 0 && <p className="text-muted-foreground px-1 text-xs">Files don't come with a story. They wait for your next message.</p>}
      {story && (
        <p role="status" className="text-muted-foreground px-1 text-xs">
          The story plays by itself, for up to {story.left} more {story.left === 1 ? "message" : "messages"}. What you say in between becomes part of it.
        </p>
      )}
      {told.length > 0 && (
        <p className="text-muted-foreground px-1 text-xs break-words">
          The narrator says first: <em>{told.join(" ")}</em>
        </p>
      )}
      <div className="bg-card focus-within:border-ring flex items-end gap-1 rounded-3xl border p-1.5 shadow-sm transition-colors">
        <DictationButton dictation={dictation} />
        {!generating && <AttachButton className="size-9 rounded-full" title="Show them pictures, videos or documents. You can also paste or drop them." onFiles={files.add} />}
        <Picker
          size="sm"
          className={cn("h-9 w-auto max-w-32 shrink-0 border-0 bg-transparent px-2 text-xs shadow-none dark:bg-transparent", sender === YOU ? "text-muted-foreground" : "text-primary font-medium")}
          aria-label="Speak as"
          value={sender}
          onChange={speakAs}
          options={[{ value: YOU, label: "You" }, { value: NARRATOR, label: "Narrator" }, { value: DIRECTOR, label: "Generate" }, ...cast.map((c) => ({ value: c.id, label: c.name, group: "Speak for" }))]}
        />
        <Textarea
          ref={box}
          aria-label="Message"
          title={generating ? "The characters play this out by themselves, without knowing it beforehand" : sender === NARRATOR ? undefined : "What you put in [square brackets] is told by the narrator, before the rest"}
          placeholder={dictation.state ? dictation.state : generating ? "What should happen between them? Empty: go on from here" : sender === NARRATOR ? "Tell what happens, or what someone does" : sender !== YOU ? `What ${nameOf(sender)} says` : group ? "Message everyone" : `Message ${names(cast)}`}
          rows={1}
          maxLength={8000}
          className="max-h-[40dvh] min-h-9 flex-1 resize-none border-0 bg-transparent px-2 py-1.5 text-[0.925rem] shadow-none focus-visible:ring-0 dark:bg-transparent"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (!isSend(e)) return
            e.preventDefault()
            submit()
          }}
          onPaste={(e) => {
            if (!e.clipboardData.files.length) return
            e.preventDefault()
            files.add([...e.clipboardData.files])
          }}
        />
        {busy && (
          <Button type="button" variant="ghost" size="icon" className="size-9 rounded-full" aria-label={story ? "Stop the story" : "Stop the reply"} title={story ? "Stop the story" : "Stop the reply"} onClick={onStop}>
            <Square className="size-3.5 fill-current" />
          </Button>
        )}
        <Button type="submit" size="icon" className="size-9 rounded-full" aria-label={generating ? "Generate" : "Send"} title={generating ? "Let them play it out (Enter)" : "Send (Enter)"} disabled={!ready || sending}>
          {generating ? <Sparkles /> : <ArrowUp />}
        </Button>
      </div>
      <div className="text-muted-foreground flex flex-wrap items-center gap-1.5 text-xs">
        {group && <span>Speaks next:</span>}
        {cast.map((c) => (
          <Button key={c.id} type="button" variant="outline" size="sm" className="h-7 rounded-full pr-3 pl-1 text-xs" disabled={thinking} aria-label={`Let ${c.name} speak`} title={`Let ${c.name} say something now, without a message from you`} onClick={async () => {
            if (await settle()) await onTurn(c.id)
          }}>
            <Avatar name={c.name} src={avatarUrl(c)} className="size-5 text-[0.55rem]" /> {group ? c.name : `Let ${c.name} speak`}
          </Button>
        ))}
        {generating && (
          <span className="ml-auto flex items-center gap-1.5" title="How many messages the story has at most. It can end earlier, when all of it has happened">
            Length:
            <Picker size="sm" className="h-7 w-auto max-w-40 text-xs" aria-label="Length of the story" value={String(length)} onChange={(n) => setLength(Number(n))} options={STORY_LENGTHS.map((n) => ({ value: String(n), label: `Up to ${n} messages` }))} />
          </span>
        )}
        {group && !generating && (
          <span className="ml-auto flex items-center gap-1.5" title="Auto: whoever you are talking to, one or several. All: everyone in the chat, one after the other">
            Answers you:
            <Picker size="sm" className="h-7 w-auto max-w-40 text-xs" aria-label="Who answers your messages" value={answers} onChange={setChosen} options={[{ value: AUTO, label: "Auto" }, { value: ALL, label: "All" }, ...cast.map((c) => ({ value: c.id, label: c.name })), { value: NOBODY, label: "Nobody" }]} />
          </span>
        )}
      </div>
    </form>
  )
}
