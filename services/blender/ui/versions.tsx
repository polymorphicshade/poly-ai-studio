import { cn } from "cn"
import { Box, ChevronDown, Code, Download, FileUp, History, Loader2, RotateCcw } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { CopyButton } from "@/components/common"
import { confirm } from "@/components/dialogs"
import { Picture } from "@/components/images"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { attempt, form, message, request } from "@/lib/api"
import { type Options, type Project, shownVersion, type Version, versionUrl } from "./api"
import type { Act } from "./project"

const when = (time: number) => new Date(time * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })

/** A version in full, and all of them below it. */
export function Versions({ project, options, act, busy, picked, onPick, tabs }: { project: Project; options: Options; act: Act; busy: boolean; picked: string | null; onPick: (id: string | null) => void; tabs: React.ReactNode }) {
  const { versions } = project
  const version = shownVersion(versions, picked)
  const [reading, setReading] = useState("")
  const newest = version === versions[0]
  const add = async (file: File) => {
    const replaces = file.name.toLowerCase().endsWith(".blend")
    if (replaces && versions.length && !(await confirm({ title: `Replace the scene with ${file.name}?`, description: "It becomes a new version. You can go back to this one in the history.", action: "Replace" }))) return
    setReading(file.name)
    if (await attempt(() => act("POST", "/files", form({ file })))) onPick(null)
    setReading("")
  }
  const restore = async (v: Version) => {
    if (await attempt(() => act("POST", `/versions/${v.id}/restore`))) onPick(null)
  }
  const upload = <AddFile reads={options.reads} reading={reading} disabled={busy} onFile={add} />

  if (!version) {
    return (
      <div className="flex h-full min-h-0 flex-col">
        <div className="bg-card border-b px-4 py-2">{tabs}</div>
        <Empty icon={Box}>
          <p className="mb-4">Describe what you want to see. A model builds it in Blender, looks at the result and corrects it. You can then change it with more requests, go back to any version, and download it for Blender, Unity, Godot and others.</p>
          {upload}
        </Empty>
      </div>
    )
  }
  return (
    <div className="flex h-full min-h-0 flex-col max-lg:h-auto">
      <div className="bg-card flex flex-wrap items-center gap-2 border-b px-4 py-2">
        {tabs}
        <div className="mr-auto min-w-40 flex-1">
          <p className="truncate font-medium" title={version.title}>
            {version.title}
          </p>
          <p className="text-muted-foreground text-xs">{newest ? `Now · ${when(version.time)}` : `An earlier version · ${when(version.time)}`}</p>
        </div>
        {!newest && (
          <Button type="button" variant="outline" size="sm" disabled={busy} title="Go on from here. The versions after it stay in the history" onClick={() => restore(version)}>
            <RotateCcw /> Go back to it
          </Button>
        )}
        <CodeButton url={`${versionUrl(project.id, version.id)}/code`} />
        {upload}
        <DownloadMenu formats={options.formats} url={(format) => `${versionUrl(project.id, version.id)}/files/${format}`} />
      </div>
      <div className="bg-muted/40 grid min-h-0 flex-1 place-items-center overflow-hidden p-4">
        <Preview key={version.id} project={project.id} version={version} large />
      </div>
      <section aria-label="History" className="bg-card border-t">
        <h2 className="text-muted-foreground flex items-center gap-1.5 px-4 pt-2 text-xs font-medium">
          <History className="size-3.5" /> History
        </h2>
        <ol className="flex gap-2 overflow-x-auto px-4 pt-2 pb-3">
          {versions.map((v, i) => (
            <li key={v.id} className="w-32 shrink-0">
              <button type="button" aria-current={v === version ? "true" : undefined} title={`${v.title}\n${when(v.time)}${v.text ? `\n\n${v.text}` : ""}`} onClick={() => onPick(i ? v.id : null)} className="group focus-visible:ring-ring/50 w-full space-y-1 rounded-md text-left outline-none focus-visible:ring-[3px]">
                <span className={cn("bg-muted grid aspect-[4/3] place-items-center overflow-hidden rounded-md border", v === version && "ring-primary ring-2")}>
                  <Preview project={project.id} version={v} />
                </span>
                <span className="block truncate text-xs">{v.title}</span>
              </button>
            </li>
          ))}
        </ol>
      </section>
    </div>
  )
}

function Preview({ project, version, large }: { project: string; version: Version; large?: boolean }) {
  const [missing, setMissing] = useState(false)
  const src = `${versionUrl(project, version.id)}/preview`
  if (missing) return <Box className={cn("text-muted-foreground opacity-50", large ? "size-10" : "size-6")} />
  if (large) {
    return (
      <div onErrorCapture={() => setMissing(true)} className="contents">
        <Picture src={src} alt={version.title} imgClassName="max-h-[62vh] max-w-full rounded-lg border object-contain shadow-sm" />
      </div>
    )
  }
  return <img src={src} alt="" loading="lazy" onError={() => setMissing(true)} className="size-full object-cover" />
}

function AddFile({ reads, reading, disabled, onFile }: { reads: string[]; reading: string; disabled: boolean; onFile: (file: File) => void }) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <Button type="button" variant="outline" size="sm" disabled={disabled || !!reading} title={`Use a model you have: ${reads.map((r) => `.${r}`).join(", ")}`} onClick={() => input.current?.click()}>
        {reading ? <Loader2 className="animate-spin" /> : <FileUp />} {reading ? "Reading it" : "Add a file"}
      </Button>
      <input ref={input} type="file" accept={reads.map((r) => `.${r}`).join(",")} hidden onChange={(e) => {
        const [file] = e.target.files ?? []
        e.target.value = ""
        if (file) onFile(file)
      }} />
    </>
  )
}

function DownloadMenu({ formats, url }: { formats: Options["formats"]; url: (format: string) => string }) {
  const [busy, setBusy] = useState(false)
  // Through fetch, because Blender has to make most of them first, which can fail.
  const download = async (format: string) => {
    setBusy(true)
    await attempt(async () => {
      const response = await request(url(format))
      const name = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1] ?? `scene.${format}`
      const href = URL.createObjectURL(await response.blob())
      Object.assign(document.createElement("a"), { href, download: name }).click()
      setTimeout(() => URL.revokeObjectURL(href), 60_000)
    })
    setBusy(false)
  }
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" disabled={busy}>
          {busy ? <Loader2 className="animate-spin" /> : <Download />} Download <ChevronDown />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuLabel className="text-muted-foreground max-w-72 text-xs font-normal">Game engines only take plain colours and image textures over. Ask for the materials to be baked if they get lost.</DropdownMenuLabel>
        {formats.map((f) => (
          <DropdownMenuItem key={f.id} onSelect={() => void download(f.id)}>
            {f.name}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function CodeButton({ url }: { url: string }) {
  const [open, setOpen] = useState(false)
  const [code, setCode] = useState<string | null>(null)
  useEffect(() => {
    if (!open) return
    setCode(null)
    request(url).then((r) => r.text()).then(setCode, (e) => toast.error(message(e)))
  }, [open, url])
  return (
    <>
      <Button type="button" variant="ghost" size="sm" onClick={() => setOpen(true)}>
        <Code /> Code
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle>What made this version</DialogTitle>
            <DialogDescription>Python for Blender, starting from the version before.</DialogDescription>
          </DialogHeader>
          {code === null ? <Loader2 className="text-muted-foreground mx-auto my-8 size-6 animate-spin" /> : <pre className="bg-muted max-h-[60vh] overflow-auto rounded-md p-3 text-xs">{code}</pre>}
          {code !== null && (
            <div>
              <CopyButton text={code} />
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}
