import { ChevronDown, Clapperboard, Download, Loader2, X } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { Elapsed } from "@/components/audio-input"
import { Facts } from "@/components/common"
import { Notice } from "@/components/fields"
import { Empty, useGpuWait } from "@/components/service"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Progress } from "@/components/ui/progress"
import { attempt, getJson, request } from "@/lib/api"
import { seconds, title } from "@/lib/format"
import { usePolling, useStored, useVisible } from "@/lib/hooks"
import { API, isOver, type Job } from "./api"

/** All jobs of the server, newest first: they go on, and stay in the list, when the page is closed. */
export function useJobs() {
  const [jobs, setJobs] = useState<Job[] | null>(null)
  const [hidden, setHidden] = useStored<string[]>("framepack.hidden", [])
  const refresh = useCallback(async () => setJobs(await getJson<Job[]>(`${API}/jobs?limit=200`)), [])
  const busy = !!jobs?.some((j) => !isOver(j))
  usePolling(refresh, busy ? 1000 : 5000, useVisible())
  /** Takes finished jobs out of the list. Their videos stay in the outputs folder. */
  const hide = (ids: string[]) => {
    const known = new Set(jobs?.map((j) => j.id))
    setHidden([...hidden.filter((id) => known.has(id)), ...ids])
  }
  return { jobs: jobs?.filter((j) => !hidden.includes(j.id)) ?? null, refresh, hide }
}

export type Use = { extend: (job: Job) => void; process: (job: Job) => void; join: (job: Job) => void; start: (job: Job) => void; seed: (seed: number) => void }

export function JobList({ jobs, refresh, hide, use }: ReturnType<typeof useJobs> & { use: Use }) {
  if (!jobs?.length) return <Empty icon={Clapperboard}>Your videos appear here. New work can be added at any time: it waits in line, also when you close this page.</Empty>
  const queued = jobs.filter((j) => j.status === "queued").length
  const over = jobs.filter(isOver).map((j) => j.id)
  return (
    <div className="mx-auto max-w-4xl space-y-3">
      <div className="flex min-h-8 flex-wrap items-center gap-2">
        <h2 className="mr-auto font-medium">Videos</h2>
        {queued > 0 && (
          <Button variant="ghost" size="sm" className="text-destructive" onClick={() => attempt(async () => {
            await request(`${API}/jobs`, { method: "DELETE" })
            await refresh()
          })}>
            Cancel {queued} queued
          </Button>
        )}
        {over.length > 0 && (
          <Button variant="ghost" size="sm" title="Takes the finished ones out of this list. The files stay." onClick={() => hide(over)}>
            Clear finished
          </Button>
        )}
      </div>
      <ul className="space-y-3">
        {jobs.map((job) => (
          <JobCard key={job.id} job={job} refresh={refresh} hide={() => hide([job.id])} use={use} />
        ))}
      </ul>
    </div>
  )
}

function JobCard({ job, refresh, hide, use }: { job: Job; refresh: () => Promise<void>; hide: () => void; use: Use }) {
  const { status, progress, files } = job
  const wait = useGpuWait()
  const over = isOver(job)
  const cancel = () => attempt(async () => {
    await request(`${API}/jobs/${job.id}`, { method: "DELETE" })
    await refresh()
  })
  return (
    <li className="bg-card space-y-3 rounded-lg border p-3">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="font-medium">
            {title(job.kind)}
            {job.model_type && job.model_type.toLowerCase() !== job.kind && <span className="text-muted-foreground font-normal"> · {job.model_type}</span>}
          </p>
          {job.prompt && <p className="text-muted-foreground line-clamp-2" title={job.prompt}>{job.prompt}</p>}
        </div>
        <Button variant="ghost" size="icon" className="size-7" aria-label={over ? "Remove from the list" : "Cancel"} title={over ? "Remove from the list" : "Cancel"} onClick={over ? hide : cancel}>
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
              {progress.total > 0 && ` · ${Math.round((100 * progress.step) / progress.total)}%`}
            </span>
            {status === "running" && job.started && <Elapsed since={job.started * 1000} />}
          </p>
          {job.preview && <img src={job.preview} alt="Preview of the video" className="w-full rounded-md" />}
        </div>
      )}
      {status === "error" && <Notice>{job.error || "It failed"}</Notice>}
      {status === "cancelled" && <p className="text-muted-foreground text-xs">Cancelled{job.videos.length > 0 && ". This is what there was:"}</p>}

      {job.videos.map((video, i) => (
          <div key={video.url} className="space-y-2">
            {!over && <p className="text-muted-foreground text-xs">What there is so far:</p>}
            {video.format === "gif" ? <img src={video.url} alt="Result" className="mx-auto max-h-[60vh] rounded-md" /> : <Clip url={video.url} final={over} />}
            {over && (
              <div className="flex flex-wrap items-center gap-1.5">
                <Button asChild variant="outline" size="sm">
                  <a href={video.url} download={`${job.kind}-${job.id}${job.videos.length > 1 ? `-${i + 1}` : ""}.${video.format ?? "mp4"}`}>
                    <Download /> Download
                  </a>
                </Button>
                {video.format !== "gif" && (
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="outline" size="sm">
                        Use it <ChevronDown />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent>
                      <DropdownMenuItem onSelect={() => use.extend(job)}>Extend it</DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => use.start(job)}>Start a new video from its last frame</DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => use.process(job)}>Upscale, convert or filter it</DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => use.join(job)}>Join it with others</DropdownMenuItem>
                      {job.seed != null && <DropdownMenuItem onSelect={() => use.seed(job.seed!)}>Use its seed</DropdownMenuItem>}
                      <DropdownMenuItem asChild>
                        <a href={`${video.url}/last-frame`} target="_blank" rel="noreferrer">
                          Show its last frame
                        </a>
                      </DropdownMenuItem>
                      {files?.metadata && (
                        <DropdownMenuItem asChild>
                          <a href={files.metadata} target="_blank" rel="noreferrer">
                            Show its settings
                          </a>
                        </DropdownMenuItem>
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>
                )}
                <Facts items={[job.seed != null && `seed ${job.seed}`, !!job.started && !!job.finished && `made in ${seconds(job.finished - job.started)}`]} />
              </div>
            )}
          </div>
      ))}
    </li>
  )
}

/** A video. One that isn't finished gets longer at the same address, so it is loaded again now and then. */
function Clip({ url, final }: { url: string; final: boolean }) {
  const [round, setRound] = useState(0)
  useEffect(() => {
    if (final) return
    const timer = setInterval(() => setRound((n) => n + 1), 30_000)
    return () => clearInterval(timer)
  }, [final])
  return <video src={final ? url : `${url}?round=${round}`} controls loop muted autoPlay={!final} preload="metadata" className="mx-auto max-h-[60vh] rounded-md" />
}
