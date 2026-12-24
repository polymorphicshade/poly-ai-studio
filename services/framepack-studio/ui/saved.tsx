import { FolderOpen, Save, Trash2 } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { ask, confirm } from "@/components/dialogs"
import { Field, Picker } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { attempt, request, send } from "@/lib/api"
import { useData } from "./api"

/** Things saved on the server under a name, at ``path``/<name>: load one (``instant``: by choosing it), save what there is now, delete one. */
export function SavedBar({ label, names, path, what, make, onLoad, instant, children }: { label: string; names: string[]; path: string; what: string; make: () => unknown; onLoad: (name: string) => unknown; instant?: boolean; children?: React.ReactNode }) {
  const { reload } = useData()
  const [picked, setPicked] = useState("")
  const name = names.includes(picked) ? picked : ""
  const url = (saved: string) => `${path}/${encodeURIComponent(saved)}`

  const load = (saved: string) => attempt(async () => onLoad(saved))
  const save = async () => {
    const chosen = await ask({ title: `Save ${what}`, description: "One with the same name is replaced.", value: name, placeholder: "Name", action: "Save" })
    if (!chosen) return
    if (names.includes(chosen) && !(await confirm({ title: `Replace "${chosen}"?`, action: "Replace" }))) return
    await attempt(async () => {
      await send("PUT", url(chosen), make())
      await reload()
      setPicked(chosen)
      toast.success(`Saved "${chosen}"`)
    })
  }
  const remove = async () => {
    if (!(await confirm({ title: `Delete "${name}"?`, action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(url(name), { method: "DELETE" })
      await reload()
    })
  }
  return (
    <Field label={label}>
      <div className="flex flex-wrap gap-1.5">
        <Picker aria-label={label} className="min-w-32 flex-1" value={name} onChange={(next) => {
          setPicked(next)
          if (instant && next) load(next)
        }} disabled={!names.length} options={[{ value: "", label: names.length ? `${names.length} saved` : "None yet" }, ...names.map((n) => ({ value: n, label: n }))]} />
        {!instant && (
          <Button type="button" variant="outline" disabled={!name} title="Replaces what is set now" onClick={() => load(name)}>
            <FolderOpen /> Load
          </Button>
        )}
        <Button type="button" variant="outline" onClick={save}>
          <Save /> Save
        </Button>
        {name && (
          <Button type="button" variant="ghost" size="icon" aria-label={`Delete "${name}"`} title="Delete it" onClick={remove}>
            <Trash2 />
          </Button>
        )}
      </div>
      {children}
    </Field>
  )
}
