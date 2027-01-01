import { cn } from "cn"
import { ChevronLeft, ChevronRight, FileText, Loader2, Pencil, RotateCw } from "lucide-react"
import { useEffect, useLayoutEffect, useRef, useState } from "react"
import { Notice } from "@/components/fields"
import { StartedJobs } from "@/components/jobs"
import { Reply } from "@/components/markdown"
import { useGpuWait } from "@/components/service"
import { CopyButton, Facts } from "@/components/common"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { attempt } from "@/lib/api"
import { given as givenTo, jobsOf } from "@/lib/studio-tools"
import type { Attached, Call, Message, Step } from "./api"
import type { Chats } from "./chats"

type Actions = { edit: (message: Message, text: string) => Promise<unknown>; regenerate: () => Promise<unknown>; context: number }

type MessagesProps = { chats: Chats; actions: Actions; /** What an empty chat shows. */ welcome?: React.ReactNode; /** Above and below a reply. */ head?: React.ReactNode; more?: (message: Message, last: boolean) => React.ReactNode }

/** The messages of the open chat. Follows the text while it is written, unless you scrolled up. */
export function Messages({ chats, actions, welcome, head, more }: MessagesProps) {
  const { api, chat, reply, running, loading, jump, setJump, showVersion } = chats
  const box = useRef<HTMLDivElement>(null)
  const following = useRef(true)
  const messages = chat?.messages ?? []
  useLayoutEffect(() => {
    following.current = true
  }, [chat?.id, messages.length])
  useLayoutEffect(() => {
    if (following.current && box.current) box.current.scrollTop = box.current.scrollHeight
  })
  const [found, setFound] = useState<number | null>(null)
  const jumping = useRef(false)
  useEffect(() => {
    // To the message that a search found, which may be another version of one that is shown.
    if (jump === null || !chat || jumping.current) return
    const show = async () => {
      if (!chat.messages.some((m) => m.id === jump)) {
        jumping.current = true
        await attempt(() => showVersion(jump))
        jumping.current = false
      }
      following.current = false
      setFound(jump)
      setJump(null)
      setTimeout(() => box.current?.querySelector(`[data-id="${jump}"]`)?.scrollIntoView({ block: "center" }), 50)
      setTimeout(() => setFound(null), 2500)
    }
    show()
  }, [jump, chat, showVersion, setJump])

  return (
    <div
      ref={box}
      className="min-h-0 flex-1 overflow-y-auto"
      onScroll={(e) => {
        const at = e.currentTarget
        following.current = at.scrollHeight - at.scrollTop - at.clientHeight < 60
      }}
    >
      <div className="mx-auto flex min-h-full max-w-3xl flex-col gap-6 px-4 py-6">
        {loading && <Loader2 className="text-muted-foreground m-auto size-6 animate-spin" />}
        {!loading && !messages.length && !running && (welcome ?? (
          <div className="m-auto space-y-2 text-center">
            <h1 className="text-2xl font-semibold tracking-tight">What can I help with?</h1>
            <p className="text-muted-foreground">Ask anything, or attach a picture, a video or a document and ask about it.</p>
          </div>
        ))}
        {messages.map((message, i) => (
          <div key={message.id} data-id={message.id} className={cn("space-y-6 rounded-lg transition-shadow duration-500", found === message.id && "ring-primary ring-2 ring-offset-8 ring-offset-background")}>
            {message.summary && (
              <Fold label="The messages above were summarized to make room">
                <Reply text={message.summary} />
              </Fold>
            )}
            {message.role === "user" ? (
              <Yours api={api} message={message} running={running} edit={actions.edit} versions={<Versions message={message} running={running} show={showVersion} />} />
            ) : (
              <Theirs message={message} status={reply?.status} last={i === messages.length - 1 && i > 0} actions={actions} head={head} more={more?.(message, i === messages.length - 1)} versions={<Versions message={message} running={running} show={showVersion} />} />
            )}
          </div>
        ))}
        {reply && !reply.message && <Waiting text="Sending…" />}
      </div>
    </div>
  )
}

