import { cn } from "cn"
import { ListChecks, Loader2, X } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { ApiError, attempt, getJson, send } from "../lib/api"
import { seconds, title } from "../lib/format"
import { usePolling } from "../lib/hooks"
import { doing, isActive, type JobList, JOBS_CHANGED, jobsChanged, jobUrl, removeJob, type ServerJob } from "../lib/jobs"
import { useStatus } from "../lib/status"
import { tools } from "../tools"
import { Elapsed } from "./audio-input"
import { Facts } from "./common"
import { Notice } from "./fields"
import { Button } from "./ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "./ui/dialog"
import { Progress } from "./ui/progress"

const nameOf = (service: string) => tools.find((t) => t.id === service)?.name ?? service

/** What everybody's work is up to, whichever page or program started it. */
export function JobsButton() {
  const active = useStatus().status?.jobs?.active ?? 0
  return (
    <Dialog>
      <DialogTrigger asChild>
        <Button variant="ghost" size={active ? "sm" : "icon"} aria-label={active ? `Jobs: ${active} waiting or running` : "Jobs"} title="Jobs: what is being made, and what was">
          {active ? <Loader2 className="text-primary animate-spin" /> : <ListChecks />}
          {active > 0 && <span className="tabular-nums">{active}</span>}
        </Button>
      </DialogTrigger>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] flex-col gap-3 sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Jobs</DialogTitle>
          <DialogDescription>They go on when you close this page. Removing one from the list keeps the files it made.</DialogDescription>
        </DialogHeader>
        <List />
      </DialogContent>
    </Dialog>
  )
}

function List() {
  const [list, setList] = useState<JobList | null>(null)
  const load = useCallback(async () => setList(await getJson<JobList>("/api/jobs?limit=200")), [])
  usePolling(load, 1000)
  const change = (work: () => Promise<unknown>) =>
    attempt(async () => {
      await work()
      jobsChanged()
      await load()
    })
  if (!list) return <Loader2 className="text-muted-foreground mx-auto my-8 size-6 animate-spin" />
  const { jobs, time } = list
  const ahead = Date.now() / 1000 - time
  if (!jobs.length) return <p className="text-muted-foreground py-8 text-center">Nothing was made yet, or it was cleared.</p>
  return (
    <>
      {jobs.some((j) => !isActive(j)) && (
        <Button variant="ghost" size="sm" className="self-end" title="Takes the finished ones out of this list, and out of the tools" onClick={() => change(() => send("DELETE", "/api/jobs?status=finished"))}>
          Clear finished
        </Button>
      )}
      <ul className="-mr-3 min-h-0 space-y-2 overflow-y-auto pr-3">
        {jobs.map((job) => (
          <JobRow key={job.id} job={job} ahead={ahead} onRemove={() => change(() => removeJob(job.id))} />
        ))}
      </ul>
    </>
  )
}

/** large: what was made is there to be looked at, not only to find it. */
export function JobRow({ job, ahead, onRemove, large }: { job: ServerJob; ahead: number; onRemove: () => void; large?: boolean }) {
  const { status, progress, started, finished } = job
  const active = isActive(job)
  const what = active ? "Cancel" : "Remove from the list"
  return (
    <li className="bg-card space-y-2 rounded-lg border p-3">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="font-medium break-words">
            {nameOf(job.service)}
            <span className="text-muted-foreground font-normal"> · {job.label || title(job.path.split("/").at(-1)!.replaceAll("-", " "))}</span>
          </p>
          {job.text && <p className="text-muted-foreground line-clamp-2 text-xs">{job.text}</p>}
        </div>
        <Button variant="ghost" size="icon" className="size-7" aria-label={what} title={what} onClick={onRemove}>
          <X />
        </Button>
      </div>
      {active && (
        <>
          {status === "running" && progress.total > 1 && <Progress value={(100 * progress.step) / progress.total} />}
          <p className="text-muted-foreground flex items-center gap-2 text-xs">
            {status === "running" && <Loader2 className="text-primary size-3.5 shrink-0 animate-spin" />}
            <span className="min-w-0 flex-1">{doing(job) || "Working…"}</span>
            {status === "running" && started && <Elapsed since={(started + ahead) * 1000} />}
          </p>
        </>
      )}
      {status === "error" && <Notice>{job.error}</Notice>}
      <Outputs job={job} large={large} />
      {!active && <Facts items={[status === "cancelled" && "Cancelled", finished != null && new Date((finished + ahead) * 1000).toLocaleString(), !!started && !!finished && `took ${seconds(finished - started)}`]} />}
    </li>
  )
}

const BUTTON = "text-primary text-xs underline"

function Outputs({ job, large }: { job: ServerJob; large?: boolean }) {
  const type = job.result?.type ?? ""
  const pictures = new Set(job.jobs.flatMap((j) => (Array.isArray(j.images) ? j.images : [])))
  if (!job.outputs.length) return null
  return (
    <div className="flex flex-wrap items-center gap-2">
      {job.outputs.map((url, i) => {
        if (type.startsWith("audio/")) return <audio key={url} controls preload="none" src={url} className="w-full" />
        const picture = type.startsWith("image/") || pictures.has(url)
        if (large && !picture && type !== "application/zip") return <video key={url} src={url} controls loop preload="metadata" className="checkerboard max-h-96 rounded-md" />
        return (
          <a key={url} href={url} target="_blank" rel="noreferrer" className={cn(!picture && BUTTON)}>
            {picture ? <img src={url} alt={`Result ${i + 1}`} loading="lazy" className={cn("checkerboard rounded-md object-contain", large ? "max-h-96" : "h-20")} /> : type === "application/zip" ? "Download" : `Open video${job.outputs.length > 1 ? ` ${i + 1}` : ""}`}
          </a>
        )
      })}
    </div>
  )
}

/** Work that a model started for a reply: how it is going, and what came of it. */
export function StartedJobs({ ids }: { ids: string[] }) {
  if (!ids.length) return null
  return (
    <ul className="space-y-2">
      {ids.map((id) => (
        <StartedJob key={id} id={id} />
      ))}
    </ul>
  )
}

function StartedJob({ id }: { id: string }) {
  const [job, setJob] = useState<ServerJob | null>(null)
  const [gone, setGone] = useState(false) // only the last ones are kept; the files are still there
  const load = async () => {
    try {
      setJob(await getJson<ServerJob>(jobUrl(id)))
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setGone(true)
    }
  }
  usePolling(load, 2000, !gone && (!job || isActive(job)))
  const remove = () =>
    attempt(async () => {
      await removeJob(id)
      setGone(true)
      jobsChanged()
    })
  return job && !gone ? <JobRow job={job} ahead={0} onRemove={remove} large /> : null
}

/** Jobs that a service with a list of its own doesn't have yet: they wait for the GPU, or were refused when it was their turn. */
export function WaitingJobs({ jobs, refresh }: { jobs: ServerJob[]; refresh: () => Promise<unknown> }) {
  const latest = useRef(refresh)
  latest.current = refresh
  useEffect(() => {
    const again = () => void latest.current().catch(() => {})
    addEventListener(JOBS_CHANGED, again)
    return () => removeEventListener(JOBS_CHANGED, again)
  }, [])
  if (!jobs.length) return null
  return (
    <ul className="space-y-3">
      {jobs.map((job) => (
        <JobRow key={job.id} job={job} ahead={0} onRemove={() => attempt(async () => {
          await removeJob(job.id)
          jobsChanged() // refreshes this too
        })} />
      ))}
    </ul>
  )
}
