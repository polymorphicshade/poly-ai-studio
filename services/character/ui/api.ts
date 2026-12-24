import { getJson } from "@/lib/api"
import { title } from "@/lib/format"

export const API = "/api/character"

export type Engine = "qwen-tts" | "chatterbox"
export type CharacterVoice = { engine: Engine; id: string; language: string; description: string }
export type Profile = {
  name: string
  tagline: string
  personality: string
  backstory: string
  style: string
  situation: string
  user: string
  greeting: string
  voice: CharacterVoice | null
  /** The chat model that plays the character. Empty: the one Qwen Chat uses. */
  model: string
}
/** thinking: writing a reply; speaking: the reply is there and is being recorded */
export type State = "idle" | "thinking" | "speaking"
export type Character = Profile & { id: string; avatar: number | null; created: number }
export type Row = Character & { state: State; error: string | null; last: { role: Role; text: string; created: number } | null }
export type Role = "user" | "character"
/** A stretch of a reply with its own mood, and the seconds of silence before it. */
export type Part = { text: string; emotion: string; intensity: string; delivery: string; pace: string; direction: string; pause: number }
export type Message = { id: number; role: Role; text: string; created: number; parts: Part[]; thought: string; audio: boolean; speech_error: string | null; learned: string[] }
export type Conversation = { messages: Message[]; total: number; state: State; error: string | null }
export type Memory = { id: number; text: string; learned: boolean }

export const load = () => getJson<Row[]>(`${API}/characters`)
export const audioUrl = (character: string, message: number) => `${API}/characters/${character}/messages/${message}/audio`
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

/** How the mood goes through a message: "🙄 Very sarcastic → 🥰 Tender, whisper". Null when there is nothing to show. */
export function mood(parts: Part[]): string | null {
  const steps = parts.flatMap(({ emotion, intensity, delivery }) => {
    const { emoji, label } = MOODS[emotion] ?? MOODS.neutral
    const how = delivery !== "normal" ? delivery : ""
    if (emotion === "neutral") return how ? [`${emoji} ${title(how)}`] : []
    const degree = DEGREE[intensity]
    return [`${emoji} ${[degree ? degree + label.toLowerCase() : label, how].filter(Boolean).join(", ")}`]
  })
  return steps.filter((step, i) => step !== steps[i - 1]).join(" → ") || null
}

/** What the voice was told, for the curious. */
export const directions = (parts: Part[]) =>
  parts.map((p) => [p.pause >= 0.05 && `(${p.pause} s pause)`, `“${p.text}”`, p.direction && `– ${p.direction}`].filter(Boolean).join(" ")).join("\n")

export const EXAMPLES: { emoji: string; tagline: string; profile: Partial<Profile> }[] = [
  {
    emoji: "🍸",
    tagline: "Bartender with a sharp tongue",
    profile: {
      name: "Mara",
      personality: "Sarcastic, quick and proud. Teases people she likes and has no patience for rudeness: an insult gets a sharper one back. Under it all she is loyal and notices when someone is having a bad day, though she would never admit that she cares.",
      backstory: "38, runs a small bar by the harbour that she took over from her uncle. Used to play bass in a band that almost made it. Has a one-eyed cat called Admiral.",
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
      style: "Lively, with comparisons from everyday life. Trails off when an idea strikes him.",
      situation: "He is at his telescope and the sky is clear.",
      user: "A student from his evening class.",
      greeting: "Oh, good, you're awake too! Go to your window, quickly. The bright one, low in the east. Do you see it?",
    },
  },
]