function Waiting({ text }: { text: string }) {
  const wait = useGpuWait()
  return (
    <p className="text-muted-foreground flex items-center gap-2">
      <Loader2 className="text-primary size-4 animate-spin" /> {wait ?? text}
    </p>
  )
}

/** Something to unfold. Its content is only made when it is open. */
function Fold({ label, tone, children }: { label: React.ReactNode; tone?: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <div>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className={cn("text-muted-foreground hover:text-foreground focus-visible:ring-ring/50 flex max-w-full items-center gap-1.5 rounded text-left outline-none focus-visible:ring-[3px]", tone)}>
        <ChevronRight className={cn("size-4 shrink-0 transition-transform", open && "rotate-90")} />
        <span className="min-w-0 truncate">{label}</span>
      </button>
      {open && <div className="text-muted-foreground mt-2 ml-2 max-h-[70dvh] overflow-y-auto border-l pl-4 break-words whitespace-pre-wrap">{children}</div>}
    </div>
  )
}

function Yours({ api, message, running, edit, versions }: { api: string; message: Message; running: boolean; edit: Actions["edit"]; versions: React.ReactNode }) {
  const [text, setText] = useState<string | null>(null)
  const send = () => {
    if (text === null || (!text.trim() && !message.attachments.length)) return
    setText(null)
    edit(message, text)
  }
  return (
    <div className="group flex flex-col items-end gap-1.5">
      {message.attachments.length > 0 && (
        <div className="flex flex-wrap justify-end gap-2">
          {message.attachments.map((a) => (
            <Media key={a.id} url={`${api}/files/${a.id}`} attachment={a} />
          ))}
        </div>
      )}
      {text === null ? (
        message.content && <div className="bg-accent max-w-[85%] rounded-2xl rounded-br-md px-4 py-2.5 leading-relaxed break-words whitespace-pre-wrap">{message.content}</div>
      ) : (
        <form
          className="w-full space-y-2"
          onSubmit={(e) => {
            e.preventDefault()
            send()
          }}
        >
          <Textarea
            autoFocus
            aria-label="Edit message"
            className="max-h-[60dvh]"
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setText(null)
              if (isSend(e)) {
                e.preventDefault()
                send()
              }
            }}
          />
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => setText(null)}>
              Cancel
            </Button>
            <Button type="submit" size="sm">
              Send
            </Button>
          </div>
        </form>
      )}
      <div className="text-muted-foreground flex min-h-7 items-center gap-1 text-xs">
        {!running && text === null && (
          <Button type="button" variant="ghost" size="sm" className="h-7 text-xs opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100" onClick={() => setText(message.content)}>
            <Pencil className="size-3.5" /> Edit
          </Button>
        )}
        {versions}
      </div>
    </div>
  )
}

/** last: it can be written again. */
function Theirs({ message, status, last, actions, head, more, versions }: { message: Message; status?: string; last: boolean; actions: Actions; head?: React.ReactNode; more?: React.ReactNode; versions: React.ReactNode }) {
  const running = message.status === "running"
  const { stats } = message
  const waiting = message.steps.at(-1)?.calls.some((c) => c.result === null) // for a tool, which has its own spinner
  return (
    <article className="min-w-0 space-y-3">
      {head}
      {message.steps.map((step, i) => (
        // biome-ignore lint: steps are only ever added
        <StepView key={i} step={step} />
      ))}
      {message.reasoning && (
        <Fold label={running && !message.content ? "Thinking…" : "Thoughts"}>{message.reasoning}</Fold>
      )}
      {message.content && <Reply text={message.content} />}
      <StartedJobs ids={jobsOf(message.steps.flatMap((step) => step.calls))} />
      {running && !waiting && (!message.content || status) && <Waiting text={status || (message.reasoning ? "Thinking…" : "Reading…")} />}
      {message.status === "error" && <Notice>{message.error}</Notice>}
      {stats.cut_off && <Notice tone="warning">The reply was cut off because it is too long.</Notice>}
      {!running && more}
      {!running && (
        <div className="text-muted-foreground flex min-h-7 flex-wrap items-center gap-1 text-xs">
          {message.content && <CopyButton variant="ghost" className="-ml-2 h-7 text-xs" text={message.content} />}
          {last && (
            <Button type="button" variant="ghost" size="sm" className="h-7 text-xs" onClick={actions.regenerate}>
              <RotateCw className="size-3.5" /> {message.status === "error" ? "Try again" : "Regenerate"}
            </Button>
          )}
          {versions}
          <Facts
            items={[
              message.status === "stopped" && "Stopped",
              !!stats.tokens && `${stats.tokens.toLocaleString()} tokens at ${stats.tokens_per_second} per second`,
              last && !!stats.context_used && `context ${Math.round((100 * stats.context_used) / actions.context)}% full`,
            ]}
          />
        </div>
      )}
    </article>
  )
}

