/** Small parts that several tools use. */
import { Check, Copy } from "lucide-react"
import { useState } from "react"
import type { useQueue } from "../lib/queue"
import { Notice, NumberInput } from "./fields"
import { Button } from "./ui/button"

export const MAX_TAKES = 20

/** Starts the job, or puts it in line behind the ones before it. */
export function SubmitBar<R, P>({ label, queue, error, takes, onTakes }: { label: string; queue: ReturnType<typeof useQueue<R, P>>; error?: string; takes?: number | null; onTakes?: (takes: number | null) => void }) {
  return (
    <>
      <Notice>{error}</Notice>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" title="Ctrl+Enter">
          {queue.busy ? "Add to queue" : label}
        </Button>
        {onTakes && (
          <span className="flex items-center gap-2" title="Make this many takes, one after another. With a seed, each take uses the next one.">
            <span className="text-muted-foreground text-xs">Takes</span>
            <NumberInput aria-label="Takes" integer min={1} max={MAX_TAKES} value={takes ?? null} placeholder="1" onChange={onTakes} className="h-8 w-16" />
          </span>
        )}
        {queue.queued > 0 && (
          <Button type="button" variant="ghost" size="sm" className="text-destructive ml-auto" onClick={queue.cancelQueued}>
            Cancel {queue.queued} queued
          </Button>
        )}
      </div>
    </>
  )
}

/** "4.2 s of audio · made in 1.3 s · ..." */
export function Facts({ items }: { items: (string | false | null | undefined)[] }) {
  const shown = items.filter(Boolean)
  return shown.length ? <p className="text-muted-foreground text-xs">{shown.join(" · ")}</p> : null
}

export function CopyButton({ text, label = "Copy", ...props }: { text: string | (() => string); label?: string } & React.ComponentProps<typeof Button>) {
  const [copied, setCopied] = useState(false)
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      onClick={async () => {
        await copyText(typeof text === "string" ? text : text())
        setCopied(true)
        setTimeout(() => setCopied(false), 1500)
      }}
      {...props}
    >
      {copied ? <Check /> : <Copy />} {label && (copied ? "Copied" : label)}
    </Button>
  )
}

/** The clipboard API only exists on HTTPS pages and localhost; the old way works everywhere. */
export async function copyText(text: string) {
  if (navigator.clipboard) return navigator.clipboard.writeText(text)
  const area = document.createElement("textarea")
  area.value = text
  area.style.position = "fixed"
  area.style.opacity = "0"
  document.body.append(area)
  area.select()
  document.execCommand("copy")
  area.remove()
}
