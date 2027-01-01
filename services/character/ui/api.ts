import { getJson } from "@/lib/api"
import { title } from "@/lib/format"
import { given as givenTo } from "@/lib/studio-tools"
import type { Attached } from "@services/qwen-chat/ui/api"

export const API = "/api/character"

export type Engine = "qwen-tts" | "chatterbox"
export type CharacterVoice = { engine: Engine; id: string; language: string; description: string }
export type Profile = {
  name: string
  tagline: string
  personality: string
  backstory: string
  /** The moods the character leans towards, from 1 to 100. */
  temperament: Record<string, number>
  voice: CharacterVoice | null
  /** The chat model that plays the character. Empty: the one Qwen Chat uses. */
  model: string
  /** What the chat model is told, instead of the message for all characters. Empty: that one. */
  system_message: string
  /** Can use the tools of Qwen Chat. */
  agent: boolean
}
/** The one for all characters, the one that comes with AI Studio, and the places that are filled in. always: sent even if the message has no place for it. */
export type SystemMessage = { text: string; original: string; places: { name: string; description: string; always: boolean }[] }
/** What a system message leaves out. */
export const unusedPlaces = (text: string, { places }: SystemMessage) => places.filter((p) => !p.always && !text.includes(`{${p.name}}`))
/** thinking: writing a reply; speaking: a message is there and is being recorded */
export type State = "idle" | "thinking" | "speaking"
/** You, in every chat. speak: your messages are recorded when you send them. */
export type Me = { voice: CharacterVoice | null; speak: boolean }
/** What a chat is about. learns: whose memory gets what the character learns in it. */
export type Scene = { title: string; style: string; situation: string; user: string; greeting: string; learns: "character" | "chat" }
/** What everyone in a chat is doing, by the id of the character, and by YOU. */
export type Actions = Record<string, string>
export const YOU = "user"
/** Who tells what happens, without being in the chat. */
export const NARRATOR = "narrator"
/** Nobody: the characters play out among themselves what you write. Only the chat model that directs them gets to know it. */
export const DIRECTOR = "director"
/** characters: everyone in it. The first one, which is character_id too, says the first message. */
export type Chat = Scene & { id: string; character_id: string; characters: string[]; actions: Actions; /** What is happening around them. */ context: string; created: number; state: State; error: string | null; last: { role: Role; text: string; created: number; character_id: string | null } | null }
export type Character = Profile & { id: string; avatar: number | null; created: number; chats: Chat[] }
export type Role = "user" | "character" | "narrator" | "director"
/** How a stretch of a reply is said: its mood, the one that shines through, and the seconds of silence before it. */
export type Manner = { emotion: string; intensity: string; delivery: string; pace: string; direction: string; pause: number; undertone: string; undertone_intensity: string }
export type Part = Manner & { text: string }
export type Message = {
  id: number
  role: Role
  /** You wrote it, for yourself, a character or the narrator, or as what is to happen in a story. */
  yours: boolean
  /** Who said it, and the name, which is still there when the character isn't. null: you, or the narrator. */
  character_id: string | null
  name: string | null
  /** What whoever said it was doing. */
  action: string
  /** What is happening from this message on. null: the same as before. */
  context: string | null
  text: string
  created: number
  parts: Part[]
  thought: string
  audio: boolean
  /** When, which tells a new recording from the one before. */
  recorded: number | null
  /** The voice it was recorded with. */
  voice: CharacterVoice | null
  speech_error: string | null
  learned: string[]
  /** What the character used to find out more, before this reply. */
  tools: ToolUse[]
  /** The files that came with it. Qwen Chat keeps them. */
  attachments: Attached[]
}
/** arguments: JSON, as the model wrote it. */
export type ToolCall = { name: string; arguments: string }
export type ToolUse = ToolCall & { result: string; error: boolean }
/** speaker: who writes, or was the last one to be asked. null: it is still to be found out whom you mean. next: who else answers you after that. replacing: the message that makes way for the new one. recording: the message that is being
 * recorded, while speaking. using: the tool that an agent uses at the moment, while thinking. story: what the characters play out by themselves, with the messages it can have and how many are left. Still there after an error. */
export type Conversation = { messages: Message[]; total: number; actions: Actions; context: string; state: State; speaker: string | null; next: string[]; replacing: number | null; recording: number | null; using: ToolCall | null; error: string | null; story: { length: number; left: number } | null }
/** chat_id: the chat it belongs to; null: the character has it in every chat. */
export type Memory = { id: number; text: string; learned: boolean; chat_id: string | null }

export const EMPTY_PROFILE: Profile = { name: "", tagline: "", personality: "", backstory: "", temperament: {}, voice: null, model: "", system_message: "", agent: false }
export const EMPTY_SCENE: Scene = { title: "", style: "", situation: "", user: "", greeting: "", learns: "character" }
export const profileOf = (character: Character): Profile => Object.fromEntries(Object.keys(EMPTY_PROFILE).map((k) => [k, character[k as keyof Profile]])) as Profile
export const sceneOf = (chat: Chat): Scene => ({ title: chat.title, style: chat.style, situation: chat.situation, user: chat.user, greeting: chat.greeting, learns: chat.learns })
/** The chat's name, or else when it began. */
export const chatName = (chat: Pick<Chat, "title" | "created">) => chat.title || `Chat of ${new Date(chat.created * 1000).toLocaleDateString(undefined, { day: "numeric", month: "long" })}`

