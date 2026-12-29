/** What is on a timeline, and what can be done with it. The service does the same sums for the finished video: see timeline.py. */
import { uid } from "@/lib/format"
import type { Item } from "./api"

/** A part of a file, in its own seconds */
type Part = { id: string; media: string; start: number; end: number }
export type Edge = "start" | "end"
export type Transition = "cut" | "fade" | "black" | "wipe" | "slide"
export type Clip = Part & { speed: number; volume: number; smooth: boolean; transition: Transition; seconds: number }
export type Title = { id: string; text: string; at: number; seconds: number; position: "top" | "middle" | "bottom"; size: number; colour: string; style: "shadow" | "box" | "plain" }
export type Sound = Part & { at: number; volume: number; fade_in: number; fade_out: number }
export type Shape = "auto" | "16:9" | "9:16" | "1:1" | "4:3" | "4:5"
export type Timeline = { clips: Clip[]; titles: Title[]; sounds: Sound[]; shape: Shape; fit: "contain" | "cover"; fps: 24 | 25 | 30 | 50 | 60 | null; ending: number }

/** ``at``: where a clip begins. ``lead``: how long it shares the picture with the one before. */
export type Placed = { clip: Clip; at: number; length: number; lead: number }

export const SHORTEST = 0.1
export const MOST_PICTURE_SECONDS = 600
export const lengthOf = (clip: Clip) => (clip.end - clip.start) / clip.speed
/** To a thousandth. Sums of decimals leave a trail of digits. */
export const round = (value: number) => Math.round(value * 1000) / 1000
export const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), Math.max(min, max))

export function place(clips: Clip[]): Placed[] {
  const placed: Placed[] = []
  for (const clip of clips) {
    const before = placed.at(-1)
    const length = lengthOf(clip)
    const lead = before && clip.transition !== "cut" ? Math.min(clip.seconds, length / 2, before.length / 2) : 0
    placed.push({ clip, length, lead, at: before ? before.at + before.length - lead : 0 })
  }
  return placed
}

export function total(clips: Clip[]): number {
  const last = place(clips).at(-1)
  return last ? last.at + last.length : 0
}

/** The clip at a time, the later one during a transition. -1 if there is none. */
export const indexAt = (placed: Placed[], time: number) => placed.findLastIndex((p) => p.at <= time + 1e-6)

/** Where a clip is in its own file at a time of the timeline. */
export const sourceTime = ({ clip, at }: Placed, time: number) => clip.start + (time - at) * clip.speed

// ------------------------------------------------------------------ clips

export const newClip = (item: Item): Clip => ({ id: uid(), media: item.id, start: 0, end: item.duration, speed: 1, volume: 1, smooth: false, transition: "cut", seconds: 0.5 })

/** ``after``: the id of a clip. Otherwise it goes to the end. */
export function insert(timeline: Timeline, clip: Clip, after?: string | null): Timeline {
  const i = timeline.clips.findIndex((c) => c.id === after)
  return { ...timeline, clips: timeline.clips.toSpliced(i < 0 ? timeline.clips.length : i + 1, 0, clip) }
}

/** ``to``: its place among the others */
export function move(timeline: Timeline, id: string, to: number): Timeline {
  const clip = timeline.clips.find((c) => c.id === id)
  return clip ? { ...timeline, clips: timeline.clips.filter((c) => c !== clip).toSpliced(to, 0, clip) } : timeline
}

/** Cuts the clip at a time in two. null if there is nothing to cut, or too little. */
export function split(timeline: Timeline, time: number): Timeline | null {
  const placed = place(timeline.clips)
  const i = indexAt(placed, time)
  const now = placed[i]
  if (!now || time - now.at < SHORTEST || now.at + now.length - time < SHORTEST) return null
  const at = round(sourceTime(now, time))
  return { ...timeline, clips: timeline.clips.toSpliced(i, 1, { ...now.clip, end: at }, { ...now.clip, id: uid(), start: at, transition: "cut" }) }
}

