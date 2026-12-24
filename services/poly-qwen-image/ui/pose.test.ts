import { expect, test } from "vitest"
import type { Pose } from "./api"
import { upscaleTarget } from "./modes"
import { addFigure, hideJoint, jointAt, mirrorFigure, move } from "./pose"

const empty: Pose = { width: 768, height: 1024, people: [] }
const one = addFigure(empty)
const view = { width: 300, height: 400 }

test("figures stand next to each other", () => {
  const five = [1, 2, 3, 4, 5].reduce(addFigure, empty)
  expect(new Set(five.people.map((p) => p.body[0]![0])).size).toBe(5)
})
test("mirroring twice changes nothing, and once swaps the sides", () => {
  const posed = move(one, 0, 4, -0.2, 0) // the right wrist
  const once = mirrorFigure(posed, 0)
  expect(once.people[0].body[7]![0]).toBeCloseTo(1 - posed.people[0].body[4]![0])
  mirrorFigure(once, 0).people[0].body.forEach((q, i) => expect(q![0]).toBeCloseTo(posed.people[0].body[i]![0]))
})
test("a hand follows its wrist only", () => {
  const withHands: Pose = { ...one, people: [{ ...one.people[0], right_hand: [[0.3, 0.5]], left_hand: [[0.7, 0.5]] }] }
  const [person] = move(withHands, 0, 4, 0.1, 0).people
  expect(person.right_hand![0]![0]).toBeCloseTo(0.4)
  expect(person.left_hand![0]![0]).toBeCloseTo(0.7)
  expect(person.body[3]).toEqual(one.people[0].body[3])
})
test("a hidden joint can't be found or moved", () => {
  const [x, y] = one.people[0].body[10]!
  expect(jointAt(one, [x, y], view, 0)).toEqual({ person: 0, joint: 10 })
  const hidden = hideJoint(one, 0, 10)
  expect(jointAt(hidden, [x, y], view, 0)).toBeNull()
  expect(move(hidden, 0, null, 0.1, 0.1).people[0].body[10]).toBeNull()
})
test("the size of an upscale", () => {
  const source = { width: 640, height: 400 }
  expect(upscaleTarget(source, { scale: 2.5 })).toMatchObject({ width: 1600, height: 1000, tooBig: false })
  expect(upscaleTarget(source, { width: 1280, height: null })).toMatchObject({ width: 1280, height: 800 })
  expect(upscaleTarget(source, { width: 1280, height: 400 })).toMatchObject({ width: 640, height: 400 })
  expect(upscaleTarget(source, { width: null, height: null })).toBeNull()
  expect(upscaleTarget(source, { scale: 20 })?.tooBig).toBe(true)
})
