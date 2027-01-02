import { type Models as PictureModels } from "@services/qwen-image/ui/api"
import { Film, Loader2, PersonStanding, ScanFace, Square, X } from "lucide-react"
import { useEffect, useState } from "react"
import { confirm } from "@/components/dialogs"
import { Field, Hint, Notice, NumberField, Row, Section, SeedField, Segmented, SelectField, SliderField, SwitchField, TextArea, TextField } from "@/components/fields"
import { FileArea, Picture, useDrop, usePastedImages } from "@/components/images"
import { Empty, ToolLayout, useGpuWait } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Progress } from "@/components/ui/progress"
import { ClipInput, type Part, WHOLE } from "@/components/video"
import { attempt, form, getJson } from "@/lib/api"
import { plural, seconds } from "@/lib/format"
import { API, avatarUrl, doing, faceUrl, motionUrl, type Project, type Settings, type Stage } from "./api"
import { Frames, Strip, TakeFrames } from "./frames"
import { type Act, useProject } from "./project"
import { Skeleton, SkeletonEditor, type Subject } from "./skeleton"
import { Videos } from "./videos"

const NEEDS: Record<string, string> = { "qwen-image": "Qwen Image", framepack: "Framepack" }

/** Loaded once. Without an answer, there is nothing to say about it. */
function useOnce<T>(path: string): T | null {
  const [value, setValue] = useState<T | null>(null)
  useEffect(() => {
    getJson<T>(path).then(setValue, () => {})
  }, [path])
  return value
}

