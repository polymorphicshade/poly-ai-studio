import { cn } from "cn"
import { ArrowLeft, ChevronLeft, ChevronRight, Download, File, FileArchive, FolderOpen, Images, Loader2, Music, RefreshCw, Trash2, Video } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { attempt, getJson, request, send } from "../lib/api"
import { bytes, plural } from "../lib/format"
import { confirm } from "./dialogs"
import { Picker } from "./fields"
import { ModelsManager, useUploads } from "./models"
import { Button } from "./ui/button"
import { Checkbox } from "./ui/checkbox"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "./ui/dialog"
import { Input } from "./ui/input"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs"

type Kind = "image" | "video" | "audio" | "folder" | "other"
type Entry = { path: string; name: string; service: string; kind: Kind; size: number; modified: number; count: number }
type Listing = { time: number; total: number; size: number; services: { id: string; name: string; files: number; size: number }[]; files: Entry[] }
type Result = { deleted: number; failed: Record<string, string> }

const PAGE = 100
const ICONS = { image: Images, video: Video, audio: Music, folder: FolderOpen, other: File }
const KINDS = [["", "All kinds"], ["image", "Images"], ["video", "Videos"], ["audio", "Audio"], ["folder", "Frames of videos"], ["other", "Other"]]
const SORTS = [["newest", "Newest first"], ["oldest", "Oldest first"], ["largest", "Largest first"], ["name", "By name"]]
const options = (pairs: string[][]) => pairs.map(([value, label]) => ({ value, label }))

const url = (what: "content" | "thumbnail", { path, modified }: Entry) => `/api/files/${what}/${path.split("/").map(encodeURIComponent).join("/")}?v=${modified}`

const whereOf = (file: Entry) => (file.kind === "folder" ? plural(file.count, "frame") : file.path.split("/").slice(1, -1).join("/"))

/** Downloads a zip that the server makes while it is sent. A form, because fetch() would hold all of it in memory. */
function downloadZip(fields: Record<string, string>) {
  const form = document.createElement("form")
  form.method = "POST"
  form.action = "/api/files/zip"
  form.target = "file-download"
  for (const [name, value] of Object.entries(fields)) {
    if (!value) continue
    const input = document.createElement("input")
    input.type = "hidden"
    input.name = name
    input.value = value
    form.append(input)
  }
  document.body.append(form)
  form.submit()
  form.remove()
}

/** Everything the tools made, to look at, download and delete, and the models they use. */
export function FilesDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const uploads = useUploads()
  const view = "flex min-h-0 flex-col gap-3"
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex h-[calc(100dvh-2rem)] flex-col gap-3 sm:max-w-[calc(100%-2rem)]">
        <DialogHeader>
          <DialogTitle>Files</DialogTitle>
          <DialogDescription>What the tools have made, and the models they use, on the server.</DialogDescription>
        </DialogHeader>
        <Tabs defaultValue="made" className="min-h-0 flex-1 gap-3">
          <TabsList>
            <TabsTrigger value="made">Made by the tools</TabsTrigger>
            <TabsTrigger value="models">Models</TabsTrigger>
          </TabsList>
          <TabsContent value="made" className={view}>
            <Manager />
          </TabsContent>
          <TabsContent value="models" className={view}>
            <ModelsManager {...uploads} />
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  )
}

