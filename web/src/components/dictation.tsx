import { cn } from "cn"
import { Loader2, Mic, Square } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { form, message, send } from "@/lib/api"
import { record } from "@/lib/audio"
import { Elapsed } from "./audio-input"
import { Button } from "./ui/button"

/** Speaking instead of typing. api: where speech becomes text, with what to send along. onRecording: the microphone is on, or off again. */
export function useDictation({ api, fields, onText, onRecording }: { api: string; fields?: Record<string, unknown>; onText: (text: string) => void; onRecording?: (on: boolean) => void }) {
  const [since, setSince] = useState<number | null>(null)
  const [hearing, setHearing] = useState(false)
  const [error, setError] = useState("")
  const recorder = useRef<Awaited<ReturnType<typeof record>> | null>(null)
  useEffect(() => () => void recorder.current?.stop().catch(() => {}), [])

  const toggle = async () => {
    setError("")
    try {
      if (!recorder.current) {
        recorder.current = await record()
        onRecording?.(true)
        setSince(Date.now())
        return
      }
      const { stop } = recorder.current
      recorder.current = null
      setSince(null)
      setHearing(true)
      const { file } = await stop()
      onRecording?.(false)
      const { text } = await send<{ text: string }>("POST", api, form({ audio: file, ...fields }))
      if (text) onText(text)
      else setError("Nothing was said, or it couldn't be understood")
    } catch (e) {
      onRecording?.(false)
      setError(message(e))
    } finally {
      setHearing(false)
    }
  }
  return { since, hearing, error, toggle, /** What a text box can say meanwhile. */ state: since ? "Listening…" : hearing ? "Turning speech into text…" : undefined }
}

export function DictationButton({ dictation: { since, hearing, toggle }, className }: { dictation: ReturnType<typeof useDictation>; className?: string }) {
  return (
    <Button type="button" variant={since ? "destructive" : "ghost"} size={since ? "sm" : "icon"} className={cn("h-9 rounded-full", !since && "w-9", className)} disabled={hearing} aria-label={since ? "Stop recording" : "Speak instead of typing"} title={since ? "Stop, and turn it into text" : "Speak instead of typing"} onClick={toggle}>
      {hearing ? <Loader2 className="animate-spin" /> : since ? <Square className="fill-current" /> : <Mic />}
      {since && <Elapsed since={since} />}
    </Button>
  )
}
