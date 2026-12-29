import { cn } from "cn"
import { Check, ChevronRight, Download, FlaskConical, ImagePlus, Loader2, Sparkles, Trash2, WandSparkles } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { Facts } from "@/components/common"
import { Compare } from "@/components/compare"
import { confirm } from "@/components/dialogs"
import { Field, Hint, Notice, Row, Section, SeedField, Segmented, SwitchField, TextArea } from "@/components/fields"
import { FileArea } from "@/components/images"
import { Button } from "@/components/ui/button"
import { attempt, send } from "@/lib/api"
import { seconds } from "@/lib/format"
import { submitJob } from "@/lib/jobs"
import { type Item, lookUrl, mediaUrl, type Options, projectUrl, type QualityName } from "./api"
import { type Clock, useClock } from "./clock"
import { Look } from "./files"
import { Num, Slide } from "./inputs"
import { Work } from "./jobs"
import type { Shared } from "./project"
import { type Clip, clipAt, fits, insert, newClip, partOf, type Placed, place, round, SHORTEST, sourceTime, putChanged } from "./timeline"

export const DEFAULTS = {
  prompt: "",
  quality: "fast" as QualityName,
  size: 848 as 640 | 848,
  fps: 16 as 16 | 24,
  seed: null as number | null,
  steps: null as number | null,
  strength: 4,
  reference_strength: 4.5,
  refine: true,
}
export type How = typeof DEFAULTS
/** The part of a clip that someone chose, in seconds of its file. Otherwise it follows the playhead. */
export type Chosen = { clip: string; start: number; seconds: number } | null
export const MOST_PICTURES = 4

/** How many seconds can be changed at once. */
export const mostSeconds = (options: Options, how: How) => Math.floor((100 * options.most_frames) / how.fps) / 100

/** The clip that would be changed, and which part of it. */
export function useTarget(clock: Clock, placed: Placed[], selected: string | null, chosen: Chosen, most: number): { placed: Placed; start: number; seconds: number } | null {
  // As a text, since only a change of it is to draw the page again. In steps of a tenth, for the same reason.
  const key = useClock(clock, ({ time }) => {
    const at = clipAt(placed, selected, time)
    if (!at) return ""
    const part = partOf(at, chosen?.clip === at.clip.id ? chosen : null, Math.round(time * 10) / 10, most)
    return [at.clip.id, part.start, part.seconds].join(" ")
  })
  const [id, start, length] = key.split(" ")
  const found = placed.find((p) => p.clip.id === id)
  return found ? { placed: found, start: Number(start), seconds: Number(length) } : null
}

/** The part on the timeline. */
export function Mark({ scale, clock, clips, selected, chosen, most }: { scale: number; clock: Clock; clips: Clip[]; selected: string | null; chosen: Chosen; most: number }) {
  const target = useTarget(clock, place(clips), selected, chosen, most)
  if (!target) return null
  const { placed, start, seconds: length } = target
  const at = placed.at + (start - placed.clip.start) / placed.clip.speed
  return <span className="border-primary bg-primary/20 absolute inset-y-0 rounded border-2 border-dashed" style={{ left: at * scale, width: (length / placed.clip.speed) * scale }} />
}

