import { cn } from "cn"
import { ChevronDown, Clapperboard, Download, Loader2, X } from "lucide-react"
import { useCallback, useState } from "react"
import { Elapsed } from "@/components/audio-input"
import { Facts } from "@/components/common"
import { Notice } from "@/components/fields"
import { WaitingJobs } from "@/components/jobs"
import { CHANGES_SETTINGS, Empty, useGpuWait } from "@/components/service"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Progress } from "@/components/ui/progress"
import { attempt, getJson, request } from "@/lib/api"
import { plural, seconds } from "@/lib/format"
import { usePolling, useVisible } from "@/lib/hooks"
import { isActive, type ServerJob, waitingJobs } from "@/lib/jobs"
import { API, isOver, type Job } from "./api"

const KINDS: Record<string, string> = { animate: "Video", clip: "Video from a picture", motion: "Motion preview", face: "Face", face_check: "Face check", faces: "Looking for faces", download: "Download", load: "Loading a model" }

const FORMATS = [
  ["MP4", "format=mp4"],
  ["WebM", "format=webm"],
  ["GIF, small (15 frames per second)", "format=gif&fps=15&width=400"],
  ["GIF, full size", "format=gif"],
]
const TRANSPARENT_FORMATS = [
  ["Sprite sheet (PNG)", "format=sheet&fps=8"],
  ["Every frame as a PNG (ZIP)", "format=zip"],
  ["Animated PNG", "format=png"],
  ["WebM, transparent", "format=webm"],
  ["GIF, transparent", "format=gif"],
  ["MP4, on white", "format=mp4"],
]

/** All jobs of the server, newest first: they go on, and stay in the list, when the page is closed. */
export function useJobs() {
  const [jobs, setJobs] = useState<Job[] | null>(null)
  const [waiting, setWaiting] = useState<ServerJob[]>([]) // for the GPU; the service doesn't know them yet
  const refresh = useCallback(async () => {
    const waiting = await waitingJobs("wan") // first, so that none is missing in between
    setJobs(await getJson<Job[]>(`${API}/jobs?limit=200`))
    setWaiting(waiting)
  }, [])
  const busy = waiting.some(isActive) || !!jobs?.some((j) => !isOver(j))
  usePolling(refresh, busy ? 1000 : 5000, useVisible())
  return { jobs, waiting, refresh }
}

export type Use = Record<"settings" | "source" | "motion", (job: Job) => void> & { seed: (seed: number) => void }

export function JobList({ jobs, waiting, refresh, use }: { jobs: Job[] | null; waiting: ServerJob[]; refresh: () => Promise<void>; use: Use }) {
  // Another tool that waits for the GPU has "unload" put into this queue. It isn't work of anybody here.
  const shown = (jobs ?? []).filter((j) => j.kind === "animate" || j.kind === "clip" || j.kind === "motion" || (!isOver(j) && j.kind !== "unload"))
  const finished = shown.filter(isOver)
  const queued = shown.filter((j) => j.status === "queued")
  const all = (list: Job[], query = "") => attempt(async () => {
    await Promise.all(list.map((j) => request(`${API}/jobs/${j.id}${query}`, { method: "DELETE" })))
    await refresh()
  })
  if (!shown.length && !waiting.length) return <Empty icon={Clapperboard}>Your videos appear here. New work can be added at any time: it waits in line, also when you close this page.</Empty>
  return (
    <div className="space-y-3">
      <div className="flex min-h-8 flex-wrap items-center justify-end gap-2">
        {queued.length > 0 && (
          <Button variant="ghost" size="sm" className="text-destructive" onClick={() => all(queued)}>
            Cancel {queued.length} queued
          </Button>
        )}
        {finished.length > 0 && (
          <Button variant="ghost" size="sm" title="Takes the finished ones out of this list. The videos stay in the outputs." onClick={() => all(finished, "?remove=true")}>
            Clear finished
          </Button>
        )}
      </div>
      <WaitingJobs jobs={waiting} refresh={refresh} />
      <ul className="space-y-3">
        {shown.map((job) => (
          <JobCard key={job.id} job={job} refresh={refresh} use={use} />
        ))}
      </ul>
    </div>
  )
}

