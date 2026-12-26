import { History, Loader2, ScanText, Settings2, Sparkles } from "lucide-react"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { Field, Hint, Notice, NumberField, Row, Section, SeedField, Segmented, SelectField, SliderField, SwitchField, TextArea } from "@/components/fields"
import { ImageInput, ImageList, usePastedImages } from "@/components/images"
import { ToolLayout } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { fetchFile } from "@/components/video"
import type { WorkspaceProps } from "@/components/workspaces"
import { attempt, form, getJson, message, send } from "@/lib/api"
import { title } from "@/lib/format"
import { readStored, useSettings } from "@/lib/hooks"
import { submitJob } from "@/lib/jobs"
import { API, isOver, type LastState, type State, useData, type Video } from "./api"
import { Frames } from "./frames"
import { JobList, useJobs } from "./jobs"
import { Loras } from "./loras"
import { Outputs } from "./outputs"
import { Axes } from "./plot"
import { PresetBar } from "./presets"
import { newStep, Steps } from "./process"
import { apply, axisValues, choicesOf, countParts, DEFAULTS, fromState, generationType, type Num, operations, optionsOf, type Settings, type Step } from "./settings"
import { SettingsDialog } from "./settings-dialog"
import { SizeHint } from "./size"
import type { Use } from "./use"
import { sourcesOf, VideoInput, VideoList } from "./video-input"

const MODES: { id: Settings["mode"]; label: string; hint: string; run: string }[] = [
  { id: "generate", label: "Generate", run: "Generate", hint: "Makes a video from an image and a prompt, or from the prompt alone. An end frame sets where it goes." },
  { id: "extend", label: "Extend", run: "Extend", hint: "Continues a video, optionally towards an end frame." },
  { id: "sequence", label: "Sequence", run: "Generate", hint: "One video through several images, with a generated part between each two of them." },
  { id: "randomize", label: "Randomize", run: "Generate", hint: "One long video that wanders between pictures of a character in different poses, in a random order." },
  { id: "batch", label: "Batch", run: "Generate all", hint: "One video for each image, all with the same settings." },
  { id: "plot", label: "Compare", run: "Generate all", hint: "The same video with other settings each time, side by side in one video: an XY plot." },
  { id: "process", label: "Process", run: "Start", hint: "Upscales, smooths, colours, loops or converts videos, in any order." },
  { id: "join", label: "Join", run: "Join", hint: "Puts videos one after another." },
  { id: "frames", label: "Frames", run: "Take it apart", hint: "Makes a picture of every frame, to keep one, or to delete the bad ones and make a video of the rest." },
]
const MAKES = ["generate", "extend", "sequence", "randomize", "batch", "plot"]
const sourceOf = (video: Video) => ("file" in video ? { video: video.file } : { source_job: video.job })
type View = "jobs" | "outputs" | "frames"

