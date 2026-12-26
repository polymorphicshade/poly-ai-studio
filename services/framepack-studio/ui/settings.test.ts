import { expect, test } from "vitest"
import type { Options } from "./api"
import { apply, axisValues, choicesOf, countParts, countValues, DEFAULTS, fromState, generationType, operations, optionsOf } from "./settings"

test.each(["Original", "Original with Endframe", "F1", "Video", "Video with Endframe", "Video F1", "Sequence"])("%s is made by its own choices", (type) => {
  const { mode, model } = { ...DEFAULTS, ...choicesOf(type) }
  expect(generationType({ mode, model }, type.includes("Endframe"))).toBe(type)
})
test("a preset replaces what it has, and its missing seed means a random one", () => {
  const now = { ...DEFAULTS, prompt: "a fox", numbers: { steps: 12, seed: 7 } }
  expect(apply(now, { cache: "none", seconds: 3, loras: { a: 0.5 }, nonsense: 1 })).toEqual({ cache: "none", loras: { a: 0.5 }, numbers: { steps: 12, seconds: 3, seed: null } })
})
test("only what differs from the defaults is sent", () => {
  expect(optionsOf({ ...DEFAULTS, prompt: " a fox ", negative_prompt: "blur", numbers: { steps: 12, seed: null } })).toEqual({ prompt: "a fox", cache: "magcache", steps: 12, negative_prompt: undefined, loras: undefined })
  expect(optionsOf({ ...DEFAULTS, negative_prompt: "blur", numbers: { cfg: 2 } }).negative_prompt).toBe("blur")
})
test("a sequence and a plot come back as they were made", () => {
  const sequence = fromState(DEFAULTS, { generation_type: "Sequence", settings: { prompt: "x", prompts: ["a", ""], segment_seconds: [1, 2], chain: false, seed: 4 } })
  expect(sequence).toMatchObject({ mode: "sequence", chain: false, numbers: { seed: 4 }, segments: [{ prompt: "a", seconds: 1 }, { prompt: "", seconds: 2 }] })
  const plot = fromState(DEFAULTS, { generation_type: "F1", settings: { plot: { x: { axis: "steps", values: [10, 20] }, y: { axis: "prompt_add", values: ["big, red", "blue"] } } } })
  expect(plot).toMatchObject({ mode: "plot", model: "f1", axes: [{ axis: "steps", values: "10, 20" }, { axis: "prompt_add", values: "big, red\nblue" }] })
})
test("a randomized video comes back as one", () => {
  const settings = { prompt: "x", prompts: ["x sits", ""], segment_seconds: [2, 3], randomize: { total_seconds: 20, stay: 0, loop: true, prompts: ["sits", ""] } }
  const back = fromState(DEFAULTS, { generation_type: "Sequence", settings })
  expect(back).toMatchObject({ mode: "randomize", segments: [], randomize: { total_seconds: 20, min_seconds: null, stay: 0, loop: true, prompts: ["sits", ""] } })
  expect(countParts({ total: 30, shortest: 2, longest: 4 })).toBe(10)
})
test("a batch comes back as a batch", () => {
  const batch = fromState(DEFAULTS, { generation_type: "F1", settings: { prompt: "x", batch: true, random_seeds: true } })
  expect(batch).toMatchObject({ mode: "batch", model: "f1", random_seeds: true })
})
test("the settings of a file without a type leave the mode alone", () => {
  expect(fromState({ ...DEFAULTS, mode: "batch" }, { generation_type: null, settings: { prompt: "x" } }).mode).toBeUndefined()
})
test("the values of a plot", () => {
  const axes = { steps: { label: "Steps", kind: "number", example: "" }, prompt_add: { label: "Add", kind: "text", example: "" } } as Options["plot"]["axes"]
  expect(axisValues({ axis: "steps", values: " 15-30 [3] " }, axes)).toBe("15-30 [3]")
  expect(axisValues({ axis: "prompt_add", values: "big, red\n\nblue " }, axes)).toEqual(["big, red", "blue"])
  expect(["15-30 [3]", "15, 20,", "7", ""].map(countValues)).toEqual([3, 2, 1, 0])
})
test("steps are sent without what is empty", () => {
  expect(operations([{ key: "1", op: "export", format: "gif", name: "", quality: null, loops: 0 }])).toEqual([{ op: "export", format: "gif", loops: 0 }])
})
