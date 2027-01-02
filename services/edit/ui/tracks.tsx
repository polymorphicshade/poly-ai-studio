import { cn } from "cn"
import { ArrowLeftRight, Copy, Music, Redo2, Scissors, Trash2, Type, Undo2, VolumeX, WandSparkles, ZoomIn, ZoomOut } from "lucide-react"
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { uid } from "@/lib/format"
import { useLatest, useVisible } from "@/lib/hooks"
import { type Item, lookUrl } from "./api"
import { type Clock, stamp } from "./clock"
import type { Shared } from "./project"
import { clamp, duplicate, type Edge, lanes, move, type Placed, place, remove, shiftSound, shiftTitle, type Sound, sourceTime, split, type Title, trim, update } from "./timeline"

const RULER = 24
const CLIPS = 54 // as high as the pictures of the service
const TITLE = 24
const SOUND = 32
const GAP = 4
const ZOOM = { min: 0.5, max: 300 } // pixels per second
const STEPS = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600]
/** Something that is moved: how far, and between which clips it would go. */
type Moving = { id: string; by: number; to: number }

/** Follows the pointer from where it was pressed, also outside of the element. ``moved`` is false for a click. */
function drag(e: React.PointerEvent<HTMLElement>, onMove: (dx: number) => void, onEnd?: (moved: boolean, dropped: boolean) => void) {
  if (e.button) return
  e.stopPropagation()
  const element = e.currentTarget
  const from = e.clientX
  let moved = false
  element.setPointerCapture(e.pointerId)
  const go = (now: PointerEvent) => {
    const dx = now.clientX - from
    moved ||= Math.abs(dx) > 3
    if (moved) onMove(dx)
  }
  const stop = (now: PointerEvent) => {
    element.removeEventListener("pointermove", go)
    element.removeEventListener("pointerup", stop)
    element.removeEventListener("pointercancel", stop)
    onEnd?.(moved, now.type === "pointerup")
  }
  element.addEventListener("pointermove", go)
  element.addEventListener("pointerup", stop)
  element.addEventListener("pointercancel", stop)
}