/** Moves the start or the end of a clip by some seconds of the timeline, as far as the file goes. */
export function trim(clip: Clip, edge: Edge, by: number, item: Item): Clip {
  const least = SHORTEST * clip.speed
  const most = item.kind === "image" ? MOST_PICTURE_SECONDS : item.duration
  if (edge === "end") return { ...clip, end: round(clamp(clip.end + by * clip.speed, clip.start + least, most)) }
  // A picture has no beginning: only its length counts.
  if (item.kind === "image") return { ...clip, start: 0, end: round(clamp(clip.end - clip.start - by * clip.speed, least, most)) }
  return { ...clip, start: round(clamp(clip.start + by * clip.speed, 0, clip.end - least)) }
}

/** Moves a title by some seconds, or only one of its ends. */
export function shiftTitle(title: Title, how: Edge | "move", by: number): Title {
  if (how === "end") return { ...title, seconds: round(Math.max(SHORTEST, title.seconds + by)) }
  if (how === "move") return { ...title, at: round(Math.max(0, title.at + by)) }
  const moved = clamp(by, -title.at, title.seconds - SHORTEST)
  return { ...title, at: round(title.at + moved), seconds: round(title.seconds - moved) }
}

/** The same for a sound. Its ends go as far as the file does: ``duration``. */
export function shiftSound(sound: Sound, how: Edge | "move", by: number, duration: number): Sound {
  if (how === "end") return { ...sound, end: round(clamp(sound.end + by, sound.start + SHORTEST, duration)) }
  if (how === "move") return { ...sound, at: round(Math.max(0, sound.at + by)) }
  const moved = clamp(by, -Math.min(sound.at, sound.start), sound.end - sound.start - SHORTEST)
  return { ...sound, at: round(sound.at + moved), start: round(sound.start + moved) }
}

/** In which row each goes, so that none covers another. */
export function lanes(spans: { at: number; length: number }[]): number[] {
  const rows: number[] = [] // where each ends
  const lane: number[] = []
  for (const i of spans.map((_, i) => i).sort((a, b) => spans[a].at - spans[b].at)) {
    const free = rows.findIndex((end) => end <= spans[i].at + 1e-6)
    lane[i] = free < 0 ? rows.length : free
    rows[lane[i]] = spans[i].at + spans[i].length
  }
  return lane
}

/** Changes the thing with an id, whatever it is. */
export function update(timeline: Timeline, id: string, change: Partial<Clip> | Partial<Title> | Partial<Sound>): Timeline {
  const among = <T extends { id: string }>(things: T[]) => things.map((x) => (x.id === id ? { ...x, ...change } : x))
  return { ...timeline, clips: among(timeline.clips), titles: among(timeline.titles), sounds: among(timeline.sounds) }
}

export function remove(timeline: Timeline, id: string): Timeline {
  const without = <T extends { id: string }>(things: T[]) => things.filter((x) => x.id !== id)
  return { ...timeline, clips: without(timeline.clips), titles: without(timeline.titles), sounds: without(timeline.sounds) }
}

/** The copy comes right after it. Returns its id too. */
export function duplicate(timeline: Timeline, id: string): [Timeline, string] {
  const copy = uid()
  const after = <T extends { id: string }>(things: T[], change: (thing: T) => Partial<T>) => things.flatMap((x) => (x.id === id ? [x, { ...x, id: copy, ...change(x) }] : [x]))
  return [
    {
      ...timeline,
      clips: after(timeline.clips, () => ({ transition: "cut" as const })),
      titles: after(timeline.titles, (t) => ({ at: round(t.at + t.seconds) })),
      sounds: after(timeline.sounds, (s) => ({ at: round(s.at + s.end - s.start) })),
    },
    copy,
  ]
}

// ------------------------------------------------------------------ changed videos

