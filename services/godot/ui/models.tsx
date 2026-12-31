import { Box } from "lucide-react"
import { useEffect, useState } from "react"
import { SelectField, TextArea, TextField } from "@/components/fields"
import { getJson, send } from "@/lib/api"
import type { Row as Project } from "@services/blender/ui/api"
import { Frame } from "@services/code/ui/form"
import type { Game, Model } from "./api"
import { type Kind, Shelf, WORDS } from "./shelf"

const MODELS: Kind<Model> = {
  path: "models",
  tab: "3D",
  hash: "blender",
  icon: Box,
  add: "New model",
  making: "Being built",
  example: "Make it taller, with darker leaves",
  empty: "Blender builds 3D models for the game from descriptions. The agent orders what it needs by itself. You can add some of your own, also ones you made in the 3D tab.",
  words: WORDS,
  files: (m) => [m.file],
  preview: (m) => <Preview key={`${m.project} ${m.updated}`} model={m} />,
  dialog: (props) => <AddDialog {...props} />,
}

/** The 3D models that Blender builds for the game. */
export const Models = ({ game, refresh }: { game: Game; refresh: () => Promise<void> }) => <Shelf game={game} items={game.models} kind={MODELS} refresh={refresh} />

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
