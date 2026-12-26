import { Pencil, Plus, ScanFace, Trash2 } from "lucide-react"
import { toast } from "sonner"
import { ask, confirm } from "@/components/dialogs"
import { Picker } from "@/components/fields"
import { ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, message, request, send } from "@/lib/api"
import { API, load, type Project, projectUrl, type Row } from "./api"
import { useProjects } from "./project"
import { Studio } from "./studio"

export default function Face() {
  return (
    <ServiceGate id="face" load={load}>
      {(rows) => <FacePage first={rows} />}
    </ServiceGate>
  )
}

function FacePage({ first }: { first: Row[] }) {
  const { rows, refresh, openId, go } = useProjects(first)
  const open = rows.find((r) => r.id === openId) ?? rows[0]

  const create = async () => {
    const name = await ask({ title: "New project", description: "What is it called?", value: `Video ${rows.length + 1}`, action: "Create" })
    if (name) await attempt(async () => {
      const project = await send<Project>("POST", `${API}/projects`, { name })
      await refresh()
      go(project.id)
    })
  }
  const rename = async () => {
    const name = await ask({ title: "Rename the project", value: open.name, action: "Rename" })
    if (name) await attempt(async () => {
      await send("PATCH", projectUrl(open.id), { name })
      await refresh()
    })
  }
  const remove = async () => {
    if (!(await confirm({ title: `Delete ${open.name}?`, description: "Its video, the pictures of faces and what you tried are deleted. Finished videos stay in the outputs. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(projectUrl(open.id), { method: "DELETE" })
      go(rows.find((r) => r.id !== open.id)?.id ?? null)
      await refresh()
    })
  }

  if (!open) return <Welcome onStart={create} />
  return (
    <Studio
      key={open.id}
      id={open.id}
      onChange={() => void refresh().catch((e) => toast.error(message(e)))}
      picker={
        <div className="flex items-center gap-1.5">
          <Picker aria-label="Project" className="flex-1" value={open.id} onChange={go} options={rows.map((r) => ({ value: r.id, label: r.state === "idle" ? r.name : `${r.name} (working)` }))} />
          <Button type="button" variant="outline" size="icon" aria-label="New project" title="New project" onClick={create}>
            <Plus />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label="Rename the project" title="Rename" onClick={rename}>
            <Pencil />
          </Button>
          <Button type="button" variant="ghost" size="icon" aria-label="Delete the project" title="Delete" onClick={remove}>
            <Trash2 />
          </Button>
        </div>
      }
    />
  )
}

const STEPS = [
  ["A video", "One of yours, or one that another tool here has made."],
  ["A face", "A picture of it. You can also take one from the video, or describe one."],
  ["A person", "If there are several in the video, point at the one whose face changes."],
  ["Try, then do it", "See a short part first. The rest of the video stays as it is, with its sound."],
]

function Welcome({ onStart }: { onStart: () => void }) {
  return (
    <div className="grid h-full place-items-center overflow-y-auto p-6">
      <div className="max-w-lg space-y-6 text-center">
        <ScanFace className="text-muted-foreground mx-auto size-10 opacity-50" />
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">Give a video the right face</h1>
          <p className="text-muted-foreground">For faces that change from frame to frame, are blurred, or should be those of someone else.</p>
        </div>
        <Button onClick={onStart}>
          <Plus /> New project
        </Button>
        <ol className="grid gap-3 text-left sm:grid-cols-2">
          {STEPS.map(([title, text], i) => (
            <li key={title} className="bg-card rounded-lg border p-3">
              <p className="font-medium">
                {i + 1}. {title}
              </p>
              <p className="text-muted-foreground text-xs">{text}</p>
            </li>
          ))}
        </ol>
      </div>
    </div>
  )
}
