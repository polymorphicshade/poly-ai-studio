import { cn } from "cn"
import { Clapperboard, Pause, Play, SkipBack, Volume2, VolumeX } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { Button } from "@/components/ui/button"
import { useLatest, useStored, useVisible } from "@/lib/hooks"
import { type Item, mediaUrl, type Project, titleUrl } from "./api"
import { type Clock, stamp, useClock } from "./clock"
import { clamp, indexAt, type Placed, place, sourceTime, type Timeline } from "./timeline"

const TITLE_FADE = 0.3

/** How a clip looks while it comes, from 0 to 1, or while the next one takes its place. */
function look(placed: Placed[], i: number, time: number): React.CSSProperties {
  const now = placed[i]
  const next = placed[i + 1]
  const { clip, at, length, lead } = now
  const style = { opacity: 1, clipPath: "none", transform: "none" }
  if (time < at - 1e-6 || time >= at + length + (next ? 0 : 0.05)) return { ...style, opacity: 0 }
  if (i === 0 && clip.transition !== "cut") style.opacity = clamp((time - at) / Math.min(clip.seconds, length / 2), 0, 1)
  const comes = lead ? clamp((time - at) / lead, 0, 1) : 1
  if (comes < 1) {
    if (clip.transition === "fade") style.opacity = comes
    if (clip.transition === "black") style.opacity = clamp(comes * 2 - 1, 0, 1)
    if (clip.transition === "wipe") style.clipPath = `inset(0 0 0 ${(1 - comes) * 100}%)`
    if (clip.transition === "slide") style.transform = `translateX(${(1 - comes) * 100}%)`
  }
  const goes = next?.lead ? clamp((time - next.at) / next.lead, 0, 1) : 0
  if (goes > 0) {
    if (next.clip.transition === "black") style.opacity *= clamp(1 - goes * 2, 0, 1)
    if (next.clip.transition === "slide") style.transform = `translateX(${-goes * 100}%)`
  }
  return style
}

/** Brings a video or a sound to where it should be. Small differences are made up for with its speed, since jumping stutters. */
function follow(media: HTMLMediaElement, want: number, speed: number, playing: boolean): void {
  if (media.seeking || !media.readyState) return
  const off = want - media.currentTime
  if (Math.abs(off) > (playing ? 0.3 : 0.015)) media.currentTime = clamp(want, 0, (media.duration || want) - 0.001)
  const rate = clamp(speed * (playing && Math.abs(off) > 0.04 ? 1 + clamp(off, -0.1, 0.1) : 1), 0.0625, 16)
  if (Math.abs(media.playbackRate - rate) > 0.001) media.playbackRate = rate
  if (playing && media.paused) media.play().catch(() => {})
  if (!playing && !media.paused) media.pause()
}

