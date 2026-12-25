import { cn } from "cn"
import { Download, ImageUp, Loader2, PersonStanding, RefreshCw, X } from "lucide-react"
import { useRef, useState } from "react"
import { confirm } from "@/components/dialogs"
import { Hint, NumberInput, Segmented } from "@/components/fields"
import { Picture } from "@/components/images"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { attempt, form } from "@/lib/api"
import { plural, seconds } from "@/lib/format"
import { type Frame, frameUrl, MAX_FRAMES, nearest, pictureUrl, type Project, projectUrl, thumbnailUrl } from "./api"
import type { Act } from "./project"
import { Skeleton, type Subject } from "./skeleton"

type Props = { project: Project; act: Act; busy: boolean }

/** Pictures that were made are lost with their frames. */
async function mayLose(frames: Frame[]) {
  const made = frames.filter((f) => f.picture).length
  return !made || confirm({ title: "Take new key frames?", description: `${plural(made, "key picture")} of the key frames there are now can be lost.`, action: "Take new ones", destructive: true })
}

/** Taking frames out of the video by number or by distance. */
export function TakeFrames({ project, act, busy, start, end, now }: Props & { start: number; end: number | null; now: () => number }) {
  const [how, setHow] = useState<"count" | "every">("count")
  const [count, setCount] = useState<number | null>(6)
  const [every, setEvery] = useState<number | null>(0.5)
  const [taking, setTaking] = useState(false)
  const most = MAX_FRAMES - Number(project.settings.loop)
  const take = async (pick: object, add = false) => {
    if (!add && !(await mayLose(project.frames))) return
    setTaking(true)
    await attempt(() => act("POST", "/frames", { ...pick, add }))
    setTaking(false)
  }
  const value = how === "count" ? count : every
  return (
    <div className="space-y-2 border-t pt-2">
      <Segmented aria-label="How to choose the key frames" value={how} onChange={setHow} options={[{ value: "count", label: "Number of key frames" }, { value: "every", label: "Seconds between them" }]} />
      <div className="flex flex-wrap items-center gap-2">
        {how === "count" ? (
          <NumberInput aria-label="Number of key frames" className="w-24" integer min={2} max={most} value={count} onChange={setCount} />
        ) : (
          <NumberInput aria-label="Seconds between them" className="w-24" min={0.05} value={every} onChange={setEvery} />
        )}
        <Button type="button" size="sm" className="h-9" disabled={busy || taking || value == null} onClick={() => take({ [how]: value, start, end })}>
          {taking && <Loader2 className="animate-spin" />} Take the key frames
        </Button>
        <Button type="button" variant="outline" size="sm" className="h-9" title="Where the video is now" disabled={busy || taking || project.frames.length >= most} onClick={() => take({ times: [now()] }, true)}>
          Add the frame shown
        </Button>
      </div>
      <Hint>Evenly over the part chosen above. You can also click pictures of the strip on the right.</Hint>
    </div>
  )
}

/** The whole video in small pictures. A click makes one a key frame, or takes it out again. */
export function Strip({ project, act, busy }: Props) {
  const [working, setWorking] = useState<number | null>(null)
  const times = project.motion!.thumbnails
  const chosen = new Map(project.frames.map((f, i) => [nearest(times, f.time), { frame: f, number: i + 1 }]))
  const toggle = async (index: number) => {
    const there = chosen.get(index)
    if (there?.frame.picture && !(await confirm({ title: "Remove this key frame?", description: "Its key picture is deleted too.", action: "Remove", destructive: true }))) return
    setWorking(index)
    await attempt(() => (there ? act("DELETE", `/frames/${there.frame.id}`) : act("POST", "/frames", { times: [times[index]], add: true })))
    setWorking(null)
  }
  return (
    <div className="bg-card flex gap-1 overflow-x-auto rounded-lg border p-2">
      {times.map((time, i) => {
        const there = chosen.get(i)
        return (
          <button key={time} type="button" disabled={busy || working !== null} aria-pressed={!!there} title={`${time.toFixed(2)} s: ${there ? "remove this key frame" : "make it a key frame"}`} onClick={() => toggle(i)} className={cn("focus-visible:ring-ring/50 relative h-20 shrink-0 overflow-hidden rounded-md outline-none focus-visible:ring-[3px]", there ? "ring-primary ring-2" : "opacity-60 hover:opacity-100")}>
            <img src={thumbnailUrl(project, i)} alt={`At ${time.toFixed(2)} seconds`} loading="lazy" className="h-full" />
            {there && <span className="bg-primary text-primary-foreground absolute top-0 left-0 rounded-br-md px-1.5 text-xs font-medium">{there.number}</span>}
            {working === i && <Loader2 className="absolute inset-0 m-auto size-5 animate-spin" />}
          </button>
        )
      })}
    </div>
  )
}

export function Frames({ project, act, busy, onEdit }: Props & { onEdit: (subject: Subject) => void }) {
  const { frames, timing, settings } = project
  const link = (what: string, label: string) => (
    <Button asChild variant="ghost" size="sm">
      <a href={`${projectUrl(project.id)}/export?what=${what}`} download>
        <Download /> {label}
      </a>
    </Button>
  )
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="mr-auto font-medium">
          Key frames <span className="text-muted-foreground font-normal">{frames.length > 0 && `· ${frames.length}${timing ? `, for a video of ${seconds(timing.length)}` : ""}`}</span>
        </h2>
        {frames.length > 0 && link("frames", "Frames")}
        {frames.some((f) => f.picture) && link("pictures", "Key pictures")}
      </div>
      {!frames.length && <Hint>Choose 2 to 10 moments of the video that say most about the movement: where a foot lands, where a hand is highest, where the direction changes.</Hint>}
      <ol className="grid grid-cols-[repeat(auto-fill,minmax(17rem,1fr))] gap-3">
        {frames.map((frame, i) => (
          <Card key={frame.id} number={i + 1} frame={frame} last={i === frames.length - 1 && !settings.loop} loops={i === frames.length - 1} project={project} act={act} busy={busy} onEdit={onEdit} />
        ))}
      </ol>
    </section>
  )
}

