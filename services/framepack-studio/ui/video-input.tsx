import { cn } from "cn"
import { ArrowUp, Film, Info, Loader2, X } from "lucide-react"
import { useState } from "react"
import { Field, Notice } from "@/components/fields"
import { FileArea, useDrop } from "@/components/images"
import { Button } from "@/components/ui/button"
import { attempt, form, request, send } from "@/lib/api"
import { useObjectUrl } from "@/lib/hooks"
import { API, type Video } from "./api"

const isVideo = (file: File) => file.type.startsWith("video/") || /\.(mp4|webm|mov|mkv|avi)$/i.test(file.name)
export const nameOf = (video: Video) => ("file" in video ? video.file.name : video.name)

export const fetchFile = async (url: string, name: string) => {
  const blob = await (await request(url)).blob()
  return new File([blob], name, { type: blob.type })
}
/** Videos as the API takes them. It puts those it already has after the files, so a mix is sent as files, in the order that is shown. */
export async function sourcesOf(videos: Video[]): Promise<Record<string, unknown>> {
  const jobs = videos.flatMap((v) => ("file" in v ? [] : [v.job]))
  if (jobs.length === videos.length) return { source_jobs: jobs }
  return { videos: await Promise.all(videos.map((v) => ("file" in v ? v.file : fetchFile(v.url, v.url.endsWith(".webm") ? "video.webm" : "video.mp4")))) }
}

export function VideoArea({ label, multiple, onFiles }: { label: string; multiple?: boolean; onFiles: (files: File[]) => void }) {
  return (
    <FileArea label={label} accept="video/*,.mkv" accepts={isVideo} multiple={multiple} onFiles={onFiles}>
      <Film className="size-5" /> {multiple ? "Drop videos or click to choose them" : "Drop a video or click to choose one"}
    </FileArea>
  )
}

export function VideoInput({ label, hint, video, onChange }: { label: string; hint?: React.ReactNode; video: Video | null; onChange: (video: Video | null) => void }) {
  const url = useObjectUrl(video && "file" in video ? video.file : null)
  const { over, props } = useDrop(([file]) => onChange({ file }), isVideo)
  return (
    <Field label={label} hint={hint ?? 'Results have a "Use it" menu that puts them here'}>
      {video ? (
        <div className={cn("relative overflow-hidden rounded-lg border", over && "border-primary")} {...props}>
          <video src={"file" in video ? url : video.url} controls loop preload="metadata" className="mx-auto max-h-56" />
          <p className="text-muted-foreground truncate border-t px-2.5 py-1.5 text-xs">{nameOf(video)}</p>
          <Button type="button" variant="secondary" size="icon" className="absolute top-1 right-1 size-6 opacity-80 hover:opacity-100" aria-label="Remove the video" title="Remove the video" onClick={() => onChange(null)}>
            <X />
          </Button>
        </div>
      ) : (
        <VideoArea label={label} onFiles={([file]) => onChange({ file })} />
      )}
    </Field>
  )
}

/** Several videos, in order. */
export function VideoList({ label, hint, videos, onChange }: { label: string; hint?: React.ReactNode; videos: Video[]; onChange: (change: (now: Video[]) => Video[]) => void }) {
  return (
    <Field label={label} hint={hint}>
      {videos.map((video, i) => (
        // biome-ignore lint: the same video can be in it twice
        <VideoRow key={i} video={video} index={i} onUp={() => onChange((now) => now.with(i, now[i - 1]).with(i - 1, video))} onRemove={() => onChange((now) => now.toSpliced(i, 1))} />
      ))}
      <VideoArea label="Add videos" multiple onFiles={(files) => onChange((now) => [...now, ...files.map((file) => ({ file }))])} />
    </Field>
  )
}

function VideoRow({ video, index, onUp, onRemove }: { video: Video; index: number; onUp: () => void; onRemove: () => void }) {
  const own = useObjectUrl("file" in video ? video.file : null)
  const url = "file" in video ? own : video.url
  const [report, setReport] = useState<{ video: Video; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const analyze = async () => {
    if (report?.video === video) return setReport(null)
    setBusy(true)
    await attempt(async () => {
      const file = "file" in video ? video.file : await fetchFile(video.url, "video.mp4")
      setReport({ video, text: (await send<{ report: string }>("POST", `${API}/analyze`, form({ video: file }))).report })
    })
    setBusy(false)
  }
  return (
    <div className="space-y-2 rounded-lg border p-2">
      <div className="flex items-center gap-1">
        <span className="text-muted-foreground w-5 text-center tabular-nums">{index + 1}</span>
        <video src={url} muted preload="metadata" className="bg-muted mr-1 h-10 w-14 rounded object-cover" />
        <span className="min-w-0 flex-1 truncate" title={nameOf(video)}>
          {nameOf(video)}
        </span>
        <Button type="button" variant="ghost" size="icon" className="size-7" aria-label="Details of the video" title="Format, size, frame rate and length" aria-expanded={report?.video === video} disabled={busy} onClick={analyze}>
          {busy ? <Loader2 className="animate-spin" /> : <Info />}
        </Button>
        <Button type="button" variant="ghost" size="icon" className="size-7" aria-label="Move up" title="Move up" disabled={index === 0} onClick={onUp}>
          <ArrowUp />
        </Button>
        <Button type="button" variant="ghost" size="icon" className="size-7" aria-label="Remove the video" title="Remove the video" onClick={onRemove}>
          <X />
        </Button>
      </div>
      {report?.video === video && <Notice tone="info" className="max-h-[60dvh] overflow-y-auto font-mono">{report.text}</Notice>}
    </div>
  )
}