export function Studio({ storageKey }: WorkspaceProps) {
  const { options: { options: limits, latent_types, caches, sequence, randomize, postprocess, plot }, settings: general } = useData()
  const [isNew] = useState(() => readStored(storageKey, null) === null)
  const [s, set] = useSettings(storageKey, DEFAULTS)
  const [start, setStart] = useState<File | null>(null)
  const [end, setEnd] = useState<File | null>(null)
  const [face, setFace] = useState<File | null>(null)
  const [images, setImages] = useState<File[]>([]) // of a sequence, a randomized video or a batch
  const [video, setVideo] = useState<Video | null>(null) // to extend or take apart
  const [toProcess, setToProcess] = useState<Video[]>([])
  const [toJoin, setToJoin] = useState<Video[]>([])
  const [firstSteps] = useState<Step[]>(() => [newStep("upscale", postprocess)])
  const [working, setWorking] = useState("")
  const [error, setError] = useState("")
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [view, setView] = useState<View>("jobs")
  const [frameSet, setFrameSet] = useState("")
  const jobs = useJobs()
  const finished = jobs.jobs?.filter(isOver).map((j) => j.id).join() ?? "" // changes when there may be new files

  // A new workspace starts with the type and preset chosen in the settings.
  useEffect(() => {
    const type = general.startup_model_type?.value
    const preset = general.startup_preset_name?.value
    if (!isNew || !type) return
    set(choicesOf(String(type)))
    if (preset) attempt(async () => {
      const options = await getJson<Record<string, unknown>>(`${API}/presets/${encodeURIComponent(String(type))}/${encodeURIComponent(String(preset))}`)
      set((now) => apply(now, options))
    })
    // Only once, however often the settings change later.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const { mode } = s
  const info = MODES.find((m) => m.id === mode)!
  const makes = MAKES.includes(mode)
  const inParts = mode === "sequence" || mode === "randomize"
  const f1 = s.model === "f1" && !inParts
  const steps = s.steps ?? firstSteps
  const axes = mode === "plot" ? s.axes : []
  const changes = (axis: string) => axes.some((a) => a.axis === axis)
  const takesEnd = (mode === "generate" || mode === "extend" || mode === "plot") && (!f1 || axes.some((a) => a.axis === "model" && a.values.includes("original")))
  const fromImage = mode === "generate" || mode === "plot"
  const type = generationType(s, takesEnd && !!end)
  const number = (key: Num) => s.numbers[key] ?? null
  const setNumber = (key: Num) => (value: number | null) => set((now) => ({ numbers: { ...now.numbers, [key]: value } }))
  const segments = Array.from({ length: Math.max(0, images.length - 1) }, (_, i) => s.segments[i] ?? { prompt: "", seconds: null })
  const setSegment = (at: number, patch: Partial<Settings["segments"][number]>) => set({ segments: segments.map((x, i) => (i === at ? { ...x, ...patch } : x)) })
  const setRandom = (patch: Partial<Settings["randomize"]>) => set({ randomize: { ...s.randomize, ...patch } })
  const random = (key: "total_seconds" | "min_seconds" | "max_seconds") => s.randomize[key] ?? randomize[key].default
  const setAxes = (axes: Settings["axes"]) => set({ axes })

  usePastedImages((files) => {
    if (inParts || mode === "batch") setImages((now) => [...now, ...files])
    else if (fromImage && !start) setStart(files[0])
    else if (takesEnd) setEnd(files[0])
    else if (fromImage) setStart(files[0])
  })

  /** Something that keeps its button busy, and says what went wrong in a message. */
  const during = async (what: string, work: () => Promise<unknown>) => {
    setWorking(what)
    await attempt(work)
    setWorking("")
  }
  const enhance = () => during("enhance", async () => {
    const { prompt } = await send<{ prompt: string }>("POST", `${API}/enhance`, form({ prompt: s.prompt }))
    set({ prompt })
  })
  const describe = () => during("describe", async () => {
    const { prompt } = await send<{ prompt: string }>("POST", `${API}/caption`, form({ image: fromImage ? start : images[0] }))
    set({ prompt })
  })
  const takeState = (state: State) => set((now) => fromState(now, state))
  const restore = () => during("restore", async () => {
    const last = await getJson<LastState>(`${API}/last-state`)
    const files = Object.fromEntries(await Promise.all(Object.entries(last.files).flatMap(([name, url]) => (url ? [fetchFile(url, name).then((file) => [name, file] as const)] : []))))
    set((now) => fromState(now, last))
    setStart(files.input_image ?? null)
    setEnd(files.end_frame_image ?? null)
    setFace(files.face_image ?? null)
    if (files.input_video) setVideo({ file: files.input_video })
    // Of a sequence, a randomized video or a batch, by their number: sequence_image_1, sequence_image_2 ...
    const several = Object.keys(files).filter((name) => /^(sequence|batch)_image_\d+$/.test(name))
    const place = (name: string) => Number(name.split("_")[2])
    if (several.length) setImages(several.sort((a, b) => place(a) - place(b)).map((name) => files[name]))
    toast.success("Your last settings are back")
  })

  const makeRequest = async (): Promise<[path: string, fields: Record<string, unknown>]> => {
    const need = <T,>(value: T | null | undefined | "", what: string): T => {
      if (!value) throw new Error(what)
      return value
    }
    if (mode === "process") {
      if (!steps.length) throw new Error("Add a step: what should be done with the video?")
      if (!toProcess.length) throw new Error("Add a video")
      return ["postprocess", { ...(await sourcesOf(toProcess)), operations: operations(steps) }]
    }
    if (mode === "join") {
      if (toJoin.length < 2) throw new Error("Add at least 2 videos")
      return ["join", await sourcesOf(toJoin)]
    }
    if (mode === "frames") return ["frames", { ...sourceOf(need(video, "Add a video")), every: s.every ?? 1 }]
    const common = { ...optionsOf(s), ...(face ? { face, face_hold: s.face_hold } : { face_strength: undefined }), remember: true }
    const several = mode === "sequence" && segments.length > 0 && segments.every((x) => x.prompt.trim())
    if (!several) need(s.prompt.trim(), "Write a prompt")
    const endFrame = takesEnd && end ? { end_frame: end } : { end_frame_strength: undefined }
    if (mode === "generate") return ["generate", { ...common, ...endFrame, model: s.model, image: start, latent_type: start ? undefined : s.latent_type, count: s.count ?? 1, random_seeds: s.random_seeds }]
    if (mode === "plot") {
      if (!axes.length) throw new Error("Choose what changes from video to video")
      const [x, y, z] = axes.map((a) => ({ axis: a.axis, values: axisValues(a, plot.axes) }))
      return ["plot", { ...common, ...endFrame, model: s.model, image: start, latent_type: start ? undefined : s.latent_type, x, y, z }]
    }
    if (mode === "extend") return ["extend", { ...common, ...endFrame, ...sourceOf(need(video, "Add the video to continue")), model: s.model, combine_with_source: s.combine_with_source }]
    if (mode === "batch") {
      if (!images.length) throw new Error("Add an image for each video")
      return ["batch", { ...common, model: s.model, images, random_seeds: s.random_seeds, end_frame_strength: undefined }]
    }
    if (mode === "randomize") {
      if (images.length < randomize.min_images) throw new Error(`Add at least ${randomize.min_images} images`)
      const { prompts, ...how } = s.randomize
      return ["randomize", { ...common, ...how, images, prompts: images.map((_, i) => prompts[i] ?? ""), count: s.count ?? 1, random_seeds: s.random_seeds, seconds: undefined }]
    }
    if (images.length < sequence.min_images) throw new Error(`Add at least ${sequence.min_images} images`)
    const length = s.numbers.seconds ?? limits.seconds.default
    return ["sequence", { ...common, images, prompts: segments.map((x) => x.prompt), segment_seconds: segments.map((x) => x.seconds ?? length), chain: s.chain }]
  }

  const submit = async () => {
    if (working) return
    setError("")
    try {
      setWorking("send")
      const [path, fields] = await makeRequest()
      await submitJob(`${API}/${path}`, form(fields), { label: title(path), text: s.prompt })
      setView("jobs")
      await jobs.refresh()
    } catch (e) {
      setError(message(e))
    } finally {
      setWorking("")
    }
  }

  const slider = (key: Num, label: string, step = 1) => {
    const { default: fallback, min, max, description } = limits[key]
    return <SliderField key={key} label={label} hint={description} value={number(key)} fallback={fallback} min={min} max={max} step={step} onChange={setNumber(key)} />
  }

  const inputs = (
    <>
      {makes && !inParts && !changes("model") && (
        <Field label="Model" hint={f1 ? "F1 only works forwards, and usually moves more" : "The original works towards an end, so it can take an end frame, and it drifts less"}>
          <Segmented aria-label="Model" value={s.model} onChange={(model) => set({ model })} options={[{ value: "original", label: "Original" }, { value: "f1", label: "F1" }]} />
        </Field>
      )}
      {fromImage && <ImageInput label="Start image" hint={start ? undefined : "Without one, the video is made from the prompt alone"} file={start} onChange={setStart} />}
      {fromImage && !start && !changes("latent_type") && <SelectField label="Start from" value={s.latent_type} onChange={(latent_type) => set({ latent_type })} options={latent_types.map((v) => ({ value: v, label: title(v) }))} />}
      {(mode === "extend" || mode === "frames") && <VideoInput label={mode === "extend" ? "Video to continue" : "Video"} video={video} onChange={setVideo} />}
      {mode === "frames" && <NumberField label="Keep every … frame" hint="1: all of them, 2: every second one" integer min={1} max={1000} placeholder="1" value={s.every} onChange={(every) => set({ every })} />}
      {mode === "extend" && (
        <>
          <SwitchField label="Join the result onto the video" checked={s.combine_with_source} onChange={(combine_with_source) => set({ combine_with_source })} />
          {slider("context_frames", "Frames to look back at")}
        </>
      )}
      {takesEnd && (
        <>
          <ImageInput label="End frame (optional)" file={end} onChange={setEnd} />
          {end && !changes("end_frame_strength") && slider("end_frame_strength", "Strength of the end frame", 0.05)}
        </>
      )}
      {mode === "batch" && <ImageList label="Start images" hint="One video for each" files={images} onChange={setImages} max={100} />}
      {mode === "sequence" && (
        <>
          <ImageList label="Images, in order" files={images} onChange={setImages} max={sequence.max_images} />
          {segments.map((x, i) => (
            // biome-ignore lint: they go by their place
            <Field key={i} label={`From image ${i + 1} to ${i + 2}`}>
              <div className="flex gap-2">
                <Input aria-label={`Prompt from image ${i + 1} to ${i + 2}`} placeholder="What happens? Empty: the prompt below" value={x.prompt} onChange={(e) => setSegment(i, { prompt: e.target.value })} />
                <NumberField aria-label="Seconds" className="w-24 shrink-0" min={limits.seconds.min} max={limits.seconds.max} placeholder={`${s.numbers.seconds ?? limits.seconds.default} s`} value={x.seconds} onChange={(seconds) => setSegment(i, { seconds })} />
              </div>
            </Field>
          ))}
          <SwitchField label="Continue from the last frame made" hint="No jump between the parts. Off: every part starts exactly on its image" checked={s.chain} onChange={(chain) => set({ chain })} />
          {slider("end_frame_strength", "Strength of the next image", 0.05)}
        </>
      )}
      {mode === "randomize" && (
        <>
          <ImageList label="Poses" hint="The same character in the same place, each time in another pose or state. The order doesn't matter" files={images} onChange={setImages} max={randomize.max_images} />
          {images.length > 0 && (
            <Field label="On the way to each pose (optional)" hint="Added to the prompt below">
              <div className="space-y-2">
                {images.map((_, i) => (
                  // biome-ignore lint: they go by their place
                  <Input key={i} aria-label={`Prompt for image ${i + 1}`} placeholder={`Image ${i + 1}: sits down on the ground`} value={s.randomize.prompts[i] ?? ""} onChange={(e) => setRandom({ prompts: images.map((_, j) => (j === i ? e.target.value : (s.randomize.prompts[j] ?? ""))) })} />
                ))}
              </div>
            </Field>
          )}
          <SliderField label="Length of the video (seconds)" hint={`About ${countParts({ total: random("total_seconds"), shortest: random("min_seconds"), longest: random("max_seconds") })} parts`} value={s.randomize.total_seconds} fallback={randomize.total_seconds.default} min={randomize.total_seconds.min} max={randomize.total_seconds.max} step={1} onChange={(total_seconds) => setRandom({ total_seconds })} />
          <Row>
            <NumberField label="Shortest part (seconds)" min={randomize.min_seconds.min} max={random("max_seconds")} placeholder={String(randomize.min_seconds.default)} value={s.randomize.min_seconds} onChange={(min_seconds) => setRandom({ min_seconds })} />
            <NumberField label="Longest part (seconds)" min={random("min_seconds")} max={randomize.max_seconds.max} placeholder={String(randomize.max_seconds.default)} value={s.randomize.max_seconds} onChange={(max_seconds) => setRandom({ max_seconds })} />
          </Row>
          <SliderField label="Parts that stay in their pose" hint="Small movements, like breathing or looking around. A share: 0 is none, 1 is all" value={s.randomize.stay} fallback={randomize.stay.default} min={0} max={1 - (s.randomize.free ?? randomize.free.default)} step={0.05} onChange={(stay) => setRandom({ stay })} />
          <SliderField label="Parts without a target" hint="They start in a pose and go where the prompt takes them. The next part always finds back to a pose" value={s.randomize.free} fallback={randomize.free.default} min={0} max={1 - (s.randomize.stay ?? randomize.stay.default)} step={0.05} onChange={(free) => setRandom({ free })} />
          <SwitchField label="End where it starts" hint="So that the video can be looped" checked={s.randomize.loop} onChange={(loop) => setRandom({ loop })} />
          {slider("end_frame_strength", "Strength of the poses", 0.05)}
        </>
      )}
      {mode === "plot" && <Axes axes={s.axes} onChange={setAxes} hasImage={!!start} hasEnd={takesEnd && !!end} hasFace={!!face} />}
      {mode === "process" && (
        <>
          <VideoList label="Videos" hint="All of them go through the same steps" videos={toProcess} onChange={setToProcess} />
          <Steps steps={steps} onChange={(steps) => set({ steps })} />
        </>
      )}
      {mode === "join" && <VideoList label="Videos, in order" videos={toJoin} onChange={setToJoin} />}
    </>
  )

  const generation = (
    <>
      <div className="space-y-2">
        <TextArea label="Prompt" className="min-h-28" placeholder="The woman turns around and smiles, her hair moving in the wind" value={s.prompt} onChange={(prompt) => set({ prompt })} />
        <div className="flex flex-wrap items-center gap-1.5">
          <Button type="button" variant="outline" size="sm" disabled={!!working || !s.prompt.trim()} title="A small language model adds visual detail" onClick={enhance}>
            {working === "enhance" ? <Loader2 className="animate-spin" /> : <Sparkles />} Improve it
          </Button>
          <Button type="button" variant="outline" size="sm" disabled={!!working || !(fromImage ? start : mode !== "extend" && images[0])} title="Describes the image, as a start for the prompt" onClick={describe}>
            {working === "describe" ? <Loader2 className="animate-spin" /> : <ScanText />} Describe the image
          </Button>
        </div>
        <Hint>
          Times give parts of the video their own prompt: <code>[1s: waves at the camera] [3s: jumps]</code>
        </Hint>
      </div>
      <ImageInput label="Face (optional)" hint="Someone the people in the video should look like. Best is a clear picture of only the face. The model sees it next to the start image, so it guides more than it copies" file={face} onChange={setFace} />
      {face && (
        <>
          {!changes("face_strength") && slider("face_strength", "Strength of the face", 0.05)}
          <SwitchField label="Hold on to it" hint="Also shows the picture to the model as if it were a part of the video. Stronger, but its background or clothes can get into the video, so try a short one first" checked={s.face_hold} onChange={(face_hold) => set({ face_hold })} />
        </>
      )}
      {mode !== "randomize" && slider("seconds", mode === "sequence" ? "Length of a part (seconds)" : "Length (seconds)", 0.5)}
      <Row>
        <NumberField label="Width" integer min={limits.width.min} max={limits.width.max} placeholder={String(limits.width.default)} value={number("width")} onChange={setNumber("width")} />
        <NumberField label="Height" integer min={limits.height.min} max={limits.height.max} placeholder={String(limits.height.default)} value={number("height")} onChange={setNumber("height")} />
        {(mode === "generate" || mode === "randomize") && <NumberField label="Videos" integer min={1} max={mode === "randomize" ? 20 : 100} placeholder="1" value={s.count} onChange={(count) => set({ count })} />}
      </Row>
      <SizeHint width={number("width") ?? limits.width.default} height={number("height") ?? limits.height.default} image={fromImage ? start : (images[0] ?? null)} from={fromImage || images[0] ? null : mode === "extend" ? "the video" : "each image"} />
      <SeedField value={number("seed")} onChange={setNumber("seed")} />
      {(mode === "batch" || ((mode === "generate" || mode === "randomize") && (s.count ?? 1) > 1)) && <SwitchField label="A new random seed for every video" hint="Off: the seed goes up by one" checked={s.random_seeds} onChange={(random_seeds) => set({ random_seeds })} />}
      <Loras values={s.loras} onChange={(loras) => set({ loras })} />
      <Section title="Sampling">
        {slider("steps", "Steps")}
        {slider("distilled_cfg", "Distilled CFG", 0.1)}
        {slider("cfg", "CFG", 0.1)}
        {((s.numbers.cfg ?? 1) > 1 || changes("cfg")) && <TextArea label="Negative prompt" value={s.negative_prompt} onChange={(negative_prompt) => set({ negative_prompt })} />}
        {slider("cfg_rescale", "CFG rescale", 0.05)}
        {slider("latent_window_size", "Latent window")}
        {slider("blend_sections", "Blend between timed prompts")}
        <SelectField label="Speed-up" hint="Skips steps that change little. None is slowest and most exact" value={s.cache} onChange={(cache) => set({ cache })} options={caches.map((v) => ({ value: v, label: { magcache: "MagCache", teacache: "TeaCache" }[v] ?? "None" }))} />
        {(s.cache === "magcache" || changes("cache")) && [slider("magcache_threshold", "MagCache tolerance", 0.01), slider("magcache_max_skips", "Skips in a row"), slider("magcache_retention", "Early steps to keep", 0.01)]}
        {(s.cache === "teacache" || changes("cache")) && [slider("teacache_steps", "TeaCache steps"), slider("teacache_threshold", "TeaCache threshold", 0.01)]}
      </Section>
      <PresetBar type={type} make={() => ({ ...optionsOf(s), latent_type: s.latent_type, combine_with_source: s.combine_with_source, face_hold: s.face_hold })} onLoad={(options) => set((now) => apply(now, options))} onState={takeState} />
    </>
  )

  const go = (next: Settings["mode"]) => {
    setError("")
    set({ mode: next })
  }
  const startFrom = (url: string) => attempt(async () => {
    setStart(await fetchFile(url, "frame.png"))
    if (!fromImage) go("generate")
  })
  const use: Use = {
    extend: (picked) => {
      go("extend")
      setVideo(picked)
    },
    frames: (picked) => {
      go("frames")
      setVideo(picked)
    },
    process: (picked) => {
      go("process")
      setToProcess((now) => [...now, picked])
    },
    join: (picked) => {
      go("join")
      setToJoin((now) => [...now, picked])
    },
    start: (picked) => startFrom(picked.lastFrame),
    settings: (picked) => attempt(async () => {
      if (picked.settings) takeState(await picked.settings())
      toast.success("The prompt and settings of that video are filled in")
    }),
    seed: setNumber("seed"),
  }
  const showWork = () => {
    setView("jobs")
    jobs.refresh()
  }
  const results = {
    jobs: () => <JobList {...jobs} use={use} onFrames={(name) => {
      setFrameSet(name)
      setView("frames")
    }} />,
    outputs: () => <Outputs stamp={finished} use={use} />,
    frames: () => <Frames stamp={finished} set={frameSet} onSet={setFrameSet} onWork={showWork} onStart={startFrom} onEnd={(url) => attempt(async () => {
      setEnd(await fetchFile(url, "end-frame.png"))
      set({ model: "original" })
      if (!takesEnd) go("generate")
    })} />,
  }[view]()

  return (
    <>
      <ToolLayout
        settings={
          <>
            <div className="space-y-2">
              <Segmented aria-label="Mode" value={mode} onChange={go} options={MODES.map((m) => ({ value: m.id, label: m.label }))} />
              <Hint>{info.hint}</Hint>
            </div>
            {inputs}
            {makes && generation}
          </>
        }
        onSubmit={submit}
        actions={
          <>
            <Notice>{error}</Notice>
            <div className="flex flex-wrap items-center gap-2">
              <Button type="submit" title="Ctrl+Enter" disabled={working === "send"}>
                {working === "send" && <Loader2 className="animate-spin" />} {info.run}
              </Button>
              <span className="ml-auto" />
              <Button type="button" variant="ghost" size="sm" disabled={!!working} title="The settings and images of the last video you made" onClick={restore}>
                <History /> Restore the last
              </Button>
              <Button type="button" variant="ghost" size="sm" onClick={() => setSettingsOpen(true)}>
                <Settings2 /> Settings
              </Button>
            </div>
          </>
        }
        results={
          <div className="flex min-h-full flex-col gap-4">
            <Segmented aria-label="Show" className="w-full max-w-sm" value={view} onChange={setView} options={[{ value: "jobs", label: "Current work" }, { value: "outputs", label: "All outputs" }, { value: "frames", label: "Frames" }]} />
            <div className="flex-1">{results}</div>
          </div>
        }
      />
      <SettingsDialog open={settingsOpen} onOpenChange={setSettingsOpen} />
    </>
  )
}
