import { cn } from "cn"
import { Loader2 } from "lucide-react"
import { useEffect, useState } from "react"
import { Segmented } from "@/components/fields"
import { useDrop, usePastedImages } from "@/components/images"
import { attempt, form, getJson, send } from "@/lib/api"
import { useSettings } from "@/lib/hooks"
import { API, isWorking, type Item, type Options, projectUrl } from "./api"
import { ChangePanel, type Chosen, DEFAULTS, Mark, MOST_PICTURES, mostSeconds } from "./change"
import { Clock } from "./clock"
import { Details } from "./details"
import { Finish } from "./export"
import { Files, isMedia } from "./files"
import { Player } from "./player"
import { useProject } from "./project"
import { insert, newClip, type Timeline } from "./timeline"
import { Tracks } from "./tracks"

type Tab = "files" | "change" | "details" | "export"
type Source = { name: string; get: () => Promise<File> }

export function Studio({ id, picker, options: first, onChange }: { id: string; picker: React.ReactNode; options: Options; onChange: () => void }) {
  const editor = useProject(id, onChange)
  const { project, timeline } = editor
  const [clock] = useState(() => new Clock())
  const [tab, setTab] = useState<Tab>("files")
  const [selected, setSelected] = useState<string | null>(null)
  const [adding, setAdding] = useState<string | null>(null) // the name of a file on its way
  const [how, setHow] = useSettings("edit.change", DEFAULTS)
  const [references, setReferences] = useState<string[]>([])
  const [chosen, setChosen] = useState<Chosen>(null)
  const [options, setOptions] = useState(first)

  // Models are downloaded in the meantime, and Qwen Chat can be started.
  const working = !!project?.jobs.some(isWorking)
  useEffect(() => {
    if (tab === "change" && !working) getJson<Options>(`${API}/options`).then(setOptions, () => {})
  }, [tab, working])

  const add = async (files: Source[], toGoBy = false) => {
    const added: Item[] = []
    for (const { name, get } of files) {
      setAdding(name)
      await attempt(async () => added.push(await send<Item>("POST", `${projectUrl(id)}/media`, form({ file: await get() }))))
    }
    await attempt(editor.refresh)
    setAdding(null)
    if (toGoBy) return setReferences((now) => [...now, ...added.filter((a) => a.kind === "image").map((a) => a.id)].slice(0, MOST_PICTURES))
    // The first ones go straight onto the timeline: that is what someone wants who begins.
    const start = (t: Timeline) => (t.clips.length ? t : added.filter((a) => a.kind !== "audio").reduce((now, item) => insert(now, newClip(item)), t))
    editor.edit(start)
  }
  const addFiles = (files: File[], toGoBy = false) => void add(files.map((f) => ({ name: f.name, get: async () => f })), toGoBy)
  const { over, props } = useDrop((files) => addFiles(files), isMedia)
  usePastedImages((images) => addFiles(images, tab === "change"))

  if (!project || !timeline) return <Loader2 className="text-muted-foreground m-auto mt-20 size-6 animate-spin" />

  const select = (id: string | null) => {
    setSelected(id)
    // Its settings are shown, unless a clip is to be changed with words.
    if (id && !(tab === "change" && editor.timeline?.clips.some((c) => c.id === id))) setTab("details")
  }
  const shared = { project, timeline, editor, clock, selected, select }
  return (
    <div className="grid h-full grid-cols-1 content-start overflow-y-auto lg:grid-cols-[minmax(21rem,26rem)_1fr] lg:content-stretch lg:overflow-hidden">
      <div className="order-2 flex min-w-0 flex-col border-t lg:order-1 lg:min-h-0 lg:border-t-0 lg:border-r">
        <div className="space-y-3 border-b p-4">
          {picker}
          <Segmented
            aria-label="What to do"
            value={tab}
            onChange={setTab}
            options={[{ value: "files", label: "Files" }, { value: "change", label: "Change" }, { value: "details", label: "Details" }, { value: "export", label: "Finish" }]}
          />
        </div>
        <div className="p-4 lg:min-h-0 lg:flex-1 lg:overflow-y-auto">
          {tab === "files" && <Files {...shared} select={setSelected} adding={adding} onAdd={(files) => void add(files)} />}
          {tab === "change" && <ChangePanel {...shared} select={setSelected} {...{ options, how, setHow, references, setReferences, chosen, setChosen, adding }} onPictures={(files) => addFiles(files, true)} />}
          {tab === "details" && <Details {...shared} onChange={() => setTab("change")} />}
          {tab === "export" && <Finish {...shared} />}
        </div>
      </div>
      <div className={cn("order-1 flex min-w-0 flex-col lg:order-2 lg:min-h-0", over && "bg-primary/5")} {...props}>
        <div className="h-[42dvh] min-h-64 lg:h-auto lg:min-h-0 lg:flex-1">
          <Player project={project} timeline={timeline} clock={clock} />
        </div>
        <Tracks {...shared} mark={tab === "change" ? (scale) => <Mark {...{ scale, clock, selected, chosen }} clips={timeline.clips} most={mostSeconds(options, how)} /> : null} />
      </div>
    </div>
  )
}
