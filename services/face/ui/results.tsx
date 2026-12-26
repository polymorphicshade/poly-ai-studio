import { Clapperboard, Download, Trash2 } from "lucide-react"
import { useRef, useState } from "react"
import { toast } from "sonner"
import { Facts } from "@/components/common"
import { confirm } from "@/components/dialogs"
import { Notice, Segmented } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { attempt } from "@/lib/api"
import { plural, seconds } from "@/lib/format"
import { faceUrl, type Project, type Result, resultUrl, type Settings, videoUrl } from "./api"
import type { Act } from "./project"

export function Results({ project, act, busy, onSettings }: { project: Project; act: Act; busy: boolean; onSettings: (settings: Partial<Settings>) => void }) {
  if (!project.results.length) return null
  return (
    <section className="space-y-3">
      <h2 className="flex items-center gap-2 font-medium">
        <Clapperboard className="size-4" /> Videos
      </h2>
      <ul className="space-y-3">
        {project.results.map((result) => (
          <Card key={result.id} project={project} result={result} act={act} busy={busy} onSettings={onSettings} />
        ))}
      </ul>
    </section>
  )
}

function Card({ project, result, act, busy, onSettings }: { project: Project; result: Result; act: Act; busy: boolean; onSettings: (settings: Partial<Settings>) => void }) {
  const whole = result.kind === "whole"
  const face = project.faces.find((f) => f.id === result.face)
  const use = () => attempt(async () => {
    await act("POST", `/results/${result.id}/use`)
    toast.success("The project goes on with that video")
  })
  const settings = () => attempt(async () => {
    const { start: _, end: __, ...others } = result.settings
    onSettings({ ...others, seed: result.seed })
    if (face && face.id !== project.face) await act("PATCH", "", { face: face.id })
    toast.success("The settings of that video are filled in")
  })
  const remove = async () => {
    if (await confirm({ title: "Delete this video?", description: whole ? "The file is deleted from the outputs. This can't be undone." : "This can't be undone.", action: "Delete", destructive: true })) await attempt(() => act("DELETE", `/results/${result.id}`))
  }
  return (
    <li className="bg-card space-y-3 rounded-lg border p-3">
      <div className="flex items-center gap-2">
        {face && <img src={faceUrl(project, face.id)} alt="The face it was made with" title="The face it was made with" className="size-8 rounded object-cover" />}
        <p className="min-w-0 flex-1 truncate font-medium">{whole ? "The whole video" : `Tried from ${seconds(result.start)}`}</p>
        <Button type="button" variant="ghost" size="icon" className="size-8" aria-label="Delete this video" title="Delete this video" onClick={remove}>
          <Trash2 />
        </Button>
      </div>
      {!result.found && <Notice tone="warning">No face was found in the picture of the face, so all of the picture was used. It works best with a clear one of only the face.</Notice>}
      <Compare after={resultUrl(project, result)} before={videoUrl(project, result.source)} start={result.start} length={result.seconds} />
      <div className="flex flex-wrap items-center gap-1.5">
        <Button asChild variant="outline" size="sm">
          <a href={`${resultUrl(project, result)}?download=true`} download>
            <Download /> Download
          </a>
        </Button>
        {whole && (
          <Button type="button" variant="outline" size="sm" disabled={busy} title="Go on with it, for example to change the face of someone else" onClick={use}>
            Use it as the video
          </Button>
        )}
        <Button type="button" variant="ghost" size="sm" title="With its face and its seed" onClick={settings}>
          Use its settings
        </Button>
        <Facts items={[`${result.width} × ${result.height}`, seconds(result.seconds), result.seen != null && `new face in ${plural(result.seen, "frame")}`, `seed ${result.seed}`]} />
      </div>
    </li>
  )
}

type View = "after" | "before" | "side"

/** A video and what it was made from. ``start``: where it begins there. Another view goes on at the same moment. */
function Compare({ after, before, start, length }: { after: string; before: string; start: number; length: number }) {
  const [view, setView] = useState<View>("after")
  const time = useRef(0)
  const playing = useRef(false)
  const follower = useRef<HTMLVideoElement>(null)
  const offset = view === "before" ? start : 0

  /** Keeps the video on the left where the one on the right is. */
  const follow = (lead: HTMLVideoElement) => {
    const other = follower.current
    if (!other) return
    const want = lead.currentTime + start
    if (Math.abs(other.currentTime - want) > (lead.paused ? 0.01 : 0.15)) other.currentTime = want
    other.playbackRate = lead.playbackRate
    if (lead.paused) other.pause()
    else if (other.paused) other.play().catch(() => {})
  }
  const changed = (e: React.SyntheticEvent<HTMLVideoElement>) => {
    const video = e.currentTarget
    // Of the whole video, only the part that was tried is shown.
    if (view === "before" && start + length > 0 && (video.currentTime < start - 0.3 || (start > 0 && video.currentTime > start + length))) video.currentTime = start
    time.current = Math.max(0, video.currentTime - offset)
    playing.current = !video.paused
    follow(video)
  }
  const player = (
    <video
      key={view}
      src={view === "before" ? before : after}
      controls
      loop
      muted
      preload="metadata"
      className={view === "side" ? "w-full rounded-md" : "mx-auto max-h-[60vh] rounded-md"}
      onLoadedMetadata={(e) => {
        const video = e.currentTarget
        if (time.current + offset) video.currentTime = time.current + offset
        if (playing.current) video.play().catch(() => {})
      }}
      onPlay={changed}
      onPause={changed}
      onSeeking={changed}
      onTimeUpdate={changed}
      onRateChange={changed}
    />
  )
  return (
    <div className="space-y-2">
      {view === "side" ? (
        <div className="grid grid-cols-2 gap-2">
          <video ref={follower} src={before} muted preload="auto" className="w-full rounded-md" aria-label="Before" />
          {player}
        </div>
      ) : (
        player
      )}
      <Segmented aria-label="Compare" className="mx-auto w-fit" value={view} onChange={setView} options={[{ value: "after", label: "After" }, { value: "before", label: "Before" }, { value: "side", label: "Side by side" }]} />
    </div>
  )
}
