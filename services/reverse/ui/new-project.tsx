import { cn } from "cn"
import { useState } from "react"
import { AttachButton, AttachedFiles, useAttachedFiles } from "@/components/attachments"
import { Notice, TextArea, TextField } from "@/components/fields"
import { useDrop } from "@/components/images"
import { form, message, send } from "@/lib/api"
import { readStored, writeStored } from "@/lib/hooks"
import { FILES, type Options, instanceUrl, isOffline, SETUP, type Setup } from "@services/code/ui/api"
import { Frame, SetupFields } from "@services/code/ui/form"
import { API, type NewProject, type Project, projectUrl, usualName } from "./api"

type Made = Project & { error: string | null }

function useAgent(options: Options) {
  const [setup, setSetup] = useState<Setup>(() => readStored("reverse.setup", { ...SETUP, offline: true })) // as the last one
  const sentTo = { anthropic: "Anthropic", openrouter: "OpenRouter", own: "the provider you sign in to", local: null }[setup.provider]
  const fields = (
    <>
      <SetupFields setup={setup} change={(patch) => setSetup((now) => ({ ...now, ...patch }))} options={options} canBeOffline />
      {setup.cli !== "shell" && sentTo && <Notice tone="info">What the agent reads in your files goes to {sentTo}, also when it is offline otherwise. With Qwen Chat, everything stays on this machine.</Notice>}
    </>
  )
  return { agent: { ...setup, offline: isOffline(setup) }, fields, remember: () => writeStored("reverse.setup", setup) }
}

export function NewProjectDialog({ options, onDone, onClose }: { options: Options; onDone: (made: Made) => Promise<void>; onClose: () => void }) {
  const [name, setName] = useState("")
  const [question, setQuestion] = useState("")
  const { files, add, remove } = useAttachedFiles(FILES)
  const { over, props } = useDrop(add, () => true)
  const { agent, fields, remember } = useAgent(options)
  const usual = usualName(files)
  const create = async () => {
    const start = !files.length
    const body: NewProject = { name: name.trim() || usual, question: question.trim() || (start ? "" : "What are these files, and what do they do?"), agent, start }
    const made = await send<Made>("POST", `${API}/projects`, body)
    remember()
    if (!start)
      try {
        await send("POST", `${projectUrl(made.id)}/targets`, form({ files }))
        if (made.agent && !made.error) await send("POST", `${instanceUrl(made.agent)}/start`)
      } catch (e) {
        made.error = message(e) // the project is there anyway
      }
    await onDone(made)
  }
  return (
    <Frame title="New project" description="An agent reads your files with REA and Ghidra, answers your question, and writes down how it knows." action="Create it" onSubmit={create} onClose={onClose}>
      <div {...props} className={cn("flex min-h-11 flex-wrap items-center gap-2 rounded-lg border border-dashed px-2 py-1", over && "border-primary bg-primary/5")}>
        <AttachButton title="Add files to look into" onFiles={add} disabled={files.length >= FILES.most} />
        {files.length ? <AttachedFiles files={files} onRemove={remove} /> : <span className="text-muted-foreground text-xs">The program to look into, with its libraries if it has some</span>}
      </div>
      <TextField label="Name" placeholder={usual} maxLength={60} value={name} onChange={setName} />
      <TextArea
        label="What do you want to know?"
        placeholder="What does this program do when it starts? How does it store its settings?"
        rows={4}
        maxLength={20_000}
        value={question}
        onChange={setQuestion}
        hint={files.length ? "Left empty, it finds out what the files are and what they do" : "The agent begins with this. Leave it empty to tell it yourself"}
      />
      {fields}
    </Frame>
  )
}

/** For a project that has none, or whose agent was deleted. */
export function AgentDialog({ project, options, onDone, onClose }: { project: Project; options: Options; onDone: (made: Made) => Promise<void>; onClose: () => void }) {
  const { agent, fields, remember } = useAgent(options)
  const hire = async () => {
    const made = await send<Made>("POST", `${projectUrl(project.id)}/agent`, agent)
    remember()
    await onDone(made)
  }
  return (
    <Frame title={`An agent for ${project.name}`} description="It gets a container of its own with REA and Ghidra in it, and goes on working when you close this page." action="Start it" onSubmit={hire} onClose={onClose}>
      {fields}
    </Frame>
  )
}
