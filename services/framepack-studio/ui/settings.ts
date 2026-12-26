import type { Operation, Options, State } from "./api"

/** What can be set for a video, in the names of the API. null: the default. */
export const NUMBERS = [
  "seconds", "width", "height", "steps", "cfg", "distilled_cfg", "cfg_rescale", "latent_window_size", "blend_sections",
  "magcache_threshold", "magcache_max_skips", "magcache_retention", "teacache_steps", "teacache_threshold", "end_frame_strength", "face_strength", "context_frames", "seed",
] as const
export type Num = (typeof NUMBERS)[number]

export type Mode = "generate" | "extend" | "sequence" | "randomize" | "batch" | "plot" | "process" | "join" | "frames"
/** An axis of a plot. A choice or a text is a line of ``values``; numbers are "15, 20" or "15-30 [3]". */
export type Axis = { axis: string; values: string }
/** How a randomized video is put together. null: the default. */
export type Randomize = Record<"total_seconds" | "min_seconds" | "max_seconds" | "stay" | "free", number | null> & { loop: boolean; prompts: string[] }
export type Step = { key: string } & Operation

export const DEFAULTS = {
  mode: "generate" as Mode,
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
  face_hold: false,
  chain: true,
  segments: [] as { prompt: string; seconds: number | null }[], // of a sequence, between its images
  randomize: { total_seconds: null, min_seconds: null, max_seconds: null, stay: null, free: null, loop: false, prompts: [] } as Randomize, // a prompt for each image
  axes: [{ axis: "steps", values: "15-30 [3]" }] as Axis[],
  steps: null as Step[] | null, // of the processing; null: not chosen yet
  every: 1 as number | null, // frame to take out of a video
}
export type Settings = typeof DEFAULTS

/** The type of video a set of choices makes. Presets are kept by it. */
export function generationType({ mode, model }: Pick<Settings, "mode" | "model">, hasEndFrame: boolean): string {
  if (mode === "sequence" || mode === "randomize") return "Sequence"
  const f1 = model === "f1"
  if (mode === "extend") return f1 ? "Video F1" : hasEndFrame ? "Video with Endframe" : "Video"
  return f1 ? "F1" : hasEndFrame && mode !== "batch" ? "Original with Endframe" : "Original"
}

/** The other way around, for going back to how a video was made. */
export function choicesOf(type: string | null): Partial<Settings> {
  const model = type?.includes("F1") ? "f1" : "original"
  return { model, mode: type === "Sequence" ? "sequence" : type?.startsWith("Video") ? "extend" : "generate" }
}

const TEXTS = ["prompt", "negative_prompt", "cache", "latent_type"] as const

/** The settings from a preset, over the ones there are. */
export function apply(now: Settings, options: Record<string, unknown>): Partial<Settings> {
  const patch: Partial<Settings> = {}
  for (const key of TEXTS) if (typeof options[key] === "string") patch[key] = options[key]
  if (options.loras && typeof options.loras === "object") patch.loras = options.loras as Record<string, number>
  if (typeof options.combine_with_source === "boolean") patch.combine_with_source = options.combine_with_source
  if (typeof options.face_hold === "boolean") patch.face_hold = options.face_hold
  const numbers = Object.fromEntries(NUMBERS.flatMap((key) => (typeof options[key] === "number" ? [[key, options[key]]] : [])))
  // A preset without a seed asks for a random one.
  return { ...patch, numbers: { ...now.numbers, seed: null, ...numbers } }
}

/** Everything about how a video was made, from the last state or its metadata. */
export function fromState(now: Settings, { generation_type, settings }: State): Partial<Settings> {
  const { prompts, segment_seconds: lengths, count, random_seeds, chain, plot, batch, randomize } = settings as {
    prompts?: (string | null)[] | null
    segment_seconds?: number[] | null
    count?: number
    random_seeds?: boolean
    chain?: boolean
    batch?: boolean
    randomize?: Partial<Randomize> | null
    plot?: Record<string, { axis: string; values: unknown[] }>
  }
  return {
    ...(generation_type && choicesOf(generation_type)),
    ...apply(now, settings),
    ...(count && { count }),
    ...(random_seeds != null && { random_seeds }),
    ...(chain != null && { chain }),
    ...(batch && { mode: "batch" }),
    ...(plot && { mode: "plot", axes: Object.values(plot).map(({ axis, values }) => ({ axis, values: values.join(values.some((v) => typeof v === "string") ? "\n" : ", ") })) }),
    ...(randomize && { mode: "randomize", randomize: { ...DEFAULTS.randomize, ...randomize } }),
    segments: (randomize ? [] : prompts ?? lengths ?? []).map((_, i) => ({ prompt: prompts?.[i] ?? "", seconds: lengths?.[i] ?? null })),
  }
}

/** The settings as the API takes them, without the ones left at their default. */
export function optionsOf(s: Settings): Record<string, unknown> {
  return {
    prompt: s.prompt.trim(),
    negative_prompt: (s.numbers.cfg ?? 1) > 1 || (s.mode === "plot" && s.axes.some((a) => a.axis === "cfg")) ? s.negative_prompt : undefined,
    cache: s.cache,
    ...Object.fromEntries(Object.entries(s.numbers).filter(([, v]) => v != null)),
    loras: Object.keys(s.loras).length ? s.loras : undefined,
  }
}

const lines = (text: string) => text.split("\n").map((v) => v.trim()).filter(Boolean)

/** About how many parts a randomized video has. */
export const countParts = ({ total, shortest, longest }: { total: number; shortest: number; longest: number }) => Math.max(1, Math.round((2 * total) / (shortest + longest)))

/** An axis as the API takes it. */
export const axisValues = ({ axis, values }: Axis, axes: Options["plot"]["axes"]): string | string[] => (axes[axis]?.kind === "number" ? values.trim() : lines(values))

/** How many videos an axis makes: "15-30 [3]" and "15, 20, 30" are 3. */
export function countValues(value: string | string[]): number {
  if (Array.isArray(value)) return new Set(value).size
  const range = /\[\s*(\d+)\s*\]\s*$/.exec(value)
  return range ? Number(range[1]) : new Set(value.split(",").map((v) => v.trim()).filter(Boolean)).size
}

/** The steps as the API takes them. */
export const operations = (steps: Step[]): Operation[] =>
  steps.map(({ key: _, ...step }) => Object.fromEntries(Object.entries(step).filter(([, v]) => v !== null && v !== "")) as Operation)
