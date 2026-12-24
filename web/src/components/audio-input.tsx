import { cn } from "cn"
import { FileAudio, Mic, Square, X } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { message } from "../lib/api"
import { type Clip, readClip, record } from "../lib/audio"
import { seconds } from "../lib/format"
import { useObjectUrl } from "../lib/hooks"
import { Field, Notice } from "./fields"
import { Button } from "./ui/button"

/** Upload, drop or record a clip. ``extra`` is shown under a clip, e.g. a button that does something with it. */
export function AudioInput({ label, hint, clip, onChange, minSeconds, extra }: { label: string; hint?: React.ReactNode; clip: Clip | null; onChange: (clip: Clip | null) => void; minSeconds?: number; extra?: React.ReactNode }) {
  const url = useObjectUrl(clip?.file)
  const file = useRef<HTMLInputElement>(null)
  const recorder = useRef<Awaited<ReturnType<typeof record>> | null>(null)
  const [startedAt, setStartedAt] = useState<number | null>(null)
  const [error, setError] = useState("")
  const [over, setOver] = useState(false)

  const take = async (picked: File | undefined) => {
    if (!picked) return
    setError("")
    onChange(await readClip(picked))
  }
  const toggle = async () => {
    setError("")
    try {
      if (recorder.current) {
        const { stop } = recorder.current
        recorder.current = null
        setStartedAt(null)
        onChange(await stop())
      } else {
        recorder.current = await record()
        setStartedAt(Date.now())
      }
    } catch (e) {
      setError(message(e))
    }
  }
  useEffect(() => () => void recorder.current?.stop().catch(() => {}), [])
  const short = minSeconds != null && clip?.seconds != null && clip.seconds < minSeconds

  return (
    <Field label={label} hint={!clip && hint}>
      <div
        className={cn("space-y-2 rounded-lg border border-dashed p-3 transition-colors", over && "border-primary bg-primary/5")}
        onDragOver={(e) => {
          e.preventDefault()
          setOver(true)
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault()
          setOver(false)
          take(e.dataTransfer.files[0])
        }}
      >
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="outline" size="sm" onClick={() => file.current?.click()}>
            <FileAudio /> {clip ? "Replace" : "Choose a file"}
          </Button>
          <Button type="button" variant={startedAt ? "destructive" : "outline"} size="sm" onClick={toggle}>
            {startedAt ? <Square /> : <Mic />} {startedAt ? <Elapsed since={startedAt} /> : "Record"}
          </Button>
          {!clip && !startedAt && <span className="text-muted-foreground text-xs">or drop one here</span>}
          <input ref={file} type="file" accept="audio/*,video/*" aria-label={label} className="hidden" onChange={(e) => {
            take(e.target.files?.[0])
            e.target.value = ""
          }} />
        </div>
        {clip && (
          <>
            <div className="flex items-center gap-2 text-xs">
              <span className="truncate">{clip.file.name}</span>
              {clip.seconds != null && <span className="text-muted-foreground shrink-0">{seconds(clip.seconds)}</span>}
              <Button type="button" variant="ghost" size="icon" className="ml-auto size-6" aria-label="Remove the clip" onClick={() => onChange(null)}>
                <X />
              </Button>
            </div>
            {short && <Notice tone="warning">{`This clip is too short: at least ${minSeconds} seconds are needed.`}</Notice>}
            <audio controls src={url} />
            {extra}
          </>
        )}
      </div>
      <Notice>{error}</Notice>
    </Field>
  )
}

export function Elapsed({ since }: { since: number }) {
  const [, tick] = useState(0)
  useEffect(() => {
    const timer = setInterval(() => tick((n) => n + 1), 500)
    return () => clearInterval(timer)
  }, [])
  const s = Math.max(0, Math.floor((Date.now() - since) / 1000))
  return (
    <span className="tabular-nums">
      {Math.floor(s / 60)}:{String(s % 60).padStart(2, "0")}
    </span>
  )
}
