import { useState } from "react"
import { SelectField, TextArea, TextField } from "@/components/fields"
import { send } from "@/lib/api"
import { readStored, writeStored } from "@/lib/hooks"
import { type Options as CodeOptions, SETUP, type Setup } from "@services/code/ui/api"
import { Frame, SetupFields } from "@services/code/ui/form"
import { API, type Game, gameUrl, type NewGame } from "./api"

type Made = Game & { error: string | null }

function useAgent(options: CodeOptions) {
  const [setup, setSetup] = useState<Setup>(() => readStored("godot.setup", SETUP)) // as the last one
  const [home, setHome] = useState("default")
  const homes = [...new Set(["default", ...options.folders.homes])]
  const fields = (
    <>
      <SetupFields setup={setup} change={(patch) => setSetup((now) => ({ ...now, ...patch }))} options={options} />
      {homes.length > 1 && <SelectField label="Home folder" value={home} onChange={setHome} options={homes.map((f) => ({ value: f, label: f }))} hint="Its settings, sign-ins, skills and conversations, shared with the Code tab" />}
    </>
  )
  return { agent: { ...setup, home }, fields, remember: () => writeStored("godot.setup", setup) }
}

export function NewGameDialog({ options, onDone, onClose }: { options: CodeOptions; onDone: (made: Made) => Promise<void>; onClose: () => void }) {
  const [name, setName] = useState("")
  const [description, setDescription] = useState("")
  const { agent, fields, remember } = useAgent(options)
  const create = async () => {
    const body: NewGame = { name: name.trim() || "My game", description, agent }
    const made = await send<Made>("POST", `${API}/games`, body)
    remember()
    await onDone(made)
  }
  return (
    <Frame title="New game" description="An agent writes it in Godot, has 3D models built in Blender, and tries it out. You play it here and say what should be different." action="Create it" onSubmit={create} onClose={onClose}>
      <TextField label="Name" placeholder="My game" maxLength={60} value={name} onChange={setName} />
      <TextArea
        label="What kind of game is it?"
        placeholder="A small 3D game in which a fox collects apples on an island before the sun sets. Seen from above, played with the arrow keys."
        rows={5}
        maxLength={20_000}
        value={description}
        onChange={setDescription}
        hint="The agent begins with this. Leave it empty to tell it yourself"
      />
      {fields}
    </Frame>
  )
}

/** For a game that has none, or whose agent was deleted. */
export function AgentDialog({ game, options, onDone, onClose }: { game: Game; options: CodeOptions; onDone: (made: Made) => Promise<void>; onClose: () => void }) {
  const { agent, fields, remember } = useAgent(options)
  const hire = async () => {
    const made = await send<Made>("POST", `${gameUrl(game.id)}/agent`, agent)
    remember()
    await onDone(made)
  }
  return (
    <Frame title={`An agent for ${game.name}`} description="It gets a container of its own with Godot in it, and goes on working when you close this page." action="Start it" onSubmit={hire} onClose={onClose}>
      {fields}
    </Frame>
  )
}
