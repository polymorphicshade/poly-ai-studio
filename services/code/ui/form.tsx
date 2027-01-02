import { Loader2 } from "lucide-react"
import { useId, useState } from "react"
import { ModelField } from "@/components/chat-model"
import { Field, Hint, Notice, Row, Section, Segmented, SelectField, SwitchField, TextField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { message, send } from "@/lib/api"
import { readStored, writeStored } from "@/lib/hooks"
import { useModels } from "@/lib/providers"
import { API, CLIS, type Cli, freeName, type Instance, instanceUrl, isElsewhere, isOffline, type NewInstance, type Options, PROVIDERS, type Provider, SETUP, type Setup, signsIn } from "./api"

const NEW = "" // a folder that isn't there yet

/** ``canBeOffline``: with a switch for that. What is sent then needs ``isOffline``, because some choices rule it out. */
export function SetupFields({ setup, change, options, canBeOffline }: { setup: Setup; change: (patch: Partial<Setup>) => void; options: Options; canBeOffline?: boolean }) {
  const { models, error } = useModels(setup.cli !== "shell" && (setup.provider === "anthropic" || setup.provider === "openrouter") ? setup.provider : null)
  const list = useId()
  const setModel = (id: string) => change({ model: id, context: models?.find((m) => m.id === id)?.context ?? null })
  const local = Math.round(options.local_context / 1024)
  return (
    <>
      <Field label="Agent">
        <Segmented aria-label="Agent" value={setup.cli} onChange={(cli) => change({ cli })} options={(Object.keys(CLIS) as Cli[]).map((value) => ({ value, label: CLIS[value] }))} />
      </Field>
      {setup.cli === "shell" ? (
        <Hint>Only a terminal. Both agents are installed there too.</Hint>
      ) : (
        <>
          <SelectField
            label="Model"
            value={setup.provider}
            onChange={(v) => change({ provider: v as Provider, model: "", context: null })}
            options={(Object.keys(PROVIDERS) as Provider[]).map((value) => ({ value, label: PROVIDERS[value] }))}
            hint={{
              local: `Free and private. It holds ${local}K tokens, which long sessions fill up: CHAT_CONTEXT in .env changes that`,
              anthropic: "Billed to your key. The agent never gets to see the key itself",
              openrouter: "Billed to your key. The agent never gets to see the key itself",
              own: "With a subscription or a key of its own. The sign-in is kept in its home folder",
            }[setup.provider]}
          />
          <Notice>{error}</Notice>
          {setup.provider === "local" && <ModelField label="Which one" value={setup.model} onChange={(model) => change({ model })} />}
          {setup.provider === "anthropic" && models && (
            <SelectField label="Which one" value={setup.model} onChange={setModel} options={[{ value: "", label: "The usual one" }, ...models.map((m) => ({ value: m.id, label: m.name }))]} />
          )}
          {setup.provider === "openrouter" && (
            <>
              <TextField label="Which one" list={list} placeholder="qwen/…" value={setup.model} onChange={setModel} hint={models ? `Type to search OpenRouter's ${models.length} models. It has to be able to use tools` : undefined} />
              <datalist id={list}>{models?.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</datalist>
            </>
          )}
          <SwitchField
            label="Work without asking"
            hint={`It runs commands and changes files on its own. It can only reach ${canBeOffline && isOffline(setup) ? "its folders and its model" : "its two folders and the network, but that includes your local network"}`}
            checked={setup.auto_approve}
            onChange={(auto_approve) => change({ auto_approve })}
          />
        </>
      )}
      {canBeOffline && (
        <SwitchField
          label="Keep it offline"
          hint={signsIn(setup) ? "Not possible when it signs in by itself" : "It only reaches its model: no internet, no local network"}
          checked={isOffline(setup)}
          disabled={signsIn(setup)}
          onChange={(offline) => change({ offline })}
        />
      )}
      <Section title="Author of its commits" note={setup.git_name}>
        <Row>
          <TextField label="Name" value={setup.git_name} onChange={(git_name) => change({ git_name })} />
          <TextField label="Email" value={setup.git_email} onChange={(git_email) => change({ git_email })} />
        </Row>
      </Section>
    </>
  )
}

export function Frame({ title, description, action, onSubmit, onClose, children }: { title: string; description: string; action: string; onSubmit: () => Promise<void>; onClose: () => void; children: React.ReactNode }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        <form
          className="grid grid-cols-1 gap-4"
          onSubmit={async (e) => {
            e.preventDefault()
            setBusy(true)
            setError("")
            await onSubmit().catch((e) => setError(message(e)))
            setBusy(false)
          }}
        >
          {children}
          <Notice>{error}</Notice>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="animate-spin" />} {action}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

export function CreateDialog({ options, instances, onDone, onClose }: { options: Options; instances: Instance[]; onDone: (made: Instance & { error: string | null }) => Promise<void>; onClose: () => void }) {
  const [setup, setSetup] = useState<Setup>(() => readStored("code.setup", SETUP)) // as the last one
  const [name, setName] = useState("")
  const [work, setWork] = useState(NEW)
  const [home, setHome] = useState("default")
  const [clone, setClone] = useState("")
  const homes = [...new Set(["default", ...options.folders.homes])]
  const usual = freeName(setup.cli, instances)

  const create = async () => {
    const body: NewInstance = { ...setup, name: name.trim() || usual, work: work || null, home: home || (await unusedHome(homes, name.trim() || usual)), clone: work ? "" : clone }
    const made = await send<Instance & { error: string | null }>("POST", `${API}/instances`, body)
    writeStored("code.setup", setup)
    await onDone(made)
  }
  return (
    <Frame title="New instance" description="It gets a container of its own, and goes on working when you close this page." action="Start it" onSubmit={create} onClose={onClose}>
      <TextField label="Name" placeholder={usual} maxLength={60} value={name} onChange={setName} />
      <SetupFields setup={setup} change={(patch) => setSetup((now) => ({ ...now, ...patch }))} options={options} />
      <SelectField label="Work folder" value={work} onChange={setWork} options={[{ value: NEW, label: "A new one" }, ...options.folders.work.map((f) => ({ value: f, label: f }))]} hint="The files it works on. They stay when the instance is deleted, and are in CODE_DIR/work on the server" />
      {!work && <TextField label="Git repository to start with (optional)" placeholder="https://github.com/you/project.git" value={clone} onChange={setClone} />}
      <SelectField label="Home folder" value={home} onChange={setHome} options={[...homes.map((f) => ({ value: f, label: f })), { value: NEW, label: "A new one" }]} hint="Its settings, sign-ins, skills and conversations. Instances can share one" />
    </Frame>
  )
}

/** Named after the instance: the server only names work folders by itself. */
async function unusedHome(taken: string[], name: string) {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "home"
  let free = base
  for (let n = 2; taken.includes(free); n++) free = `${base}-${n}`
  return free
}

export function SetupDialog({ instance, options, onDone, onClose }: { instance: Instance; options: Options; onDone: () => Promise<void>; onClose: () => void }) {
  const [fields, setFields] = useState(instance.setup)
  const [name, setName] = useState(instance.name)
  const setup = { ...fields, offline: isOffline(fields) }
  const running = instance.state !== "stopped"
  const save = async () => {
    await send("PATCH", instanceUrl(instance.id), { name: name.trim() || instance.name, setup })
    if (running && JSON.stringify(setup) !== JSON.stringify(instance.setup)) await send("POST", `${instanceUrl(instance.id)}/start`)
    await onDone()
  }
  return (
    <Frame title={instance.name} description={running ? "If you change more than the name, the agent starts again and goes on with its last conversation." : "Counts from the next start."} action="Save" onSubmit={save} onClose={onClose}>
      <TextField label="Name" maxLength={60} value={name} onChange={setName} />
      <SetupFields setup={fields} change={(patch) => setFields((now) => ({ ...now, ...patch }))} options={options} canBeOffline={!!instance.reverse} />
      <Hint>{isElsewhere(instance) ? `Home folder: ${instance.home}.` : `Work folder: ${instance.work}. Home folder: ${instance.home}.`}</Hint>
    </Frame>
  )
}
