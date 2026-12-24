import { expect, test } from "vitest"
import { type Control, controlFields, NO_CONTROL, withSource } from "./control-stage"

const file = (name: string) => new File([], name)
const pose = { width: 10, height: 10, people: [{ body: [] }] }
const options = { type: "pose", isMap: false, invert: false, hands: true }

test("a pose found in the old source doesn't stand in for a new one", () => {
  const found: Control = { map: { file: file("map"), type: "pose" }, pose, extracted: true }
  const next = file("new")
  expect(controlFields(withSource(found, next), next, options)).toMatchObject({ source: next })
  expect(withSource(found, null).pose).toBe(pose) // without a source, it is all there is
})

test("a pose made by hand stays", () => {
  expect(withSource({ ...NO_CONTROL, pose }, file("new")).pose).toBe(pose)
})
