import { cn } from "cn"
import { Box, Boxes, Download, FileClock, Folder, Loader2, Plus, RefreshCw, Trash2, X } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { attempt, getJson, message, reason, send } from "../lib/api"
import { bytes, plural, uid } from "../lib/format"
import { confirm } from "./dialogs"
import { Picker } from "./fields"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"
import { Checkbox } from "./ui/checkbox"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "./ui/dropdown-menu"
import { Input } from "./ui/input"
import { Progress } from "./ui/progress"

type Model = { path: string; name: string; source: string; service: string; kind: "file" | "folder" | "repository" | "unfinished"; own: boolean; size: number; modified: number; count: number }
type Disk = { free: number; total: number } | null
type Place = { folder: string; name: string; service: string; types: string[]; disk: Disk }
type Listing = { total: number; size: number; disk: Disk; services: { id: string; name: string; models: number; size: number }[]; places: Place[]; models: Model[] }

const ICONS = { file: Box, folder: Folder, repository: Boxes, unfinished: FileClock }
const SORTS = [
  { value: "largest", label: "Largest first" },
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
  { value: "name", label: "By name" },
]
const url = (path: string) => `/api/models/files/${path.split("/").map(encodeURIComponent).join("/")}`

type Upload = { id: string; name: string; done: number; size: number; stop: () => void }

/** Sends a file, which fetch() can't do with a progress. */
function put(xhr: XMLHttpRequest, path: string, file: File, onProgress: (done: number) => void) {
  return new Promise<void>((resolve, reject) => {
    xhr.upload.onprogress = (e) => onProgress(e.loaded)
    xhr.onload = () => {
      if (xhr.status < 300) return resolve()
      let body: unknown = null
      try {
        body = JSON.parse(xhr.responseText)
      } catch {
        // not from AI Studio itself
      }
      reject(new Error(reason(body) ?? `${xhr.status} ${xhr.statusText}`))
    }
    xhr.onerror = () => reject(new Error("The upload was cut off"))
    xhr.onabort = () => reject(new Error("Cancelled"))
    xhr.open("PUT", url(path))
    xhr.send(file)
  })
}