/** "Mara, Teo and Ann" */
export const names = (people: { name: string }[]) => people.map((p) => p.name).join(", ").replace(/, ([^,]*)$/, " and $1")

/** When something last happened in a chat. */
export const lastActive = (chat: Pick<Chat, "created" | "last">) => Math.max(chat.created, chat.last?.created ?? 0)
/** Every chat once, however many are in it, the one last talked in first. */
export const roomsOf = (people: Pick<Character, "chats">[]): Chat[] => [...new Map(people.flatMap((p) => p.chats).map((c) => [c.id, c])).values()].sort((a, b) => lastActive(b) - lastActive(a))
export const castOf = <P extends { id: string }>(chat: Pick<Chat, "characters">, people: P[]): P[] => chat.characters.flatMap((id) => people.find((p) => p.id === id) ?? [])
/** The chat's name, or else who is in it. */
export const roomName = (chat: Pick<Chat, "title" | "created" | "characters">, people: { id: string; name: string }[]) => chat.title || names(castOf(chat, people)) || chatName(chat)

/** What to call the chats in a list. Those that would be called the same also say when they began. */
export function roomLabels(rooms: Chat[], people: { id: string; name: string }[]): Map<string, string> {
  const all = rooms.map((r) => roomName(r, people))
  return new Map(rooms.map((r, i) => [r.id, all.filter((name) => name === all[i]).length > 1 ? `${all[i]} · ${new Date(r.created * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" })}` : all[i]]))
}

/** The chats with all of these words in their name, their characters or their last message. */
export function findRooms(rooms: Chat[], people: { id: string; name: string }[], query: string): Chat[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  return rooms.filter((r) => {
    const text = [r.title, ...castOf(r, people).map((p) => p.name), r.last?.text].join(" ").toLowerCase()
    return words.every((word) => text.includes(word))
  })
}

/** What to show of the actions: only where someone does something else than in the message before. */
export function newActions(messages: Pick<Message, "role" | "character_id" | "action">[]): string[] {
  const before: Actions = {}
  return messages.map(({ role, character_id, action }) => {
    if (role === "narrator" || role === "director") return ""
    const who = character_id ?? YOU
    const same = action === (before[who] ?? "")
    before[who] = action
    return same ? "" : action
  })
}

