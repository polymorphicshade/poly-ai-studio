/** A chat with a model that works on something: what was asked for, what it did, and a box to ask for more. */
import { cn } from "cn"
import { ArrowUp, Bot, Check, ChevronRight, Loader2, Square, TriangleAlert } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { type AgentEntry, type AgentRun, type AgentSettings, type AgentStep, short, worker } from "../lib/agent"
import { attempt } from "../lib/api"
import { AttachButton, AttachedFiles, FileChip, MOST_FILES, useAttachedFiles } from "./attachments"
import { Facts } from "./common"
import { Notice } from "./fields"
import { Picture, useDrop, usePastedImages } from "./images"
import { useGpuWait } from "./service"
import { Button } from "./ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "./ui/collapsible"
import { Textarea } from "./ui/textarea"

type ImageUrl = (name: string) => string

/** ``actions``: what can be done with an answer. ``children``: what is there before anything was said. */
export function AgentChat<E extends AgentEntry>({ chat, run, imageUrl, actions, children }: { chat: E[]; run: AgentRun; imageUrl: ImageUrl; actions?: (entry: E) => React.ReactNode; children?: React.ReactNode }) {
  const end = useRef<HTMLDivElement>(null)
  const busy = run.state !== "idle"
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" })
  }, [chat.length, run.steps.length, busy])
  return (
    <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-4" aria-live="polite">
      {!chat.length && !busy && children}
      {chat.map((entry) =>
        entry.note ? (
          <p key={entry.id} className="text-muted-foreground text-center text-xs">
            {entry.text}
          </p>
        ) : entry.role === "user" ? (
          <Asked key={entry.id} entry={entry} imageUrl={imageUrl} />
        ) : (
          <Done key={entry.id} entry={entry} imageUrl={imageUrl} actions={actions?.(entry)} />
        ),
      )}
      {busy && <Working run={run} imageUrl={imageUrl} />}
      <div ref={end} />
    </div>
  )
}

function Asked({ entry, imageUrl }: { entry: AgentEntry; imageUrl: ImageUrl }) {
  return (
    <div className="ml-8 flex flex-col items-end gap-1.5">
      {!!entry.images?.length && (
        <div className="flex flex-wrap justify-end gap-1.5">
          {entry.images.map((name) => (
            <Picture key={name} src={imageUrl(name)} alt="Your picture" imgClassName="h-20 rounded-md border" />
          ))}
        </div>
      )}
      {!!entry.files?.length && (
        <div className="flex max-w-full flex-wrap justify-end gap-1.5">
          {entry.files.map((name, i) => (
            // biome-ignore lint: two files can have the same name
            <FileChip key={i} name={name} />
          ))}
        </div>
      )}
      <p className="bg-accent text-accent-foreground max-w-full rounded-xl px-3 py-2 break-words whitespace-pre-wrap">{entry.text}</p>
    </div>
  )
}

function Done({ entry, imageUrl, actions }: { entry: AgentEntry; imageUrl: ImageUrl; actions?: React.ReactNode }) {
  const { steps = [], tokens } = entry
  return (
    <div className="space-y-2">
      {steps.length > 0 && (
        <Collapsible>
          <CollapsibleTrigger className="group text-muted-foreground hover:text-foreground focus-visible:ring-ring/50 flex items-center gap-1 rounded text-xs outline-none focus-visible:ring-[3px]">
            <ChevronRight className="size-3.5 transition-transform group-data-[state=open]:rotate-90" /> What it did
          </CollapsibleTrigger>
          <CollapsibleContent className="pt-2">
            <Steps steps={steps} imageUrl={imageUrl} />
          </CollapsibleContent>
        </Collapsible>
      )}
      {entry.text && <p className="break-words whitespace-pre-wrap">{entry.text}</p>}
      {entry.error && <Notice tone={entry.error === "Stopped" ? "info" : "error"}>{entry.error}</Notice>}
      <div className="flex flex-wrap items-center gap-2">
        {actions}
        <Facts items={[entry.model, tokens && tokens.input > 0 && `${short(tokens.input)} tokens read, ${short(tokens.output)} written`]} />
      </div>
    </div>
  )
}

