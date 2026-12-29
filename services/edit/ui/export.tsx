import { Clapperboard, Download, Trash2 } from "lucide-react"
import { useState } from "react"
import { Facts } from "@/components/common"
import { confirm } from "@/components/dialogs"
import { Field, Row, Segmented, SelectField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { attempt, send } from "@/lib/api"
import { bytes, seconds } from "@/lib/format"
import { useSettings } from "@/lib/hooks"
import { submitJob } from "@/lib/jobs"
import { type Export, exportUrl, projectUrl } from "./api"
import { Slide } from "./inputs"
import { Work } from "./jobs"
import type { Shared } from "./project"
import type { Timeline } from "./timeline"

const SHAPES = [["auto", "Like the first video"], ["16:9", "16:9 (wide)"], ["9:16", "9:16 (phone)"], ["1:1", "1:1 (square)"], ["4:3", "4:3"], ["4:5", "4:5"]].map(([value, label]) => ({ value, label }))
const HEIGHTS = [["", "Like the first video"], ["480", "480p"], ["720", "720p"], ["1080", "1080p"], ["1440", "1440p"], ["2160", "4K"]].map(([value, label]) => ({ value, label }))
const RATES = [["", "Like the first video"], ...["24", "25", "30", "50", "60"].map((v) => [v, `${v} per second`])].map(([value, label]) => ({ value, label }))

export function Finish({ project, timeline, editor }: Shared) {
  const [how, setHow] = useSettings("edit.export", { height: "", quality: "high" as "high" | "medium" | "small" })
  const [sending, setSending] = useState(false)
  const set = (change: Partial<Timeline>) => editor.edit((t) => ({ ...t, ...change }), Object.keys(change).join())
  const start = async () => {
    setSending(true)
    await attempt(async () => {
      await editor.flush()
      await submitJob(`${projectUrl(project.id)}/export`, { height: how.height ? Number(how.height) : null, quality: how.quality }, { label: "Finished video", text: project.name })
      await editor.refresh()
    })
    setSending(false)
  }
  const { width, height, fps } = project.canvas
  return (
    <div className="space-y-5">
      <Row>
        <SelectField label="Shape" value={timeline.shape} onChange={(v) => set({ shape: v as Timeline["shape"] })} options={SHAPES} />
        <SelectField label="Size" value={how.height} onChange={(v) => setHow({ height: v })} options={HEIGHTS} />
      </Row>
      <Field label="Clips of another shape">
        <Segmented aria-label="Clips of another shape" value={timeline.fit} onChange={(fit) => set({ fit })} options={[{ value: "contain", label: "Black bars" }, { value: "cover", label: "Cut off the edges" }]} />
      </Field>
      <SelectField label="Frames" value={timeline.fps ? String(timeline.fps) : ""} onChange={(v) => set({ fps: v ? (Number(v) as Timeline["fps"]) : null })} options={RATES} />
      <Slide label="Fade to black at the end (seconds)" min={0} max={10} step={0.1} value={timeline.ending} onChange={(ending) => set({ ending })} />
      <Field label="Quality">
        <Segmented aria-label="Quality" value={how.quality} onChange={(quality) => setHow({ quality })} options={[{ value: "high", label: "High" }, { value: "medium", label: "Medium" }, { value: "small", label: "Small file" }]} />
      </Field>
      <div className="space-y-2">
        <Button type="button" className="w-full" disabled={!timeline.clips.length || sending} onClick={start}>
          <Clapperboard /> Make the video
        </Button>
        <Facts items={[!!timeline.clips.length && !how.height && `${width} × ${height}`, !!timeline.clips.length && `${fps} fps`, "It doesn't need the GPU"]} />
      </div>
      <Work kind="export" editor={editor} />
      <ul className="space-y-3">
        {project.exports.toReversed().map((made) => (
          <Made key={made.id} project={project.id} made={made} refresh={editor.refresh} />
        ))}
      </ul>
    </div>
  )
}

function Made({ project, made, refresh }: { project: string; made: Export; refresh: () => Promise<void> }) {
  const url = exportUrl(project, made.id)
  const remove = async () => {
    if (!(await confirm({ title: "Delete this video?", description: "The file is deleted from the outputs. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await send("DELETE", url)
      await refresh()
    })
  }
  return (
    <li className="bg-card space-y-2 rounded-lg border p-2">
      {/* biome-ignore lint: there are no subtitles */}
      <video src={url} controls preload="metadata" className="mx-auto max-h-64 rounded-md" />
      <div className="flex items-center gap-1.5">
        <div className="min-w-0 flex-1">
          <Facts items={[new Date(made.created * 1000).toLocaleString(), `${made.width} × ${made.height}`, seconds(made.seconds), bytes(made.size)]} />
        </div>
        <Button asChild variant="outline" size="icon" className="size-8">
          <a href={`${url}?download=true`} download aria-label="Download" title="Download">
            <Download />
          </a>
        </Button>
        <Button type="button" variant="ghost" size="icon" className="size-8" aria-label="Delete this video" title="Delete this video" onClick={remove}>
          <Trash2 />
        </Button>
      </div>
    </li>
  )
}