export function Studio({ id, picker, onChange }: { id: string; picker: React.ReactNode; onChange: () => void }) {
  const { project, change, act, busy } = useProject(id, onChange)
  const [part, setPart] = useState<Part>(WHOLE)
  const [sending, setSending] = useState<string | null>(null) // the name of a video on its way
  const [editing, setEditing] = useState<Subject | null>(null)
  const needs = useOnce<Record<string, boolean>>(`${API}/needs`)
  const models = useOnce<PictureModels>("/api/qwen-image/models")
  const setAvatar = (image: File) => void attempt(() => act("PUT", "/avatar", form({ image })))
  usePastedImages(([picture]) => !busy && setAvatar(picture))
  if (!project) return <Loader2 className="text-muted-foreground m-auto mt-20 size-6 animate-spin" />

  const { settings: s, motion, frames, run } = project
  const missing = Object.keys(NEEDS).filter((n) => needs?.[n] === false).map((n) => NEEDS[n])
  const set = <K extends keyof Settings>(name: K) => (value: Settings[K]) => change({ [name]: value })
  const start = (until: Stage) => attempt(() => act("POST", "/run", { until }))
  const again = async () => {
    if (await confirm({ title: "Make all key pictures again?", description: "The ones there are now are replaced, except those you added yourself.", action: "Make them again" })) await attempt(() => act("POST", "/run", { until: "pictures", again: true }))
  }
  const setMotion = async (file: File) => {
    if (frames.some((f) => f.picture) && !(await confirm({ title: "Use another video?", description: "The key frames and their pictures are deleted.", action: "Use it", destructive: true }))) return
    setSending(file.name)
    if (await attempt(() => act("PUT", "/motion", form({ file })))) setPart(WHOLE)
    setSending(null)
  }
  const stale = frames.filter((f) => !f.picture || f.picture.stale).length

  const settings = (
    <>
      {picker}
      {missing.length > 0 && <Notice tone="warning">{`${missing.join(" and ")} ${missing.length > 1 ? "are" : "is"} not running. This page needs ${missing.length > 1 ? "them" : "it"}.`}</Notice>}
      <AvatarInput project={project} act={act} busy={busy} onFile={setAvatar} onEdit={setEditing} />
      <FaceInput project={project} act={act} busy={busy} />
      {project.face && (
        <>
          <SwitchField label="A step of its own for the face" hint="Each key picture gets the face after it is drawn, which is more exact and takes longer. Off: the face is only shown while the picture is drawn" checked={s.face_again} onChange={set("face_again")} />
          {s.face_again && <SwitchField label="The hair too" hint="Off: the hair of the character's picture" checked={s.face_hair} onChange={set("face_hair")} />}
          <SwitchField label="Show it to Framepack too" hint="For the frames between the key pictures, if the face changes there" checked={s.face_video} onChange={set("face_video")} />
        </>
      )}
      {sending ? (
        <Field label="Motion">
          <p className="text-muted-foreground flex items-center justify-center gap-2 rounded-lg border border-dashed p-6 text-xs">
            <Loader2 className="size-4 animate-spin" /> Reading {sending}
          </p>
        </Field>
      ) : (
        <ClipInput
          label="Motion"
          hint="A video of the movement, such as an animation of a game character. One figure whose whole body can be seen is best"
          action={motion && !busy && <ReplaceButton accept="video/*,.mkv" onFile={setMotion}>Another video</ReplaceButton>}
          video={motion && { url: motionUrl(project), name: motion.name }}
          part={part}
          onPart={setPart}
          onFile={(file) => !busy && void setMotion(file)}
          extra={(now) => <TakeFrames project={project} act={act} busy={busy} start={part.from} end={part.to} now={now} />}
        />
      )}
      <SwitchField label="Loop" hint="Ends where it starts, for movements that are repeated, such as a walk" checked={s.loop} onChange={set("loop")} />
      <TextArea label="What happens (optional)" className="min-h-16" placeholder="The knight swings the sword from right to left" hint="For the video. The key pictures say most." value={s.prompt} onChange={set("prompt")} />
      <SeedField value={s.seed} onChange={set("seed")} hint="Empty: the project keeps its own for the key pictures, and each video gets a new one" />

      <Section title="Motion">
        <SelectField label="Fit the motion to the character" hint="Body proportions suits characters that aren't built like the figure in the video" value={s.retarget} onChange={(v) => change({ retarget: v as Settings["retarget"] })} options={[{ value: "bones", label: "Body proportions" }, { value: "fit", label: "Size and position" }, { value: "off", label: "As in the video" }]} />
        {s.retarget !== "off" && <SwitchField label="Keep the figure in the picture" hint="Makes the character smaller if a pose needs more room" checked={s.keep_inside} onChange={set("keep_inside")} />}
        <SwitchField label="Fingers" hint="Turn it off if the hands come out badly" checked={s.hands} onChange={set("hands")} />
        <SwitchField label="Expression" hint="Follows the face too. The character can get the face shape of the figure in the video" checked={s.face} onChange={set("face")} />
      </Section>
      <Section title="Key pictures" note="Qwen Image">
        <TextArea label="Description (optional)" className="min-h-16" placeholder="A knight in silver armour with a red cape" hint="Helps with details that get lost" value={s.description} onChange={set("description")} />
        <SelectField label="Background" value={s.background} onChange={(v) => change({ background: v as Settings["background"] })} options={[{ value: "avatar", label: "As in the character's picture" }, { value: "plain", label: "One colour, for sprites" }, { value: "described", label: "Something else" }]} />
        {s.background !== "avatar" && <TextField label={s.background === "plain" ? "Colour" : "The place"} placeholder={s.background === "plain" ? "light grey" : "A castle hall at night"} value={s.background_text} onChange={set("background_text")} />}
        <Row>
          <SelectField label="Shape" value={s.aspect} onChange={(v) => change({ aspect: v as Settings["aspect"] })} options={[{ value: "avatar", label: "As the character's" }, { value: "video", label: "As the video" }, ...["16:9", "9:16", "4:3", "3:4", "1:1"].map((v) => ({ value: v, label: v }))]} />
          <SelectField label="Size" value={String(s.picture_size)} onChange={(v) => change({ picture_size: Number(v) as Settings["picture_size"] })} options={[{ value: "768", label: "Small, fast" }, { value: "1024", label: "Normal" }, { value: "1328", label: "Large" }]} />
        </Row>
        <SliderField label="Follow the skeleton" hint="Lower if the character changes its build, higher if the pose isn't met" value={s.strength} fallback={0.8} min={0} max={1.5} step={0.05} onChange={(v) => change({ strength: v ?? 0.8 })} />
        <SwitchField label="Same scene in all pictures" hint="Shows the first key picture to the others, so that background, light and clothes stay the same" checked={s.consistent} onChange={set("consistent")} />
        {models && <SelectField label="Model" value={s.picture_model} onChange={set("picture_model")} options={[{ value: "", label: "Default" }, ...models.variants.map((v) => ({ value: v.name, label: v.name }))]} />}
        <Row>
          <NumberField label="Steps" integer min={1} max={100} placeholder="Default" value={s.picture_steps} onChange={set("picture_steps")} />
          <NumberField label="Guidance (CFG)" min={1} max={10} value={s.picture_cfg} onChange={(v) => change({ picture_cfg: v ?? 1 })} />
        </Row>
        {s.picture_cfg > 1 && <TextArea label="Negative prompt" className="min-h-16" placeholder="extra limbs, blurry" value={s.negative_prompt} onChange={set("negative_prompt")} />}
      </Section>
      <Section title="Video" note="Framepack">
        <Field label="Timing" hint={s.timing === "video" ? "The poses follow each other as fast as in the video" : "All parts between two poses are equally long"}>
          <Segmented aria-label="Timing" value={s.timing} onChange={set("timing")} options={[{ value: "video", label: "As in the video" }, { value: "even", label: "Even" }]} />
        </Field>
        {s.timing === "video" ? (
          <SliderField label="Speed" value={s.speed} fallback={1} min={0.25} max={4} step={0.05} onChange={(v) => change({ speed: v ?? 1 })} />
        ) : (
          <SliderField label="Seconds between two poses" value={s.part_seconds} fallback={1.2} min={1.2} max={12} step={1.2} onChange={(v) => change({ part_seconds: v ?? 1.2 })} />
        )}
        <SliderField label="Size" hint="The average of width and height. Smaller is faster" value={s.video_size} fallback={640} min={256} max={768} step={32} onChange={(v) => change({ video_size: v ?? 640 })} />
        <SliderField label="Hold on to the key pictures" hint="Lower for softer movements that pass them less exactly" value={s.hold} fallback={1} min={0.05} max={1} step={0.05} onChange={(v) => change({ hold: v ?? 1 })} />
        <SwitchField label="Join the parts smoothly" hint="Each part starts from the last frame of the one before. Off: from the key picture itself, which can make a small jump" checked={s.chain} onChange={set("chain")} />
        <Row>
          <SelectField label="Extra frames" hint="Smoother, computed from those there are" value={s.interpolation} onChange={(v) => change({ interpolation: v as Settings["interpolation"] })} options={[{ value: "none", label: "None" }, { value: "2x", label: "2x" }, { value: "4x", label: "4x" }]} />
          <NumberField label="Steps" integer min={1} max={100} placeholder="Default" value={s.video_steps} onChange={set("video_steps")} />
        </Row>
      </Section>
    </>
  )

  const actions = (
    <>
      <Notice>{!busy && run.error}</Notice>
      <div className="flex flex-wrap items-center gap-2">
        {busy ? (
          <Button type="button" variant="destructive" onClick={() => attempt(() => act("POST", "/stop"))}>
            <Square /> Stop
          </Button>
        ) : (
          <>
            <Button type="submit" title="Ctrl+Enter">
              Make the video
            </Button>
            <Button type="button" variant="outline" title="Shows quickly how the motion fits" disabled={!frames.length} onClick={() => start("poses")}>
              <PersonStanding /> Only the skeletons
            </Button>
            <Button type="button" variant="outline" disabled={!frames.length} title="To look at them before the video, which takes longest" onClick={() => (stale ? start("pictures") : again())}>
              {stale || !frames.length ? "Only the key pictures" : "Key pictures again"}
            </Button>
          </>
        )}
      </div>
      {!busy && frames.length > 1 && project.timing && <Hint>{`${stale ? `Makes ${plural(stale, "key picture")}, then a` : "A"} video of ${seconds(project.timing.length)}${project.timing.speed > 1 ? `. It is made ${project.timing.speed.toFixed(1)} times slower and then sped up` : ""}.`}</Hint>}
    </>
  )

  return (
    <>
      <ToolLayout
        resultsName="Steps and videos"
        settings={settings}
        onSubmit={() => !busy && void start("video")}
        actions={actions}
        results={
          <div className="space-y-6">
            {busy && <Working project={project} />}
            {project.avatar && motion && frames.some((f) => f.looked) && !project.fitted && s.retarget !== "off" && (
              <Notice tone="warning">No body was found in the character's picture, so the motion can't be fitted to it and is used as it is in the video. Show the joints yourself with the Skeleton button under the character.</Notice>
            )}
            {motion ? (
              <>
                <Strip project={project} act={act} busy={busy} />
                <Videos project={project} act={act} onSeed={set("seed")} />
                <Frames project={project} act={act} busy={busy} onEdit={setEditing} />
              </>
            ) : (
              <Empty icon={Film}>Add a picture of a character and a video with a motion. A few key frames are taken from the video, the character is drawn in each of their poses, and a video is made that goes through all of them.</Empty>
            )}
          </div>
        }
      />
      <SkeletonEditor subject={editing} onClose={() => setEditing(null)} />
    </>
  )
}

