import { cn } from "cn"
import { Download, FileCode2, Loader2, Plus, Trash2 } from "lucide-react"
import { useRef, useState } from "react"
import { toast } from "sonner"
import { confirm } from "@/components/dialogs"
import { Hint } from "@/components/fields"
import { useDrop } from "@/components/images"
import { Button } from "@/components/ui/button"
import { attempt, form, request, send } from "@/lib/api"
import { bytes } from "@/lib/format"
import { FILES } from "@services/code/ui/api"
import { type Entry, fileUrl, made, type Project, projectUrl, targetUrl } from "./api"

/** What the agent looks into, and what it has made. */
export function Files({ project, refresh }: { project: Project; refresh: () => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const add = async (files: File[]) => {
    if (!files.length || busy) return
    if (files.length > FILES.most) return void toast.error(`${FILES.most} files at once, at most`)
    setBusy(true)
    await attempt(async () => {
      await send("POST", `${projectUrl(project.id)}/targets`, form({ files }))
      await refresh()
    })
    setBusy(false)
  }
  const remove = async (path: string) => {
    if (!(await confirm({ title: `Remove ${path}?`, description: "The agent can't look into it any more. What it has found out stays.", action: "Remove", destructive: true }))) return
    await attempt(async () => {
      await request(targetUrl(project.id, path), { method: "DELETE" })
      await refresh()
    })
  }
  const { over, props } = useDrop((files) => void add(files), () => true)
  const results = made(project)
  return (
    <div {...props} className="mx-auto grid w-full max-w-4xl content-start gap-8 p-4">
      <section className="grid gap-3">
        <div className="flex items-center gap-3">
          <h2 className="font-medium">To look into</h2>
          <Button type="button" variant="outline" size="sm" className="ml-auto" disabled={busy} onClick={() => input.current?.click()}>
            {busy ? <Loader2 className="animate-spin" /> : <Plus />} Add files
          </Button>
          <input
            ref={input}
            type="file"
            multiple
            hidden
            onChange={(e) => {
              void add([...(e.target.files ?? [])])
              e.target.value = "" // so that the same file can be chosen again
            }}
          />
        </div>
        <List entries={project.targets} empty="Nothing yet. Add a program, or drop it here." highlighted={over}>
          {(f) => (
            <Button type="button" variant="ghost" size="icon-sm" aria-label={`Remove ${f.path}`} title="Remove" onClick={() => remove(f.path)}>
              <Trash2 />
            </Button>
          )}
        </List>
        <Hint>
          The agent finds them in /targets right away, and can't change them. Tell it when you add some. Whole folders, and files of more than {bytes(FILES.largest)}, can be copied on the server to CODE_DIR/reverse/{project.id}/targets.
        </Hint>
      </section>
      <section className="grid gap-3">
        <h2 className="font-medium">Made by the agent</h2>
        <List entries={results} empty="Scripts, unpacked files and lists that the agent makes are here.">
          {(f) => (
            <Button asChild variant="ghost" size="icon-sm">
              <a href={fileUrl(project.id, f.path)} download aria-label={`Download ${f.path}`} title="Download">
                <Download />
              </a>
            </Button>
          )}
        </List>
        {results.length > 0 && <Hint>Some of these can be parts of the files it looks into. Only open them if you would open those, too.</Hint>}
      </section>
    </div>
  )
}

function List({ entries, empty, highlighted, children }: { entries: Entry[]; empty: string; highlighted?: boolean; children: (entry: Entry) => React.ReactNode }) {
  const frame = cn("rounded-lg border", highlighted && "border-primary bg-primary/5")
  if (!entries.length) return <p className={cn(frame, "text-muted-foreground border-dashed p-6 text-center text-sm")}>{empty}</p>
  return (
    <ul className={cn(frame, "divide-y")}>
      {entries.map((f) => (
        <li key={f.path} className="flex items-center gap-2.5 py-1 pr-1 pl-3">
          <FileCode2 className="text-muted-foreground size-4 shrink-0" />
          <span className="min-w-0 flex-1 truncate font-mono text-xs" title={f.path}>
            {f.path}
          </span>
          <span className="text-muted-foreground shrink-0 text-xs tabular-nums">{bytes(f.size)}</span>
          {children(f)}
        </li>
      ))}
    </ul>
  )
}