/** Models on their way to the server, one after the other. Kept outside the dialog, so they go on while it is closed. */
export function useUploads() {
  const [uploads, setUploads] = useState<Upload[]>([])
  const [added, setAdded] = useState(0) // counts up when there is something new to list
  const line = useRef(Promise.resolve())
  const active = uploads.length > 0
  useEffect(() => {
    if (!active) return
    const warn = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [active])

  const add = (place: Place, files: File[]) => {
    for (const file of files) {
      const id = uid()
      const xhr = new XMLHttpRequest()
      let stopped = false
      const drop = () => setUploads((now) => now.filter((u) => u.id !== id))
      const stop = () => {
        stopped = true
        xhr.abort()
        drop()
      }
      setUploads((now) => [...now, { id, name: file.name, done: 0, size: file.size, stop }])
      line.current = line.current.then(async () => {
        if (stopped) return
        try {
          await put(xhr, `${place.folder}/${file.name}`, file, (done) => setUploads((now) => now.map((u) => (u.id === id ? { ...u, done } : u))))
          toast.success(`Added ${file.name}`)
          setAdded((n) => n + 1)
        } catch (e) {
          if (!stopped) toast.error(`${file.name}: ${message(e)}`)
        }
        drop()
      })
    }
  }
  return { uploads, added, add }
}

/** The models on the server's disk: what takes how much space, delete them, add your own. */
export function ModelsManager({ uploads, added, add }: ReturnType<typeof useUploads>) {
  const [service, setService] = useState("")
  const [search, setSearch] = useState("")
  const [sort, setSort] = useState("largest")
  const [list, setList] = useState<Listing | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const newest = useRef(0) // the last request: answers to earlier ones come too late
  const last = useRef(0) // the row clicked last, for Shift
  const input = useRef<HTMLInputElement>(null)
  const target = useRef<Place | null>(null)

  const load = useCallback(async () => {
    const round = ++newest.current
    const listing = await getJson<Listing>(`/api/models?${new URLSearchParams({ ...(service && { service }), search, sort })}`)
    if (round !== newest.current) return
    const there = new Set(listing.models.map((m) => m.path))
    setList(listing)
    setSelected((now) => new Set([...now].filter((path) => there.has(path))))
  }, [service, search, sort])
  // biome-ignore lint/correctness/useExhaustiveDependencies: also when a model was added
  useEffect(() => {
    const timer = setTimeout(() => attempt(load), 150) // not for every letter of a search
    return () => clearTimeout(timer)
  }, [load, added])

  if (!list) return <Loader2 className="text-muted-foreground m-auto size-6 animate-spin" />
  const { models, services, places, disk } = list
  const chosen = models.filter((m) => selected.has(m.path))
  const nameOf = (id: string) => services.find((s) => s.id === id)?.name ?? id
  const filter = (set: (value: string) => void) => (value: string) => {
    set(value)
    last.current = 0
  }

  const remove = async (some: Model[]) => {
    const own = some.filter((m) => m.own).length
    const size = bytes(some.reduce((n, m) => n + m.size, 0))
    const tools = [...new Set(some.map((m) => nameOf(m.service)))].join(", ")
    const description = [
      `This frees ${size}. ${tools} will be unloaded from the GPU first.`,
      own < some.length && "What a tool needs again downloads the next time it is used, which needs the internet and can take a while.",
      own && (own === some.length ? "It is in a folder for your own models, so nothing downloads it again." : `${plural(own, "model")} of your own won't download again.`),
    ]
    const title = some.length === 1 ? `Delete "${some[0].name}"?` : `Delete ${plural(some.length, "model")}?`
    if (!(await confirm({ title, description: description.filter(Boolean).join(" "), action: "Delete", destructive: true }))) return
    setBusy(true)
    await attempt(async () => {
      const { deleted, freed, failed } = await send<{ deleted: number; freed: number; failed: Record<string, string> }>("POST", "/api/models/delete", { paths: some.map((m) => m.path) })
      const problems = Object.entries(failed)
      if (deleted) toast.success(`Deleted ${plural(deleted, "model")}, ${bytes(freed)}`)
      if (problems.length) toast.error(`${plural(problems.length, "model")} could not be deleted. ${problems[0][0].split("/").pop()}: ${problems[0][1]}`)
      await load()
    })
    setBusy(false)
  }
  const toggle = (index: number, range: boolean) => {
    const now = new Set(selected)
    const on = !now.has(models[index].path)
    const [from, to] = range ? [Math.min(last.current, index), Math.max(last.current, index)] : [index, index]
    for (const { path } of models.slice(from, to + 1)) on ? now.add(path) : now.delete(path)
    last.current = index
    setSelected(now)
  }
  const choose = (place: Place) => {
    if (!input.current) return
    target.current = place
    input.current.accept = place.types.join(",")
    input.current.click()
  }
  const upload = (files: File[]) => {
    const place = target.current
    if (!place || !files.length) return
    const wrong = files.find((f) => !place.types.some((type) => f.name.toLowerCase().endsWith(type)))
    if (wrong) return toast.error(`${wrong.name}: ${place.name} must be ${place.types.join(" or ")} files`)
    const size = files.reduce((n, f) => n + f.size, 0) + uploads.reduce((n, u) => n + u.size - u.done, 0)
    if (place.disk && size > place.disk.free) return toast.error(`There is not enough space on the disk: ${bytes(place.disk.free)} are free`)
    add(place, files)
  }

  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        hidden
        aria-label="Models to add"
        onChange={(e) => {
          upload([...(e.target.files ?? [])])
          e.target.value = "" // so that the same file can be chosen again
        }}
      />
      <div className="flex flex-wrap gap-2">
        <Picker aria-label="Tool" className="w-auto min-w-40 flex-1 sm:flex-none" value={service} onChange={filter(setService)} options={[{ value: "", label: "All tools" }, ...services.map((s) => ({ value: s.id, label: `${s.name} (${bytes(s.size)})` }))]} />
        <Picker aria-label="Order" className="w-auto min-w-36 flex-1 sm:flex-none" value={sort} onChange={filter(setSort)} options={SORTS} />
        <Input aria-label="Search" type="search" placeholder="Search by name" className="min-w-40 flex-1" value={search} onChange={(e) => filter(setSearch)(e.target.value)} />
        <Button variant="ghost" size="icon" aria-label="Refresh" title="Refresh" onClick={() => attempt(load)}>
          <RefreshCw />
        </Button>
      </div>
      <div className="flex min-h-9 flex-wrap items-center gap-2">
        {chosen.length ? (
          <>
            <span className="mr-auto">
              {plural(chosen.length, "model")} selected <span className="text-muted-foreground">· {bytes(chosen.reduce((n, m) => n + m.size, 0))}</span>
            </span>
            <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
              Select none
            </Button>
            <Button variant="outline" size="sm" className="text-destructive" disabled={busy} onClick={() => remove(chosen)}>
              {busy ? <Loader2 className="animate-spin" /> : <Trash2 />} Delete
            </Button>
          </>
        ) : (
          <>
            <span className="mr-auto">
              {plural(list.total, "model")} <span className="text-muted-foreground">· {bytes(list.size)}{disk && ` · ${bytes(disk.free)} of ${bytes(disk.total)} free`}</span>
            </span>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" size="sm">
                  <Plus /> Add your own
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                {places.map((place) => (
                  <DropdownMenuItem key={place.folder} onSelect={() => choose(place)}>
                    {place.name} <span className="text-muted-foreground">for {nameOf(place.service)}</span>
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        )}
      </div>
      {uploads.map((u) => (
        <div key={u.id} className="flex items-center gap-3 text-sm">
          <span className="min-w-0 flex-1 truncate">{u.name}</span>
          <Progress className="w-1/3" aria-label={`Upload of ${u.name}`} value={u.size ? (100 * u.done) / u.size : 0} />
          <span className="text-muted-foreground w-32 text-right text-xs whitespace-nowrap tabular-nums">
            {bytes(u.done)} of {bytes(u.size)}
          </span>
          <Button variant="ghost" size="icon" className="size-8" aria-label={`Cancel the upload of ${u.name}`} title="Cancel" onClick={u.stop}>
            <X />
          </Button>
        </div>
      ))}
      <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border">
        {models.length ? (
          <table className="w-full table-fixed text-left">
            <thead className="bg-card sticky top-0 z-10 text-xs">
              <tr className="text-muted-foreground border-b *:px-2 *:py-2 *:font-medium">
                <th className="w-10">
                  <Checkbox aria-label="Select all in the list" checked={chosen.length === models.length ? true : chosen.length ? "indeterminate" : false} onCheckedChange={(on) => setSelected(new Set(on === true ? models.map((m) => m.path) : []))} />
                </th>
                <th>Name</th>
                <th className="hidden w-32 md:table-cell">Tool</th>
                <th className="w-20 text-right">Size</th>
                <th className="hidden w-52 md:table-cell">Changed</th>
                <th className="w-20">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {models.map((model, i) => {
                const Icon = ICONS[model.kind]
                const where = [model.source, model.count > 1 && plural(model.count, "file")].filter(Boolean).join(" · ")
                return (
                  <tr key={model.path} className={cn("hover:bg-muted/50 border-b last:border-0 *:px-2 *:py-1.5", selected.has(model.path) && "bg-accent/50")}>
                    <td>
                      <Checkbox aria-label={`Select ${model.name}`} checked={selected.has(model.path)} onClick={(e) => toggle(i, e.shiftKey)} />
                    </td>
                    <td>
                      <div className="flex items-center gap-2" title={model.path}>
                        <Icon className="text-muted-foreground size-4 shrink-0" />
                        <span className="truncate">{model.name}</span>
                        {model.own && <Badge variant="outline">Yours</Badge>}
                        {model.kind === "unfinished" && <Badge variant="secondary">Unfinished download</Badge>}
                      </div>
                      <p className="text-muted-foreground truncate pl-6 text-xs">
                        <span className="md:hidden">{[nameOf(model.service), where].filter(Boolean).join(" · ")}</span>
                        <span className="hidden md:inline">{where}</span>
                      </p>
                    </td>
                    <td className="text-muted-foreground hidden truncate md:table-cell">{nameOf(model.service)}</td>
                    <td className="text-muted-foreground text-right whitespace-nowrap tabular-nums">{bytes(model.size)}</td>
                    <td className="text-muted-foreground hidden truncate md:table-cell">{new Date(model.modified * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</td>
                    <td>
                      <div className="flex justify-end">
                        {model.kind !== "unfinished" && (
                          <Button asChild variant="ghost" size="icon" className="size-8" aria-label={`Download ${model.name}`} title="Download to this computer">
                            <a href={url(model.path)} download>
                              <Download />
                            </a>
                          </Button>
                        )}
                        <Button variant="ghost" size="icon" className="size-8" aria-label={`Delete ${model.name}`} title="Delete" disabled={busy} onClick={() => remove([model])}>
                          <Trash2 />
                        </Button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        ) : (
          <p className="text-muted-foreground grid h-full place-items-center p-8 text-center">{service || search.trim() ? "Nothing matches." : "There are no models yet. They download the first time a tool needs them."}</p>
        )}
      </div>
    </>
  )
}
