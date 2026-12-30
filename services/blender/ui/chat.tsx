import { cn } from "cn"
import { ArrowUp, Box, ChevronRight, Code, Eye, Loader2, Paperclip, Square, TriangleAlert, X } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { Facts } from "@/components/common"
import { Notice } from "@/components/fields"
import { Picture, Thumb, useDrop, usePastedImages } from "@/components/images"
import { useGpuWait } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Textarea } from "@/components/ui/textarea"
import { attempt, form } from "@/lib/api"
import { type Entry, imageUrl, MAX_FILES, MAX_IMAGES, type Project, short, sorted, type Step, withModels } from "./api"
import { type Act, mayReplace } from "./project"

const EXAMPLES = ["A small island in simple shapes, with palm trees, a wooden pier and a small boat", "A medieval well with a roof, for a game: under 3000 faces, plain colours", "A desk with a lamp that is on, a mug and a stack of books, at night"]

/** What was asked for and done. ``onVersion`` shows a version. */
export function Chat({ project, onVersion }: { project: Project; onVersion: (id: string) => void }) {
  const { chat, run } = project
  const end = useRef<HTMLDivElement>(null)
  const busy = run.state !== "idle"
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" })
  }, [chat.length, run.steps.length, busy])
  return (
    <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-4" aria-live="polite">
      {chat.map((entry) => (entry.role === "user" ? <Asked key={entry.id} entry={entry} project={project.id} /> : <Done key={entry.id} entry={entry} project={project.id} onVersion={onVersion} />))}
      {busy && <Working project={project} />}
      <div ref={end} />
    </div>
  )
}

function Asked({ entry, project }: { entry: Entry; project: string }) {
  if (entry.version) return <p className="text-muted-foreground text-center text-xs">{entry.text}</p> // something they did, not wrote
  return (
    <div className="ml-8 flex flex-col items-end gap-1.5">
      {!!entry.images?.length && (
        <div className="flex flex-wrap justify-end gap-1.5">
          {entry.images.map((name) => (
            <Picture key={name} src={imageUrl(project, name)} alt="Your picture" imgClassName="h-20 rounded-md border" />
          ))}
        </div>
      )}
      {!!entry.files?.length && (
        <div className="flex max-w-full flex-wrap justify-end gap-1.5">
          {entry.files.map((name, i) => (
            // biome-ignore lint: two files can have the same name
            <Model key={i} name={name} />
          ))}
        </div>
      )}
      <p className="bg-accent text-accent-foreground max-w-full rounded-xl px-3 py-2 break-words whitespace-pre-wrap">{entry.text}</p>
    </div>
  )
}

/** A file with a model, by its name. */
function Model({ name, onRemove }: { name: string; onRemove?: () => void }) {
  return (
    <span className="bg-muted flex max-w-full items-center gap-1.5 rounded-md border px-2 py-1 text-xs">
      <Box className="text-muted-foreground size-3.5 shrink-0" />
      <span className="truncate" title={name}>
        {name}
      </span>
      {onRemove && (
        <button type="button" aria-label={`Remove ${name}`} title="Remove" onClick={onRemove} className="text-muted-foreground hover:text-foreground focus-visible:ring-ring/50 rounded outline-none focus-visible:ring-[3px]">
          <X className="size-3.5" />
        </button>
      )}
    </span>
  )
}

function Done({ entry, project, onVersion }: { entry: Entry; project: string; onVersion: (id: string) => void }) {
  const { steps = [], tokens } = entry
  return (
    <div className="space-y-2">
      {steps.length > 0 && (
        <Collapsible>
          <CollapsibleTrigger className="group text-muted-foreground hover:text-foreground focus-visible:ring-ring/50 flex items-center gap-1 rounded text-xs outline-none focus-visible:ring-[3px]">
            <ChevronRight className="size-3.5 transition-transform group-data-[state=open]:rotate-90" /> How it was built
          </CollapsibleTrigger>
          <CollapsibleContent className="pt-2">
            <Steps steps={steps} project={project} />
          </CollapsibleContent>
        </Collapsible>
      )}
      {entry.text && <p className="break-words whitespace-pre-wrap">{entry.text}</p>}
      {entry.error && <Notice tone={entry.error === "Stopped" ? "info" : "error"}>{entry.error}</Notice>}
      <div className="flex flex-wrap items-center gap-2">
        {entry.version && (
          <Button type="button" variant="outline" size="xs" onClick={() => onVersion(entry.version!)}>
            <Eye /> Show this version
          </Button>
        )}
        <Facts items={[entry.model, tokens && tokens.input > 0 && `${short(tokens.input)} tokens read, ${short(tokens.output)} written`]} />
      </div>
    </div>
  )
}

