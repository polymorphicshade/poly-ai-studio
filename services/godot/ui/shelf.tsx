import { Bot, Download, ExternalLink, Loader2, type LucideIcon, Pencil, Plus, Trash2 } from "lucide-react"
import { type ReactNode, useState } from "react"
import { ask, confirm } from "@/components/dialogs"
import { Hint, Notice } from "@/components/fields"
import { ModelSettingsDialog, type ModelWords } from "@/components/model-settings"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, request, send } from "@/lib/api"
import { worker } from "@/lib/agent"
import { builder, type Game, gameUrl, type Made } from "./api"

/** What is different about things from one service. */
export type Kind<T extends Made> = {
  /** Under the game's address */
  path: string
  /** Where people find their projects */
  tab: string
  hash: string
  icon: LucideIcon
  add: string
  making: string
  /** An example of a change */
  example: string
  empty: string
  words: ModelWords
  files: (made: T) => string[]
  preview: (made: T) => ReactNode
  dialog: (props: { url: string; onDone: () => Promise<void>; onClose: () => void }) => ReactNode
}

/** Things that another service makes for the game. The agent orders them by itself, and so can you. */
export function Shelf<T extends Made>({ game, items, kind, refresh }: { game: Game; items: T[]; kind: Kind<T>; refresh: () => Promise<void> }) {
  const [adding, setAdding] = useState(false)
  const [choosing, setChoosing] = useState(false)
  const url = `${gameUrl(game.id)}/${kind.path}`
  const act = (work: () => Promise<unknown>) => attempt(async () => {
    await work()
    await refresh()
  })
  const change = async (m: T) => {
    const description = await ask({ title: `What should be different about ${m.name}?`, placeholder: kind.example, action: "Change it" })
    if (description) await act(() => send("POST", url, { name: m.slug, description }))
  }
  const remove = async (m: T) => {
    if (await confirm({ title: `Remove ${m.name} from the game?`, description: `Scenes that use it stop working, so tell the agent. In the ${kind.tab} tab, it stays.`, action: "Remove", destructive: true })) await act(() => request(`${url}/${m.slug}`, { method: "DELETE" }))
  }
  return (
    <div className="flex min-h-full flex-col">
      <div className="bg-card flex flex-wrap items-center gap-2 border-b px-3 py-1.5">
        <Button size="sm" onClick={() => setAdding(true)}>
          <Plus /> {kind.add}
        </Button>
        <Button type="button" variant="ghost" size="sm" className="text-muted-foreground" title="Choose who makes the 3D models and the pixel art" onClick={() => setChoosing(true)}>
          <Bot /> <span className="truncate">{worker(builder(game.assets))}</span>
        </Button>
      </div>
      {items.length ? (
        <ul className="grid content-start gap-4 p-4 sm:grid-cols-2 xl:grid-cols-3">
          {items.map((m) => (
            <li key={m.slug} className="bg-card flex flex-col overflow-hidden rounded-lg border">
              <div className="bg-muted relative grid aspect-[4/3] place-items-center overflow-hidden">
                {kind.preview(m)}
                {m.state === "building" && (
                  <span className="bg-background/90 absolute bottom-2 left-2 flex items-center gap-1.5 rounded-md px-2 py-1 text-xs">
                    <Loader2 className="size-3.5 animate-spin" /> {kind.making}
                  </span>
                )}
              </div>
              <div className="flex flex-1 flex-col gap-2 p-3">
                <div>
                  <p className="font-medium">{m.name}</p>
                  {kind.files(m).map((file) => (
                    <p key={file} className="text-muted-foreground font-mono text-xs break-all">{file}</p>
                  ))}
                </div>
                {m.description && <Hint className="line-clamp-3">{m.description}</Hint>}
                <Notice>{m.error}</Notice>
                <div className="mt-auto flex flex-wrap gap-1">
                  <Button type="button" variant="outline" size="sm" disabled={m.state === "building"} onClick={() => change(m)}>
                    <Pencil /> Change it
                  </Button>
                  {m.project && (
                    <>
                      <Button asChild variant="ghost" size="sm">
                        <a href={`#${kind.hash}/${m.project}`} title="See how it is made, or change it there">
                          <ExternalLink /> {kind.tab} tab
                        </a>
                      </Button>
                      <Button type="button" variant="ghost" size="sm" disabled={m.state === "building"} title={`Take over what was changed in the ${kind.tab} tab`} onClick={() => act(() => send("POST", `${url}/${m.slug}/update`))}>
                        <Download /> Take over
                      </Button>
                    </>
                  )}
                  <Button type="button" variant="ghost" size="icon-sm" className="ml-auto" aria-label={`Remove ${m.name}`} title="Remove it from the game" onClick={() => remove(m)}>
                    <Trash2 />
                  </Button>
                </div>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <Empty icon={kind.icon}>{kind.empty}</Empty>
      )}
      {adding && kind.dialog({
        url,
        onClose: () => setAdding(false),
        onDone: async () => {
          setAdding(false)
          await refresh()
        },
      })}
      {choosing && (
        <ModelSettingsDialog words={kind.words} settings={builder(game.assets)} onClose={() => setChoosing(false)} onSave={async (assets) => {
          await send("PATCH", gameUrl(game.id), { assets })
          await refresh()
        }} />
      )}
    </div>
  )
}

export const WORDS: ModelWords = {
  title: "Who makes them",
  description: "The 3D models and the pixel art of this game, from the next order on.",
  local: "Large things are hard for it: ask for one at a time",
  sent: "The descriptions, and pictures of the results, are sent there",
  effort: "More of it makes better results, and takes longer",
  sees: "It then looks at the results, and corrects them.",
  steps: "What was made is kept",
}
