import { Loader2, X } from "lucide-react"
import { Elapsed } from "@/components/audio-input"
import { Notice } from "@/components/fields"
import { WaitingJobs } from "@/components/jobs"
import { useGpuWait } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Progress } from "@/components/ui/progress"
import { attempt, request } from "@/lib/api"
import { doing } from "@/lib/jobs"
import { API, isWorking, type Job } from "./api"
import type { Editor } from "./project"

/** The work of one kind that waits, goes on or failed. */
export function Work({ kind, editor }: { kind: Job["kind"]; editor: Editor }) {
  const path = kind === "change" ? "/changes" : "/export"
  const waiting = editor.waiting.filter((j) => j.path.endsWith(path))
  const jobs = (editor.project?.jobs ?? []).filter((j) => j.kind === kind && (isWorking(j) || j.status === "error"))
  if (!waiting.length && !jobs.length) return null
  return (
    <div className="space-y-3" aria-live="polite">
      <WaitingJobs jobs={waiting} refresh={editor.refresh} />
      {jobs.map((job) => (
        <Card key={job.id} job={job} editor={editor} />
      ))}
    </div>
  )
}

function Card({ job, editor }: { job: Job; editor: Editor }) {
  const wait = useGpuWait()
  const { step, total } = job.progress
  const label = isWorking(job) ? "Cancel" : "Remove"
  const remove = () => attempt(async () => {
    await request(`${API}/jobs/${job.id}`, { method: "DELETE" })
    await editor.refresh()
  })
  return (
    <div className="bg-card space-y-2 rounded-lg border p-3">
      <div className="flex items-start gap-2">
        <p className="line-clamp-2 min-w-0 flex-1 text-xs font-medium">{job.params.prompt ?? "The finished video"}</p>
        <Button type="button" variant="ghost" size="icon" className="size-7" aria-label={label} title={label} onClick={remove}>
          <X />
        </Button>
      </div>
      {job.status === "error" ? (
        <Notice>{job.error}</Notice>
      ) : (
        <>
          {total > 1 && <Progress value={(100 * step) / total} />}
          <p className="text-muted-foreground flex items-center gap-2 text-xs">
            <Loader2 className="text-primary size-3.5 shrink-0 animate-spin" />
            <span className="min-w-0 flex-1">{doing(job) || (job.kind === "change" && wait) || "Working"}</span>
            {job.started && <Elapsed since={job.started * 1000} />}
          </p>
          {job.preview && <img src={job.preview} alt="What it looks like so far" className="mx-auto max-h-48 rounded-md" />}
        </>
      )}
    </div>
  )
}
