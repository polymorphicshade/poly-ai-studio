import { cn } from "cn"
import { Bot, Box, Loader2, Pencil, Plus, Trash2 } from "lucide-react"
import { useState } from "react"
import { ask, confirm } from "@/components/dialogs"
import { Notice, Picker, Segmented } from "@/components/fields"
import { PaneSwitch, PANES, pane } from "@/components/panes"
import { ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, getJson, request, send } from "@/lib/api"
import { readStored, writeStored } from "@/lib/hooks"
import { API, load, type Options, type Project, projectUrl, type Row, type Settings, worker } from "./api"
import { Chat, Composer } from "./chat"
import { DesktopView, useDesktop } from "./desktop"
import { useProject, useProjects } from "./project"
import { SettingsDialog } from "./settings"
import { Versions } from "./versions"

export default function Blender() {
  return (
    <ServiceGate id="blender" load={async () => ({ rows: await load(), options: await getJson<Options>(`${API}/options`) })}>
      {({ rows, options }) => <BlenderPage first={rows} options={options} />}
    </ServiceGate>
  )
}

function BlenderPage({ first, options }: { first: Row[]; options: Options }) {
  const { rows, refresh, openId, go } = useProjects(first)
  const open = rows.find((r) => r.id === openId) ?? rows[0]

  const create = async () => {
    const name = await ask({ title: "New project", description: "What is it called?", value: `Scene ${rows.length + 1}`, action: "Create" })
    if (name) await attempt(async () => {
      const settings = readStored<Partial<Settings>>("blender.settings", {}) // as in the last project
      const project = await send<Project>("POST", `${API}/projects`, { name, settings })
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
    if (!(await confirm({ title: `Delete ${open.name}?`, description: "The scene, all of its versions and the chat are deleted. This can't be undone.", action: "Delete", destructive: true }))) return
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
      options={options}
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

function Studio({ id, options, picker }: { id: string; options: Options; picker: React.ReactNode }) {
  const { project, act, busy } = useProject(id)
  const [picked, setPicked] = useState<string | null>(null) // null: the newest, whichever that is
  const [choosing, setChoosing] = useState(false)
  const [part, setPart] = useState<"chat" | "scene">("chat") // on a narrow screen
  const [view, setView] = useState<"blender" | "versions" | null>(null)
  const shown = view ?? (matchMedia("(min-width: 1024px)").matches ? "blender" : "versions")
  const { desktop, refresh } = useDesktop(shown === "blender")
  if (!project) return <Loader2 className="text-muted-foreground m-auto mt-20 size-6 animate-spin" />
  const tabs = <Segmented aria-label="View" className="w-fit" value={shown} onChange={setView} options={[{ value: "blender", label: "Blender" }, { value: "versions", label: "Versions" }]} />
  return (
    <div className={cn(PANES, shown === "blender" ? "lg:grid-cols-[22rem_1fr]" : "lg:grid-cols-[minmax(22rem,28rem)_1fr]")}>
      <PaneSwitch value={part} onChange={setPart} options={[{ value: "chat", label: "Chat" }, { value: "scene", label: "Scene" }]} />
      <div className={pane(part === "chat", "flex flex-col lg:border-r")}>
        <div className="space-y-2 border-b p-3">
          {picker}
          <Button type="button" variant="ghost" size="sm" className="text-muted-foreground max-w-full" title="Choose who builds it" onClick={() => setChoosing(true)}>
            <Bot /> <span className="truncate">{worker(project.settings)}</span>
          </Button>
          <Notice tone="warning">{options.problem}</Notice>
        </div>
        <Chat project={project} onVersion={(version) => {
          setPicked(version)
          setView("versions")
          setPart("scene")
        }} />
        <Composer project={project} reads={options.reads} act={act} busy={busy} />
      </div>
      <div className={pane(part === "scene")}>
        {shown === "blender" ? (
          <DesktopView project={project} desktop={desktop} refresh={refresh} act={act} busy={busy} tabs={tabs} />
        ) : (
          <Versions project={project} options={options} act={act} busy={busy} picked={picked} onPick={setPicked} tabs={tabs} />
        )}
      </div>
      {choosing && (
        <SettingsDialog settings={project.settings} onClose={() => setChoosing(false)} onSave={async (settings) => {
          await act("PATCH", "", { settings })
          writeStored("blender.settings", settings)
        }} />
      )}
    </div>
  )
}

const STEPS = [
  ["Describe it", "A scene, a room, or a model for a game. Pictures to go by help. Or attach a model you have, and say what to change."],
  ["It is built", "The model writes code for Blender, looks at the result and corrects it."],
  ["Change it", "With more requests, or by hand in Blender, right here. You can go back to every version."],
  ["Take it with you", "As a Blender file, or for Unity, Godot, 3D printers and others."],
]

function Welcome({ onStart }: { onStart: () => void }) {
  return (
    <div className="grid h-full place-items-center overflow-y-auto p-6">
      <div className="max-w-lg space-y-6 text-center">
        <Box className="text-muted-foreground mx-auto size-10 opacity-50" />
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">Build 3D scenes with words</h1>
          <p className="text-muted-foreground">With the model on this machine, or with your Anthropic or OpenRouter key.</p>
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