function Steps({ steps, project }: { steps: Step[]; project: string }) {
  return (
    <ol className="space-y-2 border-l pl-3">
      {steps.map((step, i) => (
        // biome-ignore lint: steps are only ever added at the end
        <li key={i}>
          {step.kind === "say" ? (
            <p className="text-muted-foreground text-xs break-words whitespace-pre-wrap">{step.text}</p>
          ) : step.kind === "look" ? (
            <Picture src={step.image && imageUrl(project, step.image)} alt={`The scene: ${step.text}`} imgClassName="max-h-40 rounded-md border" />
          ) : (
            <Collapsible>
              <CollapsibleTrigger className="focus-visible:ring-ring/50 flex max-w-full items-center gap-1.5 rounded text-left text-xs outline-none hover:underline focus-visible:ring-[3px]">
                {step.ok ? <Code className="text-muted-foreground size-3.5 shrink-0" /> : <TriangleAlert className="text-warning size-3.5 shrink-0" />}
                <span className="truncate">{step.text}</span>
                {!step.ok && <span className="text-muted-foreground shrink-0">(didn't work)</span>}
              </CollapsibleTrigger>
              <CollapsibleContent>
                <pre className="bg-muted mt-1.5 max-h-80 overflow-auto rounded-md p-2.5 text-xs">{step.code}</pre>
                {step.output && <pre className="text-muted-foreground mt-1.5 max-h-40 overflow-auto px-2.5 text-xs whitespace-pre-wrap">{step.output}</pre>}
              </CollapsibleContent>
            </Collapsible>
          )}
        </li>
      ))}
    </ol>
  )
}

function Working({ project: { id, run } }: { project: Project }) {
  const wait = useGpuWait()
  return (
    <div className="space-y-2">
      <Steps steps={run.steps} project={id} />
      {run.text && <p className="text-muted-foreground text-xs break-words whitespace-pre-wrap">{run.text}</p>}
      <p className="flex items-center gap-2 text-xs font-medium">
        <Loader2 className="text-primary size-4 animate-spin" /> {run.message || "Working"}
        {run.progress.step > 0 && <span className="text-muted-foreground font-normal">{`Step ${run.progress.step} of at most ${run.progress.total}`}</span>}
      </p>
      <p className="text-muted-foreground text-xs">{wait ?? "This goes on when you close the page"}</p>
    </div>
  )
}

export function Composer({ project, reads, act, busy }: { project: Project; reads: string[]; act: Act; busy: boolean }) {
  const [text, setText] = useState("")
  const [images, setImages] = useState<File[]>([])
  const [models, setModels] = useState<File[]>([])
  const [sending, setSending] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const { sees } = project.settings
  const endings = reads.map((r) => `.${r}`)
  const add = (files: File[]) => {
    const { pictures, models: given, others } = sorted(files, reads)
    if (sees) setImages((now) => [...now, ...pictures].slice(0, MAX_IMAGES))
    else if (pictures.length) toast.error("The model that you chose can't see pictures")
    setModels((now) => withModels(now, given))
    if (others.length) toast.error(`${others.map((f) => f.name).join(", ")} can't be used here. Models can be ${endings.join(", ")}`)
  }
  usePastedImages(add)
  const { over, props } = useDrop(add, () => true)
  const submit = async () => {
    if (!text.trim() || busy || sending || !(await mayReplace(project, models))) return
    setSending(true)
    if (await attempt(() => act("POST", "/run", form({ prompt: text.trim(), images: sees ? images : [], files: models })))) {
      setText("")
      setImages([])
      setModels([])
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
      {!project.chat.length && !text && !models.length && (
        <div className="flex flex-wrap gap-1.5">
          {EXAMPLES.map((example) => (
            <button key={example} type="button" onClick={() => setText(example)} className="text-muted-foreground hover:text-foreground hover:border-ring focus-visible:ring-ring/50 rounded-lg border px-2.5 py-1.5 text-left text-xs outline-none focus-visible:ring-[3px]">
              {example}
            </button>
          ))}
        </div>
      )}
      {images.length > 0 && (
        <div className="flex gap-2">
          {images.map((file, i) => (
            // biome-ignore lint: the same picture can be in it twice
            <div key={`${i} ${file.name}`} className="size-16">
              <Thumb file={file} index={i + 1} onRemove={() => setImages(images.toSpliced(i, 1))} />
            </div>
          ))}
        </div>
      )}
      {models.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {models.map((file, i) => (
            // biome-ignore lint: two files can have the same name
            <Model key={`${i} ${file.name}`} name={file.name} onRemove={() => setModels(models.toSpliced(i, 1))} />
          ))}
        </div>
      )}
      <div className="flex items-end gap-2">
        <Button type="button" variant="ghost" size="icon" aria-label="Attach files" title={`Attach models to change (${endings.join(", ")})${sees ? ", or pictures to go by" : ""}`} disabled={models.length >= MAX_FILES && (!sees || images.length >= MAX_IMAGES)} onClick={() => input.current?.click()}>
          <Paperclip />
        </Button>
        <input ref={input} type="file" accept={[...endings, ...(sees ? ["image/*"] : [])].join(",")} multiple hidden onChange={(e) => {
          add([...(e.target.files ?? [])])
          e.target.value = ""
        }} />
        <Textarea
          aria-label="What to build or change"
          className="max-h-60 min-h-9 flex-1 resize-none py-1.5"
          rows={1}
          placeholder={models.length ? "What should be done with it?" : project.versions.length ? "What should be different?" : "What should be there?"}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return
            e.preventDefault()
            void submit()
          }}
        />
        {busy ? (
          <Button type="button" variant="destructive" size="icon" aria-label="Stop" title="Stop. What was built so far is kept" onClick={() => attempt(() => act("POST", "/stop"))}>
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
