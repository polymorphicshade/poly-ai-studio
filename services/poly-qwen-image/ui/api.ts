import { createContext, useContext } from "react"
import { ApiError, getJson, request, send } from "@/lib/api"

export const API = "/api/qwen-image"

export type Variant = { name: string; label: string; description: string; approx_download_gb: number; downloaded: boolean; loaded: boolean }
export type AddOn = { repo: string; approx_download_gb: number; downloaded: boolean; loaded: boolean }
export type Models = { default: string | null; loaded: string | null; variants: Variant[]; segment?: AddOn; controlnet?: AddOn }
export type Points = [number, number] | null
export type Person = { body: Points[]; left_hand?: Points[]; right_hand?: Points[]; face?: Points[] }
export type Pose = { width: number; height: number; people: Person[] }
export type Job = {
  id: string
  kind: string
  status: "queued" | "running" | "done" | "error" | "cancelled"
  queue_position?: number | null
  progress: { step: number; total: number }
  message: string | null
  error: string | null
  started: number | null
  finished: number | null
  seed: number
  prompt: string | null
  variant: string | null
  info: { size?: [number, number]; pose?: Pose } | null
  images: string[]
  extras: Record<string, string>
  preview: string | null
  preview_step: number | null
}

export const load = async (): Promise<Models> => getJson<Models>(`${API}/models`)

export const ModelsContext = createContext<{ models: Models; reload: () => Promise<void> } | null>(null)
export function useModels() {
  const value = useContext(ModelsContext)
  if (!value) throw new Error("No models")
  return value
}

/** Starts a job and waits for it. ``signal`` cancels it on the server too. */
export async function runJob(path: string, body: FormData, update: (job: Job) => void, signal?: AbortSignal): Promise<Job> {
  let job = await send<Job>("POST", `${API}/${path}`, body, { signal })
  try {
    while (job.status === "queued" || job.status === "running") {
      update(job)
      await new Promise((resolve) => setTimeout(resolve, 600))
      signal?.throwIfAborted()
      job = await getJson<Job>(`${API}/jobs/${job.id}`, { signal })
    }
  } catch (e) {
    if (signal?.aborted) request(`${API}/jobs/${job.id}`, { method: "DELETE" }).catch(() => {}) // or it finished just now
    // It doesn't answer, or it started again and no longer knows the job.
    else if (e instanceof ApiError && [404, 502, 503].includes(e.status)) {
      throw new Error("Qwen Image stopped while it was working, and starts again by itself. Most often the computer ran out of memory (RAM): close other programs, or choose a smaller model.")
    }
    throw e
  }
  if (job.status !== "done") throw new Error(job.error || (job.status === "cancelled" ? "Cancelled" : "It failed"))
  return job
}

/** What a job is doing, in words. */
export function progressOf(job: Job | undefined): string {
  if (!job) return "Sending…"
  if (job.status === "queued") return job.queue_position ? `Queued (position ${job.queue_position})` : "Queued"
  const { step, total } = job.progress
  return total ? `${job.message || "Sampling"}: step ${step} of ${total}` : job.message || "Working…"
}