export function Tracks({ project, timeline, editor, clock, selected, select, mark }: Shared & { /** Something on top of the clips, for a number of pixels per second */ mark: ((scale: number) => React.ReactNode) | null }) {
  const { edit, undo, redo, steps } = editor
  const placed = useMemo(() => place(timeline.clips), [timeline.clips])
  const items = useMemo(() => new Map(project.media.map((m) => [m.id, m])), [project.media])
  const last = placed.at(-1)
  const whole = last ? last.at + last.length : 0
  const content = Math.max(whole, ...timeline.titles.map((t) => t.at + t.seconds), ...timeline.sounds.map((s) => s.at + s.end - s.start))
  const scroller = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  const [zoom, setZoom] = useState<number | null>(null) // null: all of it is seen
  const [held, setHeld] = useState<number | null>(null) // while something is dragged, the scale stays
  const [width, setWidth] = useState(800)
  const [left, setLeft] = useState(0) // where it is scrolled to, roughly. Only what is seen is drawn
  const [moving, setMoving] = useState<Moving | null>(null)
  const anchor = useRef<number | null>(null)
  const scale = held ?? zoom ?? clamp((width - 40) / Math.max(whole || content, 4), ZOOM.min, 150)
  const seen = { from: left - 500, to: left + width + 900 }
  const visible = useVisible()

  useEffect(() => {
    const element = scroller.current!
    const observer = new ResizeObserver(() => setWidth(element.clientWidth || 800))
    observer.observe(element)
    return () => observer.disconnect()
  }, [])

  /** Around the playhead, which stays where it is on the screen. */
  const zoomBy = (factor: number) => {
    anchor.current = clamp(clock.time * scale - scroller.current!.scrollLeft, 0, width)
    setZoom(clamp(scale * factor, ZOOM.min, ZOOM.max))
  }
  useLayoutEffect(() => {
    if (anchor.current != null) scroller.current!.scrollLeft = clock.time * scale - anchor.current
    anchor.current = null
  }, [scale, clock])

  const cut = () => {
    const next = split(timeline, clock.time)
    if (next) edit(() => next)
    else toast.info("Move the line to where a clip is to be cut")
  }
  const takeOff = () => {
    if (!selected) return
    edit((t) => remove(t, selected))
    select(null)
  }
  const copy = () => {
    if (!selected) return
    const [next, id] = duplicate(timeline, selected)
    edit(() => next)
    select(id)
  }
  const addTitle = () => {
    const title: Title = { id: uid(), text: "Title", at: Math.round(clamp(clock.time, 0, Math.max(0, whole - 1)) * 1000) / 1000, seconds: 3, position: "bottom", size: 8, colour: "#ffffff", style: "shadow" }
    edit((t) => ({ ...t, titles: [...t.titles, title] }))
    select(title.id)
  }

  const step = (by: number) => {
    clock.play(false)
    clock.set(clamp(clock.time + by, 0, whole))
  }
  const keys = useLatest((e: KeyboardEvent) => {
    const at = e.target instanceof HTMLElement ? e.target : null
    if (document.querySelector("[role=dialog], [role=alertdialog], [role=menu], [role=listbox]") || at?.closest("input, textarea, select, video, [contenteditable=true], [role=slider], [role=combobox]")) return
    const key = e.key.toLowerCase()
    const frame = 1 / (project.canvas.fps || 25)
    let work: (() => void) | undefined
    if (e.ctrlKey || e.metaKey) {
      if (key === "z") work = e.shiftKey ? redo : undo
      if (key === "y") work = redo
      if (key === "d") work = copy
    } else if (!e.altKey) {
      if (key === " " && !at?.closest("button:not([data-item]), a, summary")) work = () => clock.toggle(whole)
      if (key === "s") work = cut
      if (key === "delete" || key === "backspace") work = takeOff
      if (key === "arrowleft") work = () => step(e.shiftKey ? -1 : -frame)
      if (key === "arrowright") work = () => step(e.shiftKey ? 1 : frame)
      if (key === "home") work = () => step(-whole)
      if (key === "end") work = () => step(whole)
    }
    if (!work) return
    e.preventDefault()
    work()
  })
  useEffect(() => {
    if (!visible) return
    const press = (e: KeyboardEvent) => keys.current(e)
    addEventListener("keydown", press)
    return () => removeEventListener("keydown", press)
  }, [visible, keys])
  const wheel = useLatest((e: WheelEvent) => {
    if (!e.ctrlKey) return
    e.preventDefault() // the browser would make the whole page larger
    zoomBy(e.deltaY < 0 ? 1.2 : 1 / 1.2)
  })
  useEffect(() => {
    const element = scroller.current!
    const turn = (e: WheelEvent) => wheel.current(e)
    element.addEventListener("wheel", turn, { passive: false })
    return () => element.removeEventListener("wheel", turn)
  }, [wheel])

  const scrub = (e: React.PointerEvent<HTMLElement>) => {
    const from = e.clientX
    const seek = (x: number) => clock.set(clamp((x - inner.current!.getBoundingClientRect().left) / scale, 0, whole))
    seek(from)
    drag(e, (dx) => seek(from + dx))
  }

  /** Lets one of some moments stick to the edges of clips and to the playhead, when it comes near to them. */
  const snap = (moments: number[], by: number) => {
    let best = by
    let least = 8 / scale
    for (const guide of [0, clock.time, whole, ...placed.map((p) => p.at)])
      for (const moment of moments) {
        const off = guide - moment - by
        if (Math.abs(off) < least) {
          least = Math.abs(off)
          best = by + off
        }
      }
    return best
  }

  const pressClip = (e: React.PointerEvent<HTMLElement>, p: Placed) => {
    const x = e.clientX - inner.current!.getBoundingClientRect().left
    const others = placed.filter((o) => o !== p)
    const targetOf = (dx: number) => others.filter((o) => (o.at + o.length / 2) * scale < (p.at + p.length / 2) * scale + dx).length
    let to = placed.indexOf(p)
    drag(e, (dx) => {
      to = targetOf(dx)
      setMoving({ id: p.clip.id, by: dx, to })
    }, (moved, dropped) => {
      setMoving(null)
      if (!moved) clock.set(clamp(x / scale, p.at, p.at + p.length - 0.001))
      else if (dropped && to !== placed.indexOf(p)) edit((t) => move(t, p.clip.id, to))
      if (dropped) select(p.clip.id)
    })
  }
  const trimClip = (e: React.PointerEvent<HTMLElement>, p: Placed, item: Item, edge: Edge) => {
    const what = `trim ${uid()}`
    select(p.clip.id)
    clock.play(false)
    setHeld(scale)
    drag(e, (dx) => {
      const clip = trim(p.clip, edge, dx / scale, item)
      edit((t) => update(t, clip.id, { start: clip.start, end: clip.end }), what)
      clock.set(edge === "start" ? p.at + p.lead : p.at + (clip.end - clip.start) / clip.speed - 0.04) // the picture at the cut is seen
    }, () => setHeld(null))
  }
  const pressOther = <T extends Title | Sound>(e: React.PointerEvent<HTMLElement>, thing: T, how: Edge | "move", length: number, shift: (by: number) => T) => {
    const what = `${how} ${uid()}`
    const moments = how === "move" ? [thing.at, thing.at + length] : [how === "start" ? thing.at : thing.at + length]
    select(thing.id)
    setHeld(scale)
    drag(e, (dx) => edit((t) => update(t, thing.id, shift(snap(moments, dx / scale))), what), (moved) => {
      setHeld(null)
      if (!moved && "text" in thing && (clock.time < thing.at || clock.time > thing.at + length)) clock.set(Math.min(whole, thing.at + length / 2))
    })
  }

  const titleLanes = lanes(timeline.titles.map((t) => ({ at: t.at, length: t.seconds })))
  const soundLanes = lanes(timeline.sounds.map((s) => ({ at: s.at, length: s.end - s.start })))
  const titlesHeight = (Math.max(-1, ...titleLanes) + 1) * (TITLE + GAP)
  const soundsHeight = (Math.max(-1, ...soundLanes) + 1) * (SOUND + GAP)
  const clipsTop = RULER + GAP + titlesHeight
  const soundsTop = clipsTop + CLIPS + GAP * 2
  const others = moving && placed.filter((p) => p.clip.id !== moving.id)
  const gap = moving && others && (moving.to ? others[moving.to - 1].at + others[moving.to - 1].length : 0)

  return (
    <section aria-label="Timeline" className="border-t">
      <div className="flex flex-wrap items-center gap-0.5 px-2 py-1">
        <Tool icon={Undo2} label="Undo (Ctrl+Z)" disabled={!steps.undo} onClick={undo} />
        <Tool icon={Redo2} label="Redo (Ctrl+Shift+Z)" disabled={!steps.redo} onClick={redo} />
        <span className="bg-border mx-1 h-5 w-px" />
        <Tool icon={Scissors} label="Cut the clip at the line (S)" disabled={!placed.length} onClick={cut} />
        <Tool icon={Copy} label="Duplicate (Ctrl+D)" disabled={!selected} onClick={copy} />
        <Tool icon={Trash2} label="Take it off the timeline (Delete)" disabled={!selected} onClick={takeOff} />
        <span className="bg-border mx-1 h-5 w-px" />
        <Button type="button" variant="ghost" size="sm" disabled={!placed.length} title="Text on the picture, from the line on" onClick={addTitle}>
          <Type /> Add a title
        </Button>
        <span className="flex-1" />
        <Tool icon={ZoomOut} label="Show more of it (Ctrl+wheel)" onClick={() => zoomBy(1 / 1.5)} />
        <Tool icon={ZoomIn} label="Show it larger (Ctrl+wheel)" onClick={() => zoomBy(1.5)} />
        <Button type="button" variant="ghost" size="sm" disabled={zoom === null} title="Show all of it" onClick={() => setZoom(null)}>
          All
        </Button>
      </div>
      {/* biome-ignore lint: with the keyboard, the arrow keys move the playhead */}
      <div ref={scroller} className="bg-muted/40 max-h-72 overflow-auto pb-2 select-none" onScroll={(e) => setLeft(Math.floor(e.currentTarget.scrollLeft / 400) * 400)} onPointerDown={(e) => e.target === e.currentTarget && select(null)}>
        <div className="mx-3">
          <div ref={inner} className="relative" style={{ width: Math.max(width - 24, content * scale + 40), height: soundsTop + Math.max(soundsHeight, GAP) }}>
            {/* biome-ignore lint: see above */}
            <div className="absolute inset-0" onPointerDown={(e) => { select(null); scrub(e) }} />
            <Ruler scale={scale} from={seen.from} to={Math.min(seen.to, Math.max(width, content * scale + 40))} onPointerDown={scrub} />

            {timeline.titles.map((title, i) => (
              <Bar
                key={title.id}
                className="border-violet-500/50 bg-violet-500/25"
                label={title.text || "Title"}
                style={{ left: title.at * scale, width: title.seconds * scale, top: RULER + GAP + titleLanes[i] * (TITLE + GAP), height: TITLE }}
                selected={selected === title.id}
                onSelect={() => select(title.id)}
                onPress={(e, how) => pressOther(e, title, how, title.seconds, (by) => shiftTitle(title, how, by))}
              >
                <Type className="size-3 shrink-0" /> {title.text}
              </Bar>
            ))}

            {placed.map((p, i) => {
              const item = items.get(p.clip.media)
              const x = p.at * scale
              const long = p.length * scale
              if (x > seen.to || x + long < seen.from) return null
              const { clip } = p
              return (
                <Bar
                  key={clip.id}
                  className={cn("bg-secondary border-border", moving?.id === clip.id && "z-20 opacity-80 shadow-lg")}
                  label={`Clip ${i + 1}: ${item?.name ?? "missing"}`}
                  style={{ left: x, width: long, top: clipsTop, height: CLIPS, transform: moving?.id === clip.id ? `translateX(${moving.by}px)` : undefined }}
                  selected={selected === clip.id}
                  onSelect={() => {
                    select(clip.id)
                    clock.set(p.at + p.lead)
                  }}
                  onPress={(e, how) => (how === "move" ? pressClip(e, p) : item && trimClip(e, p, item, how))}
                  back={
                    <>
                      {item && <Strip project={project.id} item={item} p={p} scale={scale} from={seen.from} to={seen.to} />}
                      {p.lead > 0 && <span className="absolute inset-y-0 left-0 bg-linear-to-r from-black/70 to-transparent" style={{ width: Math.max(6, p.lead * scale) }} />}
                    </>
                  }
                >
                  <span className="flex min-w-0 items-center gap-1 self-start rounded bg-black/60 px-1 text-[0.6875rem] text-white">
                    {item?.change && <WandSparkles className="size-3 shrink-0" />}
                    {clip.volume === 0 && item?.audio && <VolumeX className="size-3 shrink-0" />}
                    {clip.speed !== 1 && <span className="shrink-0">{clip.speed}×</span>}
                    <span className="truncate">{item?.name ?? "Missing"}</span>
                  </span>
                </Bar>
              )
            })}
            {mark && !moving && !!placed.length && <div className="pointer-events-none absolute inset-x-0 z-10" style={{ top: clipsTop, height: CLIPS }}>{mark(scale)}</div>}
            {gap != null && moving && <span className="bg-primary pointer-events-none absolute z-30 w-1 rounded" style={{ left: gap * scale - 2, top: clipsTop - 4, height: CLIPS + 8 }} />}

            {timeline.sounds.map((sound, i) => {
              const item = items.get(sound.media)
              const long = (sound.end - sound.start) * scale
              return (
                <Bar
                  key={sound.id}
                  className="border-emerald-500/50 bg-emerald-500/20"
                  label={`Sound: ${item?.name ?? "missing"}`}
                  style={{ left: sound.at * scale, width: long, top: soundsTop + soundLanes[i] * (SOUND + GAP), height: SOUND }}
                  selected={selected === sound.id}
                  onSelect={() => select(sound.id)}
                  onPress={(e, how) => pressOther(e, sound, how, sound.end - sound.start, (by) => shiftSound(sound, how, by, item?.duration ?? sound.end))}
                  back={item?.kind === "audio" && <span className="absolute inset-0 opacity-70" style={{ backgroundImage: `url(${lookUrl(project.id, item.id)})`, backgroundRepeat: "no-repeat", backgroundSize: `${item.duration * scale}px 100%`, backgroundPosition: `${-sound.start * scale}px 0` }} />}
                >
                  <Music className="size-3 shrink-0" /> <span className="truncate">{item?.name ?? "Missing"}</span>
                </Bar>
              )
            })}
            <Playhead clock={clock} scale={scale} scroller={scroller} />
          </div>
        </div>
      </div>
    </section>
  )
}

