export const MODES = [
  { id: "design", label: "Design a voice", hint: "Describe a new voice in plain language: timbre, age, accent, emotion, pace and style." },
  { id: "control", label: "Emotion", hint: "Fine control over the emotion, delivery, pace, pitch, intonation and pauses." },
  { id: "clone", label: "Clone", hint: "Clones a voice from a clip of 3 seconds or more. The clip's transcript makes the clone more faithful: if you leave it empty, Whisper writes it." },
  { id: "cross", label: "Cross-lingual", hint: "Clones a voice in one language and has it speak another, with the same timbre and accent." },
  { id: "styled", label: "Styled clone", hint: "A cloned voice with emotion and style: a built-in voice performs the line, then voice conversion gives it the cloned voice's timbre." },
  { id: "convert", label: "Convert voice", hint: "Record yourself and sound like someone else: keeps your words, timing and delivery, but changes the voice to any from the library or from a clip." },
  { id: "voice", label: "Library", hint: "Ready-made voices: native speakers, designed voices and the ones you saved." },
  { id: "style", label: "Style", hint: "A library voice with a style instruction in plain language." },
] as const

export type Mode = (typeof MODES)[number]["id"]

export const DESIGN_EXAMPLES = [
  "Deep male voice with a slight rasp, speaking in a calm, authoritative narrator tone",
  "Cheerful young woman with a bright, bubbly voice, talking fast and excitedly",
  "Elderly British gentleman, soft and wise, with a warm, slow storytelling cadence",
  "Nervous teenage boy whose voice cracks, speaking hesitantly",
  "Low female jazz-club host with a smooth, relaxed delivery",
]
export const STYLE_EXAMPLES = [
  "Sound incredulous, as if you can't believe what you just heard",
  "Very excited, almost shouting with joy",
  "Whisper it like a secret",
  "Sad and tired, speaking slowly with sighs",
  "Speak like a sports commentator at the final whistle",
]
export const SAMPLE_TEXTS: Record<string, string> = {
  Chinese: "今天的天气真好，我们一起去公园散步吧。",
  English: "The weather is wonderful today, let's go for a walk in the park.",
  Japanese: "今日はとてもいい天気ですね。一緒に公園を散歩しましょう。",
  Korean: "오늘 날씨가 정말 좋네요. 같이 공원에 산책하러 가요.",
  German: "Das Wetter ist heute wunderbar, lass uns im Park spazieren gehen.",
  French: "Il fait un temps magnifique aujourd'hui, allons nous promener au parc.",
  Russian: "Сегодня прекрасная погода, давай прогуляемся в парке.",
  Portuguese: "O tempo está maravilhoso hoje, vamos passear no parque.",
  Spanish: "Hace un tiempo estupendo hoy, vamos a pasear por el parque.",
  Italian: "Oggi il tempo è splendido, andiamo a fare una passeggiata nel parco.",
}
