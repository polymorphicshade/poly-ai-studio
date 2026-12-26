import { Clapperboard, Download, EllipsisVertical, FileDown, FileUp, Loader2, Save, X } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { Elapsed } from "@/components/audio-input"
import { Facts } from "@/components/common"
import { confirm } from "@/components/dialogs"
import { Notice, Section } from "@/components/fields"
import { WaitingJobs } from "@/components/jobs"
import { Empty, useGpuWait } from "@/components/service"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Progress } from "@/components/ui/progress"
import { fetchFile } from "@/components/video"
import { attempt, form, getJson, request, send } from "@/lib/api"
import { plural, seconds, title } from "@/lib/format"
import { usePolling, useVisible } from "@/lib/hooks"
import { isActive, type ServerJob, waitingJobs } from "@/lib/jobs"
import { API, isGeneration, isOver, type Job, type ServerVideo, type State } from "./api"
import { type Use, UseMenu } from "./use"

const KINDS: Record<string, string> = { postprocess: "Process", reassemble: "Video from frames" }
const kindOf = (job: Job) => KINDS[job.kind] ?? title(job.kind)

/** All jobs of the server, newest first: they go on, and stay in the list, when the page is closed. */
export function useJobs() {
  const [jobs, setJobs] = useState<Job[] | null>(null)
  const [waiting, setWaiting] = useState<ServerJob[]>([]) // for the GPU; the service doesn't know them yet
  const refresh = useCallback(async () => {
    const waiting = await waitingJobs("framepack") // first, so that none is missing in between
    setJobs(await getJson<Job[]>(`${API}/jobs?limit=500`))
    setWaiting(waiting)
  }, [])
  const busy = waiting.some(isActive) || !!jobs?.some((j) => !isOver(j))
  usePolling(refresh, busy ? 1000 : 5000, useVisible())
  return { jobs, waiting, refresh }
}

const videoOf = (job: Job, index: number): ServerVideo => {
  const { url } = job.videos[index]
  const metadata = job.files?.metadata
  return {
    job: index ? `${job.id}/${index}` : job.id,
    url,
    name: `Result of ${kindOf(job)}${job.prompt ? `: ${job.prompt}` : ""}`,
    lastFrame: `${url}/last-frame`,
    seed: job.seed,
    settings: metadata ? async () => send<State>("POST", `${API}/metadata`, form({ file: await fetchFile(metadata, "video.json") })) : undefined,
  }
}

const say = ({ loaded, problems }: { loaded: number; problems: string[] }) => {
  if (loaded) toast.success(`Added ${plural(loaded, "video")} to the queue`)
  if (problems.length) toast.warning(problems.join("\n"))
}

type Actions = { refresh: () => Promise<void>; use: Use; onFrames: (set: string) => void }

export function JobList({ jobs, waiting: coming, ...actions }: { jobs: Job[] | null; waiting: ServerJob[] } & Actions) {
  const { refresh } = actions
  const [saved, setSaved] = useState(0) // videos that were waiting when the app stopped
  const input = useRef<HTMLInputElement>(null)
  const loadSaved = useCallback(async () => setSaved((await getJson<{ waiting: number }>(`${API}/queue/saved`)).waiting), [])
  useEffect(() => {
    loadSaved().catch(() => {})
  }, [loadSaved])

  const all = jobs ?? []
  const ids = new Set(all.map((j) => j.id))
  const top = all.filter((j) => !j.parent || !ids.has(j.parent))
  const parts = (job: Job) => (job.children ?? []).flatMap((url) => all.find((j) => url.endsWith(`/${j.id}`)) ?? []) // in the order of the plot
  const queued = all.filter((j) => j.status === "queued" && j.kind !== "plot").length
  const waiting = all.some((j) => isGeneration(j) && !isOver(j))

  const change = (work: () => Promise<unknown>) => attempt(async () => {
    await work()
    await Promise.all([refresh(), loadSaved()])
  })
  const cancelAll = async () => {
    if (await confirm({ title: `Cancel ${plural(queued, "video")}?`, description: "Those waiting in the queue are not made. The one that is running goes on.", action: "Cancel them", destructive: true })) change(() => request(`${API}/jobs`, { method: "DELETE" }))
  }
  return (
    <div className="mx-auto max-w-4xl space-y-3">
      <div className="flex min-h-8 flex-wrap items-center gap-2">
        <h2 className="mr-auto font-medium">Videos</h2>
        {queued > 0 && (
          <Button variant="ghost" size="sm" className="text-destructive" onClick={cancelAll}>
            Cancel {queued} queued
          </Button>
        )}
        {all.some(isOver) && (
          <Button variant="ghost" size="sm" title="Takes the finished ones out of this list. They stay in the outputs." onClick={() => change(() => request(`${API}/jobs/finished`, { method: "DELETE" }))}>
            Clear finished
          </Button>
        )}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" className="size-8" aria-label="Queue" title="Export or import the queue">
              <EllipsisVertical />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem asChild disabled={!waiting}>
              <a href={`${API}/queue/export`} download="queue_export.zip">
                <FileDown /> Export the queue
              </a>
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => input.current?.click()}>
              <FileUp /> Import a queue
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <input ref={input} type="file" hidden aria-label="Queue file" accept=".zip,.json" onChange={(e) => {
          const file = e.target.files?.[0]
          e.target.value = ""
          if (file) change(async () => say(await send("POST", `${API}/queue/import`, form({ file }))))
        }} />
      </div>
      {saved > 0 && (
        <Notice tone="info">
          <span className="flex flex-wrap items-center gap-2">
            <span className="mr-auto">{plural(saved, "video")} had not been made when AI Studio last stopped.</span>
            <Button variant="outline" size="sm" onClick={() => change(async () => say(await send("POST", `${API}/queue/resume`)))}>
              Make {saved === 1 ? "it" : "them"} now
            </Button>
            <Button variant="ghost" size="sm" onClick={() => change(() => request(`${API}/queue/saved`, { method: "DELETE" }))}>
              Forget {saved === 1 ? "it" : "them"}
            </Button>
          </span>
        </Notice>
      )}
      <WaitingJobs jobs={coming} refresh={refresh} />
      {top.length ? (
        <ul className="space-y-3">
          {top.map((job) => (
            <JobCard key={job.id} job={job} parts={parts(job)} {...actions} />
          ))}
        </ul>
      ) : !coming.length && (
        <Empty icon={Clapperboard}>Your videos appear here. New work can be added at any time: it waits in line, also when you close this page.</Empty>
      )}
    </div>
  )
}

