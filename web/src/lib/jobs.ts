/** Work that the server does by itself: it goes on when the page is closed. See /api/jobs in the API's documentation. */
import { ApiError, getJson, request, send } from "./api"

export type Status = "queued" | "running" | "done" | "error" | "cancelled"
export type ServerJob = {
  id: string
  service: string
  path: string
  status: Status
  label: string
  text: string
  tag: string
  progress: { step: number; total: number }
  message: string
  position: number
  error: string | null
  created: number
  started: number | null
  finished: number | null
  freed: string | null
  warning: string | null
  jobs: Record<string, unknown>[] // what the service itself says about the work, if it has a queue of its own
  result: { url: string; type: string; size: number; meta: Record<string, unknown> | null } | null
  outputs: string[]
}
export type JobList = { time: number; total: number; jobs: ServerJob[] }

export const isActive = (job: ServerJob) => job.status === "queued" || job.status === "running"
export const jobUrl = (id: string) => `/api/jobs/${id}`

/** Tells everything on the page that shows jobs that there are others now. */
export const JOBS_CHANGED = "ai-studio-jobs"
export const jobsChanged = () => dispatchEvent(new Event(JOBS_CHANGED))

type About = { label?: string; text?: string; tag?: string }

/** Starts a job with a request that a service takes: its address, such as /api/chatterbox/tts/turbo, and the body. */
export async function startJob(path: string, body: FormData | object, { label, text, tag }: About = {}): Promise<ServerJob> {
  const headers: Record<string, string> = {}
  for (const [name, value] of [["X-Job-Label", label], ["X-Job-Text", text && [...text].slice(0, 500).join("")], ["X-Job-Tag", tag]]) if (value) headers[name!] = encodeURIComponent(value)
  const job = await send<ServerJob>("POST", path.replace(/^\/api\//, "/api/jobs/"), body, { headers })
  jobsChanged()
  return job
}

/** Takes a job out of the list, and stops it if it isn't finished. */
export async function removeJob(id: string): Promise<void> {
  try {
    await request(jobUrl(id), { method: "DELETE" })
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 404)) throw e
  }
}

export const removeJobs = (tag: string, status: "finished" | "queued" | "all") => send("DELETE", `/api/jobs?${new URLSearchParams({ tag, status })}`)

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

/**
 * Starts a job for a service with a queue of its own, which then lists it. What is wrong with the request is thrown,
 * if it shows within a moment. If the GPU is busy, the service only gets the request later.
 */
export async function submitJob(path: string, body: FormData | object, about?: About): Promise<void> {
  let job = await startJob(path, body, about)
  for (let i = 0; i < 10 && isActive(job) && !job.jobs.length; i++) {
    await pause(200)
    job = await getJson<ServerJob>(jobUrl(job.id))
  }
  if (job.status === "error" && !job.jobs.length) {
    await removeJob(job.id).catch(() => {})
    throw new Error(job.error ?? "It failed")
  }
}

/** Jobs of such a service that it doesn't have yet, or that it refused when their turn came. */
export async function waitingJobs(service: string): Promise<ServerJob[]> {
  const { jobs } = await getJson<JobList>(`/api/jobs?${new URLSearchParams({ service, limit: "200" })}`)
  return jobs.filter((j) => !j.jobs.length && (isActive(j) || j.status === "error"))
}

/** The answer to a request that was started as a job, as soon as it begins. ``signal`` takes the request back until then. */
export async function answerOf(id: string, signal: AbortSignal): Promise<Response> {
  const remove = () => void removeJob(id).catch(() => {})
  try {
    signal.throwIfAborted()
    const response = await request(`${jobUrl(id)}/result?wait=true`, { signal })
    // Once it was read, there is nothing to keep: the service has it.
    return new Response(response.body?.pipeThrough(new TransformStream({ flush: remove })) ?? null, response)
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 0)) remove() // when only the connection broke, the work goes on
    throw e
  }
}

/** What a job is doing, in words. */
export function doing({ status, message, progress: { step, total } }: Pick<ServerJob, "status" | "message" | "progress">): string {
  if (status === "queued") return message || "Queued"
  return [message || (total ? "Working" : ""), total > 1 && `step ${step} of ${total}`].filter(Boolean).join(" · ")
}