/** Plays the timeline. It is close to the finished video, but no copy of it: the browser plays the files as they are. */
export function Player({ project, timeline, clock }: { project: Project; timeline: Timeline; clock: Clock }) {
  const placed = useMemo(() => place(timeline.clips), [timeline.clips])
  const items = useMemo(() => new Map(project.media.map((m) => [m.id, m])), [project.media])
  const length = placed.length ? placed.at(-1)!.at + placed.at(-1)!.length : 0
  const [muted, setMuted] = useStored("edit.muted", false)
  const playing = useClock(clock, (c) => c.playing)
  // Only the clips around it are there: browsers don't play hundreds of videos.
  const near = useClock(clock, (c) => Math.max(0, indexAt(placed, c.time)))
  const elements = useRef(new Map<string, HTMLElement>())
  const black = useRef<HTMLDivElement>(null)
  const visible = useVisible()
  const latest = useLatest({ placed, timeline, items, length, muted })
  const { width, height } = project.canvas

  useEffect(() => {
    if (!visible) return
    let frame = 0
    let before = performance.now()
    const tick = (now: number) => {
      const { placed, timeline, items, length, muted } = latest.current
      const passed = Math.min(0.1, (now - before) / 1000)
      before = now
      const get = (id: string) => elements.current.get(id)
      let time = clock.time
      if (time > length) clock.set((time = length))
      if (clock.playing) {
        // It waits for videos that aren't there yet.
        const ready = placed.every(({ clip, at, length }) => {
          if (time < at || time >= at + length) return true
          const video = get(clip.id)
          return !(video instanceof HTMLVideoElement) || (video.readyState >= 3 && !video.seeking) || !!video.error
        })
        if (ready) time += passed
        if (time >= length) {
          time = length
          clock.play(false)
        }
        clock.set(time)
      }
      placed.forEach((p, i) => {
        const element = get(p.clip.id)
        if (!element) return
        const style = look(placed, i, time)
        Object.assign(element.style, style)
        if (!(element instanceof HTMLVideoElement)) return
        const active = time >= p.at && time < p.at + p.length
        // The next one waits at its beginning, and the last picture stays at the end.
        const inside = clamp(sourceTime(p, time), p.clip.start, Math.max(p.clip.start, p.clip.end - 0.03))
        follow(element, inside, p.clip.speed, clock.playing && active)
        element.muted = muted || !items.get(p.clip.media)?.audio
        const next = placed[i + 1]
        const comes = p.lead ? clamp((time - p.at) / p.lead, 0, 1) : 1
        const goes = next?.lead ? clamp((time - next.at) / next.lead, 0, 1) : 0
        element.volume = clamp(p.clip.volume * comes * (1 - goes), 0, 1)
      })
      for (const title of timeline.titles) {
        const element = get(title.id)
        if (!element) continue
        const at = time - title.at
        const fade = Math.min(TITLE_FADE, title.seconds / 3)
        element.style.opacity = String(at < 0 || at > title.seconds ? 0 : clamp(Math.min(at, title.seconds - at) / fade, 0, 1))
      }
      for (const sound of timeline.sounds) {
        const element = get(sound.id)
        if (!(element instanceof HTMLMediaElement)) continue
        const at = time - sound.at
        const lasts = sound.end - sound.start
        const active = at >= 0 && at < lasts && time < length
        follow(element, sound.start + clamp(at, 0, lasts), 1, clock.playing && active)
        const loud = Math.min(sound.fade_in ? at / sound.fade_in : 1, sound.fade_out ? (Math.min(lasts, length - sound.at) - at) / sound.fade_out : 1, 1)
        element.muted = muted
        element.volume = clamp(sound.volume * Math.max(0, loud), 0, 1)
      }
      if (black.current) black.current.style.opacity = String(timeline.ending && length ? clamp(1 - (length - time) / Math.min(timeline.ending, placed.at(-1)?.length ?? 1), 0, 1) : 0)
      frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    const all = elements.current
    return () => {
      cancelAnimationFrame(frame)
      clock.play(false)
      for (const element of all.values()) if (element instanceof HTMLMediaElement) element.pause()
    }
  }, [visible, clock, latest])

  const keep = (id: string) => (element: HTMLElement | null) => {
    if (element) elements.current.set(id, element)
    else elements.current.delete(id)
  }
  const fit = (item: Item): React.CSSProperties => {
    const same = !!item.width && !!item.height && Math.abs(item.width / item.height / (width / height) - 1) < 0.025
    return { objectFit: same ? "fill" : timeline.fit }
  }
  const toggle = () => clock.toggle(length)

  return (
    <div className="flex h-full min-h-64 flex-col gap-2 p-3">
      <div className="grid min-h-0 flex-1 place-items-center" style={{ containerType: "size" }}>
        {placed.length ? (
          <div className="relative overflow-hidden rounded-md bg-black" style={{ aspectRatio: `${width} / ${height}`, width: `min(100cqw, ${(100 * width) / height}cqh)` }}>
            {placed.map(({ clip }, i) => {
              const item = items.get(clip.media)
              if (!item || i < near - 1 || i > near + 1) return null
              const url = mediaUrl(project.id, item.id)
              const props = { style: { ...fit(item), opacity: 0 }, className: "absolute inset-0 size-full" }
              return item.kind === "image" ? <img key={clip.id} ref={keep(clip.id)} src={url} alt="" {...props} /> : <video key={`${clip.id} ${item.id}`} ref={keep(clip.id)} src={url} preload="auto" playsInline {...props} />
            })}
            <div ref={black} className="absolute inset-0 bg-black opacity-0" />
            {timeline.titles.map((title) => title.text && <TitlePicture key={title.id} show={keep(title.id)} url={titleUrl(title, project.canvas)} text={title.text} />)}
            {timeline.sounds.map((sound) => (
              <audio key={sound.id} ref={keep(sound.id)} src={mediaUrl(project.id, sound.media)} preload="auto" />
            ))}
            <button type="button" aria-label={playing ? "Pause" : "Play"} className="absolute inset-0 size-full outline-none" onClick={toggle} />
          </div>
        ) : (
          <div className="text-muted-foreground max-w-sm space-y-3 text-center">
            <Clapperboard className="mx-auto size-8 opacity-50" />
            <p>Add a video under Files. Then cut it, put clips in order, and change any of them with words.</p>
          </div>
        )}
      </div>
      <div className="flex items-center justify-center gap-1.5">
        <Button type="button" variant="ghost" size="icon" aria-label="To the beginning" title="To the beginning (Home)" onClick={() => clock.set(0)}>
          <SkipBack />
        </Button>
        <Button type="button" size="icon" aria-label={playing ? "Pause" : "Play"} title={`${playing ? "Pause" : "Play"} (Space)`} disabled={!placed.length} onClick={toggle}>
          {playing ? <Pause /> : <Play />}
        </Button>
        <Button type="button" variant="ghost" size="icon" aria-label={muted ? "Sound on" : "Sound off"} title={muted ? "Sound on" : "Sound off"} aria-pressed={muted} onClick={() => setMuted(!muted)}>
          {muted ? <VolumeX /> : <Volume2 />}
        </Button>
        <Time clock={clock} length={length} />
      </div>
    </div>
  )
}

/** The service draws it. While someone types, not every letter is a new picture. */
function TitlePicture({ show, url, text }: { show: (element: HTMLElement | null) => void; url: string; text: string }) {
  const [src, setSrc] = useState(url)
  useEffect(() => {
    const timer = setTimeout(() => setSrc(url), 250)
    return () => clearTimeout(timer)
  }, [url])
  return <img ref={show} src={src} alt={text} className="pointer-events-none absolute inset-0 size-full" style={{ opacity: 0 }} />
}

function Time({ clock, length, className }: { clock: Clock; length: number; className?: string }) {
  const time = useClock(clock, (c) => stamp(c.time))
  return (
    <span className={cn("text-muted-foreground min-w-24 text-xs tabular-nums", className)}>
      {time} / {stamp(length)}
    </span>
  )
}
