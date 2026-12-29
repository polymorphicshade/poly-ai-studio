import { expect, test } from "vitest"
import type { Change, Item } from "./api"
import { type Clip, duplicate, fits, indexAt, insert, lanes, move, originOf, partOf, place, remove, shiftSound, shiftTitle, split, switchTo, type Timeline, total, trim, update, putChanged, versions } from "./timeline"

const clip = (id: string, start: number, end: number, more: Partial<Clip> = {}): Clip => ({ id, media: "v", start, end, speed: 1, volume: 1, smooth: false, transition: "cut", seconds: 0.5, ...more })
const timeline = (...clips: Clip[]): Timeline => ({ clips, titles: [], sounds: [], shape: "auto", fit: "contain", fps: null, ending: 0 })
const video = (id: string, duration: number, source?: string, start = 0, more: Partial<Change> = {}): Item => ({
  id, kind: "video", name: id, created: 0, duration, audio: true, pictures: 1, change: source ? ({ source, start, seconds: duration, clip: null, ...more } as Change) : null,
})
const shown = (t: Timeline) => t.clips.map((c) => [c.media, c.start, c.end])

test("clips follow each other, and overlap in transitions", () => {
  const placed = place([clip("a", 0, 2), clip("b", 0, 4, { transition: "fade", seconds: 1 }), clip("c", 0, 1, { transition: "wipe", seconds: 5 }), clip("d", 0, 1, { speed: 2 })])
  expect(placed.map((p) => [p.at, p.length, p.lead])).toEqual([[0, 2, 0], [1, 4, 1], [4.5, 1, 0.5], [5.5, 0.5, 0]])
  expect(total([])).toBe(0)
  expect([-1, 0, 1.5, 5.9].map((t) => indexAt(placed, t))).toEqual([-1, 0, 1, 3])
})

test("cutting, moving and trimming", () => {
  const two = split(timeline(clip("a", 1, 5, { speed: 2, transition: "fade" })), 0.5)!
  expect(shown(two)).toEqual([["v", 1, 2], ["v", 2, 5]])
  expect(two.clips.map((c) => c.transition)).toEqual(["fade", "cut"])
  expect(split(two, 0.02)).toBeNull()
  expect(split(timeline(), 1)).toBeNull()
  const three = timeline(clip("a", 0, 1), clip("b", 0, 1), clip("c", 0, 1))
  expect(move(three, "a", 2).clips.map((c) => c.id)).toEqual(["b", "c", "a"])
  expect(insert(three, clip("d", 0, 1), "a").clips.map((c) => c.id)).toEqual(["a", "d", "b", "c"])
  expect(remove(three, "b").clips).toHaveLength(2)
  expect(update(three, "b", { volume: 0 }).clips.map((c) => c.volume)).toEqual([1, 0, 1])
  const [copied, id] = duplicate(three, "a")
  expect(copied.clips[1].id).toBe(id)
  const item = video("v", 6)
  expect(trim(clip("a", 1, 5), "end", 9, item).end).toBe(6)
  expect(trim(clip("a", 1, 5), "start", -9, item).start).toBe(0)
  expect(trim(clip("a", 1, 5), "start", 9, item).start).toBe(4.9)
  expect(trim(clip("a", 0, 4), "end", 9, { ...item, kind: "image" }).end).toBe(13)
  expect(trim(clip("a", 0, 4), "start", 1, { ...item, kind: "image" })).toMatchObject({ start: 0, end: 3 })
})