function JobCard({ job, parts = [], ...actions }: { job: Job; parts?: Job[] } & Actions) {
  const { refresh, use, onFrames } = actions
  const { status, progress, info, log } = job
  const wait = useGpuWait()
  const over = isOver(job)
  const preview = job.preview ?? parts.find((p) => p.status === "running")?.preview
  const change = (path: string, method: string) => attempt(async () => {
    await request(`${API}/jobs/${job.id}${path}`, { method })
    await refresh()
  })
  return (
    <li className="bg-card space-y-3 rounded-lg border p-3">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="font-medium">
            {job.cell ?? kindOf(job)}
            {!job.cell && job.model_type && job.model_type.toLowerCase() !== job.kind && <span className="text-muted-foreground font-normal"> · {job.model_type}</span>}
          </p>
          {job.prompt && !job.cell && <p className="text-muted-foreground line-clamp-2" title={job.prompt}>{job.prompt}</p>}
        </div>
        <Button variant="ghost" size="icon" className="size-7" aria-label={over ? "Remove from the list" : "Cancel"} title={over ? "Remove from the list" : "Cancel"} onClick={() => change(over ? "?remove=true" : "", "DELETE")}>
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
              {status === "running" && progress.total > 0 && ` · ${Math.round((100 * progress.step) / progress.total)}%`}
            </span>
            {status === "running" && job.started && <Elapsed since={job.started * 1000} />}
          </p>
          {preview && <img src={preview} alt="Preview of the video" className="w-full rounded-md" />}
        </div>
      )}
      {status === "error" && <Notice>{job.error || "It failed"}</Notice>}
      {status === "cancelled" && <p className="text-muted-foreground text-xs">Cancelled{job.videos.length > 0 && ". This is what there was:"}</p>}
      {!!info?.failed?.length && <Notice tone="warning">{`These could not be processed: ${info.failed.join(", ")}`}</Notice>}
      {info?.frames && (
        <Button variant="outline" size="sm" onClick={() => onFrames(info.frames!)}>
          Open the {plural(info.count ?? 0, "frame")}
        </Button>
      )}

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
                <UseMenu video={videoOf(job, i)} use={use}>
                  {job.files?.metadata && (
                    <DropdownMenuItem asChild>
                      <a href={job.files.metadata} target="_blank" rel="noreferrer">
                        Show its settings
                      </a>
                    </DropdownMenuItem>
                  )}
                </UseMenu>
              )}
              {i === 0 && <Facts items={[job.seed != null && job.kind !== "plot" && `seed ${job.seed}`, !!job.started && !!job.finished && `made in ${seconds(job.finished - job.started)}`]} />}
            </div>
          )}
        </div>
      ))}
      {info?.temporary && (
        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" onClick={() => change("/save", "POST")}>
            <Save /> Keep it
          </Button>
          <p className="text-muted-foreground text-xs">It is among the temporary files, and goes when they are cleaned up.</p>
        </div>
      )}
      {parts.length > 0 && (
        <Section title="The videos in it" note={`${parts.filter((p) => p.status === "done").length} of ${parts.length} made`}>
          <ul className="space-y-3">
            {parts.map((part) => (
              <JobCard key={part.id} job={part} {...actions} />
            ))}
          </ul>
        </Section>
      )}
      {over && !!log?.length && (
        <Section title="Messages">
          <pre className="text-muted-foreground max-h-[70dvh] overflow-y-auto font-mono text-xs whitespace-pre-wrap">{log.join("\n")}</pre>
        </Section>
      )}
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
