import { FolderOpen, Save, Trash2 } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { ask, confirm } from "@/components/dialogs"
import { Field, Picker } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { attempt, getJson, request, send } from "@/lib/api"
import { API, useData } from "./api"

/** Settings kept on the server, for one type of video. */
export function PresetBar({ type, make, onLoad }: { type: string; make: () => Record<string, unknown>; onLoad: (options: Record<string, unknown>) => void }) {
  const { presets, reload } = useData()
  const [picked, setPicked] = useState("")
  const names = presets[type] ?? []
  const name = names.includes(picked) ? picked : ""
  const path = (preset: string) => `${API}/presets/${encodeURIComponent(type)}/${encodeURIComponent(preset)}`

  const save = async () => {
    const chosen = await ask({ title: `Save a preset for "${type}"`, description: "Keeps the prompt and all settings. A preset with the same name is replaced.", value: name, placeholder: "Name", action: "Save" })
    if (!chosen) return
    if (names.includes(chosen) && !(await confirm({ title: `Replace the preset "${chosen}"?`, action: "Replace" }))) return
    await attempt(async () => {
      await send("PUT", path(chosen), make())
      await reload()
      setPicked(chosen)
      toast.success(`Saved "${chosen}"`)
    })
  }
  const remove = async () => {
    if (!(await confirm({ title: `Delete the preset "${name}"?`, action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(path(name), { method: "DELETE" })
      await reload()
    })
  }
  return (
    <Field label={`Presets for ${type}`}>
      <div className="flex gap-1.5">
        <Picker value={name} onChange={setPicked} disabled={!names.length} options={[{ value: "", label: names.length ? `${names.length} saved` : "None yet" }, ...names.map((n) => ({ value: n, label: n }))]} />
        <Button type="button" variant="outline" disabled={!name} title="Replaces the prompt and the settings" onClick={() => attempt(async () => onLoad(await getJson(path(name))))}>
          <FolderOpen /> Load
        </Button>
        <Button type="button" variant="outline" onClick={save}>
          <Save /> Save
        </Button>
        {name && (
          <Button type="button" variant="ghost" size="icon" aria-label="Delete the preset" onClick={remove}>
            <Trash2 />
          </Button>
        )}
      </div>
    </Field>
  )
}
