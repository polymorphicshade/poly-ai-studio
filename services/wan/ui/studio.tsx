import { Bookmark, Boxes, Library, PersonStanding } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { ask } from "@/components/dialogs"
import { Field, Hint, Notice, Row, Section, SeedField, Segmented, SelectField, SliderField, SwitchField, TextArea } from "@/components/fields"
import { ImageInput, usePastedImages } from "@/components/images"
import { ToolLayout } from "@/components/service"
import { Button } from "@/components/ui/button"
import { ClipInput, type Part, partFields, WHOLE } from "@/components/video"
import type { WorkspaceProps } from "@/components/workspaces"
import { attempt, form, message, send } from "@/lib/api"
import { useObjectUrl, useSettings } from "@/lib/hooks"
import { submitJob } from "@/lib/jobs"
import { API, type Job, type Motion, motionUrl, useData, type Value } from "./api"
import { JobList, type Use, useJobs } from "./jobs"
import { ModelsDialog } from "./models-dialog"
import { Motions } from "./motions"
import { clipFields, DEFAULTS, fields, fromJob } from "./settings"

type Source = { file: File } | { motion: Motion } | { job: Job }
const nameOf = (source: Source) => ("file" in source ? source.file.name : "motion" in source ? source.motion.name : "An earlier result")
const sourceFields = (source: Source) => ("file" in source ? { video: source.file } : "motion" in source ? { motion: source.motion.id } : { source_job: source.job.id })
const choices = (labels: Record<string, string>) => Object.entries(labels).map(([value, label]) => ({ value, label }))

