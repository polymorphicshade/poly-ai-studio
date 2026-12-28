import { MOODS } from "@services/character/ui/api"
import { cn } from "cn"
import { Download, Loader2, Trash2, X } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { toast } from "sonner"
import { Facts } from "@/components/common"
import { confirm } from "@/components/dialogs"
import { Notice } from "@/components/fields"
import { useGpuWait } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Progress } from "@/components/ui/progress"
import { attempt, getJson, request, send } from "@/lib/api"
import { seconds } from "@/lib/format"
import { usePolling } from "@/lib/hooks"
import { type Clip, clipUrl, isLive, isOver, LABELS } from "./api"

/** ``plays``: it was asked for on this page just now, so it plays by itself. */
export function ClipCard({ clip, plays, onChange }: { clip: Clip; plays: boolean; onChange: () => Promise<unknown> }) {
  const over = isOver(clip)
  const remove = async () => {
    if (clip.status === "done" && !(await confirm({ title: "Delete this video?", description: "This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(() => request(clipUrl(clip.id), { method: "DELETE" }))
    await onChange()
  }
  const cancel = async () => {
    await attempt(() => send("POST", `${clipUrl(clip.id)}/cancel`))
    await onChange()
  }
  const mood = clip.how.emotion && MOODS[clip.how.emotion]
  return (
    <li className="bg-card space-y-3 rounded-lg border p-3">
      <Player clip={clip} plays={plays} />
      <p className="line-clamp-4 text-sm break-words whitespace-pre-line">{clip.text || <span className="text-muted-foreground">A recording</span>}</p>
      {!over && <Working clip={clip} />}
      {clip.status === "error" && <Notice>{clip.error}</Notice>}
      {clip.status === "cancelled" && <Notice tone="info">Cancelled</Notice>}
      <div className="flex flex-wrap items-center gap-1.5">
        {clip.status === "done" && (
          <Button asChild variant="outline" size="sm">
            <a href={`${clipUrl(clip.id)}/video?download=true`} download>
              <Download /> Download
            </a>
          </Button>
        )}
        {over ? (
          <Button type="button" variant="ghost" size="icon" className="size-8" aria-label="Delete this clip" title="Delete" onClick={remove}>
            <Trash2 />
          </Button>
        ) : (
          <Button type="button" variant="outline" size="sm" onClick={cancel}>
            <X /> Cancel
          </Button>
        )}
        <Facts items={[clip.seconds != null && seconds(clip.seconds), LABELS[clip.quality], mood && `${mood.emoji} ${mood.label}`, clip.silent && "no sound", clip.quality !== "video" && `seed ${clip.seed}`]} />
      </div>
    </li>
  )
}

/** Shows a video while it is being made if that is fast enough, and the finished one when that has played to its end: only then can one jump around in it. */
function Player({ clip, plays }: { clip: Clip; plays: boolean }) {
  const [live, setLive] = useState<string | null>(null)
  const now = isLive(clip) ? clip.live : null
  const ended = clip.status === "error" || clip.status === "cancelled"
  useEffect(() => {
    if (now) setLive(now)
  }, [now])
  const src = ended ? undefined : (live ?? clip.videos[0]?.url)
  if (!src) return null
  // biome-ignore lint: what it says is written below it
  return <video key={src} src={src} controls playsInline autoPlay={plays && (!!live || !isLive(clip))} preload="metadata" style={{ aspectRatio: `${clip.width} / ${clip.height}` }} className={cn("mx-auto max-h-[70vh] max-w-full rounded-md bg-black", clip.width === clip.height && "w-full max-w-lg", clip.width > clip.height && "w-full")} onEnded={() => setLive(null)} onError={() => setLive(null)} />
}

/** Something of a face that is being made, and isn't one of its videos. ``id``: what the face says about that. */
export function useMaking(id: string | null, onChange: () => Promise<unknown>) {
  const [making, setMaking] = useState<Clip | null>(null)
  const now = making?.id ?? id
  const refresh = useCallback(async () => {
    if (!now) return
    const clip = await getJson<Clip>(clipUrl(now))
    if (isOver(clip)) {
      if (clip.status === "error") toast.error(clip.error)
      await onChange()
      setMaking(null)
    } else setMaking(clip)
  }, [now, onChange])
  usePolling(refresh, 1000, !!now)
  return { making, begin: async (url: string, what: object) => setMaking(await send<Clip>("POST", url, what)) }
}

export function Working({ clip }: { clip: Clip }) {
  const wait = useGpuWait()
  const { step, total } = clip.progress
  return (
    <div className="space-y-2" aria-live="polite">
      <p className="text-muted-foreground flex items-center gap-2 text-xs">
        <Loader2 className="text-primary size-4 shrink-0 animate-spin" />
        {(clip.message === "Waiting for the GPU" && wait) || clip.message}
        {total > 0 && ` · ${step} of ${total}${clip.kind === "look" ? "" : " s"}`}
      </p>
      {total > 0 && <Progress value={(100 * step) / total} />}
    </div>
  )
}