export function ChangePanel({ project, timeline, editor, clock, selected, select, options, how, setHow, references, setReferences, chosen, setChosen, onPictures, adding }: Shared & {
  options: Options
  how: How
  setHow: (patch: Partial<How>) => void
  references: string[]
  setReferences: (ids: string[]) => void
  chosen: Chosen
  setChosen: (chosen: Chosen) => void
  onPictures: (files: File[]) => void
  adding: string | null
}) {
  const most = mostSeconds(options, how)
  const target = useTarget(clock, place(timeline.clips), selected, chosen, most)
  const [sending, setSending] = useState<"try" | "all" | "improve" | null>(null)
  const item = target && project.media.find((m) => m.id === target.placed.clip.media)
  const quality = options.qualities.find((q) => q.id === how.quality) ?? options.qualities[0]
  const used = references.filter((id) => project.media.some((m) => m.id === id))
  const clip = target?.placed.clip
  const ready = !!target && item?.kind === "video"

  const run = (what: typeof sending, work: () => Promise<unknown>) => async () => {
    setSending(what)
    await attempt(work)
    setSending(null)
  }
  const part = () => {
    if (!target || item?.kind !== "video") throw new Error("Put a video on the timeline first")
    if (!how.prompt.trim()) throw new Error("Say what is to be different")
    return { media: item.id, start: target.start, seconds: target.seconds, prompt: how.prompt.trim(), references: used }
  }
  const start = (trial: boolean) => run(trial ? "try" : "all", async () => {
    const body = { ...how, ...part(), trial, clip: clip!.id }
    await editor.flush()
    await submitJob(`${projectUrl(project.id)}/changes`, body, { label: trial ? "Try a change" : "Change a clip", text: body.prompt })
    await editor.refresh()
  })
  const improve = run("improve", async () => {
    const { prompt } = await send<{ prompt: string }>("POST", `${projectUrl(project.id)}/improve`, part())
    setHow({ prompt })
  })
  const choose = (change: { start?: number; seconds?: number }) => target && setChosen({ clip: clip!.id, start: target.start, seconds: target.seconds, ...change })
  const here = () => {
    if (!target) return
    const at = sourceTime(target.placed, clock.time)
    if (at < clip!.start || at > clip!.end - SHORTEST) return void toast.info("The line isn't on this clip")
    choose({ start: round(at), seconds: most })
  }
  const pictures = project.media.filter((m) => m.kind === "image")
  const changed = project.media.filter((m) => m.change).toReversed()

  return (
    <form
      className="space-y-5"
      onSubmit={(e) => {
        e.preventDefault()
        if (ready && !sending) void start(false)()
      }}
    >
      {!target ? (
        <Notice tone="info">Put a video on the timeline first, under Files. Then say here what is to be different in it.</Notice>
      ) : (
        item && (
          <div className="flex items-center gap-2 rounded-lg border p-2">
            <Look project={project.id} item={item} />
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-medium">{item.name}</p>
              <Hint>{selected === clip!.id ? "The selected clip" : "The clip that is seen"}</Hint>
            </div>
          </div>
        )
      )}
      {item?.kind === "image" && <Notice tone="info">Only videos can be changed here. For pictures, there is Qwen Image.</Notice>}
      <TextArea
        label="What is to be different"
        placeholder="Make it snow. The people and the street stay as they are."
        className="min-h-24"
        maxLength={4000}
        value={how.prompt}
        onChange={(prompt) => setHow({ prompt })}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) e.currentTarget.form?.requestSubmit()
        }}
        hint="In English it works best. Say what stays, too"
        action={
          options.qwen_chat && (
            <Button type="button" variant="ghost" size="sm" className="h-6 px-2 text-xs" disabled={!ready || !how.prompt.trim() || !!sending} title="Qwen Chat looks at the clip and says it in more detail" onClick={improve}>
              {sending === "improve" ? <Loader2 className="animate-spin" /> : <Sparkles />} Word it better
            </Button>
          )
        }
      />
      <Field label="Pictures to go by (optional)" hint={pictures.length ? `A person, a thing, clothes, a place or a style, up to ${MOST_PICTURES}. Click on those to use, and say what for: "the coat from picture 1"` : undefined}>
        <div className="grid grid-cols-[repeat(auto-fill,minmax(4rem,1fr))] gap-2">
          {pictures.map((picture) => {
            const number = used.indexOf(picture.id) + 1
            return (
              <button
                key={picture.id}
                type="button"
                title={picture.name}
                aria-label={picture.name}
                aria-pressed={!!number}
                disabled={!number && used.length >= MOST_PICTURES}
                className={cn("focus-visible:ring-ring/50 relative aspect-square overflow-hidden rounded-lg border outline-none focus-visible:ring-[3px]", number ? "ring-primary ring-2" : "opacity-60 hover:opacity-100 disabled:opacity-30")}
                onClick={() => setReferences(number ? used.filter((id) => id !== picture.id) : [...used, picture.id])}
              >
                <img src={lookUrl(project.id, picture.id)} alt="" className="size-full object-cover" />
                {!!number && <span className="bg-primary text-primary-foreground absolute bottom-1 left-1 rounded px-1.5 text-xs font-medium tabular-nums">{number}</span>}
              </button>
            )
          })}
          <FileArea multiple label="Add pictures" className="aspect-square p-1" onFiles={onPictures}>
            {adding ? <Loader2 className="size-5 animate-spin" /> : <ImagePlus className="size-5" />} Add
          </FileArea>
        </div>
      </Field>
      {ready && (
        <Field
          label="Which part"
          hint={`${clip!.end - clip!.start > most ? `Up to ${most} seconds at once. ` : ""}It is marked on the timeline. The rest of the clip stays as it is`}
          action={
            <div className="flex">
              {chosen?.clip === clip!.id && (
                <Button type="button" variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => setChosen(null)}>
                  Reset
                </Button>
              )}
              <Button type="button" variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={here}>
                From the line on
              </Button>
            </div>
          }
        >
          <Row>
            <Num label="From (seconds)" min={0} max={round(clip!.end - clip!.start - SHORTEST)} value={round(target.start - clip!.start)} onChange={(v) => choose({ start: round(clip!.start + v) })} />
            <Num label="For (seconds)" min={SHORTEST} max={round(Math.min(most, clip!.end - target.start))} value={target.seconds} onChange={(v) => choose({ seconds: v })} />
          </Row>
        </Field>
      )}
      <Field label="Quality" hint={quality.description}>
        <Segmented aria-label="Quality" value={how.quality} onChange={(v) => setHow({ quality: v, steps: null })} options={options.qualities.map((q) => ({ value: q.id, label: q.label }))} />
      </Field>
      {quality.download_gb > 0 && <Notice tone="info">{`The first time, ${quality.download_gb} GB are downloaded.`}</Notice>}
      <Section title="More settings">
        <Row>
          <Field label="Picture" hint={how.size === 640 ? "About half the time" : "More detail"}>
            <Segmented aria-label="Picture" value={String(how.size)} onChange={(v) => setHow({ size: Number(v) as How["size"] })} options={[{ value: "640", label: "640" }, { value: "848", label: "848" }]} />
          </Field>
          <Field label="Frames per second" hint={how.fps === 16 ? "What the model was made for" : "Smoother, but shorter parts"}>
            <Segmented aria-label="Frames per second" value={String(how.fps)} onChange={(v) => setHow({ fps: Number(v) as How["fps"] })} options={[{ value: "16", label: "16" }, { value: "24", label: "24" }]} />
          </Field>
        </Row>
        <SeedField value={how.seed} onChange={(seed) => setHow({ seed })} />
        <Slide label="Steps" min={1} max={60} step={1} value={how.steps ?? quality.steps} onChange={(steps) => setHow({ steps })} />
        {quality.guided && (
          <>
            <Slide label="How closely it follows the words" min={1} max={10} step={0.5} value={how.strength} onChange={(strength) => setHow({ strength })} />
            {used.length > 0 && <Slide label="How closely it follows the pictures" min={1} max={10} step={0.5} value={how.reference_strength} onChange={(reference_strength) => setHow({ reference_strength })} />}
            <SwitchField label="Better movement and light" hint="With I2VT, an addition to the model" checked={how.refine} onChange={(refine) => setHow({ refine })} />
          </>
        )}
      </Section>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" className="flex-1" disabled={!ready || !!sending} title="Ctrl+Enter">
          {sending === "all" ? <Loader2 className="animate-spin" /> : <WandSparkles />} Change it
        </Button>
        <Button type="button" variant="outline" disabled={!ready || !!sending} title={`Only the first ${options.trial_seconds} seconds of the part`} onClick={start(true)}>
          {sending === "try" ? <Loader2 className="animate-spin" /> : <FlaskConical />} Try {options.trial_seconds} seconds
        </Button>
      </div>
      <Work kind="change" editor={editor} />
      {!!changed.length && (
        <section className="space-y-2">
          <h2 className="font-medium">Changed videos</h2>
          <Results
            {...{ project, timeline, editor, clock, selected, select }}
            items={changed}
            onSettings={(item) => {
              const { change } = item
              if (!change) return
              const usual = options.qualities.find((q) => q.id === change.quality)?.steps
              setHow({ prompt: change.prompt, quality: change.quality, size: change.size, fps: change.fps, seed: change.seed, steps: change.steps === usual ? null : change.steps, strength: change.strength, reference_strength: change.reference_strength, refine: change.refine })
              setReferences(change.references.filter((id) => pictures.some((p) => p.id === id)))
              toast.success("The settings of that video are filled in")
            }}
          />
        </section>
      )}
    </form>
  )
}