function Working({ project: { run, frames } }: { project: Project }) {
  const wait = useGpuWait()
  const { step, total } = run.progress
  return (
    <div className="bg-card space-y-2 rounded-lg border p-3" aria-live="polite">
      <p className="flex items-center gap-2 font-medium">
        <Loader2 className="text-primary size-4 animate-spin" /> {doing(run, frames)}
      </p>
      {total > 0 && <Progress value={(100 * step) / total} />}
      <p className="text-muted-foreground text-xs">
        {run.message || wait || "This goes on when you close the page"}
        {total > 0 && ` · ${step} of ${total}`}
      </p>
      {run.stage === "video" && run.preview && <img src={run.preview} alt="Preview of the video" className="mx-auto max-h-[40vh] rounded-md" />}
    </div>
  )
}

function ReplaceButton({ accept, onFile, children }: { accept: string; onFile: (file: File) => void; children: React.ReactNode }) {
  return (
    <Button type="button" variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => {
      const input = Object.assign(document.createElement("input"), { type: "file", accept })
      input.onchange = () => input.files?.[0] && onFile(input.files[0])
      input.click()
    }}>
      {children}
    </Button>
  )
}

function FaceInput({ project, act, busy }: { project: Project; act: Act; busy: boolean }) {
  const set = (image: File) => !busy && void attempt(() => act("PUT", "/face", form({ image })))
  const { over, props } = useDrop(([file]) => set(file))
  const hint = "The same face in all pictures. Best is a sharp picture of the face alone, in the style of the character"
  if (!project.face) {
    return (
      <Field label="Face (optional)" hint={hint}>
        <FileArea label="Face" onFiles={([file]) => set(file)}>
          <ScanFace className="size-5" /> Drop a picture or click to choose one
        </FileArea>
      </Field>
    )
  }
  return (
    <Field label="Face" action={!busy && <ReplaceButton accept="image/*" onFile={set}>Another picture</ReplaceButton>}>
      <div className={`flex items-center gap-3 rounded-lg border p-2 ${over ? "border-primary" : ""}`} {...props}>
        <Picture src={faceUrl(project)} alt="The face" imgClassName="max-h-28" />
        <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => attempt(() => act("DELETE", "/face"))}>
          <X /> Remove
        </Button>
      </div>
    </Field>
  )
}

