import { ChevronDown, Download, ImageIcon, Loader2, Trash2, X } from "lucide-react"
import { Elapsed } from "@/components/audio-input"
import { Facts } from "@/components/common"
import { Notice } from "@/components/fields"
import { Picture } from "@/components/images"
import { CHANGES_SETTINGS, Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Progress } from "@/components/ui/progress"
import { fetchFile } from "@/components/video"
import { attempt } from "@/lib/api"
import { seconds } from "@/lib/format"
import type { ServerJob } from "@/lib/jobs"
import type { Entry, useQueue } from "@/lib/queue"
import { type Job, progressOf } from "./api"

type Shot = { url: string; name: string }
type Made = { job: Job; images: Shot[] }
/** What a finished job made. */
export function madeBy({ jobs }: ServerJob): Made {
  const job = jobs[0] as Job
  return { job, images: job.images.map((url, i) => ({ url, name: `${job.kind}-${job.id}-${i + 1}.png` })) }
}
type Queue = ReturnType<typeof useQueue<Made>>
type Actions = { onWork: (mode: string, file: File) => void; onUse: (file: File) => void; onSeed: (seed: number) => void; onNewWorkspace: (file: File) => void }

export function Results({ queue, ...actions }: { queue: Queue } & Actions) {
  const { entries } = queue
  if (!entries.length) return <Empty icon={ImageIcon}>Your images appear here</Empty>
  return (
    <div className="space-y-3">
      <div className="flex min-h-8 items-center justify-between">
        <h2 className="font-medium">Results</h2>
        {entries.some((e) => e.state === "done" || e.state === "error") && (
          <Button variant="ghost" size="sm" onClick={queue.clear}>
            <Trash2 /> Clear
          </Button>
        )}
      </div>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(17rem,1fr))] items-start gap-3">
        {entries.flatMap((entry) =>
          entry.result ? entry.result.images.map((shot) => <Result key={shot.name} shot={shot} job={entry.result!.job} text={entry.text} onRemove={() => queue.remove(entry.id)} {...actions} />) : [<Pending key={entry.id} entry={entry} queue={queue} />],
        )}
      </ul>
    </div>
  )
}

function Pending({ entry, queue }: { entry: Entry<Made>; queue: Queue }) {
  const { state, progress: { step, total } } = entry
  const job = entry.job?.jobs[0] as Job | undefined
  return (
    <li className="bg-card overflow-hidden rounded-lg border">
      {job?.preview && <Picture src={job.preview} alt="Live preview" className="w-full" imgClassName="checkerboard mx-auto max-h-80 object-contain" />}
      <div className="space-y-2 p-3">
        <div className="flex items-start gap-2">
          <p className="min-w-0 flex-1 truncate font-medium" title={entry.text}>
            {entry.label}
            {entry.text && <span className="text-muted-foreground font-normal"> · {entry.text}</span>}
          </p>
          <Button variant="ghost" size="icon" className="-mt-1 size-7" aria-label={state === "error" ? "Remove" : "Cancel"} title={state === "error" ? "Remove" : "Cancel"} onClick={() => queue.remove(entry.id)}>
            <X />
          </Button>
        </div>
        {state === "error" && <Notice>{entry.error}</Notice>}
        {state === "queued" && <p className="text-muted-foreground text-xs">{entry.message ?? "Queued"}</p>}
        {state === "running" && (
          <>
            {total > 0 && <Progress value={(100 * step) / total} />}
            <p className="text-muted-foreground flex items-center gap-2 text-xs">
              <Loader2 className="text-primary size-3.5 shrink-0 animate-spin" />
              <span className="min-w-0 flex-1">{progressOf(job)}</span>
              {entry.started && <Elapsed since={entry.started} />}
            </p>
          </>
        )}
      </div>
    </li>
  )
}

function Result({ shot: { url, name }, job, text, onRemove, onWork, onUse, onSeed, onNewWorkspace }: { shot: Shot; job: Job; text?: string; onRemove: () => void } & Actions) {
  const take = (use: (file: File) => void) => attempt(async () => use(await fetchFile(url, name)))
  const size = job.kind === "upscale" && job.info?.size
  const { control } = job.extras
  return (
    <li className="bg-card overflow-hidden rounded-lg border">
      <Picture src={url} alt={text || job.kind} className="w-full" imgClassName="checkerboard mx-auto max-h-96 object-contain" />
      <div className="space-y-2 p-3">
        {text && <p className="text-muted-foreground line-clamp-2 text-xs" title={text}>{text}</p>}
        <Facts items={[job.kind, job.variant, size && `${size[0]} × ${size[1]}`, job.seed >= 0 && `seed ${job.seed}`, !!job.started && !!job.finished && seconds(job.finished - job.started)]} />
        <div className="flex flex-wrap gap-1.5">
          <Button asChild variant="outline" size="sm">
            <a href={url} download={name}>
              <Download /> Download
            </a>
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" size="sm">
                Use it <ChevronDown />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent>
              <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => take(onUse)}>As input here</DropdownMenuItem>
              <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => take((file) => onWork("edit", file))}>Edit it</DropdownMenuItem>
              <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => take((file) => onWork("isolate", file))}>Isolate a subject</DropdownMenuItem>
              <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => take((file) => onWork("upscale", file))}>Upscale it</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => take(onNewWorkspace)}>Edit it in a new workspace</DropdownMenuItem>
              {job.seed >= 0 && <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => onSeed(job.seed)}>Use its seed</DropdownMenuItem>}
              {control && (
                <DropdownMenuItem asChild>
                  <a href={control} target="_blank" rel="noreferrer">
                    Show the control map
                  </a>
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
          <Button variant="ghost" size="icon" className="ml-auto size-8" aria-label="Remove" title={job.images.length > 1 ? "Remove it, and the others made with it" : "Remove"} onClick={onRemove}>
            <X />
          </Button>
        </div>
      </div>
    </li>
  )
}