function Card({ project, act, busy, frame, number, last, loops, onEdit }: Props & { frame: Frame; number: number; last: boolean; loops: boolean; onEdit: (subject: Subject) => void }) {
  const upload = useRef<HTMLInputElement>(null)
  const { picture, pose } = frame
  const path = `/frames/${frame.id}`
  const size = project.size ?? project.motion!
  const working = project.run.frame === frame.id
  const shape = { aspectRatio: `${size.width} / ${size.height}` }
  const remove = async () => {
    if (picture && !(await confirm({ title: `Remove key frame ${number}?`, description: "Its key picture is deleted too.", action: "Remove", destructive: true }))) return
    await attempt(() => act("DELETE", path))
  }
  const redo = async () => {
    if (picture?.own && !(await confirm({ title: "Replace your picture?", description: "A new one is made from the skeleton.", action: "Replace it", destructive: true }))) return
    await attempt(() => act("POST", `${path}/picture`, {}))
  }
  const edit = () => onEdit({
    title: `Skeleton of key frame ${number}`,
    description: "The character takes this pose in the key picture.",
    size,
    person: pose,
    edited: frame.edited,
    behind: pictureUrl(project, frame),
    example: frameUrl(project, frame),
    save: (person) => act("PUT", `${path}/pose`, person),
    reset: () => act("DELETE", `${path}/pose`),
  })
  const note = picture?.stale ? "Something changed since: it is made again with the next video" : picture?.own ? "Your own picture" : !pose && frame.looked ? "Nobody was found. Draw the skeleton, or remove this frame" : frame.edited ? "Skeleton changed by hand" : null
  return (
    <li className={cn("bg-card min-w-0 space-y-2 rounded-lg border p-2.5", working && "border-primary")}>
      <div className="flex items-center gap-2 text-xs">
        <span className="font-medium">{number}</span>
        <span className="text-muted-foreground flex-1">at {frame.time.toFixed(2)} s</span>
        <Button type="button" variant="ghost" size="icon" className="size-6" aria-label={`Remove key frame ${number}`} title="Remove this key frame" disabled={busy} onClick={remove}>
          <X />
        </Button>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <div className="relative overflow-hidden rounded-md bg-black" style={shape}>
          <Picture src={frameUrl(project, frame)} alt={`Key frame ${number}`} className="size-full" imgClassName="size-full object-contain" />
        </div>
        <div className="relative overflow-hidden rounded-md bg-black" style={shape}>
          {picture ? <Picture src={pictureUrl(project, frame)} alt={`Key picture ${number}`} className="size-full" imgClassName={cn("size-full object-cover", picture.stale && "opacity-50")} /> : pose ? <Skeleton person={pose} size={size} className="size-full" /> : <p className="grid size-full place-items-center p-2 text-center text-xs text-white/60">{frame.looked ? "Nobody found" : "The key picture"}</p>}
          {working && (
            <div className="absolute inset-0 grid place-items-center bg-black/40">
              {project.run.stage === "pictures" && project.run.preview && <img src={project.run.preview} alt="Preview of the key picture" className="absolute size-full object-cover" />}
              <Loader2 className="relative size-6 animate-spin text-white" />
            </div>
          )}
        </div>
      </div>
      {note && <p className={cn("text-xs", picture?.stale || (!pose && frame.looked) ? "text-warning" : "text-muted-foreground")}>{note}</p>}
      <div className="flex flex-wrap gap-1">
        <Button type="button" variant="outline" size="sm" disabled={!project.avatar} title={project.avatar ? "See and change the pose" : "Add the character first"} onClick={edit}>
          <PersonStanding /> Skeleton
        </Button>
        <Button type="button" variant="outline" size="sm" disabled={busy || !project.avatar} title="With another seed" onClick={redo}>
          <RefreshCw /> {picture ? "Again" : "Make it"}
        </Button>
        <Button type="button" variant="outline" size="icon" className="size-8" disabled={busy} aria-label="Use a picture of your own" title="Use a picture of your own, for example one you corrected" onClick={() => upload.current?.click()}>
          <ImageUp />
        </Button>
        <input ref={upload} type="file" accept="image/*" hidden onChange={(e) => {
          const [image] = e.target.files ?? []
          e.target.value = ""
          if (image) void attempt(() => act("PUT", `${path}/picture`, form({ image })))
        }} />
      </div>
      {!last && (
        <Input key={frame.prompt} defaultValue={frame.prompt} aria-label={`What happens after key frame ${number}`} placeholder={loops ? "Then, back to the first (optional)" : "Then, until the next (optional)"} title="What happens from this pose to the next one. Empty: the prompt of the video" className="h-8 text-xs" maxLength={4000}
          onBlur={(e) => e.target.value.trim() !== frame.prompt && void attempt(() => act("PATCH", path, { prompt: e.target.value }))}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.ctrlKey && !e.metaKey) {
              e.preventDefault()
              e.currentTarget.blur()
            }
          }}
        />
      )}
    </li>
  )
}