function Results({ items, onSettings, ...shared }: Shared & { items: Item[]; onSettings: (item: Item) => void }) {
  const [open, setOpen] = useState<string | null | undefined>() // undefined: the newest
  const shown = open === undefined ? items[0].id : open
  return (
    <ul className="space-y-2">
      {items.map((item) => (
        <li key={item.id} className="bg-card rounded-lg border">
          <button type="button" aria-expanded={shown === item.id} className="focus-visible:ring-ring/50 flex w-full items-center gap-2 rounded-lg p-2 text-left outline-none focus-visible:ring-[3px]" onClick={() => setOpen(shown === item.id ? null : item.id)}>
            <Look project={shared.project.id} item={item} />
            <span className="line-clamp-2 min-w-0 flex-1 text-xs">{item.change!.prompt}</span>
            <ChevronRight className={cn("text-muted-foreground size-4 shrink-0 transition-transform", shown === item.id && "rotate-90")} />
          </button>
          {shown === item.id && <Result {...shared} item={item} onSettings={() => onSettings(item)} />}
        </li>
      ))}
    </ul>
  )
}

function Result({ project, timeline, editor, clock, select, item, onSettings }: Shared & { item: Item; onSettings: () => void }) {
  const change = item.change!
  const before = project.media.find((m) => m.id === change.source)
  const inUse = timeline.clips.some((c) => c.media === item.id)
  const placeable = fits(project.media, timeline, item)
  const use = () => {
    const next = placeable ? putChanged(project.media, timeline, item) : insert(timeline, newClip(item))
    editor.edit(() => next)
    const now = place(next.clips).find((p) => p.clip.media === item.id)
    if (!now) return
    select(now.clip.id)
    clock.play(false)
    clock.set(now.at + now.lead)
  }
  const remove = async () => {
    if (await confirm({ title: "Delete this video?", description: "This can't be undone. The video it was made from stays.", action: "Delete", destructive: true })) await attempt(() => editor.forget(item.id))
  }
  return (
    <div className="space-y-3 border-t p-2">
      {before ? <Compare after={mediaUrl(project.id, item.id)} before={mediaUrl(project.id, before.id)} start={change.start} length={change.seconds} /> : <video src={mediaUrl(project.id, item.id)} controls loop muted className="mx-auto max-h-64 rounded-md" />}
      <Facts items={[change.trial && "Tried", `${change.quality}, ${change.steps} steps`, seconds(item.duration), `${item.width} × ${item.height}`, `seed ${change.seed}`]} />
      <div className="flex flex-wrap items-center gap-1.5">
        <Button type="button" size="sm" disabled={inUse && !placeable} title={placeable ? "In the place of what it was made from. You can undo this" : inUse ? undefined : "What it was made from is no longer on the timeline"} onClick={use}>
          <Check /> {inUse && !placeable ? "On the timeline" : placeable ? "Use it" : "Add it to the end"}
        </Button>
        <Button type="button" variant="outline" size="sm" title="With the same seed, to change something about it" onClick={onSettings}>
          Use its settings
        </Button>
        <span className="flex-1" />
        <Button asChild variant="ghost" size="icon" className="size-8">
          <a href={`${mediaUrl(project.id, item.id)}?download=true`} download aria-label="Download" title="Download">
            <Download />
          </a>
        </Button>
        <Button type="button" variant="ghost" size="icon" className="size-8" disabled={inUse} aria-label="Delete this video" title={inUse ? "It is on the timeline" : "Delete this video"} onClick={remove}>
          <Trash2 />
        </Button>
      </div>
    </div>
  )
}
