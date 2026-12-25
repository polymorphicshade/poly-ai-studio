import { Film, Pencil, Plus, Trash2 } from "lucide-react"
import { toast } from "sonner"
import { ask, confirm } from "@/components/dialogs"
import { Picker } from "@/components/fields"
import { ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, message, request, send } from "@/lib/api"
import { API, load, type Project, projectUrl, type Row } from "./api"
import { useProjects } from "./project"
import { Studio } from "./studio"

export default function Animation() {
  return (
    <ServiceGate id="animation" load={load}>
      {(rows) => <AnimationPage first={rows} />}
    </ServiceGate>
  )
}

function AnimationPage({ first }: { first: Row[] }) {
  const { rows, refresh, openId, go } = useProjects(first)
  const open = rows.find((r) => r.id === openId) ?? rows[0]

  const create = async () => {
    const name = await ask({ title: "New animation", description: "What is it called?", value: `Animation ${rows.length + 1}`, action: "Create" })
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
    if (!(await confirm({ title: `Delete ${open.name}?`, description: "Its character, motion and key pictures are deleted. Finished videos stay in the outputs. This can't be undone.", action: "Delete", destructive: true }))) return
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
  ["A character and a motion", "A picture of the character, and a video of someone or something that moves."],
  ["Key frames", "A few moments of the video are chosen, by number or by hand."],
  ["Key pictures", "Qwen Image draws the character in the pose of each key frame."],
  ["The video", "Framepack makes a video that goes through all of them, in the rhythm of the original."],
]

function Welcome({ onStart }: { onStart: () => void }) {
  return (
    <div className="grid h-full place-items-center overflow-y-auto p-6">
      <div className="max-w-lg space-y-6 text-center">
        <Film className="text-muted-foreground mx-auto size-10 opacity-50" />
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">Make a picture move like a video</h1>
          <p className="text-muted-foreground">You can stop after each step, look at it and change it, or do it all with one button.</p>
        </div>
        <Button onClick={onStart}>
          <Plus /> New animation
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
