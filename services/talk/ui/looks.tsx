import { cn } from "cn"
import { Loader2, Wand2, X } from "lucide-react"
import { useState } from "react"
import { confirm } from "@/components/dialogs"
import { Hint, Notice, Section, TextArea } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { attempt, request, send } from "@/lib/api"
import { type Face, faceUrl, lookUrl, ORIGINAL } from "./api"
import { useMaking, Working } from "./clips"

const IDEAS = ["Smiling warmly, with the mouth closed", "Cheerful, with bright eyes", "Serious", "Worried", "Tired"]

/** Qwen Image changes the picture, such as its expression. All versions stay, and one of them speaks. Not for faces in videos. */
export function Looks({ face, running, onChange }: { face: Face; running: boolean; onChange: () => Promise<unknown> }) {
  const [prompt, setPrompt] = useState("")
  const [sending, setSending] = useState(false)
  const { making, begin } = useMaking(face.changing, onChange)
  const busy = sending || !!making || !!face.changing
  const url = faceUrl(face.id)
  const looks = [{ id: ORIGINAL, prompt: "Original" }, ...face.looks]
  const used = looks.find((l) => l.id === face.look)

  const use = (look: string) => attempt(async () => {
    await send("PATCH", url, { look })
    await onChange()
  })
  const remove = async (look: string) => {
    if (!(await confirm({ title: "Delete this look?", description: "Videos that were made with it stay. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(`${url}/looks/${look}`, { method: "DELETE" })
      await onChange()
    })
  }
  const make = async () => {
    setSending(true)
    await attempt(() => begin(`${url}/looks`, { prompt }))
    setSending(false)
  }

  return (
    <Section title="Change the face with words" note={face.look === ORIGINAL ? "Qwen Image" : used?.prompt}>
      {!running && <Notice tone="warning">Qwen Image is not running. It is only needed to make new looks.</Notice>}
      {looks.length > 1 && (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(5.5rem,1fr))] gap-2">
          {looks.map((look) => (
            <div key={look.id} className="relative min-w-0">
              <button type="button" title={look.prompt} aria-label={`Use this look: ${look.prompt}`} aria-pressed={look.id === face.look} className="focus-visible:ring-ring/50 w-full rounded-lg text-left outline-none focus-visible:ring-[3px]" onClick={() => look.id !== face.look && use(look.id)}>
                <img src={lookUrl(face, look.id)} alt="" loading="lazy" className={cn("aspect-square w-full rounded-lg border object-cover", look.id === face.look && "ring-primary ring-2")} />
                <span className="mt-1 block truncate text-xs">{look.prompt}</span>
              </button>
              {look.id !== ORIGINAL && (
                <Button type="button" variant="secondary" size="icon" className="absolute top-1 right-1 size-5 opacity-80 hover:opacity-100" aria-label={`Delete the look: ${look.prompt}`} title="Delete this look" onClick={() => remove(look.id)}>
                  <X />
                </Button>
              )}
            </div>
          ))}
        </div>
      )}
      <TextArea
        label="What changes"
        className="min-h-16"
        maxLength={2000}
        placeholder={IDEAS[0]}
        hint={looks.length > 1 ? "It begins with the look that is chosen above. The new one is added and used, and the others stay." : "The new look is added and used. The original stays."}
        value={prompt}
        onChange={setPrompt}
      />
      <div className="flex flex-wrap gap-1.5">
        {IDEAS.map((idea) => (
          <Button key={idea} type="button" variant="outline" size="sm" className="h-7 px-2 text-xs font-normal" onClick={() => setPrompt(idea)}>
            {idea}
          </Button>
        ))}
      </div>
      <Hint>Only the square that speaks changes. The face keeps this expression through a whole video, and the mouth moves with the words. A closed mouth works best to begin with.</Hint>
      {making ? (
        <Working clip={making} />
      ) : (
        <Button type="button" variant="outline" size="sm" className="justify-self-start" disabled={busy || !running || !prompt.trim()} onClick={make}>
          {busy ? <Loader2 className="animate-spin" /> : <Wand2 />} Change the face
        </Button>
      )}
    </Section>
  )
}