function AvatarInput({ project, act, busy, onFile, onEdit }: { project: Project; act: Act; busy: boolean; onFile: (file: File) => void; onEdit: (subject: Subject) => void }) {
  const { avatar } = project
  const { over, props } = useDrop(([file]) => !busy && onFile(file))
  const [shown, setShown] = useState(false)
  if (!avatar) {
    return (
      <Field label="Character" hint="Best from the front, with the whole body in it. The key pictures show no more than you give them to know">
        <FileArea label="Character" onFiles={([file]) => onFile(file)}>
          <PersonStanding className="size-5" /> Drop a picture or click to choose one
        </FileArea>
      </Field>
    )
  }
  const edit = () => onEdit({
    title: "Skeleton of the character",
    description: "The motion is fitted to it. Put the joints where the body has them, also if the picture is a drawing or a creature.",
    size: avatar,
    person: avatar.pose,
    edited: avatar.edited,
    behind: avatarUrl(project),
    save: (person) => act("PUT", "/avatar/pose", person),
    reset: () => act("DELETE", "/avatar/pose"),
  })
  return (
    <Field label="Character" action={!busy && <ReplaceButton accept="image/*" onFile={onFile}>Another picture</ReplaceButton>}>
      <div className={`overflow-hidden rounded-lg border ${over ? "border-primary" : ""}`} {...props}>
        <div className="relative mx-auto w-fit">
          <Picture src={avatarUrl(project)} alt="The character" imgClassName="max-h-64" />
          {shown && avatar.pose && <Skeleton person={avatar.pose} size={avatar} className="pointer-events-none absolute inset-0 size-full opacity-80" />}
        </div>
        <div className="flex flex-wrap items-center gap-2 border-t p-2">
          <Button type="button" variant="outline" size="sm" onClick={edit}>
            <PersonStanding /> Skeleton
          </Button>
          {avatar.pose && (
            <Button type="button" variant="ghost" size="sm" aria-pressed={shown} onClick={() => setShown(!shown)}>
              {shown ? "Hide it" : "Show it"}
            </Button>
          )}
          <span className="text-muted-foreground text-xs">{avatar.edited ? "Set by hand" : avatar.pose ? "Found in the picture" : avatar.looked ? "No body was found: set it by hand" : "Is looked for when the work starts"}</span>
        </div>
      </div>
    </Field>
  )
}
