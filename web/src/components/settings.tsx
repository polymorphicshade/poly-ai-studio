import { Eye, EyeOff, Loader2 } from "lucide-react"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { attempt, getJson, message, send } from "../lib/api"
import { setLimits } from "../lib/limits"
import { confirm } from "./dialogs"
import { Field, Hint, Notice, useFieldId } from "./fields"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"
import { Checkbox } from "./ui/checkbox"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "./ui/dialog"
import { Input } from "./ui/input"
import { Label } from "./ui/label"

type Settings = { auto_unload: boolean; attachment_mb: number; password: boolean; password_from_env: boolean; keys: Keys }
/** Whether there is one: the keys themselves never come back from the server. */
type Keys = { anthropic: boolean; openrouter: boolean }

const PROVIDERS: { id: keyof Keys; name: string; page: string }[] = [
  { id: "anthropic", name: "Anthropic", page: "https://platform.claude.com/settings/keys" },
  { id: "openrouter", name: "OpenRouter", page: "https://openrouter.ai/settings/keys" },
]

export function SettingsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Settings</DialogTitle>
          <DialogDescription>They are stored on the server and count for everyone who uses it.</DialogDescription>
        </DialogHeader>
        <Form />
      </DialogContent>
    </Dialog>
  )
}

function Form() {
  const [settings, setSettings] = useState<Settings | null>(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    getJson<Settings>("/api/settings").then(setSettings, (e) => setError(message(e)))
  }, [])
  useEffect(() => {
    if (settings) setLimits(settings)
  }, [settings])

  const change = async (patch: { auto_unload?: boolean; attachment_mb?: number; password?: string; keys?: Partial<Record<keyof Keys, string>> }) => {
    setBusy(true)
    const ok = await attempt(async () => setSettings(await send<Settings>("PATCH", "/api/settings", patch)))
    setBusy(false)
    return ok
  }

  if (error) return <Notice>{error}</Notice>
  if (!settings) return <Loader2 className="text-muted-foreground mx-auto my-8 size-6 animate-spin" />
  return (
    <div className="grid gap-5">
      <div className="flex items-start gap-3">
        <Checkbox id="auto-unload" className="mt-0.5" checked={settings.auto_unload} disabled={busy} onCheckedChange={(on) => change({ auto_unload: on === true })} />
        <div className="grid gap-1">
          <Label htmlFor="auto-unload" className="leading-snug">
            Auto Unload Models
          </Label>
          <Hint>
            Before a tool uses the GPU, wait for the other tools to finish and unload their models. Turn it off to switch between tools without loading their models again each time. They
            then have to fit on the GPU together, also while both are working.
          </Hint>
        </div>
      </div>
      <div className="border-t pt-5">
        <AttachmentSetting now={settings.attachment_mb} busy={busy} change={(attachment_mb) => change({ attachment_mb })} />
      </div>
      <div className="border-t pt-5">
        <PasswordSetting settings={settings} busy={busy} change={(password) => change({ password })} />
      </div>
      <div className="grid gap-3 border-t pt-5">
        <div className="grid gap-1">
          <p className="text-sm font-medium">Models of other providers</p>
          <Hint>Optional, for Pixel Art, Draw, Blender, Code, Reverse Engineer, Godot and Notebook. With a key, they can use these models instead of the one on this machine. What they work on is then sent there, and the provider bills you for it.</Hint>
        </div>
        {PROVIDERS.map((p) => (
          <KeySetting key={p.id} name={p.name} page={p.page} on={settings.keys[p.id]} busy={busy} change={(key) => change({ keys: { [p.id]: key } })} />
        ))}
      </div>
    </div>
  )
}

const MOST_MB = 2000

function AttachmentSetting({ now, busy, change }: { now: number; busy: boolean; change: (mb: number) => Promise<boolean> }) {
  const [text, setText] = useState(String(now))
  const mb = Number(text)
  const good = Number.isInteger(mb) && mb >= 1 && mb <= MOST_MB
  const save = async () => {
    if (await change(mb)) toast.success(`Files of up to ${mb} MB can be attached now`)
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        if (good && mb !== now) void save()
      }}
    >
      <Field label="Largest attachment in a chat" hint={`1 to ${MOST_MB} MB for each file, in every chat. The file is uploaded to this machine, and very large ones need room in its memory. How much of a file's text a model can read stays the same.`}>
        <div className="flex items-center gap-2">
          <Input type="number" inputMode="numeric" min={1} max={MOST_MB} step={1} className="w-28" aria-invalid={!good} value={text} onChange={(e) => setText(e.target.value)} />
          <span className="text-muted-foreground text-sm">MB</span>
          <Button type="submit" disabled={busy || !good || mb === now}>
            Change
          </Button>
        </div>
      </Field>
    </form>
  )
}