function JobCard({ job, refresh, use }: { job: Job; refresh: () => Promise<void>; use: Use }) {
  const { status, progress, info, params } = job
  const [shown, setShown] = useState<"video" | "pose" | "before">("video")
  const wait = useGpuWait()
  const over = isOver(job)
  const video = job.videos[0]?.url
  const made = job.kind === "animate" || job.kind === "clip"
  const from = params.motion_name ?? params.video ?? (job.kind === "clip" ? params.image : undefined)
  const remove = () => attempt(async () => {
    await request(`${API}/jobs/${job.id}${over ? "?remove=true" : ""}`, { method: "DELETE" })
    await refresh()
  })
  return (
    <li className="bg-card space-y-3 rounded-lg border p-3">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="font-medium">
            {KINDS[job.kind] ?? job.kind}
            {job.kind === "animate" && params.mode === "replace" && <span className="text-muted-foreground font-normal"> · replaced the person</span>}
            {!!from && <span className="text-muted-foreground font-normal"> · {String(from)}</span>}
          </p>
          {job.prompt && (
            <p className="text-muted-foreground line-clamp-2" title={job.prompt}>
              {job.prompt}
            </p>
          )}
        </div>
        <Button variant="ghost" size="icon" className="size-7" aria-label={over ? "Remove from the list" : "Cancel"} title={over ? "Remove from the list. The video stays in the outputs" : "Cancel"} onClick={remove}>
          <X />
        </Button>
      </div>

      {!over && (
        <div className="space-y-2">
          {status === "running" && progress.total > 0 && <Progress value={(100 * progress.step) / progress.total} />}
          <p className="text-muted-foreground flex items-center gap-2 text-xs">
            {status === "running" && <Loader2 className="text-primary size-3.5 shrink-0 animate-spin" />}
            <span className="min-w-0 flex-1">
              {status === "queued" ? (wait ?? `Waiting in the queue${job.queue_position ? ` (position ${job.queue_position})` : ""}`) : job.message || "Working…"}
              {status === "running" && progress.total > 0 && ` · step ${progress.step} of ${progress.total}`}
            </span>
            {status === "running" && job.started && <Elapsed since={job.started * 1000} />}
          </p>
          {job.preview && <img src={job.preview} alt="Preview of the video" className="mx-auto max-h-[50vh] rounded-md" />}
        </div>
      )}
      {status === "error" && <Notice>{job.error || "It failed"}</Notice>}
      {status === "cancelled" && <p className="text-muted-foreground text-xs">Cancelled</p>}
      {info.fitted === false && <Notice tone="warning">No person was found in the character's picture, so the motion could not be fitted to it. It works best with a picture that shows the whole body from the front.</Notice>}
      {info.face === null && <Notice tone="warning">No face was found in the video, so it is as it was before that step.</Notice>}
      {info.face?.found === false && <Notice tone="warning">No face was found in the picture of the face, so all of the picture was used. It works best with a clear one of only the face.</Notice>}
      {!!info.missing && info.missing > (info.frames ?? 0) / 10 && <Notice tone="warning">{`The person can't be seen in ${plural(info.missing, "frame")} of ${info.frames}.`}</Notice>}

      {video ? (
        <>
          <video key={shown} src={shown === "video" ? video : job.extras[shown]} controls loop muted autoPlay={job.kind === "motion" || shown !== "video"} preload="metadata" className={cn("mx-auto max-h-[60vh] rounded-md", info.transparent && "checkerboard")} />
          <div className="flex flex-wrap items-center gap-1.5">
            {made && (
              <>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="outline" size="sm">
                      <Download /> Download <ChevronDown />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent>
                    {(info.transparent ? TRANSPARENT_FORMATS : FORMATS).map(([label, query]) => (
                      <DropdownMenuItem key={query} asChild>
                        <a href={`${video}?${query}&download=true`} download>
                          {label}
                        </a>
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuContent>
                </DropdownMenu>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="outline" size="sm">
                      Use it <ChevronDown />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent>
                    <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.settings(job)}>Use its prompt and settings</DropdownMenuItem>
                    {job.seed != null && <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.seed(job.seed!)}>Use its seed</DropdownMenuItem>}
                    <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.source(job)}>Use it as the video with the motion</DropdownMenuItem>
                    <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.motion(job)}>Add it to the motions</DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
                {(["before", "pose"] as const).map(
                  (what) =>
                    job.extras[what] && (
                      <Button key={what} variant="ghost" size="sm" aria-pressed={shown === what} onClick={() => setShown(shown === what ? "video" : what)}>
                        {shown === what ? "Show the video" : what === "pose" ? "Show the skeleton" : "Show it before the face"}
                      </Button>
                    ),
                )}
              </>
            )}
            <Facts
              items={[
                info.size && `${info.size[0]} × ${info.size[1]}`,
                info.seconds != null && `${seconds(info.seconds)} at ${Math.round(info.fps ?? 0)} fps`,
                job.seed != null && `seed ${job.seed}`,
                !!job.started && !!job.finished && `made in ${seconds(job.finished - job.started)}`,
              ]}
            />
          </div>
        </>
      ) : (
        status === "done" && (made || job.kind === "motion") && <p className="text-muted-foreground text-xs">The video was deleted.</p>
      )}
    </li>
  )
}
