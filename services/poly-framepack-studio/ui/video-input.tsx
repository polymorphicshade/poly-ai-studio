import { cn } from "cn"
import { Film, X } from "lucide-react"
import { Field } from "@/components/fields"
import { FileArea, useDrop } from "@/components/images"
import { Button } from "@/components/ui/button"
import { useObjectUrl } from "@/lib/hooks"
import type { Video } from "./api"

const isVideo = (file: File) => file.type.startsWith("video/") || /\.(mp4|webm|mov|mkv|avi)$/i.test(file.name)
export const nameOf = (video: Video) => ("file" in video ? video.file.name : video.name)

export function VideoArea({ label, multiple, onFiles }: { label: string; multiple?: boolean; onFiles: (files: File[]) => void }) {
  return (
    <FileArea label={label} accept="video/*,.mkv" accepts={isVideo} multiple={multiple} onFiles={onFiles}>
      <Film className="size-5" /> Drop a video or click to choose one
    </FileArea>
  )
}

export function VideoInput({ label, hint, video, onChange, action }: { label: string; hint?: React.ReactNode; video: Video | null; onChange: (video: Video | null) => void; action?: React.ReactNode }) {
  const url = useObjectUrl(video && "file" in video ? video.file : null)
  const { over, props } = useDrop(([file]) => onChange({ file }), isVideo)
  return (
    <Field label={label} hint={hint ?? "Results have a \"Use it\" menu that puts them here"} action={action}>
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
