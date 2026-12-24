import { FileUp } from "lucide-react"
import { useRef } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { attempt, form, getJson, send } from "@/lib/api"
import { API, type State, useData } from "./api"
import { SavedBar } from "./saved"

/** Settings kept on the server for one type of video, and those in the file next to a video. */
export function PresetBar({ type, make, onLoad, onState }: { type: string; make: () => Record<string, unknown>; onLoad: (options: Record<string, unknown>) => void; onState: (state: State) => void }) {
  const { presets } = useData()
  const input = useRef<HTMLInputElement>(null)
  const path = `${API}/presets/${encodeURIComponent(type)}`
  return (
    <SavedBar label={`Presets for ${type}`} what={`the prompt and all settings for "${type}"`} names={presets[type] ?? []} path={path} make={make} onLoad={async (name) => onLoad(await getJson(`${path}/${encodeURIComponent(name)}`))}>
      <Button type="button" variant="link" size="sm" className="h-auto justify-self-start p-0 text-xs" title="The JSON file or the start picture (PNG) that is saved next to a video" onClick={() => input.current?.click()}>
        <FileUp /> Load the settings from a video's file
      </Button>
      <input ref={input} type="file" hidden aria-label="File with settings" accept=".json,.png" onChange={(e) => {
        const file = e.target.files?.[0]
        e.target.value = ""
        if (file) attempt(async () => {
          onState(await send<State>("POST", `${API}/metadata`, form({ file })))
          toast.success(`These are the settings from ${file.name}`)
        })
      }} />
    </SavedBar>
  )
}
