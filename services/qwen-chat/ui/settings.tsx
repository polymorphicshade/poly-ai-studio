import { Download, Pencil, Plus, Trash2 } from "lucide-react"
import { useState } from "react"
import { confirm } from "@/components/dialogs"
import { Field, Hint, Notice, SwitchField, TextArea, TextField } from "@/components/fields"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { attempt, message, request, send } from "@/lib/api"
import { API, type Preset, type Settings } from "./api"

export function SettingsDialog({ open, onOpenChange, settings, presets, reload }: { open: boolean; onOpenChange: (open: boolean) => void; settings: Settings; presets: Preset[]; reload: () => Promise<void> }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Chat settings</DialogTitle>
          <DialogDescription>They apply to everyone who uses this AI Studio.</DialogDescription>
        </DialogHeader>
        <WebSearch settings={settings} reload={reload} />
        <StudioTools settings={settings} reload={reload} />
        <Presets presets={presets} reload={reload} />
        <section className="space-y-2 border-t pt-4">
          <h3 className="font-medium">Export</h3>
          <Hint>A zip with every chat as Markdown, and all of them as JSON. Attachments are not included.</Hint>
          <Button asChild variant="outline" size="sm">
            <a href={`${API}/export`} download>
              <Download /> Download all chats
            </a>
          </Button>
        </section>
      </DialogContent>
    </Dialog>
  )
}

function WebSearch({ settings, reload }: { settings: Settings; reload: () => Promise<void> }) {
  const [url, setUrl] = useState(settings.searxng_url)
  const [note, setNote] = useState<{ tone: "info" | "error"; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const run = async (work: () => Promise<string>) => {
    setBusy(true)
    try {
      setNote({ tone: "info", text: await work() })
    } catch (e) {
      setNote({ tone: "error", text: message(e) })
    }
    setBusy(false)
  }
  const save = (searxng_url: string | null) =>
    run(async () => {
      const saved = await send<Settings>("PATCH", `${API}/settings`, { searxng_url })
      setUrl(saved.searxng_url)
      await reload()
      return saved.searxng_url ? "Saved." : "Saved. Web search is off."
    })
  const test = () =>
    run(async () => {
      await send("POST", `${API}/settings/test-search`, { searxng_url: url })
      return "It works."
    })
  return (
    <form
      className="space-y-2"
      onSubmit={(e) => {
        e.preventDefault()
        save(url)
      }}
    >
      <Field
        label="Web search"
        hint={
          <>
            The model searches the web through a{" "}
            <a href="https://docs.searxng.org/" target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">
              SearXNG
            </a>{" "}
            server of your own. Its <code>settings.yml</code> must list <code>json</code> under <code>search</code>, <code>formats</code>.
          </>
        }
      >
        <div className="flex gap-2">
          <Input aria-label="SearXNG address" inputMode="url" placeholder="http://192.168.1.20:8080" autoComplete="off" spellCheck={false} value={url} onChange={(e) => setUrl(e.target.value)} />
          <Button type="button" variant="outline" disabled={busy || !url.trim()} onClick={test}>
            Test
          </Button>
          <Button type="submit" disabled={busy}>
            Save
          </Button>
        </div>
      </Field>
      {note && <Notice tone={note.tone}>{note.text}</Notice>}
      {!settings.searxng_url_from_env && settings.searxng_url_in_env && (
        <Button type="button" variant="link" size="sm" className="h-auto p-0" disabled={busy} onClick={() => save(null)}>
          Use the address from .env
        </Button>
      )}
    </form>
  )
}

function StudioTools({ settings, reload }: { settings: Settings; reload: () => Promise<void> }) {
  if (settings.studio_tools === null) return null
  const change = (studio_tools: boolean) =>
    attempt(async () => {
      await send("PATCH", `${API}/settings`, { studio_tools })
      await reload()
    })
  return (
    <section className="space-y-2 border-t pt-4">
      <SwitchField
        label="AI Studio as a tool"
        hint="Wherever Tools are on, here, for assistants and for characters, the model can look into your notebook and write in it, make pictures, and use the other tabs. It can't delete anything."
        checked={settings.studio_tools}
        onChange={change}
      />
      <Hint>It also reads web pages, and a page can contain text that tries to steer it. Turn this off if what is in AI Studio must never get out.</Hint>
    </section>
  )
}

function Presets({ presets, reload }: { presets: Preset[]; reload: () => Promise<void> }) {
  const [edited, setEdited] = useState<Omit<Preset, "id"> & { id?: number } | null>(null)
  const change = async (method: string, path: string, body?: object) => {
    const done = await attempt(async () => {
      if (body) await send(method, `${API}/presets${path}`, body)
      else await request(`${API}/presets${path}`, { method })
      await reload()
    })
    if (done) setEdited(null)
  }
  const remove = async (preset: Preset) => {
    if (await confirm({ title: `Delete "${preset.name}"?`, description: "Chats that use it go on without instructions.", action: "Delete", destructive: true })) change("DELETE", `/${preset.id}`)
  }
  return (
    <section className="space-y-3 border-t pt-4">
      <div>
        <h3 className="font-medium">Instructions</h3>
        <Hint>Saved instructions to choose from under the message box, for example a role or a style of answer.</Hint>
      </div>
      {edited ? (
        <form
          className="space-y-3 rounded-lg border p-3"
          onSubmit={(e) => {
            e.preventDefault()
            const { id, ...body } = edited
            change(id ? "PUT" : "POST", id ? `/${id}` : "", body)
          }}
        >
          <TextField label="Name" autoFocus required maxLength={60} value={edited.name} onChange={(name) => setEdited({ ...edited, name })} />
          <TextArea label="Instructions" required maxLength={20000} className="min-h-32" value={edited.text} onChange={(text) => setEdited({ ...edited, text })} />
          <SwitchField label="Use for new chats" checked={edited.default} onChange={(on) => setEdited({ ...edited, default: on })} />
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => setEdited(null)}>
              Cancel
            </Button>
            <Button type="submit">Save</Button>
          </div>
        </form>
      ) : (
        <>
          <ul className="space-y-2">
            {presets.map((p) => (
              <li key={p.id} className="flex items-start gap-2 rounded-lg border p-3">
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-2 font-medium">
                    {p.name} {p.default && <Badge variant="secondary">New chats</Badge>}
                  </p>
                  <p className="text-muted-foreground line-clamp-2 text-xs">{p.text}</p>
                </div>
                <Button type="button" variant="ghost" size="icon" className="size-7" aria-label={`Edit ${p.name}`} onClick={() => setEdited(p)}>
                  <Pencil />
                </Button>
                <Button type="button" variant="ghost" size="icon" className="size-7" aria-label={`Delete ${p.name}`} onClick={() => remove(p)}>
                  <Trash2 />
                </Button>
              </li>
            ))}
          </ul>
          <Button type="button" variant="outline" size="sm" onClick={() => setEdited({ name: "", text: "", default: false })}>
            <Plus /> Add
          </Button>
        </>
      )}
    </section>
  )
}
