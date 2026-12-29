import { FolderOpen, Loader2, Music, Plus, Trash2, Upload, WandSparkles } from "lucide-react"
import { useState } from "react"
import { Facts } from "@/components/common"
import { confirm } from "@/components/dialogs"
import { FileArea } from "@/components/images"
import { Button } from "@/components/ui/button"
import { fetchFile } from "@/components/video"
import { VideosDialog } from "@/components/videos-dialog"
import { attempt } from "@/lib/api"
import { seconds, uid } from "@/lib/format"
import { type Item, lookUrl } from "./api"
import type { Shared } from "./project"
import { clipAt, insert, newClip, place, round } from "./timeline"

/** Videos, pictures and sounds. The service finds out itself what a file really is. */
export const isMedia = (file: File) => /^(video|image|audio)\//.test(file.type) || /\.(mp4|m4v|webm|mov|mkv|avi|ts|gif|png|jpe?g|webp|bmp|mp3|m4a|aac|wav|ogg|opus|flac)$/i.test(file.name)

/** ``onAdd`` gets functions, since a video of another tool is only fetched when it is its turn. */
export function Files({ project, timeline, editor, clock, selected, select, adding, onAdd }: Shared & { adding: string | null; onAdd: (files: { name: string; get: () => Promise<File> }[]) => void }) {
  const [choosing, setChoosing] = useState(false)
  const used = new Set([...timeline.clips, ...timeline.sounds].map((x) => x.media))

  const addClip = (item: Item) => {
    const clip = newClip(item)
    // After the one that is seen
    const after = clipAt(place(timeline.clips), selected, clock.time)?.clip.id
    const next = insert(timeline, clip, after)
    editor.edit(() => next)
    select(clip.id)
    clock.play(false)
    clock.set(place(next.clips).find((p) => p.clip === clip)!.at)
  }
  const addSound = (item: Item) => {
    const sound = { id: uid(), media: item.id, at: round(clock.time), start: 0, end: item.duration, volume: 1, fade_in: 0, fade_out: 0 }
    editor.edit((t) => ({ ...t, sounds: [...t.sounds, sound] }))
    select(sound.id)
  }
  const remove = async (item: Item) => {
    if (await confirm({ title: `Delete ${item.name}?`, description: "It is deleted from this project. This can't be undone.", action: "Delete", destructive: true })) await attempt(() => editor.forget(item.id))
  }

  return (
    <div className="space-y-4">
      <FileArea multiple label="Add files" accept="video/*,image/*,audio/*,.mkv" accepts={isMedia} onFiles={(files) => onAdd(files.map((f) => ({ name: f.name, get: async () => f })))}>
        <Upload className="size-5" /> Drop videos, pictures or music, or click to choose them
      </FileArea>
      <Button type="button" variant="outline" className="w-full" onClick={() => setChoosing(true)}>
        <FolderOpen /> Videos from the other tools
      </Button>
      {adding && (
        <p className="text-muted-foreground flex items-center gap-2 text-xs" aria-live="polite">
          <Loader2 className="size-4 shrink-0 animate-spin" /> <span className="truncate">Reading {adding}</span>
        </p>
      )}
      <ul className="space-y-2">
        {project.media.toReversed().map((item) => (
          <li key={item.id} className="bg-card flex items-center gap-2 rounded-lg border p-2">
            <Look project={project.id} item={item} />
            <div className="min-w-0 flex-1">
              <p className="flex items-center gap-1 text-xs font-medium">
                {item.change && <WandSparkles className="text-muted-foreground size-3 shrink-0" />}
                <span className="truncate" title={item.name}>{item.name}</span>
              </p>
              <Facts items={[item.kind !== "image" && seconds(item.duration), !!item.width && `${item.width} × ${item.height}`, item.change?.trial && "tried", used.has(item.id) && "in use"]} />
            </div>
            <div className="flex shrink-0">
              {item.kind === "video" && item.audio && (
                <Button type="button" variant="ghost" size="icon" className="size-8" aria-label={`Add only the sound of ${item.name}`} title="Add only its sound, where the line is" onClick={() => addSound(item)}>
                  <Music />
                </Button>
              )}
              <Button type="button" variant="ghost" size="icon" className="size-8" aria-label={`Put ${item.name} on the timeline`} title={item.kind === "audio" ? "Put it on the timeline, where the line is" : "Put it on the timeline, after the clip that is seen"} onClick={() => (item.kind === "audio" ? addSound : addClip)(item)}>
                <Plus />
              </Button>
              <Button type="button" variant="ghost" size="icon" className="size-8" disabled={used.has(item.id)} aria-label={`Delete ${item.name}`} title={used.has(item.id) ? "It is on the timeline" : "Delete"} onClick={() => remove(item)}>
                <Trash2 />
              </Button>
            </div>
          </li>
        ))}
      </ul>
      <VideosDialog
        open={choosing}
        onOpenChange={setChoosing}
        onPick={(url, name) => {
          setChoosing(false)
          onAdd([{ name, get: () => fetchFile(url, name) }])
        }}
      />
    </div>
  )
}

/** What a file looks like, in small: of a video, the first of its pictures. */
export function Look({ project, item, className = "h-10 w-16" }: { project: string; item: Item; className?: string }) {
  if (item.kind === "audio") return <span className={`bg-muted grid shrink-0 place-items-center rounded ${className}`}><Music className="text-muted-foreground size-4" /></span>
  return (
    <span className={`bg-muted grid shrink-0 place-items-center overflow-hidden rounded ${className}`}>
      <span className="h-full max-w-full" style={{ aspectRatio: `${item.width ?? 16} / ${item.height ?? 9}`, backgroundImage: `url(${lookUrl(project, item.id)})`, backgroundSize: `${item.pictures * 100}% 100%` }} />
    </span>
  )
}
