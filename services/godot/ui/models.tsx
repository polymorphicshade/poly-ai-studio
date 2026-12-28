import { Bot, Box, Download, ExternalLink, Loader2, Pencil, Plus, Trash2 } from "lucide-react"
import { useEffect, useState } from "react"
import { ask, confirm } from "@/components/dialogs"
import { Hint, Notice, SelectField, TextArea, TextField } from "@/components/fields"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, getJson, request, send } from "@/lib/api"
import { type Row as Project, worker } from "@services/blender/ui/api"
import { SettingsDialog } from "@services/blender/ui/settings"
import { Frame } from "@services/code/ui/form"
import { builder, type Game, gameUrl, type Model } from "./api"

/** The 3D models that Blender builds for the game. The agent orders them by itself, and so can you. */
export function Models({ game, refresh }: { game: Game; refresh: () => Promise<void> }) {
  const [adding, setAdding] = useState(false)
  const [choosing, setChoosing] = useState(false)
  const url = `${gameUrl(game.id)}/models`
  const act = (work: () => Promise<unknown>) => attempt(async () => {
    await work()
    await refresh()
  })
  const change = async (m: Model) => {
    const description = await ask({ title: `What should be different about ${m.name}?`, placeholder: "Make it taller, with darker leaves", action: "Change it" })
    if (description) await act(() => send("POST", url, { name: m.slug, description }))
  }
  const remove = async (m: Model) => {
    if (await confirm({ title: `Remove ${m.name} from the game?`, description: "Scenes that use it stop working, so tell the agent. In the 3D tab, it stays.", action: "Remove", destructive: true })) await act(() => request(`${url}/${m.slug}`, { method: "DELETE" }))
  }
  return (
    <div className="flex min-h-full flex-col">
      <div className="bg-card flex flex-wrap items-center gap-2 border-b px-3 py-1.5">
        <Button size="sm" onClick={() => setAdding(true)}>
          <Plus /> New model
        </Button>
        <Button type="button" variant="ghost" size="sm" className="text-muted-foreground" title="Choose who builds them in Blender" onClick={() => setChoosing(true)}>
          <Bot /> <span className="truncate">{worker(builder(game.assets))}</span>
        </Button>
      </div>
      {game.models.length ? (
        <ul className="grid content-start gap-4 p-4 sm:grid-cols-2 xl:grid-cols-3">
          {game.models.map((m) => (
            <li key={m.slug} className="bg-card flex flex-col overflow-hidden rounded-lg border">
              <div className="bg-muted relative grid aspect-[4/3] place-items-center overflow-hidden">
                <Preview key={`${m.project} ${m.updated}`} model={m} />
                {m.state === "building" && (
                  <span className="bg-background/90 absolute bottom-2 left-2 flex items-center gap-1.5 rounded-md px-2 py-1 text-xs">
                    <Loader2 className="size-3.5 animate-spin" /> Being built
                  </span>
                )}
              </div>
              <div className="flex flex-1 flex-col gap-2 p-3">
                <div>
                  <p className="font-medium">{m.name}</p>
                  <p className="text-muted-foreground font-mono text-xs">{m.file}</p>
                </div>
                {m.description && <Hint className="line-clamp-3">{m.description}</Hint>}
                <Notice>{m.error}</Notice>
                <div className="mt-auto flex flex-wrap gap-1">
                  <Button type="button" variant="outline" size="sm" disabled={m.state === "building"} onClick={() => change(m)}>
                    <Pencil /> Change it
                  </Button>
                  {m.project && (
                    <>
                      <Button asChild variant="ghost" size="sm">
                        <a href={`#blender/${m.project}`} title="See how it is built, or change it by hand">
                          <ExternalLink /> 3D tab
                        </a>
                      </Button>
                      <Button type="button" variant="ghost" size="sm" disabled={m.state === "building"} title="Take over what was changed in the 3D tab" onClick={() => act(() => send("POST", `${url}/${m.slug}/update`))}>
                        <Download /> Take over
                      </Button>
                    </>
                  )}
                  <Button type="button" variant="ghost" size="icon-sm" className="ml-auto" aria-label={`Remove ${m.name}`} title="Remove it from the game" onClick={() => remove(m)}>
                    <Trash2 />
                  </Button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <Empty icon={Box}>Blender builds 3D models for the game from descriptions. The agent orders what it needs by itself. You can add some of your own, also ones you made in the 3D tab.</Empty>
      )}
      {adding && <AddDialog url={url} onClose={() => setAdding(false)} onDone={async () => {
        setAdding(false)
        await refresh()
      }} />}
      {choosing && (
        <SettingsDialog settings={builder(game.assets)} onClose={() => setChoosing(false)} onSave={async (assets) => {
          await send("PATCH", gameUrl(game.id), { assets })
          await refresh()
        }} />
      )}
    </div>
  )
}

function Preview({ model }: { model: Model }) {
  const [missing, setMissing] = useState(false)
  if (!model.project || missing) return <Box className="text-muted-foreground size-8 opacity-50" />
  return <img src={`/api/blender/projects/${model.project}/versions/latest/preview?at=${model.updated}`} alt="" onError={() => setMissing(true)} className="size-full object-cover" />
}

const BUILD = ""

function AddDialog({ url, onDone, onClose }: { url: string; onDone: () => Promise<void>; onClose: () => void }) {
  const [name, setName] = useState("")
  const [description, setDescription] = useState("")
  const [project, setProject] = useState(BUILD)
  const [projects, setProjects] = useState<Project[]>([])
  useEffect(() => {
    getJson<Project[]>("/api/blender/projects").then(setProjects, () => {}) // without them, there is one choice less
  }, [])
  const add = async () => {
    const usual = projects.find((p) => p.id === project)?.name ?? ""
    await send("POST", url, project ? { name: name.trim() || usual, project } : { name, description })
    await onDone()
  }
  return (
    <Frame title="New model" description="It is put into the game as a file. Then tell the agent what to do with it." action={project ? "Add it" : "Build it"} onSubmit={add} onClose={onClose}>
      {projects.length > 0 && <SelectField label="Where from" value={project} onChange={setProject} options={[{ value: BUILD, label: "Have it built" }, ...projects.map((p) => ({ value: p.id, label: p.name, group: "From the 3D tab" }))]} />}
      <TextField label="Name" required={!project} maxLength={60} placeholder={projects.find((p) => p.id === project)?.name ?? "Oak tree"} value={name} onChange={setName} />
      {!project && <TextArea label="What does it look like?" required rows={4} placeholder="An old oak with a thick trunk and a door in it, 6 metres high, in simple shapes" value={description} onChange={setDescription} />}
    </Frame>
  )
}
