import { Clapperboard, Download, Trash2 } from "lucide-react"
import { Facts } from "@/components/common"
import { confirm } from "@/components/dialogs"
import { CHANGES_SETTINGS } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt } from "@/lib/api"
import { plural, seconds } from "@/lib/format"
import { type Project, videoUrl } from "./api"
import type { Act } from "./project"

export function Videos({ project, act, onSeed }: { project: Project; act: Act; onSeed: (seed: number) => void }) {
  if (!project.videos.length) return null
  return (
    <section className="space-y-3">
      <h2 className="flex items-center gap-2 font-medium">
        <Clapperboard className="size-4" /> Videos
      </h2>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(17rem,1fr))] gap-3">
        {project.videos.map((video) => (
          <li key={video.id} className="bg-card space-y-2 rounded-lg border p-2.5">
            <video src={videoUrl(project, video)} controls loop muted preload="metadata" className="mx-auto max-h-[60vh] rounded-md" />
            <Facts items={[seconds(video.seconds), plural(video.frames, "key frame"), video.loop && "loop", `seed ${video.seed}`]} />
            <div className="flex flex-wrap gap-1">
              <Button asChild variant="outline" size="sm">
                <a href={`${videoUrl(project, video)}?download=true`} download>
                  <Download /> Download
                </a>
              </Button>
              <Button {...CHANGES_SETTINGS} type="button" variant="ghost" size="sm" onClick={() => onSeed(video.seed)}>
                Use its seed
              </Button>
              <Button type="button" variant="ghost" size="icon" className="ml-auto size-8" aria-label="Delete this video" title="Delete this video" onClick={async () => {
                if (await confirm({ title: "Delete this video?", description: "The file is deleted from the outputs. This can't be undone.", action: "Delete", destructive: true })) await attempt(() => act("DELETE", `/videos/${video.id}`))
              }}>
                <Trash2 />
              </Button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}
