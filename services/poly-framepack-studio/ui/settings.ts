/** What can be set for a video, in the names of the API. null: the default. */
export const NUMBERS = [
  "seconds", "width", "height", "steps", "cfg", "distilled_cfg", "cfg_rescale", "latent_window_size", "blend_sections",
  "magcache_threshold", "magcache_max_skips", "magcache_retention", "teacache_steps", "teacache_threshold", "end_frame_strength", "context_frames", "seed",
] as const
export type Num = (typeof NUMBERS)[number]

export const DEFAULTS = {
  mode: "generate" as "generate" | "extend" | "sequence" | "batch" | "process" | "join",
  model: "original",
  prompt: "",
  negative_prompt: "",
  cache: "magcache",
  latent_type: "noise",
  loras: {} as Record<string, number>,
  numbers: {} as Partial<Record<Num, number | null>>,
  count: 1 as number | null,
  random_seeds: false,
  combine_with_source: true,
  save_metadata: true,
  chain: true,
  segments: [] as { prompt: string; seconds: number | null }[], // of a sequence, between its images
}
export type Settings = typeof DEFAULTS

/** The type of video a set of choices makes. Presets are kept by it. */
export function generationType({ mode, model }: Pick<Settings, "mode" | "model">, hasEndFrame: boolean): string {
  if (mode === "sequence") return "Sequence"
  const f1 = model === "f1"
  if (mode === "extend") return f1 ? "Video F1" : hasEndFrame ? "Video with Endframe" : "Video"
  return f1 ? "F1" : hasEndFrame && mode === "generate" ? "Original with Endframe" : "Original"
}

/** The other way around, for restoring what was made last. */
export function choicesOf(type: string | null): Partial<Settings> {
  const model = type?.includes("F1") ? "f1" : "original"
  return { model, mode: type === "Sequence" ? "sequence" : type?.startsWith("Video") ? "extend" : "generate" }
}

const TEXTS = ["prompt", "negative_prompt", "cache", "latent_type"] as const

/** The settings from a preset or the last state, over the ones there are. */
export function apply(now: Settings, options: Record<string, unknown>): Partial<Settings> {
  const patch: Partial<Settings> = {}
  for (const key of TEXTS) if (typeof options[key] === "string") patch[key] = options[key]
  if (options.loras && typeof options.loras === "object") patch.loras = options.loras as Record<string, number>
  if (typeof options.combine_with_source === "boolean") patch.combine_with_source = options.combine_with_source
  const numbers = Object.fromEntries(NUMBERS.flatMap((key) => (typeof options[key] === "number" ? [[key, options[key]]] : [])))
  // A preset without a seed asks for a random one.
  return { ...patch, numbers: { ...now.numbers, seed: null, ...numbers } }
}

/** The settings as the API takes them, without the ones left at their default. */
export function optionsOf(s: Settings): Record<string, unknown> {
  return {
    prompt: s.prompt.trim(),
    negative_prompt: (s.numbers.cfg ?? 1) > 1 ? s.negative_prompt : undefined,
    cache: s.cache,
    ...Object.fromEntries(Object.entries(s.numbers).filter(([, v]) => v != null)),
    loras: Object.keys(s.loras).length ? s.loras : undefined,
  }
}
