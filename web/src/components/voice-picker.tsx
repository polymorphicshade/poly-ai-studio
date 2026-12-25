import { cn } from "cn"
import { Search, Trash2 } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { attempt, request } from "../lib/api"
import { confirm } from "./dialogs"
import { Field, Hint, Picker } from "./fields"
import { Button } from "./ui/button"
import { Input } from "./ui/input"

export type Voice = { id: string; name: string; kind: string; language: string; gender: string; age?: string; description: string; tags?: string[]; supports_style?: boolean }

const KINDS: Record<string, string> = { native: "Native speakers", builtin: "Built-in", sample: "Demo voices", designed: "Designed voices", cloned: "My voices" }

/** The voice library, to search and pick from. ``api`` is the service's, for deleting a cloned voice. */
export function VoicePicker({ label = "Voice", voices, value, onChange, languageName = (l) => l, api, reload }: { label?: string; voices: Voice[]; value: string; onChange: (id: string) => void; languageName?: (language: string) => string; api: string; reload: () => Promise<void> }) {
  const [query, setQuery] = useState("")
  const [kind, setKind] = useState("")
  const [language, setLanguage] = useState("")
  const kinds = Object.keys(KINDS).filter((k) => voices.some((v) => v.kind === k))
  const languages = useMemo(() => [...new Set(voices.map((v) => v.language).filter(Boolean))].sort((a, b) => languageName(a).localeCompare(languageName(b))), [voices, languageName])
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = voices.filter((v) => {
    const text = `${v.id} ${v.name} ${v.description} ${v.gender} ${v.age ?? ""} ${v.tags?.join(" ") ?? ""} ${languageName(v.language)}`.toLowerCase()
    return (!kind || v.kind === kind) && (!language || v.language === language) && words.every((w) => text.includes(w))
  })
  const current = voices.find((v) => v.id === value)
  const list = useRef<HTMLDivElement>(null)
  const known = current !== undefined
  // biome-ignore lint: shows the chosen voice when it is one from further down
  useEffect(() => {
    const chosen = list.current?.querySelector<HTMLElement>("[aria-checked=true]")
    if (!chosen || !list.current) return
    const [box, row] = [list.current.getBoundingClientRect(), chosen.getBoundingClientRect()]
    if (row.top < box.top || row.bottom > box.bottom) list.current.scrollTop += row.top - box.top - box.height / 2
  }, [value, known])

  const remove = async () => {
    if (!current || !(await confirm({ title: `Delete the voice "${current.name}"?`, description: "Its recording is deleted too.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${api}/voices/${encodeURIComponent(current.id)}`, { method: "DELETE" })
      await reload()
    })
  }

  // The least height of the list, for ToolLayout: all of its rows, or a good part of the window.
  const rows = `${shown.length * 2 + new Set(shown.map((v) => v.kind)).size * 1.5}rem`
  return (
    <Field label={label} className="fill-height flex flex-col" style={{ minHeight: `calc(min(${rows}, max(14rem, 40dvh)) + 7.5rem)` }}>
      <div className="flex min-h-0 flex-col rounded-lg border">
        <div className="flex shrink-0 flex-wrap gap-1.5 border-b p-1.5">
          <div className="relative min-w-24 flex-1">
            <Search className="text-muted-foreground absolute top-2 left-2 size-4" />
            <Input aria-label="Search voices" placeholder={`Search ${voices.length} voices`} value={query} onChange={(e) => setQuery(e.target.value)} className="h-8 pl-8" />
          </div>
          {kinds.length > 1 && <Picker aria-label="Kind" size="sm" className="w-36" value={kind} onChange={setKind} options={[{ value: "", label: "All kinds" }, ...kinds.map((k) => ({ value: k, label: KINDS[k] }))]} />}
          {languages.length > 1 && <Picker aria-label="Language" size="sm" className="w-40" value={language} onChange={setLanguage} options={[{ value: "", label: "All languages" }, ...languages.map((l) => ({ value: l, label: languageName(l) }))]} />}
        </div>
        <div ref={list} role="radiogroup" aria-label={label} className="max-h-[max(14rem,50dvh)] min-h-0 overflow-y-auto p-1 lg:group-has-[>.fill-height]/settings:max-h-none">
          {kinds.map((k) => {
            const group = shown.filter((v) => v.kind === k)
            if (!group.length) return null
            return (
              <div key={k}>
                <p className="text-muted-foreground px-2 pt-1.5 pb-1 text-xs">{KINDS[k]}</p>
                {group.map((v) => (
                  <button
                    key={v.id}
                    type="button"
                    role="radio"
                    aria-checked={v.id === value}
                    title={v.description}
                    onClick={() => onChange(v.id)}
                    className={cn("focus-visible:ring-ring/50 flex w-full items-baseline gap-2 rounded-md px-2 py-1.5 text-left outline-none focus-visible:ring-[3px]", v.id === value ? "bg-primary/15 font-medium" : "hover:bg-muted")}
                  >
                    <span className="truncate">{v.name}</span>
                    <span className="text-muted-foreground ml-auto shrink-0 text-xs font-normal">{[v.language && languageName(v.language), v.gender !== "unknown" && v.gender, v.age].filter(Boolean).join(" · ")}</span>
                  </button>
                ))}
              </div>
            )
          })}
          {!shown.length && <p className="text-muted-foreground p-4 text-center">No voices match</p>}
        </div>
      </div>
      <div className="flex min-h-7 shrink-0 items-center gap-2">
        <Hint className="flex-1">{current ? current.description : "Pick a voice"}</Hint>
        {current?.kind === "cloned" && (
          <Button type="button" variant="ghost" size="sm" className="text-destructive" onClick={remove}>
            <Trash2 /> Delete
          </Button>
        )}
      </div>
    </Field>
  )
}

/** Keeps a clip as a voice that every mode can use. */
export function SaveVoice({ save, disabled }: { save: (name: string) => Promise<void>; disabled?: boolean }) {
  const [name, setName] = useState("")
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    setBusy(true)
    if (await attempt(() => save(name.trim()))) setName("")
    setBusy(false)
  }
  return (
    <div className="flex gap-2">
      <Input
        aria-label="Name for the voice"
        placeholder="Save this voice as…"
        value={name}
        onChange={(e) => setName(e.target.value)}
        className="h-8"
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.ctrlKey || e.metaKey) return
          e.preventDefault()
          if (name.trim() && !disabled && !busy) submit()
        }}
      />
      <Button type="button" variant="outline" size="sm" disabled={!name.trim() || disabled || busy} onClick={submit}>
        Save voice
      </Button>
    </div>
  )
}
