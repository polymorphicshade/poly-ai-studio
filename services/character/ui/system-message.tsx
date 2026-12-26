import { useEffect, useRef, useState } from "react"
import { confirm } from "@/components/dialogs"
import { Hint, Notice, TextArea } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { getJson, message } from "@/lib/api"
import { API, type SystemMessage, unusedPlaces } from "./api"

/** What the chat model is told before the conversation. value: empty for the usual one. */
export function SystemMessageEditor({ value, onChange, name }: { value: string; onChange: (text: string) => void; name: string }) {
  const [usual, setUsual] = useState<SystemMessage | null>(null)
  const [error, setError] = useState("")
  const [cleared, setCleared] = useState(false) // an empty box to write in, instead of the usual message
  const box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    getJson<SystemMessage>(`${API}/system-message`).then(setUsual, (e) => setError(message(e)))
  }, [])
  if (!usual) return error ? <Notice>{error}</Notice> : null

  const text = value || (cleared ? "" : usual.text)
  const edit = (next: string) => {
    setCleared(!next)
    onChange(next.trim() === usual.text ? "" : next)
  }
  const insert = (place: string) => {
    const area = box.current!
    area.setRangeText(`{${place}}`, area.selectionStart, area.selectionEnd, "end")
    area.focus()
    edit(area.value)
  }
  const reset = async () => {
    if (await confirm({ title: "Use the usual system message?", description: "Your own text is removed from this character.", action: "Use the usual one", destructive: true })) edit(usual.text)
  }
  const unused = value.trim() ? unusedPlaces(value, usual) : []
  return (
    <div className="space-y-4">
      <Hint>What the chat model is told before every reply. For most characters the usual message is best: it gets better with new versions of AI Studio. Change it if you want {name} to follow rules of your own.</Hint>
      <TextArea
        ref={box}
        label="System message"
        action={value ? (
          <Button type="button" variant="link" size="sm" className="h-auto p-0" onClick={reset}>
            Use the usual one
          </Button>
        ) : (
          <span className="text-muted-foreground text-xs">{cleared ? "Empty: the usual one is used" : "The usual one"}</span>
        )}
        maxLength={30000}
        spellCheck={false}
        className="max-h-none min-h-[45dvh] font-mono text-xs leading-relaxed md:text-xs"
        value={text}
        onChange={edit}
        hint="Replies always have the same form, with a thought, parts and memories. The part about JSON explains it to the model: without it, replies, voice directions and memories get worse."
      />
      {unused.length > 0 && <Notice tone="warning">{`Not in the message, so the model isn't told: ${unused.map((p) => `{${p.name}}`).join(", ")}`}</Notice>}
      <div className="space-y-2">
        <p className="text-sm font-medium">Filled in for each reply</p>
        <Hint>Click one to add it where the cursor is. All but the name come with a heading, and are left out when there is nothing to say.</Hint>
        <ul className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
          {usual.places.map((p) => (
            <li key={p.name} className="flex items-baseline gap-2 text-xs">
              <button type="button" title="Add it to the message" className="bg-muted hover:bg-accent focus-visible:ring-ring/50 shrink-0 rounded px-1.5 py-0.5 font-mono outline-none focus-visible:ring-[3px]" onClick={() => insert(p.name)}>
                {`{${p.name}}`}
              </button>
              <span className="text-muted-foreground">{p.description}</span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}