test("titles and sounds", () => {
  const title = { id: "t", text: "Hello", at: 1, seconds: 3, position: "bottom", size: 8, colour: "#ffffff", style: "shadow" } as const
  expect(shiftTitle(title, "move", -5)).toMatchObject({ at: 0, seconds: 3 })
  expect(shiftTitle(title, "start", -5)).toMatchObject({ at: 0, seconds: 4 })
  expect(shiftTitle(title, "start", 1)).toMatchObject({ at: 2, seconds: 2 })
  expect(shiftTitle(title, "end", -9)).toMatchObject({ at: 1, seconds: 0.1 })
  const sound = { id: "s", media: "m", at: 5, start: 2, end: 10, volume: 1, fade_in: 0, fade_out: 0 }
  expect(shiftSound(sound, "move", 1, 12)).toMatchObject({ at: 6, start: 2, end: 10 })
  expect(shiftSound(sound, "start", -9, 12)).toMatchObject({ at: 3, start: 0, end: 10 })
  expect(shiftSound(sound, "end", 9, 12)).toMatchObject({ at: 5, start: 2, end: 12 })
  expect(lanes([{ at: 4, length: 2 }, { at: 0, length: 5 }, { at: 5, length: 1 }])).toEqual([1, 0, 0])
})

const media = [video("v", 20), video("c", 5, "v", 3), video("d", 2, "c", 1)]

test("where a changed video comes from", () => {
  expect(originOf(media, "d")).toEqual({ root: "v", offset: 4 })
  expect(originOf(media.slice(1), "d")).toEqual({ root: "c", offset: 1 }) // the first one was deleted
  expect(versions(media, clip("a", 4.5, 5.5)).map((m) => m.id)).toEqual(["v", "c", "d"])
  expect(versions(media, clip("a", 0, 5)).map((m) => m.id)).toEqual(["v"])
  expect(switchTo(media, clip("a", 4.5, 5.5), media[2])).toMatchObject({ media: "d", start: 0.5, end: 1.5 })
  expect(switchTo(media, clip("a", 0.5, 1.5, { media: "d" }), media[0])).toMatchObject({ media: "v", start: 4.5, end: 5.5 })
})

test("a changed video takes the place of the part it was made from", () => {
  const before = timeline(clip("x", 0, 2), clip("a", 1, 12, { transition: "fade", speed: 2 }))
  const after = putChanged(media, before, media[1])
  expect(shown(after)).toEqual([["v", 0, 2], ["v", 1, 3], ["c", 0, 5], ["v", 8, 12]])
  expect(after.clips.map((c) => c.transition)).toEqual(["cut", "fade", "cut", "cut"])
  expect(new Set(after.clips.map((c) => c.id)).size).toBe(4)
  // One that was made from that goes into it.
  expect(shown(putChanged(media, after, media[2]))).toEqual([["v", 0, 2], ["v", 1, 3], ["c", 0, 1], ["d", 0, 2], ["c", 3, 5], ["v", 8, 12]])
  expect(shown(putChanged(media, timeline(clip("a", 3, 8)), media[1]))).toEqual([["c", 0, 5]])
  expect(fits(media, timeline(clip("a", 9, 12)), media[1])).toBe(false)
  // The clip it was made for, if it is still there
  const twice = timeline(clip("a", 3, 8), clip("b", 3, 8))
  expect(shown(putChanged(media, twice, { ...media[1], change: { ...media[1].change!, clip: "b" } }))).toEqual([["v", 3, 8], ["c", 0, 5]])
  expect(shown(putChanged(media, twice, media[1]))).toEqual([["c", 0, 5], ["c", 0, 5]])
})

test("the part to change", () => {
  const [short, long] = place([clip("a", 1, 4), clip("b", 0, 20)])
  expect(partOf(short, null, 0, 5)).toEqual({ start: 1, seconds: 3 })
  expect(partOf(long, null, 13, 5)).toEqual({ start: 10, seconds: 5 })
  expect(partOf(long, null, 22, 5)).toEqual({ start: 15, seconds: 5 })
  expect(partOf(long, null, 0, 5)).toEqual({ start: 0, seconds: 5 })
  expect(partOf(long, { start: 18, seconds: 9 }, 0, 5)).toEqual({ start: 18, seconds: 2 })
})