function Manager() {
  const [service, setService] = useState("")
  const [kind, setKind] = useState("")
  const [search, setSearch] = useState("")
  const [sort, setSort] = useState("newest")
  const [shown, setShown] = useState(PAGE)
  const [list, setList] = useState<Listing | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [viewed, setViewed] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const newest = useRef(0) // the last request: answers to earlier ones come too late
  const last = useRef(0) // the row clicked last, for Shift

  const load = useCallback(async () => {
    const round = ++newest.current
    const page = (offset: number) => getJson<Listing>(`/api/files?${new URLSearchParams({ ...(service && { service }), ...(kind && { kind }), search, sort, limit: String(Math.min(1000, shown - offset)), offset: String(offset) })}`)
    const pages = await Promise.all(Array.from({ length: Math.ceil(shown / 1000) }, (_, i) => page(i * 1000)))
    if (round !== newest.current) return
    const files = pages.flatMap((p) => p.files)
    const there = new Set(files.map((f) => f.path))
    setList({ ...pages[0], files })
    setSelected((now) => new Set([...now].filter((path) => there.has(path))))
  }, [service, kind, search, sort, shown])
  useEffect(() => {
    const timer = setTimeout(() => attempt(load), 150) // not for every letter of a search
    return () => clearTimeout(timer)
  }, [load])

  if (!list) return <Loader2 className="text-muted-foreground m-auto size-6 animate-spin" />
  const { files, services } = list
  const filtered = !!(service || kind || search.trim())
  const chosen = files.filter((f) => selected.has(f.path))
  const nameOf = (id: string) => services.find((s) => s.id === id)?.name ?? id
  const filter = (set: (value: string) => void) => (value: string) => {
    set(value)
    setShown(PAGE)
    last.current = 0
  }

  const remove = async (question: Parameters<typeof confirm>[0], work: () => Promise<Result>, done?: () => void) => {
    if (!(await confirm({ action: "Delete", destructive: true, ...question }))) return
    setBusy(true)
    await attempt(async () => {
      const { deleted, failed } = await work()
      const problems = Object.entries(failed)
      if (deleted) {
        toast.success(`Deleted ${plural(deleted, "file")}`)
        done?.()
      }
      if (problems.length) toast.error(`${plural(problems.length, "file")} could not be deleted. ${problems[0][0]}: ${problems[0][1]}`)
      await load()
    })
    setBusy(false)
  }
  const removeSome = (some: Entry[], done?: () => void) =>
    remove(
      { title: some.length === 1 ? `Delete "${some[0].name}"?` : `Delete ${plural(some.length, "file")}?`, description: "This can't be undone. The settings stored with them go too." },
      () => send<Result>("POST", "/api/files/delete", { paths: some.map((f) => f.path) }),
      done,
    )
  const removeAll = () => {
    const parts = [kind && KINDS.find(([k]) => k === kind)![1].toLowerCase(), service && `from ${nameOf(service)}`, search.trim() && `matching "${search.trim()}"`].filter(Boolean).join(", ")
    return remove(
      {
        title: filtered ? `Delete all ${plural(list.total, "file")} shown?` : `Delete all ${plural(list.total, "file")} of every tool?`,
        description: `${filtered ? `That is: ${parts}. ` : ""}This frees ${bytes(list.size)} and can't be undone.`,
        action: "Delete all",
      },
      // Not what was made since the list was loaded.
      async () => (await request(`/api/files?${new URLSearchParams({ ...(service && { service }), ...(kind && { kind }), search, before: String(list.time) })}`, { method: "DELETE" })).json(),
    )
  }
  const downloadSome = (some: Entry[]) => downloadZip({ paths: JSON.stringify(some.map((f) => f.path)) })
  const toggle = (index: number, range: boolean) => {
    const now = new Set(selected)
    const on = !now.has(files[index].path)
    const [from, to] = range ? [Math.min(last.current, index), Math.max(last.current, index)] : [index, index]
    for (const { path } of files.slice(from, to + 1)) on ? now.add(path) : now.delete(path)
    last.current = index
    setSelected(now)
  }

  const at = files.findIndex((f) => f.path === viewed)
  if (at >= 0) {
    return (
      <Viewer
        file={files[at]}
        tool={nameOf(files[at].service)}
        busy={busy}
        onBack={() => setViewed(null)}
        onMove={(step) => files[at + step] && setViewed(files[at + step].path)}
        first={at === 0}
        last={at === files.length - 1}
        onZip={() => downloadSome([files[at]])}
        onDelete={() => removeSome([files[at]], () => setViewed((files[at + 1] ?? files[at - 1])?.path ?? null))}
      />
    )
  }
  return (
    <>
      <iframe name="file-download" title="Download" hidden />
      <div className="flex flex-wrap gap-2">
        <Picker aria-label="Tool" className="w-auto min-w-40 flex-1 sm:flex-none" value={service} onChange={filter(setService)} options={[{ value: "", label: "All tools" }, ...services.map((s) => ({ value: s.id, label: `${s.name} (${s.files})` }))]} />
        <Picker aria-label="Kind" className="w-auto min-w-36 flex-1 sm:flex-none" value={kind} onChange={filter(setKind)} options={options(KINDS)} />
        <Picker aria-label="Order" className="w-auto min-w-36 flex-1 sm:flex-none" value={sort} onChange={filter(setSort)} options={options(SORTS)} />
        <Input aria-label="Search" type="search" placeholder="Search by name" className="min-w-40 flex-1" value={search} onChange={(e) => filter(setSearch)(e.target.value)} />
        <Button variant="ghost" size="icon" aria-label="Refresh" title="Refresh" onClick={() => attempt(load)}>
          <RefreshCw />
        </Button>
      </div>
      <div className="flex min-h-9 flex-wrap items-center gap-2">
        {chosen.length ? (
          <>
            <span className="mr-auto">
              {plural(chosen.length, "file")} selected <span className="text-muted-foreground">· {bytes(chosen.reduce((n, f) => n + f.size, 0))}</span>
            </span>
            <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
              Select none
            </Button>
            <Button variant="outline" size="sm" onClick={() => downloadSome(chosen)}>
              <FileArchive /> Download
            </Button>
            <Button variant="outline" size="sm" className="text-destructive" disabled={busy} onClick={() => removeSome(chosen)}>
              <Trash2 /> Delete
            </Button>
          </>
        ) : (
          <>
            <span className="mr-auto">
              {plural(list.total, "file")} <span className="text-muted-foreground">· {bytes(list.size)}</span>
            </span>
            <Button variant="outline" size="sm" disabled={!list.total} title="All that match, as one zip file" onClick={() => downloadZip({ service, kind, search })}>
              <FileArchive /> Download all
            </Button>
            <Button variant="outline" size="sm" className="text-destructive" disabled={busy || !list.total} onClick={removeAll}>
              <Trash2 /> Delete all
            </Button>
          </>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border">
        {files.length ? (
          <table className="w-full table-fixed text-left">
            <thead className="bg-card sticky top-0 z-10 text-xs">
              <tr className="text-muted-foreground border-b *:px-2 *:py-2 *:font-medium">
                <th className="w-10">
                  <Checkbox aria-label="Select all in the list" checked={chosen.length === files.length ? true : chosen.length ? "indeterminate" : false} onCheckedChange={(on) => setSelected(new Set(on === true ? files.map((f) => f.path) : []))} />
                </th>
                <th className="w-16">
                  <span className="sr-only">Preview</span>
                </th>
                <th>Name</th>
                <th className="hidden w-32 md:table-cell">Tool</th>
                <th className="hidden w-20 text-right sm:table-cell">Size</th>
                <th className="hidden w-52 md:table-cell">Changed</th>
                <th className="w-20">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {files.map((file, i) => (
                <tr key={file.path} className={cn("hover:bg-muted/50 border-b last:border-0 *:px-2 *:py-1.5", selected.has(file.path) && "bg-accent/50")}>
                  <td>
                    <Checkbox aria-label={`Select ${file.name}`} checked={selected.has(file.path)} onClick={(e) => toggle(i, e.shiftKey)} />
                  </td>
                  <td>
                    <button type="button" tabIndex={-1} aria-hidden className="block" onClick={() => setViewed(file.path)}>
                      <Thumbnail file={file} />
                    </button>
                  </td>
                  <td>
                    <button type="button" title={file.path} className="focus-visible:ring-ring/50 block max-w-full truncate rounded text-left outline-none hover:underline focus-visible:ring-[3px]" onClick={() => setViewed(file.path)}>
                      {file.name}
                    </button>
                    <p className="text-muted-foreground truncate text-xs">
                      <span className="md:hidden">{[nameOf(file.service), whereOf(file)].filter(Boolean).join(" · ")}</span>
                      <span className="hidden md:inline">{whereOf(file)}</span>
                    </p>
                  </td>
                  <td className="text-muted-foreground hidden truncate md:table-cell">{nameOf(file.service)}</td>
                  <td className="text-muted-foreground hidden text-right whitespace-nowrap tabular-nums sm:table-cell">{bytes(file.size)}</td>
                  <td className="text-muted-foreground hidden truncate md:table-cell">{new Date(file.modified * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</td>
                  <td>
                    <div className="flex justify-end">
                      <DownloadButton file={file} icon onZip={() => downloadSome([file])} />
                      <Button variant="ghost" size="icon" className="size-8" aria-label={`Delete ${file.name}`} title="Delete" disabled={busy} onClick={() => removeSome([file])}>
                        <Trash2 />
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="text-muted-foreground grid h-full place-items-center p-8 text-center">{filtered ? "Nothing matches." : "There is nothing here yet. Images, videos and audio you make appear here."}</p>
        )}
        {files.length < list.total && (
          <Button variant="ghost" className="w-full" onClick={() => setShown(shown + PAGE)}>
            Show more ({list.total - files.length} left)
          </Button>
        )}
      </div>
    </>
  )
}

function DownloadButton({ file, icon, onZip }: { file: Entry; icon?: boolean; onZip: () => void }) {
  const props = icon ? { variant: "ghost" as const, size: "icon" as const, className: "size-8", "aria-label": `Download ${file.name}`, title: "Download" } : { variant: "outline" as const, size: "sm" as const }
  const content = (
    <>
      <Download /> {!icon && "Download"}
    </>
  )
  if (file.kind === "folder") {
    return (
      <Button {...props} onClick={onZip}>
        {content}
      </Button>
    )
  }
  return (
    <Button asChild {...props}>
      <a href={`${url("content", file)}&download=true`} download={file.name}>
        {content}
      </a>
    </Button>
  )
}

/** Small and square. Videos show a frame of their own, once they are scrolled to. */
function Thumbnail({ file }: { file: Entry }) {
  const box = useRef<HTMLSpanElement>(null)
  const [seen, setSeen] = useState(false)
  const [broken, setBroken] = useState(false)
  const Icon = ICONS[file.kind]
  useEffect(() => {
    if (file.kind !== "video" || !box.current) return
    const observer = new IntersectionObserver(([entry]) => entry.isIntersecting && setSeen(true))
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [file.kind])
  const fill = "size-full object-cover"
  return (
    <span ref={box} className="bg-muted text-muted-foreground grid size-10 place-items-center overflow-hidden rounded">
      {!broken && (file.kind === "image" || file.kind === "folder") ? (
        <img src={url("thumbnail", file)} alt="" loading="lazy" className={fill} onError={() => setBroken(true)} />
      ) : !broken && file.kind === "video" && seen ? (
        <video src={`${url("content", file)}#t=0.1`} muted preload="metadata" className={fill} onError={() => setBroken(true)} />
      ) : (
        <Icon className="size-4" />
      )}
    </span>
  )
}

function Viewer({ file, tool, busy, onBack, onMove, first, last, onZip, onDelete }: { file: Entry; tool: string; busy: boolean; onBack: () => void; onMove: (step: number) => void; first: boolean; last: boolean; onZip: () => void; onDelete: () => void }) {
  const media = url("content", file)
  return (
    <div
      className="flex min-h-0 flex-1 flex-col gap-3 outline-none"
      tabIndex={-1}
      ref={(element) => {
        // The keys work right away, but the player keeps them while it is used.
        if (element && !element.contains(document.activeElement)) element.focus()
      }}
      onKeyDown={(e) => {
        if (e.target instanceof HTMLMediaElement) return
        if (e.key === "ArrowLeft") onMove(-1)
        if (e.key === "ArrowRight") onMove(1)
      }}
    >
      <iframe name="file-download" title="Download" hidden />
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="ghost" size="sm" onClick={onBack}>
          <ArrowLeft /> All files
        </Button>
        <div className="min-w-40 flex-1">
          <p className="truncate font-medium" title={file.path}>
            {file.name}
          </p>
          <p className="text-muted-foreground truncate text-xs">
            {tool} · {bytes(file.size)} · {new Date(file.modified * 1000).toLocaleString()}
          </p>
        </div>
        <Button variant="ghost" size="icon" aria-label="Previous file" title="Previous (←)" disabled={first} onClick={() => onMove(-1)}>
          <ChevronLeft />
        </Button>
        <Button variant="ghost" size="icon" aria-label="Next file" title="Next (→)" disabled={last} onClick={() => onMove(1)}>
          <ChevronRight />
        </Button>
        <DownloadButton file={file} onZip={onZip} />
        <Button variant="outline" size="sm" className="text-destructive" disabled={busy} onClick={onDelete}>
          <Trash2 /> Delete
        </Button>
      </div>
      <div className="grid min-h-0 flex-1 place-items-center overflow-hidden rounded-lg border">
        {file.kind === "image" && <img key={file.path} src={media} alt={file.name} className="checkerboard max-h-full max-w-full object-contain" />}
        {file.kind === "video" && <video key={file.path} src={media} controls loop autoPlay muted className="max-h-full max-w-full" />}
        {file.kind === "audio" && <audio key={file.path} src={media} controls autoPlay className="w-full max-w-lg px-4" />}
        {file.kind === "folder" && <p className="text-muted-foreground p-8 text-center">{plural(file.count, "frame")} of a video. Look at them, or make a video from them, in Framepack's Frames view.</p>}
        {file.kind === "other" && <p className="text-muted-foreground p-8 text-center">There is no preview of this kind of file.</p>}
      </div>
    </div>
  )
}
