import { MousePointerClick, WandSparkles } from "lucide-react"
import { Facts } from "@/components/common"
import { Field, Hint, Row, Segmented, SelectField, SwitchField, TextArea } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { seconds } from "@/lib/format"
import type { Item } from "./api"
import { Num, Slide } from "./inputs"
import type { Shared } from "./project"
import { type Clip, lengthOf, MOST_PICTURE_SECONDS, round, SHORTEST, shiftSound, type Sound, switchTo, type Title, type Transition, trim, update, versions } from "./timeline"

const DAY = 24 * 3600
const TRANSITIONS: { value: Transition; label: string }[] = [
  { value: "cut", label: "None" },
  { value: "fade", label: "Fade over" },
  { value: "black", label: "Through black" },
  { value: "wipe", label: "Wipe" },
  { value: "slide", label: "Slide" },
]
const KEYS = [["Space", "play or pause"], ["S", "cut the clip at the line"], ["Delete", "take it off the timeline"], ["← →", "one frame, with Shift one second"], ["Ctrl+Z", "undo"], ["Ctrl+D", "duplicate"]]

/** The settings of what is selected on the timeline. */
export function Details({ onChange, ...shared }: Shared & { onChange: () => void }) {
  const { timeline, project, editor, selected } = shared
  const clip = timeline.clips.find((c) => c.id === selected)
  const title = timeline.titles.find((t) => t.id === selected)
  const sound = timeline.sounds.find((s) => s.id === selected)
  const item = project.media.find((m) => m.id === (clip ?? sound)?.media)
  const set = (change: Partial<Clip> | Partial<Title> | Partial<Sound>) => editor.edit((t) => update(t, selected!, change), `${selected} ${Object.keys(change)}`)
  if (clip && item) return <ClipDetails key={clip.id} {...shared} clip={clip} item={item} set={set} onChange={onChange} />
  if (title) return <TitleDetails key={title.id} title={title} set={set} />
  if (sound && item) return <SoundDetails key={sound.id} sound={sound} item={item} set={set} />
  return (
    <div className="text-muted-foreground space-y-5 py-6 text-center">
      <MousePointerClick className="mx-auto size-8 opacity-50" />
      <p>Select a clip, a title or a sound on the timeline to change its settings.</p>
      <dl className="mx-auto grid w-fit grid-cols-[auto_auto] gap-x-3 gap-y-1.5 text-left text-xs">
        {KEYS.map(([key, what]) => (
          <div key={key} className="contents">
            <dt className="text-right"><kbd className="bg-muted rounded border px-1.5 py-0.5 font-mono">{key}</kbd></dt>
            <dd>{what}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

function ClipDetails({ project, timeline, editor, clip, item, set, onChange }: Shared & { clip: Clip; item: Item; set: (change: Partial<Clip>) => void; onChange: () => void }) {
  const first = timeline.clips[0].id === clip.id
  const others = versions(project.media, clip)
  const image = item.kind === "image"
  const edge = (which: "start" | "end") => (value: number) => {
    const { start, end } = trim(clip, which, (value - clip[which]) / clip.speed, item)
    set({ start, end })
  }
  return (
    <div className="space-y-5">
      <div>
        <p className="font-medium break-words">{item.name}</p>
        <Facts items={[`${seconds(lengthOf(clip))} on the timeline`, !!item.width && `${item.width} × ${item.height}`, !!item.fps && `${Number(item.fps.toFixed(2))} fps`]} />
      </div>
      {others.length > 1 && (
        <SelectField
          label="Version"
          hint="The original, and what was made of this part"
          value={clip.media}
          onChange={(id) => set(switchTo(project.media, clip, others.find((o) => o.id === id)!))}
          options={others.map((o) => ({ value: o.id, label: o.change ? `${o.change.prompt.slice(0, 60)} (${o.change.quality}${o.change.trial ? ", tried" : ""})` : "Original" }))}
        />
      )}
      {!image && (
        <Button type="button" variant="outline" className="w-full" onClick={onChange}>
          <WandSparkles /> Change it with words
        </Button>
      )}
      {image ? (
        <Num label="Seconds" min={SHORTEST} max={MOST_PICTURE_SECONDS} value={round(clip.end - clip.start)} onChange={(v) => set({ start: 0, end: v })} />
      ) : (
        <Row>
          <Num label="From (seconds)" min={0} max={clip.end - SHORTEST * clip.speed} value={clip.start} onChange={edge("start")} />
          <Num label="To (seconds)" min={clip.start + SHORTEST * clip.speed} max={item.duration} value={clip.end} onChange={edge("end")} />
        </Row>
      )}
      {!image && <Slide label="Speed" hint="0.5 takes twice as long. Voices keep their pitch" min={0.25} max={4} step={0.05} value={clip.speed} onChange={(speed) => set({ speed })} />}
      {item.audio && <Slide label="Volume" hint={clip.volume > 1 ? "Here it plays at 1 at most. In the finished video it is louder" : undefined} min={0} max={2} step={0.05} value={clip.volume} onChange={(volume) => set({ volume })} />}
      {!image && <SwitchField label="Smooth movement" hint="Makes up the frames that are missing, for slow motion and for changed clips. Only in the finished video, which takes much longer" checked={clip.smooth} onChange={(smooth) => set({ smooth })} />}
      <SelectField
        label={first ? "Beginning" : "Transition from the clip before"}
        value={first && clip.transition !== "cut" ? "black" : clip.transition}
        onChange={(v) => set({ transition: v as Transition })}
        options={first ? [TRANSITIONS[0], { value: "black", label: "Fade in from black" }] : TRANSITIONS}
      />
      {clip.transition !== "cut" && (
        <>
          <Slide label="Seconds" hint={first ? undefined : "At most half of either clip. They overlap in the meantime"} min={0.1} max={5} step={0.1} value={clip.seconds} onChange={(s) => set({ seconds: s })} />
          {!first && timeline.clips.length > 2 && (
            <Button type="button" variant="ghost" size="sm" onClick={() => editor.edit((t) => ({ ...t, clips: t.clips.map((c, i) => (i ? { ...c, transition: clip.transition, seconds: clip.seconds } : c)) }))}>
              Use it between all clips
            </Button>
          )}
        </>
      )}
    </div>
  )
}

function TitleDetails({ title, set }: { title: Title; set: (change: Partial<Title>) => void }) {
  return (
    <div className="space-y-5">
      <TextArea label="Text" value={title.text} maxLength={500} placeholder="What it says" onChange={(text) => set({ text })} />
      <Field label="Where">
        <Segmented aria-label="Where" value={title.position} onChange={(position) => set({ position })} options={[{ value: "top", label: "Top" }, { value: "middle", label: "Middle" }, { value: "bottom", label: "Bottom" }]} />
      </Field>
      <Field label="Behind the letters">
        <Segmented aria-label="Behind the letters" value={title.style} onChange={(style) => set({ style })} options={[{ value: "shadow", label: "Shadow" }, { value: "box", label: "Box" }, { value: "plain", label: "Nothing" }]} />
      </Field>
      <Slide label="Size" min={2} max={30} step={0.5} value={title.size} onChange={(size) => set({ size })} />
      <Field label="Colour">
        <input type="color" aria-label="Colour" className="h-9 w-16 cursor-pointer rounded-md border bg-transparent p-1" value={title.colour} onChange={(e) => set({ colour: e.target.value })} />
      </Field>
      <Row>
        <Num label="From (seconds)" min={0} max={DAY} value={title.at} onChange={(at) => set({ at })} />
        <Num label="For (seconds)" min={SHORTEST} max={3600} value={title.seconds} onChange={(s) => set({ seconds: s })} />
      </Row>
    </div>
  )
}

function SoundDetails({ sound, item, set }: { sound: Sound; item: Item; set: (change: Partial<Sound>) => void }) {
  const end = (value: number) => set({ end: shiftSound(sound, "end", value - sound.end, item.duration).end })
  return (
    <div className="space-y-5">
      <div>
        <p className="font-medium break-words">{item.name}</p>
        <Facts items={[`${seconds(sound.end - sound.start)} of ${seconds(item.duration)}`]} />
      </div>
      <Slide label="Volume" hint={sound.volume > 1 ? "Here it plays at 1 at most. In the finished video it is louder" : undefined} min={0} max={2} step={0.05} value={sound.volume} onChange={(volume) => set({ volume })} />
      <Row>
        <Slide label="Fade in" min={0} max={10} step={0.1} value={sound.fade_in} onChange={(fade_in) => set({ fade_in })} />
        <Slide label="Fade out" min={0} max={10} step={0.1} value={sound.fade_out} onChange={(fade_out) => set({ fade_out })} />
      </Row>
      <Num label="Begins at (seconds)" min={0} max={DAY} value={sound.at} onChange={(at) => set({ at })} />
      <Row>
        <Num label="From (seconds of the file)" min={0} max={sound.end - SHORTEST} value={sound.start} onChange={(start) => set({ start })} />
        <Num label="To" min={sound.start + SHORTEST} max={item.duration} value={sound.end} onChange={end} />
      </Row>
      <Hint>Sounds end with the last clip.</Hint>
    </div>
  )
}
