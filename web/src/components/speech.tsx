/** What the speech tools share: generation options, the submit bar, and the list of results. */
import { AudioLines, Download, Loader2, Trash2, X } from "lucide-react"
import { useEffect, useRef } from "react"
import { request } from "../lib/api"
import { seconds } from "../lib/format"
import { useObjectUrl, useVisible } from "../lib/hooks"
import type { Entry, useQueue } from "../lib/queue"
import { Elapsed } from "./audio-input"
import { Field, Hint, Notice, Picker, Section, SeedField, SliderField } from "./fields"
import { Empty, useGpuWait } from "./service"
import { Button } from "./ui/button"

export type SpeechMeta = Record<string, unknown> & { mode?: string; duration?: number; elapsed?: number; seed?: number | null; warnings?: string[] }
export type Speech = { audio?: Blob; meta: SpeechMeta; json?: Record<string, unknown> }

/** Sends a speech request. The answer is audio, with its details in a header, or JSON. */
export async function speak(path: string, body: FormData | object, signal: AbortSignal): Promise<Speech> {
  const init: RequestInit = body instanceof FormData ? { body } : { body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }
  const response = await request(path, { method: "POST", signal, ...init })
  if (response.headers.get("content-type")?.includes("json")) return { meta: {}, json: await response.json() }
  const meta = JSON.parse(decodeURIComponent(response.headers.get("x-tts-metadata") ?? "%7B%7D"))
  return { audio: await response.blob(), meta }
}

export type GenOption = { label: string; description: string; type?: string; min: number | null; max: number | null; step: number | null; primary?: boolean; default: number | boolean | null }
export type GenValues = Record<string, number | boolean | null | undefined>

/** The options that were changed, without the empty ones. */
export function setOptions(values: GenValues | undefined): Record<string, number | boolean> | undefined {
  const entries = Object.entries(values ?? {}).filter((e): e is [string, number | boolean] => e[1] != null)
  return entries.length ? Object.fromEntries(entries) : undefined
}

/** How the model samples. Labels, ranges and advice come from the service. */
export function GenerationOptions({ options, values, onChange }: { options: Record<string, GenOption>; values: GenValues; onChange: (values: GenValues) => void }) {
  const set = (key: string, value: number | boolean | null) => onChange({ ...values, [key]: value })
  const changed = Object.keys(setOptions(values) ?? {}).filter((k) => k in options).length
  return (
    <Section title="Generation options" note={changed ? `${changed} changed` : undefined}>
      <Hint>An empty box uses the model's own default, shown in grey. Set a seed first, then change one option at a time to hear what it does.</Hint>
      {Object.entries(options).map(([key, o]) => {
        const value = values[key] ?? null
        if (key === "seed") return <SeedField key={key} value={value as number | null} onChange={(v) => set(key, v)} hint={o.description} />
        if (typeof o.default === "boolean") {
          return (
            <Field key={key} label={o.label} hint={o.description}>
              <Picker value={value == null ? "" : String(value)} onChange={(v) => set(key, v === "" ? null : v === "true")} options={[{ value: "", label: `Default (${o.default ? "on" : "off"})` }, { value: "true", label: "On" }, { value: "false", label: "Off" }]} />
            </Field>
          )
        }
        return <SliderField key={key} label={o.label} hint={o.description} value={value as number | null} fallback={o.default ?? undefined} onChange={(v) => set(key, v)} min={o.min ?? 0} max={o.max ?? 100} step={o.step ?? 0.01} />
      })}
      <Button type="button" variant="ghost" size="sm" className="justify-self-start" disabled={!changed} onClick={() => onChange({})}>
        Reset to the defaults
      </Button>
    </Section>
  )
}

type Actions = (entry: Entry<Speech>) => React.ReactNode