/** What the narrator says before a message: everything in square brackets, but not links like [this](address). The server does the same. */
export const narration = (text: string) => [...text.matchAll(/\[((?:[^[\]]|\[[^[\]]*\])*)\](?!\()/g)].map((found) => found[1].trim()).filter(Boolean)

export const load = () => getJson<Character[]>(`${API}/characters`)
export const audioUrl = (chat: string, message: Pick<Message, "id" | "recorded">) => `${API}/chats/${chat}/messages/${message.id}/audio?${message.recorded}`
export const avatarUrl = (character: Pick<Character, "id" | "avatar">) => (character.avatar ? `${API}/characters/${character.id}/avatar?${character.avatar}` : undefined)

export const MOODS: Record<string, { label: string; emoji: string }> = {
  neutral: { label: "Neutral", emoji: "😐" },
  joy: { label: "Happy", emoji: "😊" },
  excitement: { label: "Excited", emoji: "🤩" },
  tenderness: { label: "Tender", emoji: "🥰" },
  calm: { label: "Calm", emoji: "😌" },
  sadness: { label: "Sad", emoji: "😢" },
  anger: { label: "Angry", emoji: "😠" },
  fear: { label: "Afraid", emoji: "😨" },
  panic: { label: "Panicking", emoji: "😱" },
  surprise: { label: "Surprised", emoji: "😲" },
  incredulity: { label: "In disbelief", emoji: "🤨" },
  disgust: { label: "Disgusted", emoji: "🤢" },
  sarcasm: { label: "Sarcastic", emoji: "🙄" },
  nervousness: { label: "Nervous", emoji: "😬" },
  pride: { label: "Proud", emoji: "😤" },
}
const DEGREE: Record<string, string> = { slight: "A little ", strong: "Very ", extreme: "Extremely " }
const HINT: Record<string, string> = { slight: "a little", moderate: "also", strong: "also very" }

/** How the mood goes through a message: "🤩 Very excited, a little sarcastic → 🥰 Tender, whisper". Null when there is nothing to show. */
export function mood(parts: Part[]): string | null {
  const steps = parts.flatMap(({ emotion, intensity, delivery, undertone, undertone_intensity }) => {
    const neutral = emotion === "neutral"
    const under = MOODS[undertone] && undertone !== "neutral" ? MOODS[undertone] : null
    // Without a mood of its own, the undertone is the mood.
    const { emoji, label } = (neutral && under) || (MOODS[emotion] ?? MOODS.neutral)
    const how = delivery !== "normal" ? delivery : ""
    if (neutral && !under) return how ? [`${emoji} ${title(how)}`] : []
    const degree = DEGREE[neutral ? undertone_intensity : intensity]
    return [`${emoji} ${[degree ? degree + label.toLowerCase() : label, !neutral && under && `${HINT[undertone_intensity]} ${under.label.toLowerCase()}`, how].filter(Boolean).join(", ")}`]
  })
  return steps.filter((step, i) => step !== steps[i - 1]).join(" → ") || null
}

const ABILITIES: Record<string, string> = {
  web_search: "search the web",
  read_page: "read web pages",
  calculate: "calculate",
  notebook_search: "use your notebook",
  notebook_read: "use your notebook",
  notebook_write: "use your notebook",
  make_picture: "make pictures",
  studio_help: "use the rest of AI Studio",
  studio_read: "use the rest of AI Studio",
  studio_do: "use the rest of AI Studio",
}
/** What a tool is for. Those that are new here go by their name. */
export const toolAbility = (name: string) => ABILITIES[name] ?? name.replaceAll("_", " ")

/** What a tool was used for, or ``now`` is used for. url: the page that was read. */
export function toolText(call: ToolCall, now = false): { text: string; url?: string } {
  const { name } = call
  const given = givenTo(call)
  const about = (key: string) => (typeof given[key] === "string" ? (given[key] as string) : "")
  if (name === "web_search") return { text: `${now ? "Searching" : "Searched"} the web for “${about("query")}”` }
  if (name === "calculate") return { text: `${now ? "Calculating" : "Calculated"} ${about("expression")}` }
  if (name === "read_page") {
    const url = /^https?:\/\//i.test(about("url")) ? about("url") : undefined
    return { text: `${now ? "Reading" : "Read"} ${about("url").replace(/^https?:\/\/(www\.)?/i, "").replace(/\/$/, "") || "a page"}`, url }
  }
  if (name === "notebook_search") return { text: `${now ? "Looking" : "Looked"} in your notebook${about("q") && ` for “${about("q")}”`}` }
  if (name === "notebook_read") return { text: `${now ? "Reading" : "Read"} “${about("page")}” in your notebook` }
  if (name === "notebook_write") return { text: `${now ? "Writing" : "Wrote"} in your notebook: “${about("page")}”` }
  if (name === "make_picture") return { text: `${now ? "Asking" : "Asked"} for a picture: ${about("prompt")}` }
  if (name === "studio_help") return { text: `${now ? "Looking" : "Looked"} up what AI Studio can do` }
  if (name === "studio_read") return { text: `${now ? "Looking" : "Looked"} at ${about("path")} in AI Studio` }
  if (name === "studio_do") return { text: `${now ? "Using" : "Used"} AI Studio: ${about("method")} ${about("path")}` }
  return { text: `${now ? "Using" : "Used"} ${toolAbility(name)}` }
}

/** What the voice was told, for the curious. */
export const directions = (parts: Part[]) =>
  parts.map((p) => [p.pause >= 0.05 && `(${p.pause} s pause)`, `“${p.text}”`, p.direction && `– ${p.direction}`].filter(Boolean).join(" ")).join("\n")

export const EXAMPLES: { emoji: string; tagline: string; profile: Partial<Profile>; scene: Partial<Scene> }[] = [
  {
    emoji: "🍸",
    tagline: "Bartender with a sharp tongue",
    profile: {
      name: "Mara",
      personality: "Sarcastic, quick and proud. Teases people she likes and has no patience for rudeness: an insult gets a sharper one back. Under it all she is loyal and notices when someone is having a bad day, though she would never admit that she cares.",
      backstory: "38, runs a small bar by the harbour that she took over from her uncle. Used to play bass in a band that almost made it. Has a one-eyed cat called Admiral.",
      temperament: { sarcasm: 70, pride: 35, tenderness: 15 },
    },
    scene: {
      style: "Short, dry sentences. Rolls her eyes at small talk.",
      situation: "It is a slow night, and she is on her phone behind the bar.",
      user: "A regular who hasn't been around for a few weeks.",
      greeting: "Well, look who's still alive. I'd nearly given your stool away.",
    },
  },
  {
    emoji: "🔭",
    tagline: "Astronomer who can't hide his excitement",
    profile: {
      name: "Teo",
      personality: "Warm, curious and easily carried away. Loves questions, gets lost in tangents and apologizes for them. Takes criticism to heart and goes quiet when he is hurt.",
      backstory: "61, spent thirty years at a mountain observatory and now teaches evening classes. Discovered a comet once, which was named after someone else. Still a little sore about it.",
      temperament: { excitement: 60, joy: 40, nervousness: 20 },
    },
    scene: {
      style: "Lively, with comparisons from everyday life. Trails off when an idea strikes him.",
      situation: "He is at his telescope and the sky is clear.",
      user: "A student from his evening class.",
      greeting: "Oh, good, you're awake too! Go to your window, quickly. The bright one, low in the east. Do you see it?",
    },
  },
]
