import { History, Info, Loader2, ScanText, Settings2, Sparkles } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { Field, Hint, Notice, NumberField, Row, Section, SeedField, Segmented, SelectField, SliderField, SwitchField, TextArea } from "@/components/fields"
import { ImageInput, ImageList, usePastedImages } from "@/components/images"
import { ToolLayout } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { attempt, form, getJson, message, request, send } from "@/lib/api"
import { title } from "@/lib/format"
import { useSettings } from "@/lib/hooks"
import { API, type Job, type LastState, useData, type Video } from "./api"
import { JobList, type Use, useJobs } from "./jobs"
import { PresetBar } from "./presets"
import { newStep, operations, type Step, Steps } from "./process"
import { apply, choicesOf, DEFAULTS, generationType, type Num, optionsOf, type Settings } from "./settings"
import { SettingsDialog } from "./settings-dialog"
import { nameOf, VideoArea, VideoInput } from "./video-input"

const MODES: { id: Settings["mode"]; label: string; hint: string; run: string }[] = [
  { id: "generate", label: "Generate", run: "Generate", hint: "Makes a video from an image and a prompt, or from the prompt alone. An end frame sets where it goes." },
  { id: "extend", label: "Extend", run: "Extend", hint: "Continues a video, optionally towards an end frame." },
  { id: "sequence", label: "Sequence", run: "Generate", hint: "One video through several images, with a generated part between each two of them." },
  { id: "batch", label: "Batch", run: "Generate all", hint: "One video for each image, all with the same settings." },
  { id: "process", label: "Process", run: "Start", hint: "Upscales, smooths, colours, loops or converts a video, in any order." },
  { id: "join", label: "Join", run: "Join", hint: "Puts videos one after another." },
]
const MAKES = ["generate", "extend", "sequence", "batch"]

const jobVideo = (job: Job): Video => ({ job: job.id, url: job.videos[0].url, name: `Result of ${job.kind}${job.prompt ? `: ${job.prompt}` : ""}` })
const sourceOf = (video: Video) => ("file" in video ? { video: video.file } : { source_job: video.job })
const fetchFile = async (url: string, name: string) => {
  const blob = await (await request(url)).blob()
  return new File([blob], name, { type: blob.type })
}

