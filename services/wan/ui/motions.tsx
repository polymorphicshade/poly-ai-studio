import { cn } from "cn"
import { Pencil, PersonStanding, Trash2 } from "lucide-react"
import { useState } from "react"
import { ask, confirm } from "@/components/dialogs"
import { Hint } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { VideoArea } from "@/components/video"
import { attempt, form, request, send } from "@/lib/api"
import { seconds } from "@/lib/format"
import { API, type Motion, motionUrl, thumbnailUrl, useData } from "./api"

/** Clips to move any character with. */
export function Motions({ current, onUse }: { current?: string; onUse: (motion: Motion) => void }) {
  const { motions, reload } = useData()
  const [adding, setAdding] = useState(0)
  const add = async (files: File[]) => {
    setAdding(files.length)
    await attempt(async () => {
      for (const file of files) {
        await send("POST", `${API}/motions`, form({ video: file, name: file.name.replace(/\.\w+$/, "").replaceAll("_", " ") }))
        setAdding((n) => n - 1)
      }
    })
    setAdding(0)
    await reload()
  }
  const rename = async (motion: Motion) => {
    const name = await ask({ title: "Rename the motion", value: motion.name, action: "Rename" })
    if (name) attempt(async () => {
      await send("PATCH", `${API}/motions/${motion.id}`, form({ name }))
      await reload()
    })
  }
  const remove = async (motion: Motion) => {
    if (await confirm({ title: `Delete "${motion.name}"?`, description: "Videos made with it stay.", action: "Delete", destructive: true })) attempt(async () => {
      await request(`${API}/motions/${motion.id}`, { method: "DELETE" })
      await reload()
    })
  }
  return (
    <div className="space-y-3">
      <Hint>Clips you use again and again, such as a walk, a wave or a dance. Pick one, and any character moves like that.</Hint>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(9rem,1fr))] gap-3">
        <li>
          <VideoArea label="Add motions" multiple onFiles={add} className="size-full min-h-40">
            {adding ? `Adding ${adding}…` : "Add clips"}
          </VideoArea>
        </li>
        {motions.map((motion) => (
          <li key={motion.id} className={cn("bg-card overflow-hidden rounded-lg border", motion.id === current && "ring-primary ring-2")}>
            <Moving motion={motion} onUse={() => onUse(motion)} />
            <div className="flex items-center gap-0.5 border-t py-1 pr-1 pl-2">
              <span className="min-w-0 flex-1 truncate text-xs" title={motion.name}>
                {motion.name}
              </span>
              <Button variant="ghost" size="icon" className="size-6" aria-label={`Rename ${motion.name}`} title="Rename" onClick={() => rename(motion)}>
                <Pencil className="size-3" />
              </Button>
              <Button variant="ghost" size="icon" className="size-6" aria-label={`Delete ${motion.name}`} title="Delete" onClick={() => remove(motion)}>
                <Trash2 className="size-3" />
              </Button>
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** Plays while the mouse is over it. */
function Moving({ motion, onUse }: { motion: Motion; onUse: () => void }) {
  const [over, setOver] = useState(false)
  return (
    <button type="button" className="focus-visible:ring-ring/50 group relative block w-full outline-none focus-visible:ring-[3px]" title="Use this motion" aria-label={`Use ${motion.name}`} onClick={onUse} onMouseEnter={() => setOver(true)} onMouseLeave={() => setOver(false)}>
      {over ? <video src={motionUrl(motion)} poster={thumbnailUrl(motion)} autoPlay muted loop className="bg-muted h-36 w-full object-contain" /> : <img src={thumbnailUrl(motion)} alt="" loading="lazy" className="bg-muted h-36 w-full object-contain" />}
      <span className="bg-background/80 absolute bottom-1 left-1 rounded px-1.5 text-xs tabular-nums">{seconds(motion.duration)}</span>
      <span className="bg-primary text-primary-foreground absolute top-1 right-1 hidden items-center gap-1 rounded px-1.5 py-0.5 text-xs group-hover:flex group-focus-visible:flex">
        <PersonStanding className="size-3" /> Use
      </span>
    </button>
  )
}
