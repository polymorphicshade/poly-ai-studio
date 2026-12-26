import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { toast } from "sonner"
import { attempt, getJson, message } from "./api"
import { uid } from "./format"
import { readStored, useLatest, writeStored } from "./hooks"
import { isActive, type JobList, JOBS_CHANGED, jobsChanged, removeJob, removeJobs, type ServerJob, startJob } from "./jobs"

/** What to do: a request to a service, and how it is called in the list. */
export type Job = { label: string; text?: string; path: string; body: FormData | object }
export type Entry<R> = {
  id: string
  label: string
  text?: string
  state: "queued" | "running" | "done" | "error"
  started?: number // on the clock of this computer
  message?: string
  progress: { step: number; total: number }
  job?: ServerJob // once the server has it
  result?: R
  error?: string
  fresh: boolean // it was started here, not before the page was loaded
}
type Sending = { id: string; job: Job; error?: string }

const POLL = 1000

/** Marks what belongs to a workspace of this browser. The server has the jobs of all of them. */
export function tagOf(storageKey: string): string {
  let browser = readStored("browser", "")
  if (!browser) writeStored("browser", (browser = uid()))
  return `${browser}/${storageKey}`
}

/**
 * A workspace's jobs, one after another, and their results, newest first. The server does and keeps them, so they are
 * still there after the page was closed. What a job sends is settled when it is added, so changing the settings
 * afterwards doesn't affect it. ``load`` makes the result to show from a finished job; ``onDone`` runs when one that was
 * started here is done.
 */
export function useQueue<R>(storageKey: string, load: (job: ServerJob) => R | Promise<R>, onDone?: (job: ServerJob) => void) {
  const [tag] = useState(() => tagOf(storageKey))
  const [jobs, setJobs] = useState<ServerJob[]>([])
  const [sending, setSending] = useState<Sending[]>([])
  const [results, setResults] = useState<Record<string, { result?: R; error?: string }>>({})
  const ahead = useRef(0) // seconds that this computer's clock is ahead of the server's
  const round = useRef(0) // counts questions and changes, so that an answer from before a change isn't used
  const mine = useRef(new Set<string>())
  const dropped = useRef(new Set<string>()) // cancelled before the server had it
  const told = useRef(new Set<string>())
  const loading = useRef(new Set<string>())
  const chain = useRef(Promise.resolve())
  const latest = useLatest({ load, onDone, jobs, sending })

  const change = useCallback((update: (now: ServerJob[]) => ServerJob[]) => {
    round.current++
    setJobs(update)
  }, [])
  const refresh = useCallback(async () => {
    const asked = ++round.current
    const { time, jobs } = await getJson<JobList>(`/api/jobs?${new URLSearchParams({ tag, limit: "200" })}`)
    if (asked !== round.current) return
    ahead.current = Date.now() / 1000 - time
    setJobs(jobs)
  }, [tag])

  const busy = sending.some((s) => !s.error) || jobs.some(isActive)
  const working = jobs.some(isActive)
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>
    let stopped = false
    const tick = async () => {
      await refresh().catch(() => {}) // it goes on without us
      if (!stopped && working) timer = setTimeout(tick, POLL)
    }
    tick()
    const again = () => void refresh().catch(() => {})
    addEventListener(JOBS_CHANGED, again)
    return () => {
      stopped = true
      clearTimeout(timer)
      removeEventListener(JOBS_CHANGED, again)
    }
  }, [refresh, working])

  useEffect(() => {
    for (const job of jobs) {
      if (mine.current.has(job.id) && !told.current.has(job.id) && (job.freed || job.warning)) {
        told.current.add(job.id)
        if (job.freed) toast.info(`Unloaded ${job.freed} to make room on the GPU`)
        if (job.warning) toast.warning(job.warning)
      }
      if (job.status !== "done" || loading.current.has(job.id)) continue
      loading.current.add(job.id)
      Promise.resolve()
        .then(() => latest.current.load(job))
        .then((result) => ({ result }), (e) => ({ error: message(e) }))
        .then((made) => {
          setResults((now) => ({ ...now, [job.id]: made }))
          if (mine.current.has(job.id)) latest.current.onDone?.(job)
        })
    }
  }, [jobs, latest])

  const add = useCallback(
    (list: Job[]) => {
      const added = list.map((job) => ({ id: uid(), job }))
      setSending((now) => [...added.toReversed(), ...now])
      const post = async () => {
        for (const { id, job } of added) {
          if (dropped.current.has(id)) continue
          const done = () => setSending((now) => now.filter((s) => s.id !== id))
          try {
            const made = await startJob(job.path, job.body, { label: job.label, text: job.text, tag })
            if (dropped.current.has(id)) await removeJob(made.id).catch(() => {})
            else {
              mine.current.add(made.id)
              change((now) => [made, ...now.filter((j) => j.id !== made.id)])
            }
            done()
          } catch (e) {
            setSending((now) => now.map((s) => (s.id === id ? { ...s, error: message(e) } : s)))
          }
        }
      }
      chain.current = chain.current.then(post) // one after the other, so that they keep their order
    },
    [change, tag],
  )
  /** Changes the list here at once, and then on the server. */
  const settle = useCallback(
    async (stays: (job: ServerJob) => boolean, work: () => Promise<unknown>) => {
      change((now) => now.filter(stays))
      await attempt(work)
      jobsChanged()
    },
    [change],
  )
  /** Takes a job out of the list. If it isn't finished, it is cancelled. */
  const remove = useCallback(
    (id: string) => {
      if (latest.current.sending.some((s) => s.id === id)) {
        dropped.current.add(id)
        return setSending((now) => now.filter((s) => s.id !== id))
      }
      settle((j) => j.id !== id, () => removeJob(id))
    },
    [latest, settle],
  )
  const cancelQueued = useCallback(() => {
    for (const s of latest.current.sending) dropped.current.add(s.id)
    setSending([])
    settle((j) => j.status !== "queued", () => removeJobs(tag, "queued"))
  }, [latest, settle, tag])
  const clear = useCallback(() => {
    setSending((now) => now.filter((s) => !s.error))
    settle(isActive, () => removeJobs(tag, "finished"))
  }, [settle, tag])

  const entries = useMemo<Entry<R>[]>(
    () => [
      ...sending.map(({ id, job, error }) => ({ id, label: job.label, text: job.text, state: error ? ("error" as const) : ("queued" as const), message: "Sending…", progress: { step: 0, total: 0 }, error, fresh: true })),
      ...jobs.map((job) => {
        const { result, error } = results[job.id] ?? {}
        const { id, status, progress, started } = job
        const state: Entry<R>["state"] = status === "queued" || status === "running" ? status : status === "done" && !error ? (result === undefined ? "running" : "done") : "error"
        return {
          id, job, progress, result, state, label: job.label || job.path, text: job.text || undefined, message: job.message || undefined,
          started: started && isActive(job) ? (started + ahead.current) * 1000 : undefined,
          error: error ?? job.error ?? (status === "cancelled" ? "This was cancelled" : undefined), fresh: mine.current.has(id),
        }
      }),
    ],
    [jobs, sending, results],
  )
  const queued = entries.filter((e) => e.state === "queued").length
  return useMemo(() => ({ entries, queued, busy, add, remove, cancelQueued, clear }), [entries, queued, busy, add, remove, cancelQueued, clear])
}