function Tool({ icon: Icon, label, ...props }: { icon: React.ComponentType; label: string } & React.ComponentProps<typeof Button>) {
  return (
    <Button type="button" variant="ghost" size="icon" className="size-8" aria-label={label} title={label} {...props}>
      <Icon />
    </Button>
  )
}

/** Something on the timeline: it can be moved, and has an end to pull at on either side. */
function Bar({ label, className, style, selected, onSelect, onPress, back, children }: { label: string; className?: string; style: React.CSSProperties; selected: boolean; onSelect: () => void; onPress: (e: React.PointerEvent<HTMLElement>, how: Edge | "move") => void; back?: React.ReactNode; children: React.ReactNode }) {
  const wide = Number(style.width) >= 24 // otherwise there would be nothing left to take it by
  const handle = (edge: Edge) => (
    // biome-ignore lint: with the keyboard, there are number fields
    <span className={cn("absolute inset-y-0 z-10 w-2 cursor-ew-resize touch-none pointer-coarse:w-4", edge === "start" ? "left-0" : "right-0", selected && "bg-primary")} onPointerDown={(e) => onPress(e, edge)} />
  )
  return (
    <div className={cn("absolute overflow-hidden rounded-md border", selected && "ring-primary z-10 ring-2", className)} style={style}>
      {back}
      <button type="button" data-item title={label} aria-label={label} aria-pressed={selected} className={cn("relative flex size-full min-w-0 cursor-grab items-center gap-1 overflow-hidden text-left text-xs whitespace-nowrap outline-none active:cursor-grabbing", selected && "touch-none", wide ? "px-2.5 py-1" : "px-0.5")} onPointerDown={(e) => onPress(e, "move")} onKeyUp={(e) => e.key === " " && e.preventDefault() /* it plays the video, and is no click */} onClick={(e) => e.detail === 0 && onSelect()}>
        {children}
      </button>
      {(wide || selected) && handle("start")}
      {(wide || selected) && handle("end")}
    </div>
  )
}

