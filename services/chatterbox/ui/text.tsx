import { FolderOpen, Save, Trash2 } from "lucide-react"
import { useRef, useState } from "react"
import { toast } from "sonner"
import { ask, confirm } from "@/components/dialogs"
import { Field, Hint, Picker } from "@/components/fields"
import { type GenValues, setOptions } from "@/components/speech"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { attempt, request, send } from "@/lib/api"
import { API, optionsFor, type Prompt, useData } from "./api"

/** The text to say, with everything that can be put in it: sounds, pauses, and settings or a voice for a part of it. */
export function SpokenText({ value, onChange, model, generation, voiceId }: { value: string; onChange: (text: string) => void; model: string; generation: GenValues; voiceId: string }) {
  const { info, voices } = useData()
  const area = useRef<HTMLTextAreaElement>(null)
  const [wrapVoice, setWrapVoice] = useState("")
  const sounds = model === "turbo" || model === "nano"
  const voice = wrapVoice || voiceId || voices[0]?.id

  const replace = (text: string, caret: number) => {
    onChange(text)
    requestAnimationFrame(() => {
      area.current?.focus()
      area.current?.setSelectionRange(caret, caret)
    })
  }
  const insert = (tag: string) => {
    const [start, end] = [area.current?.selectionStart ?? value.length, area.current?.selectionEnd ?? value.length]
    const before = start === 0 || value[start - 1] === " " ? "" : " "
    const after = value[end] === " " ? "" : " "
    const piece = before + tag + after
    replace(value.slice(0, start) + piece + value.slice(end), start + piece.length)
  }
  /** Spaces at the edges of the selection stay outside of the marks. */
  const wrap = (open: string, close: string) => {
    let [start, end] = [area.current?.selectionStart ?? value.length, area.current?.selectionEnd ?? value.length]
    const selected = value.slice(start, end)
    start += selected.length - selected.trimStart().length
    end = Math.max(start, end - (selected.length - selected.trimEnd().length))
    const inside = value.slice(start, end)
    replace(value.slice(0, start) + open + inside + close + value.slice(end), start + open.length + (inside ? inside.length + close.length : 0))
  }
  const changed = Object.entries(setOptions(generation) ?? {}).filter(([key]) => key !== "seed" && key in optionsFor(info, model))
  const settings = changed.length ? `[settings ${changed.map(([k, v]) => `${k}=${v}`).join(" ")}]` : ""

  return (
    <Field
      label="Text"
      hint={
        <>
          <code>[pause 800ms]</code> adds a silence. Text longer than {info.max_chunk_chars ?? 300} characters is split at sentences and joined again.
        </>
      }
    >
      <Textarea ref={area} aria-label="Text" className="max-h-[60dvh] min-h-36" placeholder="What should be said?" value={value} onChange={(e) => onChange(e.target.value)} />
      <div className="flex flex-wrap gap-1">
        {[...(sounds ? info.event_tags : []), "[pause 500ms]"].map((tag) => (
          <Button key={tag} type="button" variant="secondary" size="sm" className="h-6 px-2 text-xs font-normal" onClick={() => insert(tag)}>
            {tag.slice(1, -1)}
          </Button>
        ))}
      </div>
      <div className="mt-1 grid grid-cols-1 gap-2 rounded-lg border p-2.5">
        <p className="text-xs font-medium">For the selected text only</p>
        <div className="flex gap-2">
          <Picker aria-label="Voice for the selection" size="sm" value={voice ?? ""} onChange={setWrapVoice} options={voices.map((v) => ({ value: v.id, label: [v.name, v.language && info.languages[v.language]].filter(Boolean).join(" · ") }))} />
          <Button type="button" variant="outline" size="sm" disabled={!voice} onClick={() => wrap(`[voice: ${voice}]`, "[/voice]")}>
            Use this voice
          </Button>
        </div>
        <div className="flex items-center gap-2">
          <Hint className="min-w-0 flex-1 truncate">{settings ? <code title={settings}>{settings}</code> : "Change an option below first to use it for a part of the text"}</Hint>
          <Button type="button" variant="outline" size="sm" disabled={!settings} onClick={() => wrap(settings, "[/settings]")}>
            Use my settings
          </Button>
        </div>
      </div>
    </Field>
  )
}

/** Texts kept on the server, with their mode, voice and settings. */
export function SavedPrompts({ current, make, onLoad }: { current: string; make: () => Omit<Prompt, "id" | "name">; onLoad: (prompt: Prompt) => void }) {
  const { prompts, reload } = useData()
  const [picked, setPicked] = useState(current)
  const prompt = prompts.find((p) => p.id === picked)

  const save = async () => {
    const body = make()
    if (!body.text.trim()) return toast.error("There is no text to save")
    const name = await ask({ title: "Save this prompt", description: "Keeps the text with its mode, voice and changed options. A prompt with the same name is replaced.", value: prompt?.name, placeholder: "Name", action: "Save" })
    if (!name) return
    if (prompts.some((p) => p.name.toLowerCase() === name.toLowerCase()) && !(await confirm({ title: `Replace the prompt "${name}"?`, action: "Replace" }))) return
    await attempt(async () => {
      const saved = await send<Prompt>("POST", `${API}/prompts`, { name, ...body })
      await reload()
      setPicked(saved.id)
      toast.success(`Saved "${name}"`)
    })
  }
  const remove = async () => {
    if (!prompt || !(await confirm({ title: `Delete the prompt "${prompt.name}"?`, action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${API}/prompts/${encodeURIComponent(prompt.id)}`, { method: "DELETE" })
      setPicked("")
      await reload()
    })
  }
  return (
    <Field label="Saved prompts">
      <div className="flex gap-1.5">
        <Picker value={prompt ? picked : ""} onChange={setPicked} disabled={!prompts.length} options={[{ value: "", label: prompts.length ? `${prompts.length} saved` : "None yet" }, ...prompts.map((p) => ({ value: p.id, label: p.mode ? `${p.name} · ${p.mode}` : p.name }))]} />
        <Button type="button" variant="outline" disabled={!prompt} onClick={() => prompt && onLoad(prompt)} title="Replaces the text, mode, voice and options">
          <FolderOpen /> Load
        </Button>
        <Button type="button" variant="outline" onClick={save}>
          <Save /> Save
        </Button>
        {prompt && (
          <Button type="button" variant="ghost" size="icon" aria-label="Delete the prompt" onClick={remove}>
            <Trash2 />
          </Button>
        )}
      </div>
    </Field>
  )
}