/** What a reply did before it went on writing: its thoughts and the tools it used. */
function StepView({ step }: { step: Step }) {
  return (
    <div className="space-y-2">
      {step.reasoning && <Fold label="Thoughts">{step.reasoning}</Fold>}
      {step.content && <Reply text={step.content} />}
      {step.calls.map((call) => (
        <Fold key={call.id} tone={call.error ? "text-warning" : undefined} label={<CallLabel call={call} />}>
          {call.result ?? "Not finished yet"}
        </Fold>
      ))}
    </div>
  )
}

function CallLabel({ call }: { call: Call }) {
  const given = givenTo(call)
  const known: Record<string, [string, unknown]> = {
    web_search: ["Web search", given.query],
    read_page: ["Page", String(given.url ?? "").replace(/^https?:\/\//, "")],
    calculate: ["Calculation", given.expression],
    notebook_search: ["Notebook search", given.q || "all pages"],
    notebook_read: ["Notebook", given.page],
    notebook_write: ["Written in the notebook", given.page],
    make_picture: ["Picture", given.prompt],
    studio_help: ["What AI Studio can do", given.operation || given.service],
    studio_read: ["AI Studio", given.path],
    studio_do: ["AI Studio", [given.method, given.path].filter(Boolean).join(" ")],
  }
  const [what, about] = known[call.name] ?? [call.name, ""]
  return (
    <>
      {call.result === null && <Loader2 className="mr-1.5 inline size-3.5 animate-spin" />}
      {what}
      {about ? ": " : ""}
      <b className="text-foreground font-medium">{String(about ?? "")}</b>
      {call.error ? " (failed)" : call.name === "calculate" && call.result !== null && ` = ${call.result}`}
    </>
  )
}

/** "‹ 2 of 3 ›", for a message that was edited or written again. */
function Versions({ message, running, show }: { message: Message; running: boolean; show: (id: number) => Promise<unknown> }) {
  const ids = message.versions ?? []
  const at = ids.indexOf(message.id)
  if (ids.length < 2) return null
  const step = (to: number, label: string, Icon: typeof ChevronLeft) => (
    <Button type="button" variant="ghost" size="icon" className="size-7" aria-label={label} title={label} disabled={running || !(to in ids)} onClick={() => attempt(() => show(ids[to]))}>
      <Icon />
    </Button>
  )
  return (
    <span className="flex items-center">
      {step(at - 1, "Previous version", ChevronLeft)}
      <span className="tabular-nums">
        {at + 1} of {ids.length}
      </span>
      {step(at + 1, "Next version", ChevronRight)}
    </span>
  )
}

export function Media({ url, attachment }: { url: string; attachment: Attached }) {
  if (attachment.kind === "video") return <video src={url} controls preload="metadata" title={attachment.name} className="max-h-72 rounded-lg" />
  return (
    <a href={url} target="_blank" rel="noopener" title={attachment.name}>
      {attachment.kind === "image" ? (
        <img src={url} alt={attachment.name} loading="lazy" className="max-h-72 rounded-lg" />
      ) : (
        <span className="hover:bg-muted flex items-center gap-2.5 rounded-lg border px-3 py-2">
          <FileText className="text-muted-foreground size-5" />
          <span>
            <span className="block font-medium">{attachment.name}</span>
            <span className="text-muted-foreground text-xs">{attachment.note}</span>
          </span>
        </span>
      )}
    </a>
  )
}

/** Enter sends, but on a phone it is the only way to start a new line. */
export const isSend = (e: React.KeyboardEvent) => e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing && matchMedia("(hover: hover)").matches
