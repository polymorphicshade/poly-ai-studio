import { getJson } from "@/lib/api"

export const API = "/api/qwen-chat"

export type Call = { id: string; name: string; arguments: string; result: string | null; error?: boolean }
export type Step = { reasoning: string; content: string; calls: Call[] }
export type Attached = { id: string; name: string; kind: "image" | "video" | "document"; note: string }
export type Message = {
  id: number
  role: "user" | "assistant"
  content: string
  reasoning: string
  steps: Step[]
  attachments: Attached[]
  status: "running" | "done" | "stopped" | "error"
  error: string | null
  stats: { tokens?: number; tokens_per_second?: number; context_used?: number; cut_off?: boolean }
  versions?: number[]
  summary?: string | null
}
/** state: also says what goes on after the text, for services where something does. */
export type ChatRow = { id: string; title: string; updated: number; running: boolean; state?: string; preset_id: number | null; model: string; match?: { snippet: string; message_id: number } | null }
/** Its model is empty for the configured one. */
export type Chat = ChatRow & { messages: Message[] }
export type Preset = { id: number; name: string; text: string; default: boolean }
export type Settings = { searxng_url: string; searxng_url_from_env: boolean; searxng_url_in_env: string; /** AI Studio is one of the tools. null: this runs without it. */ studio_tools: boolean | null }
export type Health = { model: string; context: number }

type Event =
  | { type: "start"; message: Message; status: string }
  | { type: "status"; text: string }
  | { type: "done"; message: Message }
  | { type: "step"; step: Step }
  | { type: "tool"; call: Call }
  | { type: "reasoning" | "content"; text: string }
  // What an assistant does after its reply is done, and the reply with what came of it
  | { type: "state"; state: string }
  | { type: "update"; message: Message }

/** The server-sent events of a reply. */
export async function* events(response: Response): AsyncGenerator<Event> {
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ""
  for (;;) {
    const { done, value } = await reader.read()
    if (done) return
    buffer += value
    const parts = buffer.split("\n\n")
    buffer = parts.pop()!
    for (const part of parts) if (part.startsWith("data: ")) yield JSON.parse(part.slice(6))
  }
}

/** The reply after an event. */
export function advance(message: Message, event: Event): Message {
  switch (event.type) {
    case "start":
    case "done":
      return event.message
    case "step":
      return { ...message, steps: [...message.steps, event.step], reasoning: "", content: "" }
    case "tool":
      return { ...message, steps: message.steps.map((s) => ({ ...s, calls: s.calls.map((c) => (c.id === event.call.id ? event.call : c)) })) }
    case "reasoning":
    case "content":
      return { ...message, [event.type]: message[event.type] + event.text }
    default:
      return message
  }
}

export type Loaded = { health: Health; presets: Preset[]; settings: Settings }
export async function load(): Promise<Loaded> {
  const [health, { presets }, settings] = await Promise.all([getJson<Health>(`${API}/health`), getJson<{ presets: Preset[] }>(`${API}/presets`), getJson<Settings>(`${API}/settings`)])
  return { health, presets, settings }
}
