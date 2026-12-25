import { cn } from "cn"
import { Film, X } from "lucide-react"
import { useRef, useState } from "react"
import { request } from "../lib/api"
import { seconds } from "../lib/format"
import { Field, NumberField } from "./fields"
import { FileArea, useDrop } from "./images"
import { Button } from "./ui/button"

export const isVideo = (file: File) => file.type.startsWith("video/") || /\.(mp4|webm|mov|mkv|avi)$/i.test(file.name)

export const fetchFile = async (url: string, name: string) => {
  const blob = await (await request(url)).blob()
  return new File([blob], name, { type: blob.type })
}

export function VideoArea({ label, multiple, onFiles, className, children }: { label: string; multiple?: boolean; onFiles: (files: File[]) => void; className?: string; children?: React.ReactNode }) {
  return (
    <FileArea label={label} accept="video/*,.mkv" accepts={isVideo} multiple={multiple} onFiles={onFiles} className={className}>
      <Film className="size-5" /> {children ?? (multiple ? "Drop videos or click to choose them" : "Drop a video or click to choose one")}
    </FileArea>
  )
}

/** The part of a video that is used, in seconds. ``to`` is null for its end. */
export type Part = { from: number; to: number | null }
export const WHOLE: Part = { from: 0, to: null }
/** As the APIs take it. */
export const partFields = ({ from, to }: Part) => ({ start: from || undefined, seconds: to == null ? undefined : Math.max(0.1, Number((to - from).toFixed(3))) })

/** A video, and which part of it to use: play it to a spot and set the start or the end there. */
export function ClipInput({ label, hint, action, video, part, onPart, onFile, onRemove, extra }: {
  label: string
  hint?: React.ReactNode
  action?: React.ReactNode
  video: { url: string | undefined; name: string } | null
  part: Part
  onPart: (part: Part) => void
  onFile: (file: File) => void
  onRemove?: () => void
  /** More controls under it. ``now`` says where the video is, in seconds. */
  extra?: React.ReactNode | ((now: () => number) => React.ReactNode)
}) {
  const player = useRef<HTMLVideoElement>(null)
  const [length, setLength] = useState<number | null>(null)
  const { over, props } = useDrop(([file]) => onFile(file), isVideo)
  const end = Math.min(part.to ?? Number.POSITIVE_INFINITY, length ?? Number.POSITIVE_INFINITY)
  const now = () => Number((player.current?.currentTime ?? 0).toFixed(2))
  const set = (from: number, to: number | null) => {
    if (to != null && to <= from) return onPart({ from, to: null })
    onPart({ from: Math.max(0, from), to: to != null && length != null && to >= length - 0.02 ? null : to })
  }
  const seek = (to: number | null) => {
    if (player.current && to != null) player.current.currentTime = to
  }
  return (
    <Field label={label} hint={!video && hint} action={action}>
      {video ? (
        <div className={cn("overflow-hidden rounded-lg border", over && "border-primary")} {...props}>
          <div className="relative">
            <video
              ref={player}
              src={video.url}
              controls
              muted
              preload="metadata"
              className="mx-auto max-h-64"
              onLoadedMetadata={(e) => setLength(Number.isFinite(e.currentTarget.duration) ? e.currentTarget.duration : null)}
              // While it plays, it stays in the part that is used. Seeking elsewhere is free.
              onTimeUpdate={(e) => {
                const v = e.currentTarget
                if (!v.paused && (v.currentTime >= end || v.currentTime < part.from - 0.3)) v.currentTime = part.from
              }}
              onEnded={(e) => {
                e.currentTarget.currentTime = part.from
                e.currentTarget.play().catch(() => {})
              }}
            />
            {onRemove && (
              <Button type="button" variant="secondary" size="icon" className="absolute top-1 right-1 size-6 opacity-80 hover:opacity-100" aria-label="Remove the video" title="Remove the video" onClick={onRemove}>
                <X />
              </Button>
            )}
          </div>
          <div className="space-y-2 border-t p-2.5">
            <div className="flex items-center gap-2 text-xs">
              <span className="min-w-0 flex-1 truncate">{video.name}</span>
              <span className="text-muted-foreground shrink-0 tabular-nums">{Number.isFinite(end) && (part.from || part.to != null ? `${seconds(Math.max(0, end - part.from))} of ${seconds(length)}` : seconds(length))}</span>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <Spot label="From (seconds)" value={part.from || null} placeholder="0" max={length} onChange={(from) => { set(from ?? 0, part.to); seek(from ?? 0) }} here={() => set(now(), part.to)} />
              <Spot label="To (seconds)" value={part.to} placeholder={length == null ? "End" : length.toFixed(2)} max={length} onChange={(to) => { set(part.from, to); seek(to) }} here={() => set(part.from, now())} />
            </div>
            {typeof extra === "function" ? extra(now) : extra}
          </div>
        </div>
      ) : (
        <VideoArea label={label} onFiles={([file]) => onFile(file)} />
      )}
    </Field>
  )
}

function Spot({ here, ...props }: { label: string; value: number | null; placeholder: string; max: number | null; onChange: (value: number | null) => void; here: () => void }) {
  return (
    <div className="flex items-end gap-1.5">
      <NumberField className="min-w-0 flex-1" min={0} {...props} />
      <Button type="button" variant="outline" size="sm" className="h-9" title="Where the video is now" onClick={here}>
        Here
      </Button>
    </div>
  )
}