export function SpeechResults({ queue, name, details, actions, empty }: { queue: ReturnType<typeof useQueue<Speech>>; name: string; details: Actions; actions?: Actions; empty: React.ReactNode }) {
  const list = useRef<HTMLUListElement>(null)
  if (!queue.entries.length) return <Empty icon={AudioLines}>{empty}</Empty>
  const finished = queue.entries.some((e) => e.state === "done" || e.state === "error")
  return (
    <div className="mx-auto max-w-3xl space-y-3">
      <div className="flex min-h-8 items-center justify-between">
        <h2 className="font-medium">Results</h2>
        {finished && (
          <Button variant="ghost" size="sm" onClick={queue.clear}>
            <Trash2 /> Clear
          </Button>
        )}
      </div>
      <ul ref={list} className="space-y-3">
        {queue.entries.map((entry, i) => (
          <SpeechResult key={entry.id} entry={entry} queue={queue} fileName={`${name}-${(entry.result?.meta.mode as string) ?? "audio"}-${queue.entries.length - i}.wav`} details={details} actions={actions} isPlaying={() => [...(list.current?.querySelectorAll("audio") ?? [])].some((a) => !a.paused && !a.ended)} />
        ))}
      </ul>
    </div>
  )
}

function SpeechResult({ entry, queue, fileName, details, actions, isPlaying }: { entry: Entry<Speech>; queue: ReturnType<typeof useQueue<Speech>>; fileName: string; details: Actions; actions?: Actions; isPlaying: () => boolean }) {
  const { state, result } = entry
  const url = useObjectUrl(result?.audio)
  const audio = useRef<HTMLAudioElement>(null)
  const visible = useVisible()
  const wait = useGpuWait()
  const played = useRef(false)
  useEffect(() => {
    // A new take plays by itself, unless something else is playing or the tab isn't shown.
    if (!url || played.current) return
    played.current = true
    if (visible && !isPlaying()) audio.current?.play().catch(() => {})
  }, [url, visible, isPlaying])
  const pending = state === "queued" || state === "running"
  return (
    <li className="bg-card space-y-2.5 rounded-lg border p-3">
      <div className="flex items-start gap-2">
        <p className="min-w-0 flex-1 pt-1 font-medium break-words">{entry.label}</p>
        <Button variant="ghost" size="icon" className="size-7" aria-label={pending ? "Cancel" : "Remove"} title={pending ? "Cancel" : "Remove"} onClick={() => (pending ? queue.cancel(entry.id) : queue.remove(entry.id))}>
          <X />
        </Button>
      </div>
      {entry.text && <p className="text-muted-foreground line-clamp-3 whitespace-pre-line">{entry.text}</p>}
      {state === "queued" && <p className="text-muted-foreground text-xs">Queued: starts when the jobs before it are done</p>}
      {state === "running" && (
        <p className="text-muted-foreground flex items-center gap-2 text-xs">
          <Loader2 className="text-primary size-3.5 animate-spin" />
          {wait ?? "Working… The first request downloads and loads the model, which can take a while"}
          {entry.started && <Elapsed since={entry.started} />}
        </p>
      )}
      {state === "error" && <Notice>{entry.error}</Notice>}
      {result && (
        <>
          {result.audio && <audio ref={audio} controls preload="metadata" src={url} />}
          {details(entry)}
          {result.meta.warnings?.map((w) => (
            <Notice key={w} tone="warning">
              {w}
            </Notice>
          ))}
          {(result.audio || actions) && (
            <div className="flex flex-wrap gap-2">
              {result.audio && (
                <Button asChild variant="outline" size="sm">
                  <a href={url} download={fileName}>
                    <Download /> Download
                  </a>
                </Button>
              )}
              {actions?.(entry)}
            </div>
          )}
        </>
      )}
    </li>
  )
}

export const timing = (meta: SpeechMeta) => [meta.duration != null && `${seconds(meta.duration)} of audio`, meta.elapsed != null && `made in ${seconds(meta.elapsed)}`]