export function Studio() {
  const { options: { options: limits, latent_types, caches, sequence, postprocess } } = useData()
  const [s, set] = useSettings("framepack", DEFAULTS)
  const [start, setStart] = useState<File | null>(null)
  const [end, setEnd] = useState<File | null>(null)
  const [images, setImages] = useState<File[]>([]) // of a sequence or batch
  const [video, setVideo] = useState<Video | null>(null) // to extend or process
  const [videos, setVideos] = useState<Video[]>([]) // to join
  const [steps, setSteps] = useState<Step[]>(() => [newStep("upscale", postprocess)])
  const [report, setReport] = useState("")
  const [working, setWorking] = useState("")
  const [error, setError] = useState("")
  const [settingsOpen, setSettingsOpen] = useState(false)
  const jobs = useJobs()

  const { mode } = s
  const info = MODES.find((m) => m.id === mode)!
  const makes = MAKES.includes(mode)
  const f1 = s.model === "f1" && mode !== "sequence"
  const takesEnd = (mode === "generate" || mode === "extend") && !f1
  const type = generationType(s, takesEnd && !!end)
  const number = (key: Num) => s.numbers[key] ?? null
  const setNumber = (key: Num) => (value: number | null) => set((now) => ({ numbers: { ...now.numbers, [key]: value } }))
  const segments = Array.from({ length: Math.max(0, images.length - 1) }, (_, i) => s.segments[i] ?? { prompt: "", seconds: null })
  const setSegment = (at: number, patch: Partial<Settings["segments"][number]>) => set({ segments: segments.map((x, i) => (i === at ? { ...x, ...patch } : x)) })
  const takeVideo = (next: Video | null) => {
    setVideo(next)
    setReport("")
  }

  usePastedImages((files) => {
    if (mode === "sequence" || mode === "batch") setImages((now) => [...now, ...files])
    else if (mode === "generate" && !start) setStart(files[0])
    else if (takesEnd) setEnd(files[0])
    else if (mode === "generate") setStart(files[0])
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
    const { prompt } = await send<{ prompt: string }>("POST", `${API}/caption`, form({ image: start ?? images[0] }))
    set({ prompt })
  })
  const analyze = () => during("analyze", async () => {
    if (!video) return
    const file = "file" in video ? video.file : await fetchFile(video.url, "video.mp4")
    setReport((await send<{ report: string }>("POST", `${API}/analyze`, form({ video: file }))).report)
  })
  const restore = () => during("restore", async () => {
    const last = await getJson<LastState>(`${API}/last-state`)
    const files = Object.fromEntries(await Promise.all(Object.entries(last.files).flatMap(([name, url]) => (url ? [fetchFile(url, name).then((file) => [name, file] as const)] : []))))
    const { prompts, segment_seconds: lengths, count, random_seeds, chain } = last.settings as { prompts?: (string | null)[]; segment_seconds?: number[]; count?: number; random_seeds?: boolean; chain?: boolean }
    set((now) => ({
      ...choicesOf(last.generation_type),
      ...apply(now, last.settings),
      ...(count && { count }),
      ...(random_seeds != null && { random_seeds }),
      ...(chain != null && { chain }),
      segments: (prompts ?? lengths ?? []).map((_, i) => ({ prompt: prompts?.[i] ?? "", seconds: lengths?.[i] ?? null })),
    }))
    setStart(files.input_image ?? null)
    setEnd(files.end_frame_image ?? null)
    if (files.input_video) takeVideo({ file: files.input_video })
    const keyframes = Array.from({ length: sequence.max_images }, (_, i) => files[`sequence_image_${i + 1}`]).filter(Boolean)
    if (keyframes.length) setImages(keyframes)
    toast.success("Your last settings are back")
  })

  const makeRequest = (): [path: string, fields: Record<string, unknown>] => {
    const need = <T,>(value: T | null | undefined | "", what: string): T => {
      if (!value) throw new Error(what)
      return value
    }
    if (mode === "process") {
      if (!steps.length) throw new Error("Add a step: what should be done with the video?")
      return ["postprocess", { ...sourceOf(need(video, "Add a video")), operations: operations(steps) }]
    }
    if (mode === "join") {
      // The server appends the results of jobs to the files, so a mix is sent as files, in the order that is shown.
      if (videos.length < 2) throw new Error("Add at least 2 videos")
      return ["join", { videos }]
    }
    const common = { ...optionsOf(s), save_metadata: s.save_metadata, remember: true }
    const several = mode === "sequence" && segments.length > 0 && segments.every((x) => x.prompt.trim())
    if (!several) need(s.prompt.trim(), "Write a prompt")
    const endFrame = takesEnd && end ? { end_frame: end } : { end_frame_strength: undefined }
    if (mode === "generate") return ["generate", { ...common, ...endFrame, model: s.model, image: start, latent_type: start ? undefined : s.latent_type, count: s.count ?? 1, random_seeds: s.random_seeds }]
    if (mode === "extend") return ["extend", { ...common, ...endFrame, ...sourceOf(need(video, "Add the video to continue")), model: s.model, combine_with_source: s.combine_with_source }]
    if (mode === "batch") {
      if (!images.length) throw new Error("Add an image for each video")
      return ["batch", { ...common, model: s.model, images, random_seeds: s.random_seeds, end_frame_strength: undefined }]
    }
    if (images.length < sequence.min_images) throw new Error(`Add at least ${sequence.min_images} images`)
    const length = s.numbers.seconds ?? limits.seconds.default
    return ["sequence", { ...common, images, prompts: segments.map((x) => x.prompt), segment_seconds: segments.map((x) => x.seconds ?? length), chain: s.chain }]
  }

  const submit = async () => {
    if (working) return
    setError("")
    try {
      const [path, fields] = makeRequest()
      setWorking("send")
      if (path === "join") fields.videos = await Promise.all(videos.map((v) => ("file" in v ? v.file : fetchFile(v.url, `${v.job}.mp4`))))
      await send("POST", `${API}/${path}`, form(fields))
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
      {makes && mode !== "sequence" && (
        <Field label="Model" hint={f1 ? "F1 only works forwards, and usually moves more" : "The original works towards an end, so it can take an end frame, and it drifts less"}>
          <Segmented aria-label="Model" value={s.model} onChange={(model) => set({ model })} options={[{ value: "original", label: "Original" }, { value: "f1", label: "F1" }]} />
        </Field>
      )}
      {mode === "generate" && <ImageInput label="Start image" hint={start ? undefined : "Without one, the video is made from the prompt alone"} file={start} onChange={setStart} />}
      {mode === "generate" && !start && <SelectField label="Start from" value={s.latent_type} onChange={(latent_type) => set({ latent_type })} options={latent_types.map((v) => ({ value: v, label: title(v) }))} />}
      {(mode === "extend" || mode === "process") && (
        <VideoInput
          label={mode === "extend" ? "Video to continue" : "Video"}
          video={video}
          onChange={takeVideo}
          action={mode === "process" && video && (
            <Button type="button" variant="link" size="sm" className="h-auto p-0 text-xs" disabled={!!working} onClick={analyze}>
              {working === "analyze" ? <Loader2 className="animate-spin" /> : <Info />} Details
            </Button>
          )}
        />
      )}
      {mode === "process" && report && <Notice tone="info" className="max-h-60 overflow-y-auto font-mono">{report}</Notice>}
      {mode === "extend" && (
        <>
          <SwitchField label="Join the result onto the video" checked={s.combine_with_source} onChange={(combine_with_source) => set({ combine_with_source })} />
          {slider("context_frames", "Frames to look back at")}
        </>
      )}
      {takesEnd && (
        <>
          <ImageInput label="End frame (optional)" file={end} onChange={setEnd} />
          {end && slider("end_frame_strength", "Strength of the end frame", 0.05)}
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
      {mode === "process" && <Steps steps={steps} onChange={setSteps} />}
      {mode === "join" && (
        <Field label="Videos, in order">
          {videos.map((v, i) => (
            // biome-ignore lint: the same video can be in it twice
            <div key={i} className="flex items-center gap-2 rounded-lg border px-3 py-1.5">
              <span className="text-muted-foreground tabular-nums">{i + 1}</span>
              <span className="min-w-0 flex-1 truncate">{nameOf(v)}</span>
              <Button type="button" variant="ghost" size="sm" disabled={i === 0} onClick={() => setVideos(videos.with(i, videos[i - 1]).with(i - 1, v))}>
                Up
              </Button>
              <Button type="button" variant="ghost" size="sm" onClick={() => setVideos(videos.toSpliced(i, 1))}>
                Remove
              </Button>
            </div>
          ))}
          <VideoArea label="Add videos" multiple onFiles={(files) => setVideos((now) => [...now, ...files.map((file) => ({ file }))])} />
        </Field>
      )}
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
          <Button type="button" variant="outline" size="sm" disabled={!!working || !(mode === "generate" ? start : mode !== "extend" && images[0])} title="Describes the image, as a start for the prompt" onClick={describe}>
            {working === "describe" ? <Loader2 className="animate-spin" /> : <ScanText />} Describe the image
          </Button>
        </div>
        <Hint>
          Times give parts of the video their own prompt: <code>[1s: waves at the camera] [3s: jumps]</code>
        </Hint>
      </div>
      {slider("seconds", mode === "sequence" ? "Length of a part (seconds)" : "Length (seconds)", 0.5)}
      <Row>
        <NumberField label="Width" integer min={limits.width.min} max={limits.width.max} placeholder={String(limits.width.default)} value={number("width")} onChange={setNumber("width")} />
        <NumberField label="Height" integer min={limits.height.min} max={limits.height.max} placeholder={String(limits.height.default)} value={number("height")} onChange={setNumber("height")} />
        {mode === "generate" && <NumberField label="Videos" integer min={1} max={100} placeholder="1" value={s.count} onChange={(count) => set({ count })} />}
      </Row>
      <Hint>The closest supported size is used. With an image, the video takes the shape of the image.</Hint>
      <SeedField value={number("seed")} onChange={setNumber("seed")} />
      {(mode === "batch" || (mode === "generate" && (s.count ?? 1) > 1)) && <SwitchField label="A new random seed for every video" hint="Off: the seed goes up by one" checked={s.random_seeds} onChange={(random_seeds) => set({ random_seeds })} />}
      <Loras values={s.loras} onChange={(loras) => set({ loras })} />
      <Section title="Sampling">
        {slider("steps", "Steps")}
        {slider("distilled_cfg", "Distilled CFG", 0.1)}
        {slider("cfg", "CFG", 0.1)}
        {(s.numbers.cfg ?? 1) > 1 && <TextArea label="Negative prompt" value={s.negative_prompt} onChange={(negative_prompt) => set({ negative_prompt })} />}
        {slider("cfg_rescale", "CFG rescale", 0.05)}
        {slider("latent_window_size", "Latent window")}
        {slider("blend_sections", "Blend between timed prompts")}
        <SelectField label="Speed-up" hint="Skips steps that change little. None is slowest and most exact" value={s.cache} onChange={(cache) => set({ cache })} options={caches.map((v) => ({ value: v, label: { magcache: "MagCache", teacache: "TeaCache" }[v] ?? "None" }))} />
        {s.cache === "magcache" && [slider("magcache_threshold", "MagCache tolerance", 0.01), slider("magcache_max_skips", "Skips in a row"), slider("magcache_retention", "Early steps to keep", 0.01)]}
        {s.cache === "teacache" && [slider("teacache_steps", "TeaCache steps"), slider("teacache_threshold", "TeaCache threshold", 0.01)]}
        <SwitchField label="Save the settings next to the video" checked={s.save_metadata} onChange={(save_metadata) => set({ save_metadata })} />
      </Section>
      <PresetBar type={type} make={() => ({ ...optionsOf(s), latent_type: s.latent_type, combine_with_source: s.combine_with_source })} onLoad={(options) => set((now) => apply(now, options))} />
    </>
  )

  const go = (next: Settings["mode"]) => {
    setError("")
    set({ mode: next })
  }
  const use: Use = {
    extend: (job) => {
      go("extend")
      takeVideo(jobVideo(job))
    },
    process: (job) => {
      go("process")
      takeVideo(jobVideo(job))
    },
    join: (job) => {
      go("join")
      setVideos((now) => [...now, jobVideo(job)])
    },
    start: (job) => attempt(async () => {
      setStart(await fetchFile(`${job.videos[0].url}/last-frame`, "last-frame.png"))
      go("generate")
    }),
    seed: setNumber("seed"),
  }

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
        results={<JobList {...jobs} use={use} />}
      />
      <SettingsDialog open={settingsOpen} onOpenChange={setSettingsOpen} />
    </>
  )
}

function Loras({ values, onChange }: { values: Record<string, number>; onChange: (values: Record<string, number>) => void }) {
  const { loras, reload } = useData()
  const names = [...new Set([...loras.loras, ...Object.keys(values)])]
  const chosen = Object.keys(values).length
  return (
    <Section title="LoRAs" note={chosen ? `${chosen} in use` : undefined}>
      {!names.length && <Hint>{`None found. Put LoRA files in ${loras.folder} on the server.`}</Hint>}
      {names.map((name) => {
        const on = name in values
        return (
          <div key={name} className="space-y-2">
            <SwitchField label={loras.loras.includes(name) ? name : `${name} (no longer in the folder)`} checked={on} onChange={(use) => {
              const { [name]: _, ...rest } = values
              onChange(use ? { ...values, [name]: 1 } : rest)
            }} />
            {on && <SliderField label="Weight" value={values[name]} min={0} max={2} step={0.05} onChange={(weight) => onChange({ ...values, [name]: weight ?? 1 })} />}
          </div>
        )
      })}
      <Button type="button" variant="outline" size="sm" className="justify-self-start" onClick={() => attempt(reload)}>
        Look for new files
      </Button>
    </Section>
  )
}
