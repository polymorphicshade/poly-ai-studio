import { expect, test } from "vitest"
import type { Options } from "./api"
import { clipFields, DEFAULTS, fields, fromJob } from "./settings"

const of = (value: string | number | boolean | null) => ({ default: value, description: "" })
const options = { options: { mode: of("animate"), retarget: of("bones"), mask_margin: of(0.12), guidance: of(1), steps: of(null), seed: of(null), fast: of(true), face_margin: of(0.08), start: of(0) }, image_to_video: { options: { seconds: of(5), loop: of(false), margin: of(0.1), fast: of(true), guidance: of(null), seed: of(null) } } } as unknown as Options

test("only what has an effect is sent", () => {
  const s = { ...DEFAULTS, prompt: " dance ", negative_prompt: "blurry", values: { retarget: "off", mask_margin: 0.3, steps: null, fast: false, old_option: 1 } }
  expect(fields(s, options)).toEqual({ mode: "animate", prompt: "dance", variant: "", preview: true, retarget: "off", fast: false })
  expect(fields({ ...s, mode: "replace" }, options)).toMatchObject({ mode: "replace", mask_margin: 0.3 })
  expect(fields({ ...s, values: { guidance: 3 } }, options)).toMatchObject({ guidance: 3, negative_prompt: "blurry" })
})

test("the options of the face go with a face", () => {
  const s = { ...DEFAULTS, values: { face_margin: 0.2 } }
  expect(fields(s, options)).not.toHaveProperty("face_margin")
  expect(fields(s, options, true)).toMatchObject({ face_margin: 0.2 })
})

test("a job's settings come back", () => {
  const s = { ...DEFAULTS, mode: "replace" as const, prompt: "dance", variant: "q4_k_m", values: { mask_margin: 0.3, seed: 0 }, loras: { style: 0.5 } }
  const params = { ...fields(s, options), retarget: "bones", steps: null, start: 2, seed: 0, video: "walk.mp4" }
  const { clip, ...rest } = s
  expect(clip).toEqual({})
  expect(fromJob(params, options)).toEqual(rest)
})

test("a video from a picture has options of its own", () => {
  const s = { ...DEFAULTS, mode: "picture" as const, prompt: " waves ", negative_prompt: "blurry", values: { hands: false }, clip: { seconds: 2, loop: true, margin: 0.2 } }
  expect(clipFields(s, options, true, false)).toEqual({ prompt: "waves", variant: "", preview: true, seconds: 2, loop: true, margin: 0.2 })
  expect(clipFields(s, options, false, true)).toEqual({ prompt: "waves", variant: "", preview: true, seconds: 2 })
  expect(clipFields({ ...s, clip: { fast: false } }, options, false, false)).toMatchObject({ fast: false, negative_prompt: "blurry" })
  expect(fromJob({ prompt: "waves", seconds: 2, loop: true, margin: 0.1, seed: 0 }, options, "clip")).toMatchObject({ mode: "picture", prompt: "waves", clip: { seconds: 2, loop: true, seed: 0 } })
})
