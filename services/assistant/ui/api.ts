import { getJson } from "@/lib/api"
import type { CharacterVoice, Manner } from "@services/character/ui/api"
import type { Message as ChatMessage } from "@services/qwen-chat/ui/api"

export const API = "/api/assistant"

export type Profile = {
  name: string
  tagline: string
  /** What it is there for, and rules for its answers. */
  instructions: string
  personality: string
  backstory: string
  /** The moods it leans towards, from 1 to 100. */
  temperament: Record<string, number>
  voice: CharacterVoice | null
  /** Its first message in every new chat. */
  greeting: string
  /** The chat model that answers. Empty: the one Qwen Chat uses. */
  model: string
  /** How much it thinks and whether it uses tools, unless you choose something else for a message. */
  effort: string
  tools: boolean
  /** Notes what you tell it about yourself. */
  remembers: boolean
}
export type Assistant = Profile & { id: string; avatar: number | null; created: number }
/** A reply also has how it sounds, its recording (recorded: when), and what the assistant noted with it. */
export type Message = ChatMessage & { mood: Manner | null; audio: boolean; recorded: number | null; speech_error: string | null; learned: string[] }

export const EMPTY: Profile = { name: "", tagline: "", instructions: "", personality: "", backstory: "", temperament: {}, voice: null, greeting: "", model: "", effort: "high", tools: true, remembers: true }

/** context: how many tokens the chat model reads at most. search: it can search the web. */
export type Loaded = { assistants: Assistant[]; context: number; search: boolean }
export async function load(): Promise<Loaded> {
  // Without Qwen Chat, the page still opens, and a reply says what is wrong.
  const [{ assistants }, context, search] = await Promise.all([
    getJson<{ assistants: Assistant[] }>(`${API}/assistants`),
    getJson<{ context: number }>("/api/qwen-chat/health").then((h) => h.context, () => 65536),
    getJson<{ function: { name: string } }[]>("/api/qwen-chat/tools").then((tools) => tools.some((t) => t.function.name === "web_search"), () => false),
  ])
  return { assistants, context, search }
}
export const avatarUrl = ({ id, avatar }: Pick<Assistant, "id" | "avatar">) => (avatar ? `${API}/assistants/${id}/avatar?${avatar}` : undefined)
export const audioUrl = (chat: string, { id, recorded }: Pick<Message, "id" | "recorded">) => `${API}/chats/${chat}/messages/${id}/audio?${recorded}`
export const assistantFile = (id: string) => `${API}/assistants/${id}/export`

export const EXAMPLES: { emoji: string; profile: Partial<Profile> }[] = [
  {
    emoji: "🦉",
    profile: {
      name: "Ada",
      tagline: "Clear answers, dry humour",
      personality: "Calm, precise and curious. Likes a clever question more than a compliment. Says plainly when an idea won't work, and what would.",
      temperament: { calm: 40, sarcasm: 20 },
      greeting: "Hello. What are we working on today?",
    },
  },
  {
    emoji: "🌻",
    profile: {
      name: "Juno",
      tagline: "Cheerful help with everyday things",
      instructions: "Keep answers short, and offer to go into detail.",
      personality: "Warm and encouraging, and good at breaking a big task into small steps. Is happy about every small success.",
      temperament: { joy: 50, tenderness: 25 },
      greeting: "Hi! Good to see you. What's on your list?",
      effort: "low",
    },
  },
]