function Steps({ steps, imageUrl }: { steps: AgentStep[]; imageUrl: ImageUrl }) {
  return (
    <ol className="space-y-2 border-l pl-3">
      {steps.map((step, i) => (
        // biome-ignore lint: steps are only ever added at the end
        <li key={i}>
          {step.kind === "say" ? (
            <p className="text-muted-foreground text-xs break-words whitespace-pre-wrap">{step.text}</p>
          ) : step.image ? (
            <Picture src={imageUrl(step.image)} alt={step.text} imgClassName="max-h-40 rounded-md border" />
          ) : (
            <div className="space-y-1 text-xs">
              <p className="flex items-center gap-1.5">
                {step.ok === false ? <TriangleAlert className="text-warning size-3.5 shrink-0" /> : <Check className="text-muted-foreground size-3.5 shrink-0" />}
                <span className="min-w-0 break-words">{step.text}</span>
              </p>
              {step.output && <p className="text-muted-foreground line-clamp-6 pl-5 break-words whitespace-pre-wrap">{step.output}</p>}
            </div>
          )}
        </li>
      ))}
    </ol>
  )
}

function Working({ run, imageUrl }: { run: AgentRun; imageUrl: ImageUrl }) {
  const wait = useGpuWait()
  return (
    <div className="space-y-2">
      <Steps steps={run.steps} imageUrl={imageUrl} />
      {run.text && <p className="text-muted-foreground text-xs break-words whitespace-pre-wrap">{run.text}</p>}
      <p className="flex items-center gap-2 text-xs font-medium">
        <Loader2 className="text-primary size-4 animate-spin" /> {run.message || "Working"}
        {run.progress.step > 0 && <span className="text-muted-foreground font-normal">{`Step ${run.progress.step} of at most ${run.progress.total}`}</span>}
      </p>
      <p className="text-muted-foreground text-xs">{wait ?? "This goes on when you close the page"}</p>
    </div>
  )
}

/** Says which model does the work, and opens its settings. */
export function WorkerButton({ settings, onClick }: { settings: AgentSettings; onClick: () => void }) {
  return (
    <Button type="button" variant="ghost" size="sm" className="text-muted-foreground max-w-full min-w-0" title="Choose the model" onClick={onClick}>
      <Bot /> <span className="truncate">{worker(settings)}</span>
    </Button>
  )
}

/** ``onSend`` throws if it wasn't taken: what was written stays then. ``context``: what else the model gets to see. */
export function AskBox({ sees, busy, placeholder, examples, context, onSend, onStop }: {
  sees: boolean
  busy: boolean
  placeholder: string
  examples?: string[]
  context?: React.ReactNode
  onSend: (text: string, files: File[]) => Promise<unknown>
  onStop: () => Promise<unknown>
}) {
  const [text, setText] = useState("")
  const [sending, setSending] = useState(false)
  const { files, add, remove, clear } = useAttachedFiles({ sees })
  usePastedImages(add)
  const { over, props } = useDrop(add, () => true)
  const submit = async () => {
    if (!text.trim() || busy || sending) return
    setSending(true)
    if (await attempt(() => onSend(text.trim(), files))) {
      setText("")
      clear()
    }
    setSending(false)
  }
  return (
    <form
      {...props}
      className={cn("bg-card space-y-2 border-t p-3", over && "bg-primary/5")}
      onSubmit={(e) => {
        e.preventDefault()
        void submit()
      }}
    >
      {!!examples?.length && !text && !files.length && (
        <div className="flex flex-wrap gap-1.5">
          {examples.map((example) => (
            <button key={example} type="button" onClick={() => setText(example)} className="text-muted-foreground hover:text-foreground hover:border-ring focus-visible:ring-ring/50 rounded-lg border px-2.5 py-1.5 text-left text-xs outline-none focus-visible:ring-[3px]">
              {example}
            </button>
          ))}
        </div>
      )}
      {context}
      <AttachedFiles files={files} onRemove={remove} />
      <div className="flex items-end gap-2">
        <AttachButton title={sees ? undefined : "Attach files: PDFs, text and code"} disabled={files.length >= MOST_FILES} onFiles={add} />
        <Textarea
          aria-label="What the model should do"
          className="max-h-60 min-h-9 flex-1 resize-none py-1.5"
          rows={1}
          placeholder={placeholder}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return
            e.preventDefault()
            void submit()
          }}
        />
        {busy ? (
          <Button type="button" variant="destructive" size="icon" aria-label="Stop" title="Stop. What was done so far is kept" onClick={() => attempt(onStop)}>
            <Square />
          </Button>
        ) : (
          <Button type="submit" size="icon" aria-label="Send" title="Send" disabled={!text.trim() || sending}>
            {sending ? <Loader2 className="animate-spin" /> : <ArrowUp />}
          </Button>
        )}
      </div>
    </form>
  )
}
