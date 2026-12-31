import { Grid2x2 } from "lucide-react"
import { useEffect, useState } from "react"
import { SelectField, TextArea, TextField } from "@/components/fields"
import { getJson, send } from "@/lib/api"
import { Frame } from "@services/code/ui/form"
import { API as PIXEL_ART } from "@services/pixel-art/ui/api"
import { type Game, gameUrl, type Sprite } from "./api"
import { type Kind, Shelf, WORDS } from "./shelf"

const kindFor = (game: Game): Kind<Sprite> => ({
  path: "sprites",
  tab: "Pixel Art",
  hash: "pixel-art",
  icon: Grid2x2,
  add: "New pixel art",
  making: "Being made",
  example: "Give him a red cape",
  empty: "The Pixel Art service makes sprites, animations and tiles for the game from descriptions. The agent orders what it needs by itself. You can add some of your own, also ones you made in the Pixel Art tab.",
  words: WORDS,
  files: (s) => s.pictures.map((p) => p.frames ?? p.file),
  preview: (s) => <Preview game={game.id} sprite={s} />,
  dialog: (props) => <AddDialog sprites={game.sprites.filter((s) => s.pictures.length)} {...props} />,
})

/** The sprites, animations and tiles that the Pixel Art service makes for the game. */
export const Sprites = ({ game, refresh }: { game: Game; refresh: () => Promise<void> }) => <Shelf game={game} items={game.sprites} kind={kindFor(game)} refresh={refresh} />

/** All of its pictures, enlarged with sharp pixels. */
function Preview({ game, sprite }: { game: string; sprite: Sprite }) {
  if (!sprite.pictures.length) return <Grid2x2 className="text-muted-foreground size-8 opacity-50" />
  return (
    <div className="absolute inset-0 grid auto-rows-fr gap-2 p-3" style={{ gridTemplateColumns: `repeat(${Math.ceil(Math.sqrt(sprite.pictures.length))}, minmax(0, 1fr))` }}>
      {sprite.pictures.map((p, i) => (
        <img key={p.file} src={`${gameUrl(game)}/sprites/${sprite.slug}/pictures/${i + 1}?at=${sprite.updated}`} alt="" className="size-full min-h-0 object-contain [image-rendering:pixelated]" />
      ))}
    </div>
  )
}

type Run = { number: number; tool: string; sprites: { name: string; label: string; step: boolean }[] }

const MAKE = ""

function AddDialog({ url, sprites, onDone, onClose }: { url: string; sprites: Sprite[]; onDone: () => Promise<void>; onClose: () => void }) {
  const [name, setName] = useState("")
  const [description, setDescription] = useState("")
  const [like, setLike] = useState("")
  const [picture, setPicture] = useState(MAKE)
  const [runs, setRuns] = useState<Run[]>([])
  useEffect(() => {
    getJson<Run[]>(`${PIXEL_ART}/runs`).then(setRuns, () => {}) // without them, there is one choice less
  }, [])
  const made = runs.flatMap((r) => r.sprites.filter((s) => !s.step).map((s) => ({ value: s.name, label: `${s.name} ${r.tool.replace(/^\w+?_/, "").replaceAll("_", " ")}`, group: "From the Pixel Art tab" })))
  const add = async () => {
    await send("POST", url, picture ? { name, picture } : { name, description, like })
    await onDone()
  }
  return (
    <Frame title="New pixel art" description="It is put into the game as a file. Then tell the agent what to do with it." action={picture ? "Add it" : "Make it"} onSubmit={add} onClose={onClose}>
      {made.length > 0 && <SelectField label="Where from" hint={picture ? "The numbers are those of SpriteKiln's history" : undefined} value={picture} onChange={setPicture} options={[{ value: MAKE, label: "Have it made" }, ...made]} />}
      <TextField label="Name" required maxLength={60} placeholder="Knight" value={name} onChange={setName} />
      {!picture && (
        <>
          <TextArea label="What does it look like?" required rows={4} hint="With its size in pixels. It can be several things that belong together" placeholder="A knight in blue armour with a short sword, seen from the side, looking right, 48x48" value={description} onChange={setDescription} />
          {sprites.length > 0 && <SelectField label="Start from" hint="For the same character in another picture, or in motion" value={like} onChange={setLike} options={[{ value: "", label: "Nothing" }, ...sprites.map((s) => ({ value: s.slug, label: s.name }))]} />}
        </>
      )}
    </Frame>
  )
}
