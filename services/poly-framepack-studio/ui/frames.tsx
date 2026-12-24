import { cn } from "cn"
import { Download, Film, ImageDown, Loader2, Trash2 } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { confirm } from "@/components/dialogs"
import { Field, Hint, NumberField, Picker, TextField } from "@/components/fields"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, form, getJson, request, send } from "@/lib/api"
import { plural } from "@/lib/format"
import { API } from "./api"

type Frame = { name: string; url: string }
type FrameSet = { name: string; frames: Frame[] }

/** Videos taken apart into frames: look at them, delete some, keep one as a picture, and make a video of the rest. */
export function Frames({ stamp, set, onSet, onStart, onEnd, onWork }: { stamp: unknown; set: string; onSet: (name: string) => void; onStart: (url: string) => void; onEnd: (url: string) => void; onWork: () => void }) {
  const [sets, setSets] = useState<{ name: string; frames: number }[] | null>(null)
  const [open, setOpen] = useState<FrameSet | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [fps, setFps] = useState<number | null>(30)
  const [name, setName] = useState("")
  const [busy, setBusy] = useState(false)
  const last = useRef(0)

  // biome-ignore lint: a new stamp means loading again
  const loadSets = useCallback(async () => setSets(await getJson(`${API}/frames`)), [stamp])
  useEffect(() => {
    attempt(loadSets)
  }, [loadSets])
  const current = sets?.find((s) => s.name === set)?.name ?? sets?.[0]?.name
  useEffect(() => {
    setSelected(new Set())
    setOpen(null)
    if (!current) return
    let gone = false
    attempt(async () => {
      const loaded = await getJson<FrameSet>(`${API}/frames/${encodeURIComponent(current)}`)
      if (!gone) setOpen(loaded)
    })
    return () => {
      gone = true
    }
  }, [current])

  if (!sets) return <Loader2 className="text-muted-foreground mx-auto my-8 size-6 animate-spin" />
  if (!sets.length) return <Empty icon={ImageDown}>Take a video apart with the Frames mode, to delete the bad frames, or keep one as a picture. What is left can be made into a video again.</Empty>

  const path = `${API}/frames/${encodeURIComponent(current!)}`
  const during = async (work: () => Promise<unknown>) => {
    setBusy(true)
    await attempt(work)
    setBusy(false)
  }
  const pick = (index: number, range: boolean) => {
    const names = open!.frames.slice(range ? Math.min(last.current, index) : index, (range ? Math.max(last.current, index) : index) + 1).map((f) => f.name)
    const now = new Set(selected)
    const on = range || !now.has(names[0])
    for (const n of names) on ? now.add(n) : now.delete(n)
    last.current = index
    setSelected(now)
  }
  const deleteSet = () => during(async () => {
    if (!(await confirm({ title: `Delete the frames of "${current}"?`, description: "The video they are from stays.", action: "Delete", destructive: true }))) return
    await request(path, { method: "DELETE" })
    onSet("")
    await loadSets()
  })
  const deleteSelected = () => during(async () => {
    if (!(await confirm({ title: `Delete ${plural(selected.size, "frame")}?`, action: "Delete", destructive: true }))) return
    setOpen(await send<FrameSet>("POST", `${path}/delete`, { frames: [...selected] }))
    setSelected(new Set())
    last.current = 0
    await loadSets()
  })
  const makeVideo = () => during(async () => {
    await send("POST", `${path}/video`, form({ fps: fps ?? 30, title: name.trim() }))
    onWork()
  })
  const one = selected.size === 1 ? open?.frames.find((f) => selected.has(f.name)) : undefined
  return (
    <div className="space-y-4">
      <Field label="Frames of">
        <div className="flex gap-1.5">
          <Picker aria-label="Frames of" value={current!} onChange={onSet} options={sets.map((s) => ({ value: s.name, label: `${s.name} (${s.frames})` }))} />
          <Button variant="ghost" size="icon" aria-label="Delete all these frames" title="Delete all these frames" disabled={busy} onClick={deleteSet}>
            <Trash2 />
          </Button>
        </div>
      </Field>
      <div className="flex flex-wrap items-end gap-3 rounded-lg border p-3">
        <NumberField label="Frames per second" className="w-36" integer min={1} max={240} placeholder="30" value={fps} onChange={setFps} />
        <div className="min-w-40 flex-1">
          <TextField label="File name (optional)" value={name} onChange={setName} />
        </div>
        <Button disabled={busy || !open?.frames.length} onClick={makeVideo}>
          <Film /> Make a video of them
        </Button>
      </div>
      <div className="bg-background sticky top-0 z-10 flex min-h-10 flex-wrap items-center gap-1.5 py-1">
        {selected.size ? (
          <>
            <span className="mr-1 text-xs">{selected.size} selected</span>
            <Button variant="outline" size="sm" className="text-destructive" disabled={busy} onClick={deleteSelected}>
              <Trash2 /> Delete
            </Button>
            {one && (
              <>
                <Button asChild variant="outline" size="sm">
                  <a href={`${one.url}?download=true`} download={`${current}_${one.name}`}>
                    <Download /> Download
                  </a>
                </Button>
                <Button variant="outline" size="sm" onClick={() => onStart(one.url)}>
                  Start a video from it
                </Button>
                <Button variant="outline" size="sm" onClick={() => onEnd(one.url)}>
                  Use as end frame
                </Button>
              </>
            )}
            <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
              Select none
            </Button>
          </>
        ) : (
          <Hint>Click a frame to select it, and Shift+click another for all between them.</Hint>
        )}
      </div>
      {!open && <Loader2 className="text-muted-foreground mx-auto my-8 size-6 animate-spin" />}
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(7rem,1fr))] gap-2">
        {open?.frames.map((frame, i) => (
          <li key={frame.name}>
            <button type="button" aria-pressed={selected.has(frame.name)} aria-label={`Frame ${i + 1}`} title={frame.name} className={cn("focus-visible:ring-ring/50 relative block w-full overflow-hidden rounded-md border outline-none focus-visible:ring-[3px]", selected.has(frame.name) && "ring-primary ring-2")} onClick={(e) => pick(i, e.shiftKey)}>
              <img src={`${frame.url}?width=200`} alt="" loading="lazy" className="bg-muted aspect-video w-full object-contain" />
              <span className="bg-background/80 absolute bottom-1 left-1 rounded px-1.5 text-xs tabular-nums">{i + 1}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
