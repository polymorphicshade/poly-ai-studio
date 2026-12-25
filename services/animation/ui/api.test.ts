import { expect, test } from "vitest"
import { doing, type Frame, nearest, type Run } from "./api"

const run: Run = { state: "running", stage: null, frame: null, done: 0, count: 0, message: "", progress: { step: 0, total: 0 }, preview: null, error: null }
const frames = [{ id: "a" }, { id: "b" }] as Frame[]

test("a run in words", () => {
  expect(doing({ ...run, state: "waiting" }, frames)).toBe("Waiting for another project")
  expect(doing(run, frames)).toBe("Starting")
  expect(doing({ ...run, stage: "poses", count: 3 }, frames)).toBe("Finding the pose of the character (1 of 3)")
  expect(doing({ ...run, stage: "pictures", frame: "b", done: 1, count: 2 }, frames)).toBe("Making key picture 2 (2 of 2)")
  expect(doing({ ...run, stage: "pictures", frame: "b", count: 1 }, frames)).toBe("Making key picture 2")
  expect(doing({ ...run, stage: "video" }, frames)).toBe("Making the video")
})

test("the nearest thumbnail", () => {
  expect(nearest([0, 0.5, 1], 0.7)).toBe(1)
  expect(nearest([0, 0.5, 1], 9)).toBe(2)
  expect(nearest([], 1)).toBe(0)
})
