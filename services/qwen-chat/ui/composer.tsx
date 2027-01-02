import { cn } from "cn"
import { ArrowUp, FileText, Loader2, Paperclip, Square, X } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { ask } from "@/components/dialogs"
import { Picker } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { attempt, form, message, send as call } from "@/lib/api"
import { EXAMPLE, modelOptions, OTHER, useChatModels } from "@/lib/chat-models"
import { bytes, uid } from "@/lib/format"
import { useVisible } from "@/lib/hooks"
import { limits } from "@/lib/limits"
import { API, type Attached } from "./api"
import type { Chats } from "./chats"
import { isSend } from "./messages"

export type Options = { effort: string; tools: boolean }

export const EFFORTS = [
  { value: "off", label: "No thinking" },
  { value: "low", label: "Think a little" },
  { value: "high", label: "Think" },
  { value: "xhigh", label: "Think hard" },
]

/** A file of the message being written: uploading until it has an id. */
type Pending = { key: string; name: string; kind: Attached["kind"]; url: string; id?: string; note?: string; error?: string }

/** The files of the message being written. */
export function useAttachments(api = API) {
  const [items, setItems] = useState<Pending[]>([])
  const remove = useCallback((keys: string[]) => {
    setItems((now) => now.filter((a) => {
      if (!keys.includes(a.key)) return true
      URL.revokeObjectURL(a.url)
      return false
    }))
  }, [])
  const add = useCallback((files: Iterable<File>) => {
    for (const file of files) {
      // By name, as the server does it: to a browser, "a.ts" is a video.
      const kind = /\.(mp4|m4v|webm|mov|mkv)$/i.test(file.name) ? "video" : /\.(jpe?g|png|gif|webp|bmp)$/i.test(file.name) ? "image" : "document"
      const item: Pending = { key: uid(), name: file.name, kind, url: URL.createObjectURL(file) }
      const change = (patch: Partial<Pending>) => setItems((now) => now.map((a) => (a.key === item.key ? { ...a, ...patch } : a)))
      if (file.size > limits.attachment) {
        setItems((now) => [...now, { ...item, error: `Too large: ${bytes(limits.attachment)} at most, see the settings` }])
        continue
      }
      setItems((now) => [...now, item])
      call<Attached>("POST", `${api}/files`, form({ file })).then(({ id, note, kind }) => change({ id, note, kind }), (e) => change({ error: message(e) }))
    }
  }, [api])
  return { items, add, remove }
}
export type Attachments = ReturnType<typeof useAttachments>

/** Whether all files can be sent. If not, it says so. */
export function uploaded({ items }: Attachments): boolean {
  const ready = items.every((a) => a.id)
  if (!ready) toast.error("Wait for the attachments to upload, or remove the ones that failed.")
  return ready
}

/** The files of the message being written, to look at and to take away again. */
export function PendingFiles({ files, className }: { files: Attachments; className?: string }) {
  if (!files.items.length) return null
  return (
    <ul className={cn("flex flex-wrap gap-2", className)}>
      {files.items.map((a) => (
        <li key={a.key} title={a.error ?? a.name} className="flex max-w-64 items-center gap-2 rounded-lg border p-1.5 pr-1">
          <Preview item={a} />
          <span className="min-w-0 text-xs">
            <span className="block truncate">{a.name}</span>
            <span className={a.error ? "text-destructive line-clamp-2" : "text-muted-foreground block truncate"}>{a.error ?? (a.id ? a.note : "Uploading…")}</span>
          </span>
          <Button type="button" variant="ghost" size="icon" className="size-6 shrink-0" aria-label={`Remove ${a.name}`} onClick={() => files.remove([a.key])}>
            <X />
          </Button>
        </li>
      ))}
    </ul>
  )
}