export function Studio({ storageKey }: WorkspaceProps) {
  const { options, models, loras, reload } = useData()
  const [s, set] = useSettings(storageKey, DEFAULTS)
  const [character, setCharacter] = useState<File | null>(null)
  const [face, setFace] = useState<File | null>(null)
  const [ending, setEnding] = useState<File | null>(null)
  const [source, setSource] = useState<Source | null>(null)
  const [part, setPart] = useState<Part>(WHOLE)
  const [view, setView] = useState<"jobs" | "motions">("jobs")
  const [sending, setSending] = useState(false)
  const [error, setError] = useState("")
  const [modelsOpen, setModelsOpen] = useState(false)
  const shown = s.mode === "picture" ? "jobs" : view // a video from a picture has no motion to choose
  const jobs = useJobs()
  const file = useObjectUrl(source && "file" in source ? source.file : null)
  usePastedImages(([picture]) => setCharacter(picture))

  const replace = s.mode === "replace"
  const picture = s.mode === "picture"
  const [kept, limits, steps] = picture ? (["clip", options.image_to_video.options, options.image_to_video.steps] as const) : (["values", options.options, options.steps] as const)
  const value = <T extends Value>(name: string) => (s[kept][name] ?? limits[name].default) as T
  const change = (name: string) => (next: Value) => set((now) => ({ [kept]: { ...now[kept], [name]: next } }))
  const fast = value<boolean>("fast")
  const guidance = Number(value("guidance") ?? (fast ? 1 : 3.5))
  const url = source && ("file" in source ? file : "motion" in source ? motionUrl(source.motion) : source.job.videos[0]?.url)
  const take = (next: Source | null) => {
    setSource(next)
    setPart(WHOLE)
  }

  const slider = (name: string, label: string, step: number, extra: { hint?: string; fallback?: number } = {}) => {
    const { min = 0, max = 1, default: fallback, description } = limits[name]
    return <SliderField label={label} hint={extra.hint ?? description} value={(s[kept][name] as number | null | undefined) ?? null} fallback={extra.fallback ?? Number(fallback ?? min)} min={min} max={max} step={step} onChange={change(name)} />
  }
  const toggle = (name: string, label: string, hint?: string) => <SwitchField label={label} hint={hint} checked={value<boolean>(name)} onChange={change(name)} />
  const select = (name: string, label: string, labels: Record<string, string>, hint?: string) => <SelectField label={label} hint={hint} value={String(value(name))} onChange={change(name)} options={choices(labels)} />

  const makeFromPicture = async () => {
    if (!character) throw new Error("Add a picture")
    const { prompt, ...rest } = clipFields(s, options, value("transparent") !== "off", !!ending)
    await submitJob(`${API}/image-to-video`, form({ image: character, last_image: ending, prompt, ...rest }), { label: "Video", text: String(prompt ?? "") })
  }
  const makeFromMotion = async (path: "animate" | "motion") => {
    if (!source) throw new Error("Add the video with the motion, or choose one from the motions")
    if (!character && path === "animate") throw new Error("Add a picture of the character")
    const { prompt, negative_prompt, ...rest } = fields(s, options, !!face && path === "animate")
    const body = form({ image: character, ...sourceFields(source), ...partFields(part), ...rest, ...(path === "animate" && { prompt, negative_prompt, face }) })
    await submitJob(`${API}/${path}`, body, { label: path === "animate" ? "Video" : "Motion preview", text: path === "animate" ? String(prompt ?? "") : undefined })
  }
  const start = async (path: "animate" | "motion") => {
    if (sending) return
    setError("")
    setSending(true)
    try {
      await (picture ? makeFromPicture() : makeFromMotion(path))
      setView("jobs")
      await jobs.refresh()
    } catch (e) {
      setError(message(e))
    } finally {
      setSending(false)
    }
  }

  const keep = async (from: Source, used: Part = WHOLE) => {
    const name = await ask({ title: "Add to the motions", description: "Then you can use it with any character.", value: nameOf(from).replace(/\.\w+$/, ""), action: "Add" })
    if (name) await attempt(async () => {
      const { video, source_job } = sourceFields(from) as { video?: File; source_job?: string }
      const added = await send<Motion>("POST", `${API}/motions`, form({ name, video, source_job, ...partFields(used) }))
      await reload()
      toast.success(`"${added.name}" is in the motions`)
    })
  }
  const use: Use = {
    settings: (job) => {
      set(fromJob(job.params, options, job.kind))
      toast.success("The settings of that video are filled in")
    },
    seed: change("seed"),
    source: (job) => {
      if (picture) set({ mode: "animate" })
      take({ job })
    },
    motion: (job) => keep({ job }),
  }

  const speedAndSize = (
    <Row>
      <Field label="Speed" hint={fast ? `${steps.fast} steps, with the ${picture ? "Lightning" : "LightX2V"} LoRA` : picture ? `${steps.normal} steps: moves more, and takes about ten times as long` : `${steps.normal} steps: more exact, and three times slower`}>
        <Segmented aria-label="Speed" value={fast ? "fast" : "normal"} onChange={(next) => set((now) => ({ [kept]: { ...now[kept], fast: next === "fast", steps: null, ...(picture && { guidance: null }) } }))} options={[{ value: "fast", label: "Fast" }, { value: "normal", label: "Quality" }]} />
      </Field>
      <Field label="Size" hint={value("resolution") === "720p" ? "Sharper, and about three times slower" : "Good for trying things out"}>
        <Segmented aria-label="Size" value={value<string>("resolution")} onChange={change("resolution")} options={[{ value: "480p", label: "480p" }, { value: "720p", label: "720p" }]} />
      </Field>
    </Row>
  )
  const shape = <SelectField label="Shape" value={value<string>("aspect")} onChange={change("aspect")} options={(limits.aspect.choices ?? []).map((v) => ({ value: String(v), label: v === "auto" ? (replace ? "As the video" : "As the picture") : String(v) }))} />
  const seed = <SeedField value={(s[kept].seed as number | null | undefined) ?? null} onChange={change("seed")} />

  const settings = (
    <>
      <div className="space-y-2">
        <Segmented aria-label="Mode" value={s.mode} onChange={(mode) => set({ mode })} options={[{ value: "animate", label: "Animate" }, { value: "replace", label: "Replace" }, { value: "picture", label: "From a picture" }]} />
        <Hint>{picture ? "A picture and a sentence become a video of a few seconds. What is cut out, like a sprite, stays transparent." : replace ? "Your character takes the place of the person in the video. The rest of the video stays, and the light is matched." : "Your character moves like the person in the video, in its own picture."}</Hint>
      </div>
      {picture ? (
        <>
          <ImageInput label="Picture" hint={character ? undefined : "The video starts with it"} file={character} onChange={setCharacter} />
          <TextArea label="What happens" className="min-h-16" placeholder="The knight raises the sword and swings it twice. Fixed camera." hint="Who or what moves, and how. Say also what the camera does, or that it stays still." value={s.prompt} onChange={(prompt) => set({ prompt })} />
          <Row>
            {slider("seconds", "Seconds", 0.25, { hint: "At 16 frames per second. The model was trained with up to 5" })}
            {shape}
          </Row>
          {speedAndSize}
          <SwitchField label="Repeat without a jump" hint="It ends with the picture it starts with. For walk cycles, idle animations and backgrounds" checked={!ending && value<boolean>("loop")} disabled={!!ending} onChange={change("loop")} />
          {select("transparent", "Transparent", options.image_to_video.transparent, "With Wan-Alpha, which was made for that. Pictures with a transparent background work best")}
          {value("transparent") !== "off" && slider("margin", "Room around it", 0.01, { hint: "To move in, if the picture is transparent. More for jumps and long weapons" })}
          <ImageInput label="Last picture (optional)" hint={ending ? undefined : "If the video is to end with a certain picture"} file={ending} onChange={setEnding} />
          {seed}
        </>
      ) : (
        <>
          <ImageInput label="Character" hint={character ? undefined : "Works best from the front, with as much of the body as the motion needs"} file={character} onChange={setCharacter} />
          <ImageInput label="Face (optional)" hint={face ? "The video is made first, and then its face again from this picture, close up. That takes about twice as long." : "Keeps the face like this picture in every frame. Best is a sharp one of the face alone, in the style of the character"} file={face} onChange={setFace} />
          {face && (
            <>
              {select("face_area", "What is made again", options.face_areas)}
              {slider("face_share", "How close", 0.05)}
              {slider("face_margin", "Room around the face", 0.01)}
              {toggle("face_colour", "Match the colours", "Gives the new face the colours around it")}
            </>
          )}
          <ClipInput
            label="Motion"
            hint="A video of one person whose whole body can be seen, without cuts"
            action={
              <Button type="button" variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => setView("motions")}>
                <Library /> Choose from the motions
              </Button>
            }
            video={source && { url: url ?? undefined, name: nameOf(source) }}
            part={part}
            onPart={setPart}
            onFile={(picked) => take({ file: picked })}
            onRemove={() => take(null)}
            extra={
              source && !("motion" in source) && (
                <Button type="button" variant="outline" size="sm" onClick={() => keep(source, part)}>
                  <Bookmark /> Add to the motions
                </Button>
              )
            }
          />
          <TextArea label="Prompt (optional)" className="min-h-16" placeholder="A knight in silver armour is dancing in a castle hall" hint="What is seen, in a sentence. The picture and the video matter far more." value={s.prompt} onChange={(prompt) => set({ prompt })} />
          {speedAndSize}
          <Row>
            {shape}
            <SelectField
              label="Frames per second"
              value={String(s.values.fps ?? "")}
              onChange={(fps) => change("fps")(fps ? Number(fps) : null)}
              options={[{ value: "", label: "As the video, up to 30" }, { value: "30", label: "30" }, { value: "24", label: "24" }, { value: "16", label: "16: twice as fast" }]}
            />
          </Row>
          {seed}

          <Section title="Motion">
            {!replace && select("retarget", "Fit the motion to the character", options.retarget, "Body proportions suits characters that aren't built like the person in the video. As in the video keeps their size and place in the frame.")}
            {select("person", "Whom to follow", options.people, "If there are several people in the video")}
            {slider("smooth", "Smoothing", 0.05)}
            {toggle("hands", "Fingers", "Turn it off if the hands come out badly")}
            {toggle("expressions", "Facial expressions", "Off: the face only turns with the head")}
            {toggle("audio", "Keep the sound of the video")}
            {replace && (
              <>
                {select("mask_shape", "What is painted anew", options.masks, "The box has room for hair, wide clothes and bigger characters. Along the body keeps more of the background.")}
                {slider("mask_margin", "Room around the person", 0.01, { hint: "More for characters that are bigger than the person" })}
                {toggle("relight", "Match the light", "Gives the character the light of the video")}
                {value<boolean>("relight") && slider("relight_strength", "Strength of the light", 0.05, { hint: "" })}
              </>
            )}
          </Section>
        </>
      )}
      <Section title="LoRAs" note={Object.keys(s.loras).length ? `${Object.keys(s.loras).length} in use` : undefined}>
        {!loras.loras.length && <Hint>None found. Add LoRA files for Wan 2.1 or 2.2 (14B) with the file button at the top right, under Models.</Hint>}
        {picture && <Hint>LoRAs for image to video often come in pairs. Choose both: those with high or low in their name are used by the half of the model they belong to.</Hint>}
        {[...new Set([...loras.loras, ...Object.keys(s.loras)])].map((name) => {
          const { [name]: weight, ...others } = s.loras
          return (
            <div key={name} className="space-y-2">
              <SwitchField label={loras.loras.includes(name) ? name : `${name} (no longer in the folder)`} checked={weight !== undefined} onChange={(on) => set({ loras: on ? { ...s.loras, [name]: 1 } : others })} />
              {weight !== undefined && <SliderField label="Strength" value={weight} min={-2} max={2} step={0.05} onChange={(next) => set({ loras: { ...s.loras, [name]: next ?? 1 } })} />}
            </div>
          )
        })}
        <Button type="button" variant="outline" size="sm" className="justify-self-start" onClick={() => attempt(reload)}>
          Look for new files
        </Button>
      </Section>
      <Section title="Model and sampling">
        <SelectField
          label="Model"
          value={s.variant}
          onChange={(variant) => set({ variant })}
          options={[{ value: "", label: `Default (${models.variants.find((v) => v.name === models.default)?.label ?? models.default})` }, ...models.variants.map((v) => ({ value: v.name, label: (picture ? v.image_to_video : v).downloaded ? v.label : `${v.label} (downloads ${(picture ? v.image_to_video : v).approx_download_gb} GB)` }))]}
          action={
            <Button type="button" variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => setModelsOpen(true)}>
              <Boxes /> All models
            </Button>
          }
        />
        {slider("steps", "Steps", 1, { fallback: fast ? steps.fast : steps.normal, hint: fast ? "4 to 8 in fast mode" : "20 is enough for most" })}
        {fast && slider("fast_strength", "Strength of the fast mode's LoRA", 0.05, { hint: "Lower it if the movement gets stiff" })}
        {slider("guidance", "Guidance", 0.1, { fallback: guidance })}
        {guidance > 1 && <TextArea label="Negative prompt" hint="Empty: Wan's own" value={s.negative_prompt} onChange={(negative_prompt) => set({ negative_prompt })} />}
        {slider("shift", "Shift", 0.1)}
        {select("sampler", "Sampler", options.samplers)}
        {!picture && slider("segment_frames", "Frames per part", 4, { hint: "Longer videos are made in parts of this many frames. Fewer need less GPU memory; the model was trained with 77." })}
        {!picture && (
          <Field label="Frames taken over from the part before" hint="5 follows fast movements better where the parts meet">
            <Segmented aria-label="Frames taken over from the part before" value={String(value("context_frames"))} onChange={(n) => change("context_frames")(Number(n))} options={[{ value: "1", label: "1" }, { value: "5", label: "5" }]} />
          </Field>
        )}
      </Section>
    </>
  )

  return (
    <>
      <ToolLayout
        settings={settings}
        onSubmit={() => start("animate")}
        actions={
          <>
            <Notice>{error}</Notice>
            <div className="flex flex-wrap items-center gap-2">
              <Button type="submit" disabled={sending} title="Ctrl+Enter">
                {picture ? "Make the video" : replace ? "Replace" : "Animate"}
              </Button>
              {!picture && (
                <Button type="button" variant="outline" disabled={sending} title="Shows in a moment how the motion fits, before the long part" onClick={() => start("motion")}>
                  <PersonStanding /> Check the motion
                </Button>
              )}
            </div>
          </>
        }
        results={
          <div className="mx-auto max-w-4xl space-y-3">
            <Segmented aria-label="View" className="w-fit" value={shown} onChange={setView} options={[{ value: "jobs", label: "Videos" }, { value: "motions", label: "Motions", disabled: picture }]} />
            {shown === "jobs" ? <JobList {...jobs} use={use} /> : <Motions current={source && "motion" in source ? source.motion.id : undefined} onUse={(motion) => take({ motion })} />}
          </div>
        }
      />
      <ModelsDialog open={modelsOpen} onOpenChange={setModelsOpen} />
    </>
  )
}