/** The video that one was made from in the end, and where it begins there. */
export function originOf(media: Item[], id: string): { root: string; offset: number } {
  let offset = 0
  let item = media.find((m) => m.id === id)
  while (item?.change) {
    const source = media.find((m) => m.id === item!.change!.source)
    if (!source) break
    offset += item.change.start
    item = source
  }
  return { root: item?.id ?? id, offset }
}

const SLACK = 0.07 // about a frame of the model's

/** The original and the changed videos that show all of what a clip shows, the original first. */
export function versions(media: Item[], clip: Clip): Item[] {
  const { root, offset } = originOf(media, clip.media)
  return media.filter((m) => {
    if (m.kind !== "video") return false
    const its = originOf(media, m.id)
    return its.root === root && its.offset <= clip.start + offset + SLACK && its.offset + m.duration >= clip.end + offset - SLACK
  })
}

/** The same moments of another version. */
export function switchTo(media: Item[], clip: Clip, version: Item): Clip {
  const by = originOf(media, clip.media).offset - originOf(media, version.id).offset
  const start = clamp(clip.start + by, 0, version.duration - SHORTEST)
  return { ...clip, media: version.id, start: round(start), end: round(clamp(clip.end + by, start + SHORTEST / 2, version.duration)) }
}

/** Where a changed video belongs: the clips that show some of the same moments. */
function places(media: Item[], clips: Clip[], changed: Item): { clip: Clip; from: number; to: number }[] {
  const { root, offset } = originOf(media, changed.id)
  const found = clips.flatMap((clip) => {
    const its = originOf(media, clip.media)
    if (its.root !== root || clip.media === changed.id) return []
    const from = Math.max(clip.start, offset - its.offset)
    const to = Math.min(clip.end, offset + changed.duration - its.offset)
    return to - from > SLACK ? [{ clip, from, to }] : []
  })
  const meant = found.find((f) => f.clip.id === changed.change?.clip)
  return meant ? [meant] : found
}

export const fits = (media: Item[], timeline: Timeline, changed: Item) => places(media, timeline.clips, changed).length > 0

/** Puts a changed video in the place of what it was made from. What the clip shows before and after that part stays as it is. */
export function putChanged(media: Item[], timeline: Timeline, changed: Item): Timeline {
  const found = places(media, timeline.clips, changed)
  const clips = timeline.clips.flatMap((clip) => {
    const place = found.find((f) => f.clip === clip)
    if (!place) return [clip]
    const pieces = [
      { ...clip, end: round(place.from) },
      switchTo(media, { ...clip, start: place.from, end: place.to }, changed),
      { ...clip, start: round(place.to) },
    ].filter((p, i) => i === 1 || p.end - p.start > SLACK) // less than that is only a rest from rounding
    return pieces.map((p, i) => (i ? { ...p, id: uid(), transition: "cut" as const } : p))
  })
  return { ...timeline, clips }
}

/** The clip whose part is to be changed: the chosen one, or the one that is seen. */
export const clipAt = (placed: Placed[], selected: string | null, time: number): Placed | undefined => placed.find((p) => p.clip.id === selected) ?? placed[indexAt(placed, time)]

/** The part of a clip that is to be changed, in seconds of its file: what was chosen, or as much as goes from ``time`` on. */
export function partOf(placed: Placed, chosen: { start: number; seconds: number } | null, time: number, most: number): { start: number; seconds: number } {
  const { clip } = placed
  const all = clip.end - clip.start
  if (chosen) {
    const start = clamp(chosen.start, clip.start, clip.end - SHORTEST)
    return { start: round(start), seconds: round(clamp(chosen.seconds, SHORTEST, Math.min(most, clip.end - start))) }
  }
  if (all <= most) return { start: clip.start, seconds: round(all) }
  const here = time >= placed.at && time < placed.at + placed.length ? sourceTime(placed, time) : clip.start
  const start = Math.min(here, clip.end - most) // all of what can be changed at once
  return { start: round(start), seconds: round(most) }
}