/** controls: what else there is to choose. It can add to the text. */
export function Composer({ chats, files, placeholder = "Ask anything", controls, onSend }: {
  chats: Chats
  files: Attachments
  placeholder?: string
  controls: (insert: (text: string) => void) => React.ReactNode
  onSend: (text: string, attachments: string[], accepted: () => void) => Promise<unknown>
}) {
  const [text, setText] = useState("")
  const [stopping, setStopping] = useState(false)
  const box = useRef<HTMLTextAreaElement>(null)
  const file = useRef<HTMLInputElement>(null)
  const visible = useVisible()
  const { running, openId } = chats
  useEffect(() => {
    if (visible && matchMedia("(hover: hover)").matches) box.current?.focus({ preventScroll: true })
  }, [visible, openId])

  const send = async () => {
    const sent = files.items
    if (running || (!text.trim() && !sent.length)) return
    if (!uploaded(files)) return
    await attempt(() =>
      onSend(text, sent.map((a) => a.id!), () => {
        setText((now) => (now === text ? "" : now)) // it may have waited for the GPU, and you wrote on
        files.remove(sent.map((a) => a.key))
      }),
    )
  }
  const stop = async () => {
    setStopping(true)
    await attempt(() => chats.stop(openId!))
    setStopping(false)
  }

  const insert = (more: string) => {
    setText((now) => [now.trimEnd(), more].filter(Boolean).join(" "))
    box.current?.focus({ preventScroll: true })
  }

  return (
    <form
      className="mx-auto w-full max-w-3xl px-4 pb-4"
      onSubmit={(e) => {
        e.preventDefault()
        send()
      }}
    >
      <div className="bg-card focus-within:border-ring rounded-2xl border shadow-sm transition-colors">
        <PendingFiles files={files} className="p-3 pb-0" />
        <Textarea
          ref={box}
          aria-label="Message"
          placeholder={placeholder}
          rows={1}
          className="max-h-[40vh] min-h-12 resize-none border-0 bg-transparent px-4 pt-3.5 pb-1 text-[0.925rem] shadow-none focus-visible:ring-0 dark:bg-transparent"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (!isSend(e)) return
            e.preventDefault()
            send()
          }}
          onPaste={(e) => {
            if (!e.clipboardData.files.length) return
            e.preventDefault()
            files.add([...e.clipboardData.files])
          }}
        />
        <div className="flex flex-wrap items-center gap-2 p-2">
          <Button type="button" variant="ghost" size="icon" className="size-8" aria-label="Attach files" title="Attach pictures, videos or documents. You can also paste or drop them." onClick={() => file.current?.click()}>
            <Paperclip />
          </Button>
          <input ref={file} type="file" multiple hidden onChange={(e) => {
            files.add([...(e.target.files ?? [])])
            e.target.value = ""
          }} />
          {controls(insert)}
          {running ? (
            <Button key="stop" type="button" size="icon" className="ml-auto size-8 rounded-full" aria-label="Stop" title="Stop" disabled={stopping} onClick={stop}>
              <Square className="size-3.5 fill-current" />
            </Button>
          ) : (
            <Button key="send" type="submit" size="icon" className="ml-auto size-8 rounded-full" aria-label="Send" title="Send (Enter)" disabled={!text.trim() && !files.items.length}>
              <ArrowUp />
            </Button>
          )}
        </div>
      </div>
    </form>
  )
}

export function EffortPicker({ value, onChange }: { value: string; onChange: (effort: string) => void }) {
  return <Picker aria-label="How much the model thinks before it answers" size="sm" className="w-36" value={value} onChange={onChange} options={EFFORTS} />
}

export function ToolsSwitch({ checked, onChange, search }: { checked: boolean; onChange: (tools: boolean) => void; /** Whether it can search the web. */ search: boolean }) {
  return (
    <Label className="ml-1 gap-2 text-xs font-normal" title={`Let the model ${search ? "search the web, " : ""}read web pages, calculate, and use AI Studio, such as your notebook.${search ? "" : " For web search, set a SearXNG address in the settings of Qwen Chat."}`}>
      <Switch checked={checked} onCheckedChange={onChange} /> Tools
    </Label>
  )
}

/** The model that answers: the configured one, one that is on the disk, or any other by its name. */
export function ModelPicker({ value, onChange }: { value: string; onChange: (model: string) => void }) {
  const found = useChatModels()
  const options = modelOptions(found, found?.default || "Usual model")
  if (!options.some((o) => o.value === value)) options.splice(-1, 0, { value, label: value.split("/").at(-1)!, group: "Hugging Face" })
  const choose = async (next: string) => {
    if (next !== OTHER) return onChange(next)
    const name = await ask({
      title: "Another model",
      description: "A Hugging Face repository, or the address of one of its files. It downloads with the first message, which can take a long time and many GB.",
      placeholder: EXAMPLE,
      action: "Use it",
    })
    if (name) onChange(name)
  }
  return <Picker aria-label="The model that answers" size="sm" position="popper" className="w-48" value={value} onChange={choose} options={options} />
}

function Preview({ item }: { item: Pending }) {
  if (!item.id && !item.error) return <Loader2 className="text-muted-foreground m-2.5 size-5 shrink-0 animate-spin" />
  if (item.kind === "image") return <img src={item.url} alt="" className="size-10 shrink-0 rounded object-cover" />
  if (item.kind === "video") return <video src={item.url} muted preload="metadata" className="size-10 shrink-0 rounded object-cover" />
  return <FileText className="text-muted-foreground m-2.5 size-5 shrink-0" />
}
