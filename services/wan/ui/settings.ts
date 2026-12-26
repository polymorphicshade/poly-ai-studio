import type { Options, Value } from "./api"

/** What is chosen in a workspace. ``values`` has the API's options that were changed; the others have the service's defaults. */
export type Settings = {
  mode: "animate" | "replace"
  prompt: string
  negative_prompt: string
  variant: string
  values: Record<string, Value>
  loras: Record<string, number>
}
export const DEFAULTS: Settings = { mode: "animate", prompt: "", negative_prompt: "", variant: "", values: {}, loras: {} }

const ONLY: Record<string, Settings["mode"]> = { retarget: "animate", mask_shape: "replace", mask_margin: "replace", relight: "replace", relight_strength: "replace" }

/** The fields of a request. What has no effect is left out, so that it can't be wrong. */
export function fields(s: Settings, options: Options, hasFace = false): Record<string, unknown> {
  const out: Record<string, unknown> = { mode: s.mode, prompt: s.prompt.trim(), variant: s.variant, preview: true }
  for (const [name, value] of Object.entries(s.values)) {
    if (value !== null && name in options.options && (ONLY[name] ?? s.mode) === s.mode && (hasFace || !name.startsWith("face_"))) out[name] = value
  }
  if (Number(out.guidance ?? 1) > 1) out.negative_prompt = s.negative_prompt.trim()
  if (Object.keys(s.loras).length) out.loras = s.loras
  return out
}

/** The settings a video was made with, from its job. */
export function fromJob(params: Record<string, unknown>, options: Options): Settings {
  const values: Settings["values"] = {}
  for (const [name, { default: fallback }] of Object.entries(options.options)) {
    const value = params[name]
    if (["mode", "preview", "start", "seconds"].includes(name) || value === undefined || value === null || value === fallback) continue
    values[name] = value as Value
  }
  return {
    mode: params.mode === "replace" ? "replace" : "animate",
    prompt: String(params.prompt ?? ""),
    negative_prompt: String(params.negative_prompt ?? ""),
    variant: String(params.variant ?? ""),
    values,
    loras: (params.loras ?? {}) as Record<string, number>,
  }
}
