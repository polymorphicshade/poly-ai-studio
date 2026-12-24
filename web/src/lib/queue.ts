import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { message } from "./api"
import { uid } from "./format"

export type Entry<R, P = unknown> = {
  id: string
  label: string
  text?: string
  state: "queued" | "running" | "done" | "error"
  started?: number
  progress?: P
  result?: R
  error?: string
}
export type Job<R, P = unknown> = { label: string; text?: string; run: (signal: AbortSignal, report: (progress: P) => void) => Promise<R> }

/**
 * A workspace's requests, one after another, and their results, newest first. What a job sends is settled when it
 * is added, so changing the settings afterwards doesn't affect it.
 */
export function useQueue<R, P = unknown>() {
  const [entries, setEntries] = useState<Entry<R, P>[]>([])
  const waiting = useRef<{ id: string; job: Job<R, P> }[]>([])
  const current = useRef<{ id: string; abort: AbortController } | null>(null)
  const change = useCallback((id: string, patch: Partial<Entry<R, P>>) => setEntries((now) => now.map((e) => (e.id === id ? { ...e, ...patch } : e))), [])

  const work = useCallback(async () => {
    if (current.current) return
    for (let next = waiting.current.shift(); next; next = waiting.current.shift()) {
      const { id, job } = next
      const abort = new AbortController()
      current.current = { id, abort }
      change(id, { state: "running", started: Date.now() })
      try {
        change(id, { state: "done", result: await job.run(abort.signal, (progress) => change(id, { progress })) })
      } catch (e) {
        if (abort.signal.aborted) setEntries((now) => now.filter((x) => x.id !== id))
        else change(id, { state: "error", error: message(e) })
      }
      current.current = null
    }
  }, [change])

  const add = useCallback(
    (jobs: Job<R, P>[]) => {
      const added = jobs.map((job) => ({ id: uid(), job }))
      waiting.current.push(...added)
      setEntries((now) => [...added.map(({ id, job }) => ({ id, label: job.label, text: job.text, state: "queued" as const })).reverse(), ...now])
      work()
    },
    [work],
  )
  /** Takes a job out of the queue, or stops waiting for the one that is running. */
  const cancel = useCallback((id: string) => {
    if (current.current?.id === id) return current.current.abort.abort()
    waiting.current = waiting.current.filter((w) => w.id !== id)
    setEntries((now) => now.filter((e) => e.id !== id))
  }, [])
  const cancelQueued = useCallback(() => {
    waiting.current = []
    setEntries((now) => now.filter((e) => e.state !== "queued"))
  }, [])
  const remove = useCallback((id: string) => setEntries((now) => now.filter((e) => e.id !== id)), [])
  const clear = useCallback(() => setEntries((now) => now.filter((e) => e.state === "queued" || e.state === "running")), [])

  useEffect(() => () => {
    waiting.current = [] // the workspace was closed
    current.current?.abort.abort()
  }, [])

  const queued = entries.filter((e) => e.state === "queued").length
  const busy = entries.some((e) => e.state === "running" || e.state === "queued")
  return useMemo(() => ({ entries, queued, busy, add, cancel, cancelQueued, remove, clear }), [entries, queued, busy, add, cancel, cancelQueued, remove, clear])
}
