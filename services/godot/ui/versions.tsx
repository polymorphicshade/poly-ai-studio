import { Download, Gamepad2, Play, RotateCcw } from "lucide-react"
import { useState } from "react"
import { confirm } from "@/components/dialogs"
import { Picture } from "@/components/images"
import { Button } from "@/components/ui/button"
import { attempt, send } from "@/lib/api"
import { type Game, versionUrl } from "./api"

const when = (time: number) => new Date(time * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })

/** Every version is a commit in the game's Git repository. */
export function Versions({ game, refresh, onPlay }: { game: Game; refresh: () => Promise<void>; onPlay: (version: string) => void }) {
  const [busy, setBusy] = useState(false)
  const restore = async (id: string, title: string) => {
    const description = `All files become what they were then. It is saved as a new version, so nothing is lost.${game.changed ? " What isn't saved yet becomes a version first." : ""} If the agent is working right now, stop it before.`
    if (!(await confirm({ title: `Go back to “${title}”?`, description, action: "Go back" }))) return
    setBusy(true)
    await attempt(async () => {
      await send("POST", `${versionUrl(game.id, id)}/restore`)
      await refresh()
    })
    setBusy(false)
  }
  return (
    <ol className="grid content-start gap-4 p-4 sm:grid-cols-2 xl:grid-cols-3">
      {game.versions.map((v, i) => (
        <li key={v.id} className="bg-card flex flex-col overflow-hidden rounded-lg border">
          <div className="bg-muted grid aspect-video place-items-center overflow-hidden">
            {v.picture ? <Picture src={`${versionUrl(game.id, v.id)}/preview`} alt={v.title} className="size-full" imgClassName="size-full object-cover" /> : <Gamepad2 className="text-muted-foreground size-8 opacity-50" />}
          </div>
          <div className="flex flex-1 flex-col gap-2 p-3">
            <div>
              <p className="font-medium break-words" title={v.text || undefined}>
                {v.title}
              </p>
              <p className="text-muted-foreground text-xs">
                {i === 0 && "The newest · "}
                {when(v.time)} · <span className="font-mono">{v.id.slice(0, 7)}</span>
              </p>
            </div>
            <div className="mt-auto flex flex-wrap gap-1">
              <Button type="button" variant="outline" size="sm" onClick={() => onPlay(v.id)}>
                <Play /> Play
              </Button>
              {(i > 0 || game.changed) && (
                <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => restore(v.id, v.title)}>
                  <RotateCcw /> Go back to it
                </Button>
              )}
              <Button asChild variant="ghost" size="sm">
                <a href={`${versionUrl(game.id, v.id)}/project`} download title="The files, to open them in the Godot editor">
                  <Download /> Project
                </a>
              </Button>
            </div>
          </div>
        </li>
      ))}
    </ol>
  )
}
