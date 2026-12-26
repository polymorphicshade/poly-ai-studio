import { expect, test } from "vitest"
import { type Check, chosen, doing, type Project, type Run, verdict } from "./api"

const run: Run = { state: "running", stage: null, message: "", progress: { step: 0, total: 0 }, preview: null, error: null }

test("a run in words", () => {
  expect(doing({ ...run, state: "waiting", stage: "whole" })).toBe("Waiting for another project")
  expect(doing(run)).toBe("Starting")
  expect(doing({ ...run, stage: "try" })).toBe("Trying it on a short part")
})

test("the face that was pointed at", () => {
  const faces = [{ x: 0.2, y: 0.3 }, { x: 0.7, y: 0.4 }]
  const people = { version: "a", at: 1.5, faces } as Project["people"]
  expect(chosen({ people, spot: { x: 0.7, y: 0.4, at: 1.5 } })).toBe(1)
  expect(chosen({ people, spot: { x: 0.7, y: 0.4, at: 2 } })).toBe(-1)
  expect(chosen({ people, spot: null })).toBe(-1)
  expect(chosen({ people: null, spot: { x: 0.7, y: 0.4, at: 2 } })).toBe(-1)
})

test("a check in words", () => {
  const check = (frames: number | null, seen: number | null, pixels: number | null = null) => verdict({ version: "a", stale: false, frames, seen, pixels } as Check)
  expect(check(100, 100, 80)).toEqual({ text: "The face is followed in every frame. The head is about 80 pixels large.", bad: false })
  expect(check(100, 95)).toEqual({ text: "The face is followed in 95 of 100 frames. The others stay as they are.", bad: false })
  expect(check(100, 60).bad).toBe(true)
  expect(check(null, null).text).toBe("")
})
