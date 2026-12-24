import { expect, test } from "vitest"
import { apply, choicesOf, DEFAULTS, generationType, optionsOf } from "./settings"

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
