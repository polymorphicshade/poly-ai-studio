import { cn } from "cn"
import { ImagePlus, Loader2, Wand2, X } from "lucide-react"
import { useState } from "react"
import { confirm } from "@/components/dialogs"
import { Field, Notice, Section, Segmented, TextArea } from "@/components/fields"
import { FileArea, Picture } from "@/components/images"
import { Button } from "@/components/ui/button"
import { attempt } from "@/lib/api"
import { seconds } from "@/lib/format"
import { type Face, faceUrl, type Project } from "./api"
import type { Act } from "./project"

const about = (face: Face) => (face.origin === "video" ? `From the video, at ${seconds(face.at)}` : face.origin === "made" ? `Made: ${face.prompt}` : face.name || "Your picture")

/** The pictures of faces. One of them is used. */
export function Faces({ project, act, busy, adding, onAdd }: { project: Project; act: Act; busy: boolean; adding: boolean; onAdd: (files: File[]) => void }) {
  const { faces, face: used } = project
  const current = faces.find((f) => f.id === used)
  const remove = async (face: Face) => {
    if (await confirm({ title: "Delete this picture of a face?", description: "Videos that were made with it stay. This can't be undone.", action: "Delete", destructive: true })) await attempt(() => act("DELETE", `/faces/${face.id}`))
  }
  return (
    <Field label="Face" hint={faces.length ? undefined : "Best is a sharp picture from the front, in even light, with only one person in it"}>
      {current && (
        <div className="flex items-center gap-3 rounded-lg border p-2">
          <Picture src={faceUrl(project, current.id)} alt="The face that is used" imgClassName="max-h-32 rounded-md" />
          <div className="text-muted-foreground min-w-0 flex-1 space-y-1 text-xs">
            <p className="text-foreground font-medium">This one is used</p>
            <p className="line-clamp-3 break-words" title={about(current)}>
              {about(current)}
            </p>
            <p>{`${current.width} × ${current.height}`}</p>
          </div>
        </div>
      )}
      <div className="grid grid-cols-[repeat(auto-fill,minmax(4.5rem,1fr))] gap-2">
        {faces.length > 1 && faces.map((face) => (
          <div key={face.id} className={cn("relative aspect-square overflow-hidden rounded-lg border", face.id === used && "ring-primary ring-2")}>
            <button type="button" title={about(face)} aria-label={`Use this face: ${about(face)}`} aria-pressed={face.id === used} className="size-full" onClick={() => face.id !== used && attempt(() => act("PATCH", "", { face: face.id }))}>
              <img src={faceUrl(project, face.id)} alt="" loading="lazy" className="size-full object-cover" />
            </button>
            {!busy && <RemoveButton onClick={() => remove(face)} />}
          </div>
        ))}
        <FileArea multiple label="Add a picture of a face" className={faces.length ? "aspect-square p-1" : "col-span-full"} onFiles={onAdd}>
          {adding ? <Loader2 className="size-5 animate-spin" /> : <ImagePlus className="size-5" />} {faces.length ? "Add" : "Drop a picture or click to choose one"}
        </FileArea>
        {faces.length === 1 && !busy && (
          <Button type="button" variant="ghost" size="sm" className="self-center justify-self-start" onClick={() => remove(faces[0])}>
            <X /> Remove
          </Button>
        )}
      </div>
    </Field>
  )
}

function RemoveButton({ onClick }: { onClick: () => void }) {
  return (
    <Button type="button" variant="secondary" size="icon" className="absolute top-1 right-1 size-5 opacity-80 hover:opacity-100" aria-label="Delete this picture" title="Delete this picture" onClick={onClick}>
      <X />
    </Button>
  )
}

const CLEAR = "Seen from the front, with a neutral expression, in even light, against a plain background"

/** Qwen Image makes or changes a picture of a face. */
export function MakeFace({ project, act, busy, running }: { project: Project; act: Act; busy: boolean; running: boolean }) {
  const [mode, setMode] = useState<"change" | "new">("change")
  const [prompt, setPrompt] = useState("")
  const change = mode === "change" && !!project.face
  const make = () => attempt(() => act("POST", "/faces/make", { prompt, face: change ? project.face : null }))
  return (
    <Section title="Change or make a face with words" note="Qwen Image">
      {!running && <Notice tone="warning">Qwen Image is not running. It is only needed for this.</Notice>}
      {project.face && <Segmented aria-label="What to make" value={mode} onChange={setMode} options={[{ value: "change", label: "Change the one that is used" }, { value: "new", label: "Make a new one" }]} />}
      <TextArea
        label={change ? "What to change" : "What the person looks like"}
        className="min-h-16"
        placeholder={change ? "Without the glasses" : "A woman of about 60 with short grey hair and green eyes"}
        hint={change ? "The picture there is stays. The new one is added and used." : undefined}
        value={prompt}
        onChange={setPrompt}
        action={change && (
          <Button type="button" variant="ghost" size="sm" className="h-6 px-2 text-xs" title={CLEAR} onClick={() => setPrompt(CLEAR)}>
            From the front, evenly lit
          </Button>
        )}
      />
      <Button type="button" variant="outline" size="sm" className="justify-self-start" disabled={busy || !running || !prompt.trim()} onClick={make}>
        <Wand2 /> {change ? "Change it" : "Make it"}
      </Button>
    </Section>
  )
}