/** Pictures of what the clip shows at each place. Only where it is seen. */
function Strip({ project, item, p, scale, from, to }: { project: string; item: Item; p: Placed; scale: number; from: number; to: number }) {
  const picture = `url(${lookUrl(project, item.id)})`
  if (item.kind === "image") return <span className="absolute inset-0" style={{ backgroundImage: picture, backgroundSize: "auto 100%", backgroundRepeat: "repeat-x" }} />
  const each = Math.max(12, (CLIPS * (item.width ?? 16)) / (item.height ?? 9))
  const x = p.at * scale
  const first = Math.max(0, Math.floor((from - x) / each))
  const last = Math.min(Math.ceil((p.length * scale) / each), Math.ceil((to - x) / each))
  return Array.from({ length: Math.max(0, last - first) }, (_, i) => {
    const place = (first + i) * each
    const number = clamp(Math.floor((sourceTime(p, p.at + place / scale) / item.duration) * item.pictures), 0, item.pictures - 1)
    return <span key={first + i} className="absolute inset-y-0" style={{ left: place, width: each, backgroundImage: picture, backgroundRepeat: "no-repeat", backgroundSize: `${item.pictures * each}px 100%`, backgroundPosition: `${-number * each}px 0` }} />
  })
}

function Ruler({ scale, from, to, onPointerDown }: { scale: number; from: number; to: number; onPointerDown: (e: React.PointerEvent<HTMLElement>) => void }) {
  const step = STEPS.find((s) => s * scale >= 64) ?? 7200
  const first = Math.max(0, Math.floor(from / scale / step))
  return (
    // biome-ignore lint: with the keyboard, the arrow keys do this
    <div className="absolute inset-x-0 top-0 cursor-ew-resize touch-none border-b" style={{ height: RULER }} onPointerDown={onPointerDown}>
      {Array.from({ length: Math.max(0, Math.ceil(to / scale / step) - first) }, (_, i) => (
        <span key={first + i} className="text-muted-foreground pointer-events-none absolute inset-y-0 border-l pl-1 text-[0.6875rem] tabular-nums" style={{ left: (first + i) * step * scale }}>
          {stamp((first + i) * step, step < 1 ? 1 : 0)}
        </span>
      ))}
    </div>
  )
}

/** The line where the video is. It moves with every frame, so React doesn't draw it. */
function Playhead({ clock, scale, scroller }: { clock: Clock; scale: number; scroller: React.RefObject<HTMLDivElement | null> }) {
  const line = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    let before = clock.time
    const show = () => {
      const x = clock.time * scale
      if (line.current) line.current.style.transform = `translateX(${x}px)`
      const view = scroller.current
      // It stays in sight while the video plays, and when the keyboard moves it.
      if (view && clock.time !== before && (x > view.scrollLeft + view.clientWidth - 30 || x < view.scrollLeft)) view.scrollLeft = Math.max(0, x - (clock.playing ? 60 : view.clientWidth / 2))
      before = clock.time
    }
    show()
    return clock.subscribe(show)
  }, [clock, scale, scroller])
  return (
    <div ref={line} className="pointer-events-none absolute inset-y-0 left-0 z-20">
      <div className="bg-destructive absolute inset-y-0 -left-px w-0.5" />
      <ArrowLeftRight className="bg-destructive absolute top-0.5 -left-2 size-4 rounded-full p-0.5 text-white" />
    </div>
  )
}
