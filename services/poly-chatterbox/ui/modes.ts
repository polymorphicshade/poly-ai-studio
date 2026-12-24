export type Mode = { id: string; label: string; model?: string; action: string; hint: string }

export const MODES: Mode[] = [
  { id: "turbo", label: "Turbo", model: "turbo", action: "Generate", hint: "English, 350M. Fast, natural speech with sounds such as [laugh], [sigh] and [cough]. Clones a voice from a clip of 5 seconds or more." },
  { id: "nano", label: "Nano", model: "nano", action: "Generate", hint: "English, 110M. Turbo's design in an even smaller model, with the same sounds." },
  { id: "multilingual", label: "Multilingual", model: "multilingual", action: "Generate", hint: "Speech in 23 languages. Each has its own sample speaker, or clone any voice across languages." },
  { id: "original", label: "Original", model: "original", action: "Generate", hint: "English, 500M, with the most creative control: raise the exaggeration for drama, lower the pace to slow it down." },
  { id: "vc", label: "Convert voice", action: "Convert", hint: "Keeps the words, timing and intonation of a recording, but changes the voice." },
  { id: "speechtranslate", label: "Translate speech", action: "Translate speech", hint: "Transcribes a recording, translates it and speaks it in another language, in the original speaker's voice or any other." },
  { id: "whisper", label: "Transcribe", action: "Transcribe", hint: "Speech to text with Whisper. The language is detected unless you pick one." },
  { id: "denoise", label: "Clean audio", action: "Remove noise", hint: "Removes background noise from a recording and keeps the voice. Handy for a reference clip made in a noisy room." },
  { id: "vocals", label: "Isolate vocals", action: "Isolate vocals", hint: "Separates the vocals of a song from the instruments. Use the result on its own, or as a reference clip." },
  { id: "watermark", label: "Watermark", action: "Check for a watermark", hint: "Everything Chatterbox generates carries an inaudible watermark. Check whether a clip has one." },
]

export const SOURCES: Record<string, string> = { source: "Original speaker", sample: "Language sample", builtin: "Built-in voice", library: "Library", upload: "Clone a clip" }

/** Where the voice can come from. "sample" is the language's own speaker. */
export function sourcesFor(mode: string): string[] {
  if (mode === "multilingual") return ["sample", "builtin", "library", "upload"]
  if (mode === "speechtranslate") return ["source", "sample", "library", "upload"]
  return ["builtin", "library", "upload"]
}

export const SAMPLE_TEXT =
  "Oh, that's hilarious! [chuckle] Um anyway, we do have a new model in store. It's the SkyNet T-800 series and it's got basically everything. Would you like me to get some prices for you?"
