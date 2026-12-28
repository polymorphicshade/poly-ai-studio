import { useEffect, useRef, useState } from "react"
import { confirm } from "@/components/dialogs"
import { Hint, Notice, TextArea } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { getJson, message } from "@/lib/api"
import { API, type SystemMessage, unusedPlaces } from "./api"

/** The one for all characters, once it is there. */
export function useSystemMessage() {
  const [shared, setShared] = useState<SystemMessage | null>(null)
  const [error, setError] = useState("")
  useEffect(() => {
    getJson<SystemMessage>(`${API}/system-message`).then(setShared, (e) => setError(message(e)))
  }, [])
  return { shared, error }
}

/** What the chat model is told about one character. value: empty for the message that all characters share. */
export function SystemMessageEditor({ value, onChange, name }: { value: string; onChange: (text: string) => void; name: string }) {
  const { shared, error } = useSystemMessage()
  const [cleared, setCleared] = useState(false) // an empty box to write in, instead of the shared message
  if (!shared) return error ? <Notice>{error}</Notice> : null

  const edit = (next: string) => {
    setCleared(!next)
    onChange(next.trim() === shared.text ? "" : next)
  }
  const reset = async () => {
    if (await confirm({ title: "Use the message for all characters?", description: "Your own text is removed from this character.", action: "Use the shared one", destructive: true })) edit(shared.text)
  }
  return (
    <div className="space-y-4">
      <Hint>What the chat model is told before every reply. All characters share one message, which you can change under Characters, "System message for all". Change it here only if {name} is to follow rules of its own: from then on, changes to the shared one don't reach {name} any more.</Hint>
      <MessageFields
        text={value || (cleared ? "" : shared.text)}
        places={shared}
        onChange={edit}
        warn={!!value.trim()}
        action={value ? (
          <Button type="button" variant="link" size="sm" className="h-auto p-0" onClick={reset}>
            Use the shared one
          </Button>
        ) : (
          <span className="text-muted-foreground text-xs">{cleared ? "Empty: the shared one is used" : "The shared one"}</span>
        )}
      />
    </div>
  )
}

/** The text, and what can be filled in. warn: say what is missing. */
export function MessageFields({ text, places, onChange, action, warn }: { text: string; places: SystemMessage; onChange: (text: string) => void; action: React.ReactNode; warn: boolean }) {
  const box = useRef<HTMLTextAreaElement>(null)
  const insert = (place: string) => {
    const area = box.current!
    area.setRangeText(`{${place}}`, area.selectionStart, area.selectionEnd, "end")
    area.focus()
    onChange(area.value)
  }
  const unused = warn ? unusedPlaces(text, places) : []
  return (
    <>
      <TextArea
        ref={box}
        label="System message"
        action={action}
        maxLength={30000}
        spellCheck={false}
        className="max-h-none min-h-[45dvh] font-mono text-xs leading-relaxed md:text-xs"
        value={text}
        onChange={onChange}
        hint="{format} tells the model what an answer looks like and which moods the voice has. It is always sent: at the end, if you leave it out."
      />
      {unused.length > 0 && <Notice tone="warning">{`Not in the message, so the model isn't told: ${unused.map((p) => `{${p.name}}`).join(", ")}`}</Notice>}
      <div className="space-y-2">
        <p className="text-sm font-medium">Filled in for each reply</p>
        <Hint>Click one to add it where the cursor is. All but the name come with a heading, and are left out when there is nothing to say.</Hint>
        <ul className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
          {places.places.map((p) => (
            <li key={p.name} className="flex items-baseline gap-2 text-xs">
              <button type="button" title="Add it to the message" className="bg-muted hover:bg-accent focus-visible:ring-ring/50 shrink-0 rounded px-1.5 py-0.5 font-mono outline-none focus-visible:ring-[3px]" onClick={() => insert(p.name)}>
                {`{${p.name}}`}
              </button>
              <span className="text-muted-foreground">{p.description}</span>
            </li>
          ))}
        </ul>
      </div>
    </>
  )
}