function KeySetting({ name, page, on, busy, change }: { name: string; page: string; on: boolean; busy: boolean; change: (key: string) => Promise<boolean> }) {
  const [text, setText] = useState("")
  const save = async () => {
    if (!(await change(text.trim()))) return
    setText("")
    toast.success(`The key for ${name} is saved`)
  }
  const remove = async () => {
    if ((await confirm({ title: `Remove the key for ${name}?`, description: "What uses its models stops working until there is a new one.", action: "Remove", destructive: true })) && (await change(""))) toast.success("Key removed")
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        if (text.trim()) void save()
      }}
    >
      <Field
        label={
          <span className="flex items-center gap-2">
            {name} <Badge variant={on ? "default" : "secondary"}>{on ? "Key set" : "No key"}</Badge>
          </span>
        }
        action={
          <a href={page} target="_blank" rel="noreferrer" className="text-muted-foreground hover:text-foreground text-xs underline underline-offset-4">
            Get a key
          </a>
        }
      >
        <div className="flex flex-wrap gap-2">
          <PasswordInput what="key" value={text} onChange={setText} placeholder={on ? "New key" : "API key"} />
          <Button type="submit" disabled={busy || !text.trim()}>
            {on ? "Change" : "Set"}
          </Button>
          {on && (
            <Button type="button" variant="outline" className="text-destructive" disabled={busy} onClick={remove}>
              Remove
            </Button>
          )}
        </div>
      </Field>
    </form>
  )
}

function PasswordSetting({ settings, busy, change }: { settings: Settings; busy: boolean; change: (password: string) => Promise<boolean> }) {
  const [text, setText] = useState("")
  const on = settings.password

  const save = async () => {
    if (!(await change(text))) return
    setText("")
    toast.success(on ? "Password changed" : "Password set")
  }
  const remove = async () => {
    const ok = await confirm({ title: "Remove the password?", description: "Anyone who can reach AI Studio can then use everything, including reading the chats.", action: "Remove", destructive: true })
    if (ok && (await change(""))) toast.success("Password removed")
  }
  const label = (
    <span className="flex items-center gap-2">
      Password <Badge variant={on ? "default" : "secondary"}>{on ? "On" : "Off"}</Badge>
    </span>
  )
  return (
    <div className="grid gap-3">
      {settings.password_from_env ? (
        <>
          <p className="text-sm font-medium">{label}</p>
          <Notice tone="info">It is set by AUTH in the .env file and can only be changed there.</Notice>
        </>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (text.trim()) save()
          }}
        >
          <Field label={label} hint={on ? "A new password signs every other browser out." : "Optional. Once it is set, the web UI and the API ask for it."}>
            <div className="flex flex-wrap gap-2">
              <PasswordInput value={text} onChange={setText} placeholder={on ? "New password" : "No password"} />
              <Button type="submit" disabled={busy || !text.trim()}>
                {on ? "Change" : "Set"}
              </Button>
              {on && (
                <Button type="button" variant="outline" className="text-destructive" disabled={busy} onClick={remove}>
                  Remove
                </Button>
              )}
            </div>
          </Field>
        </form>
      )}
      {on && (
        <div className="grid gap-1.5">
          <Hint>API requests need it in this header. The password also works as an OpenAI or Anthropic API key.</Hint>
          <code className="bg-muted rounded-md px-3 py-2 text-xs break-words">Authorization: Bearer &lt;password&gt;</code>
        </div>
      )}
    </div>
  )
}

function PasswordInput({ value, onChange, placeholder, what = "password" }: { value: string; onChange: (value: string) => void; placeholder: string; what?: string }) {
  const [visible, setVisible] = useState(false)
  return (
    <div className="relative min-w-52 flex-1">
      <Input id={useFieldId()} type={visible ? "text" : "password"} autoComplete="new-password" maxLength={200} className="pr-9" placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} />
      <Button type="button" variant="ghost" size="icon" className="absolute top-0 right-0" aria-label={visible ? `Hide the ${what}` : `Show the ${what}`} onClick={() => setVisible(!visible)}>
        {visible ? <EyeOff /> : <Eye />}
      </Button>
    </div>
  )
}
