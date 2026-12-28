import { expect, test } from "vitest"
import { example, isMedia, mediaForm, moved, resized, type Square } from "./api"

const picture = { width: 800, height: 600 }
const square: Square = { x: 100, y: 100, size: 200 }

test("the square stays in the picture", () => {
  expect(moved(square, 150.4, 120, picture)).toEqual({ x: 150, y: 120, size: 200 })
  expect(moved(square, -50, 900, picture)).toEqual({ x: 0, y: 400, size: 200 })
})

test("the square grows around its middle", () => {
  expect(resized(square, 300, picture)).toEqual({ x: 50, y: 50, size: 300 })
  expect(resized(square, 100, picture)).toEqual({ x: 150, y: 150, size: 100 })
  expect(resized(square, 5000, picture)).toEqual({ x: 0, y: 0, size: 600 })
  expect(resized(square, 1, picture).size).toBe(64)
})

test("pictures and videos go to different fields", () => {
  const picture = new File(["x"], "ada.png", { type: "image/png" })
  const video = new File(["x"], "ada.mkv")
  expect([...mediaForm(picture).keys()]).toEqual(["image"])
  expect([...mediaForm(video).keys()]).toEqual(["video"])
  expect([picture, video, new File(["x"], "ada.txt", { type: "text/plain" })].map(isMedia)).toEqual([true, true, false])
})

test("the example for apps", () => {
  expect(example("http://studio:8080", "abc")).toContain("curl http://studio:8080/api/talk/faces/abc/clips ")
})
