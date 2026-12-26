import { cn } from "cn"
import { ScanFace, Users } from "lucide-react"
import { Hint, Notice } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { attempt } from "@/lib/api"
import { seconds } from "@/lib/format"
import { chosen, peopleUrl, type Project } from "./api"
import type { Act } from "./project"

/** The faces at one moment of the video: to say whose changes, or to take a picture of one. */
export function People({ project, act, busy }: { project: Project; act: Act; busy: boolean }) {
  const { people } = project
  if (!people) return null
  const current = chosen(project)
  const point = (i: number) => attempt(() => act("PUT", "/person", { x: people.faces[i].x, y: people.faces[i].y, at: people.at }))
  const percent = (value: number) => `${100 * value}%`
  return (
    <section className="space-y-3">
      <h2 className="flex items-center gap-2 font-medium">
        <Users className="size-4" /> The faces at {seconds(people.at)}
      </h2>
      {people.faces.length ? (
        <Hint>Click the one whose face changes. The person is followed from this moment, forwards and backwards.</Hint>
      ) : (
        <Notice tone="warning">No face was found at this moment. Play the video to another one, where the face is larger or can be seen better, and look again.</Notice>
      )}
      <div className="relative mx-auto w-fit overflow-hidden rounded-lg border">
        <img src={peopleUrl(project)} alt="The frame of the video" className="max-h-[50vh]" />
        {people.faces.map(({ box: [left, top, right, bottom] }, i) => (
          <button
            // biome-ignore lint: they have nothing else to tell them apart
            key={i}
            type="button"
            aria-label={`Change face ${i + 1}`}
            aria-pressed={i === current}
            title={i === current ? "This face changes" : "Change this face"}
            className={cn("focus-visible:ring-ring absolute rounded border-2 border-white/80 shadow-[0_0_0_1px_rgb(0_0_0/0.6)] outline-none hover:bg-white/20 focus-visible:ring-[3px]", i === current && "border-primary bg-primary/20 border-4")}
            style={{ left: percent(left), top: percent(top), width: percent(right - left), height: percent(bottom - top) }}
            onClick={() => point(i)}
          >
            <span className={cn("absolute top-0 left-0 rounded-br bg-black/70 px-1 text-xs font-medium text-white", i === current && "bg-primary text-primary-foreground")}>{i + 1}</span>
          </button>
        ))}
      </div>
      {people.faces.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-muted-foreground text-xs">Use as the picture of the face:</span>
          {people.faces.map((_, i) => (
            // biome-ignore lint: they have nothing else to tell them apart
            <Button key={i} type="button" variant="outline" size="sm" disabled={busy} title="If the face looks right at this moment, but not everywhere" onClick={() => attempt(() => act("POST", "/faces/from-video", { index: i }))}>
              <ScanFace /> Face {i + 1}
            </Button>
          ))}
        </div>
      )}
    </section>
  )
}
