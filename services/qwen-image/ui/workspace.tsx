import { Settings2 } from "lucide-react"
import { useEffect, useRef, useState, useSyncExternalStore } from "react"
import { SubmitBar } from "@/components/common"
import { Field, Hint, NumberField, Row, Section, SeedField, Segmented, SelectField, SliderField, SwitchField, TextArea, TextField } from "@/components/fields"
import { ImageInput, ImageList, Thumb, usePastedImages } from "@/components/images"
import { ToolLayout } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import type { WorkspaceProps } from "@/components/workspaces"
import { form, message, request } from "@/lib/api"
import { useSettings } from "@/lib/hooks"
import { useQueue } from "@/lib/queue"
import { type Job, runJob, useModels } from "./api"
import { type Control, controlFields, ControlStage, NO_CONTROL, withSource } from "./control-stage"
import { ASPECTS, CONTROL_TYPES, MAX_IMAGES, MODES, UPSCALERS, upscaleTarget } from "./modes"
import { ModelsDialog } from "./models-dialog"
import { type Made, Results } from "./results"
import { Selection } from "./selection"
import { SelectionEditor } from "./selection-editor"

const DEFAULTS = {
  mode: "generate",
  prompt: "",
  variant: "",
  aspects: {} as Record<string, string>, // by mode, so that a shape for Generate doesn't reshape what you edit
  resolution: "1024",
  steps: null as number | null,
  seed: null as number | null,
  cfg: 1 as number | null,
  images: 1 as number | null,
  negative: "",
  transparent: false,
  preview: "fast",
  maskMode: "annotate",
  keepOutside: true,
  feather: null as number | null, // null: up to the server
  keepHair: true,
  keepExpression: true,
  isolateMethod: "model",
  crop: true,
  clip: true,
  restore: true,
  keepCanvas: false,
  backgroundMethod: "model",
  keepSubject: false,
  controlType: "pose",
  controlIsMap: false,
  controlInvert: false,
  controlHands: true,
  controlStrength: null as number | null, // null: up to the server
  inpaint: false,
  upscaleBy: "scale",
  scale: 2 as number | null,
  width: null as number | null,
  height: null as number | null,
  upscaler: UPSCALERS[0].value,
  enhance: false,
}
const RESOLUTIONS = ["768", "1024", "1328", "1536", "2048"]
/** These take the shape of the image they work on. */
const OWN_SHAPE = ["isolate", "face", "background", "upscale"]
const EDITOR = ["edit", "isolate", "face", "background", "compose"]

type Component = { key: number; source: File; mask: Blob | null; label: string; thumb: Blob }
type Slot = "face" | "background" | "control" | "upscale"

export function Workspace({ storageKey, report, openWith, initial }: WorkspaceProps) {
  const { models } = useModels()
  const [s, set] = useSettings(storageKey, initial instanceof File ? { ...DEFAULTS, mode: "edit" } : DEFAULTS)
  const [selection] = useState(() => new Selection())
  useSyncExternalStore(selection.subscribe, selection.getVersion)
  const [references, setReferences] = useState<File[]>([])
  const [slots, setSlots] = useState<Record<Slot, File | null>>({ face: null, background: null, control: null, upscale: null })
  const [sources, setSources] = useState<File[]>([]) // the images opened to compose from
  const [components, setComponents] = useState<Component[]>([])
  const [control, setControl] = useState<Control>(NO_CONTROL)
  const [error, setError] = useState("")
  const [managing, setManaging] = useState(false)
  const queue = useQueue<Made, Job>()
  const { busy, entries } = queue
  useEffect(() => report({ busy, unsaved: entries.length > 0 }), [report, busy, entries.length])

  const mode = MODES.find((m) => m.id === s.mode) ?? MODES[0]
  const usesEditor = EDITOR.includes(mode.id) || (mode.id === "controlnet" && s.inpaint)
  const is = (...modes: string[]) => modes.includes(mode.id)
  const aspect = s.aspects[mode.id] ?? "auto"
  const upscaleSize = useImageSize(slots.upscale)

  const setSlot = (slot: Slot, file: File | null) => {
    setSlots((now) => ({ ...now, [slot]: file }))
    if (slot === "control") setControl((now) => withSource(now, file))
  }
  const open = async (files: File[]) => {
    setError("")
    if (mode.id === "compose") setSources((now) => [...now, ...files.filter((f) => !now.includes(f))])
    try {
      await selection.open(files[0])
    } catch {
      setError(`"${files[0].name}" could not be opened as an image`)
    }
  }
  // An image that is open already is the first one to compose from.
  const { file: opened } = selection
  useEffect(() => {
    if (mode.id === "compose" && opened) setSources((now) => (now.includes(opened) ? now : [...now, opened]))
  }, [mode.id, opened])
  const started = useRef(false)
  useEffect(() => {
    if (started.current || !(initial instanceof File)) return
    started.current = true
    selection.open(initial)
  }, [initial, selection])

  const modeSlots = ({ face: ["face"], background: ["background"], controlnet: ["control"], upscale: ["upscale"] } as Record<string, Slot[]>)[mode.id] ?? []
  /** Puts a picture where this mode needs one: an empty slot first, then the editor, then the references. */
  const take = (files: File[]) => {
    const empty = modeSlots.find((slot) => !slots[slot])
    if (empty) setSlot(empty, files[0])
    else if (usesEditor) open(files)
    else if (is("upscale")) setSlot("upscale", files[0])
    else setReferences((now) => [...now, ...files].slice(0, MAX_IMAGES))
  }
  usePastedImages(take)

  const addComponent = async () => {
    const source = selection.file
    if (!source) return setError("Open an image first")
    if (components.length >= MAX_IMAGES) return setError(`There can be at most ${MAX_IMAGES} components`)
    setError("")
    const [mask, thumb] = await Promise.all([selection.maskBlob(), selection.cutout()])
    setComponents((now) => [...now, { key: Date.now(), source, mask, thumb, label: "" }])
    selection.clear() // the next selection starts from scratch
  }
  const removeSource = (file: File) => {
    const left = sources.filter((f) => f !== file)
    setSources(left)
    setComponents((now) => now.filter((c) => c.source !== file))
    if (selection.file === file) selection.open(left[0] ?? null)
  }

  /** What the mode sends, next to the settings all of them have. */
  const fields = async (): Promise<Record<string, unknown>> => {
    const prompt = s.prompt.trim()
    const { transparent } = s
    const need = <T,>(value: T | null | undefined | "", what: string): T => {
      if (!value) throw new Error(what)
      return value
    }
    switch (mode.id) {
      case "generate":
        return { prompt: need(prompt, "Write a prompt"), transparent, references }
      case "combine":
        if (references.length < 2) throw new Error("Add at least 2 images")
        return { prompt: need(prompt, "Write a prompt"), transparent, images: references }
      case "compose": {
        if (!components.length) throw new Error("Add a component first: select a part of an image, then press \"Add as a component\"")
        const used = [...new Set(components.map((c) => c.source))]
        const masks = components.flatMap((c) => (c.mask ? [c.mask] : []))
        return { prompt, transparent, images: used, masks, components: components.map((c) => ({ image: used.indexOf(c.source), label: c.label.trim(), ...(c.mask && { mask: masks.indexOf(c.mask) }) })) }
      }
      case "controlnet": {
        need(prompt, "Describe the image to create")
        const signal = controlFields(control, slots.control, { type: s.controlType, isMap: s.controlIsMap, invert: s.controlInvert, hands: s.controlHands })
        if (!signal && !s.inpaint) throw new Error("Add a control source, draw a pose, or repaint a part of an image")
        const repaint = s.inpaint && {
          image: need(selection.file, "Open the image to repaint, below the control map"),
          mask: need(await selection.maskBlob(), "Select the region to repaint"),
          keep_outside: s.keepOutside,
          feather: s.feather,
        }
        return { prompt, transparent, control_type: s.controlType, strength: s.controlStrength, references, ...signal, ...repaint }
      }
      case "upscale": {
        if (s.upscaleBy === "size" && !s.width && !s.height) throw new Error("Enter a width, a height or both")
        const size = s.upscaleBy === "size" ? { width: s.width, height: s.height } : { scale: need(s.scale, "Enter a factor, for example 2.5") }
        return { image: need(slots.upscale, "Add the image to enlarge"), ...size, model: s.upscaler, enhance: s.enhance, prompt }
      }
    }
    const image = need(selection.file, "Open an image first")
    const mask = await selection.maskBlob()
    if (mode.id === "edit") return { image, mask, prompt: need(prompt, "Describe the change"), transparent, mask_mode: s.maskMode, keep_outside: s.keepOutside, feather: s.feather }
    if (mode.id === "background") return { image, mask, background: need(slots.background, "Add an image with the background you want"), prompt, method: s.backgroundMethod, keep_subject: s.keepSubject }
    if (mode.id === "face") return { image, mask, face: need(slots.face, "Add an image that shows the face"), prompt, keep_hair: s.keepHair, keep_expression: s.keepExpression, keep_outside: s.keepOutside, feather: s.feather }
    return { image, mask: need(mask, "Outline the subject to isolate first"), description: prompt, method: s.isolateMethod, crop: s.crop, clip: s.clip, restore_pixels: s.restore, keep_canvas: s.keepCanvas }
  }

  const submit = async () => {
    setError("")
    try {
      const resolution = Number(s.resolution)
      const ratio = is(...OWN_SHAPE) ? undefined : ASPECTS[aspect]
      const side = (length: number) => Math.round(length / 32) * 32
      const body = form({
        variant: s.variant,
        steps: s.steps,
        seed: s.seed,
        cfg: s.cfg,
        num_images: is("upscale") ? undefined : s.images,
        preview: s.preview,
        negative_prompt: (s.cfg ?? 1) > 1 ? s.negative : undefined,
        resolution,
        ...(ratio && { width: side(resolution * Math.sqrt(ratio)), height: side(resolution / Math.sqrt(ratio)) }),
        ...(await fields()),
      })
      const { id, label } = mode
      const path = id === "isolate" && s.isolateMethod === "mask" ? "isolate/mask" : id // which needs no turn on the GPU
      queue.add([{
        label,
        text: s.prompt.trim(),
        run: async (signal, progress) => {
          const job = await runJob(path, body, progress, signal)
          const images = await Promise.all(job.images.map(async (url, i) => new File([await (await request(url)).blob()], `${job.kind}-${job.id}-${i + 1}.png`, { type: "image/png" })))
          return { job, images }
        },
      }])
    } catch (e) {
      setError(message(e))
    }
  }

  const bySize = s.upscaleBy === "size"
  const target = upscaleSize && upscaleTarget(upscaleSize, bySize ? { width: s.width, height: s.height } : { scale: s.scale })
  const autoStrength = references.length ? 0.8 : 1
  const guided = (s.cfg ?? 1) > 1

  const settings = (
    <>
      <div className="space-y-2">
        <Segmented aria-label="Mode" value={mode.id} onChange={(id) => set({ mode: id })} options={MODES.map((m) => ({ value: m.id, label: m.label }))} />
        <Hint>{mode.help}</Hint>
      </div>
      <TextArea label={mode.promptLabel} placeholder={mode.placeholder} value={s.prompt} onChange={(prompt) => set({ prompt })} />

      {is("controlnet") && (
        <>
          <SelectField label="Control type" value={s.controlType} onChange={(controlType) => set({ controlType })} options={CONTROL_TYPES.map(({ value, label }) => ({ value, label }))} />
          <ImageInput label="Control source" empty="A photo or drawing to take the structure from" file={slots.control} onChange={(file) => setSlot("control", file)} />
          <SwitchField label="It is already a control map" checked={s.controlIsMap} onChange={(controlIsMap) => set({ controlIsMap })} />
          {s.controlIsMap && <SwitchField label="Invert it" hint="For black lines on white" checked={s.controlInvert} onChange={(controlInvert) => set({ controlInvert })} />}
          {s.controlType === "pose" && <SwitchField label="Include hands and face" checked={s.controlHands} onChange={(controlHands) => set({ controlHands })} />}
          <SliderField label="Control strength" hint="How closely the image follows the control map. Lower gives the prompt and the references more freedom." value={s.controlStrength} fallback={autoStrength} min={0} max={1.5} step={0.05} onChange={(controlStrength) => set({ controlStrength })} />
          <SwitchField label="Only repaint a part of an image" checked={s.inpaint} onChange={(inpaint) => set({ inpaint })} />
        </>
      )}
      {is("face") && <ImageInput label="Face to use" hint="A clear view from the front works best" file={slots.face} onChange={(file) => setSlot("face", file)} />}
      {is("background") && <ImageInput label="New background from" file={slots.background} onChange={(file) => setSlot("background", file)} />}
      {is("upscale") && (
        <>
          <ImageInput label="Image to enlarge" file={slots.upscale} onChange={(file) => setSlot("upscale", file)} />
          <Field label="Output size">
            <Segmented aria-label="Output size" value={s.upscaleBy} onChange={(upscaleBy) => set({ upscaleBy })} options={[{ value: "scale", label: "By a factor" }, { value: "size", label: "To a size" }]} />
          </Field>
          {bySize ? (
            <Row>
              <NumberField label="Width" integer min={1} max={16384} placeholder="Automatic" value={s.width} onChange={(width) => set({ width })} />
              <NumberField label="Height" integer min={1} max={16384} placeholder="Automatic" value={s.height} onChange={(height) => set({ height })} />
            </Row>
          ) : (
            <div className="flex flex-wrap items-end gap-1.5">
              <NumberField label="Factor" className="w-24" min={1} max={16} value={s.scale} onChange={(scale) => set({ scale })} />
              {[1.5, 2, 4, 8].map((scale) => (
                <Button key={scale} type="button" variant="outline" className="px-3" onClick={() => set({ scale })}>
                  {scale}×
                </Button>
              ))}
            </div>
          )}
          {upscaleSize && (
            <Hint className={target?.tooBig ? "text-destructive" : undefined}>
              {upscaleSize.width} × {upscaleSize.height}
              {target && ` → ${target.width} × ${target.height} (${Number(target.k.toFixed(3))}×, ${((target.width * target.height) / 1e6).toFixed(1)} megapixels)`}
              {target?.tooBig && ". That is too large: at most 16× and 16384 pixels on a side."}
            </Hint>
          )}
          <SelectField label="Upscale model" value={s.upscaler} onChange={(upscaler) => set({ upscaler })} options={UPSCALERS} />
          <SwitchField label="Enhance the details with Qwen first" hint="Slower, and small details can change" checked={s.enhance} onChange={(enhance) => set({ enhance })} />
        </>
      )}
      {mode.imagesLabel && <ImageList label={mode.imagesLabel} files={references} onChange={setReferences} max={MAX_IMAGES} />}
      {is("compose") && (
        <Field label={`Components (${components.length} of ${MAX_IMAGES})`}>
          {components.map((c, i) => (
            <div key={c.key} className="flex items-center gap-2">
              <div className="w-14 shrink-0">
                <Thumb file={c.thumb} index={i + 1} onRemove={() => setComponents(components.filter((x) => x !== c))} />
              </div>
              <Input aria-label={`What component ${i + 1} is`} placeholder="What is it? For example: the red lamp" value={c.label} onChange={(e) => setComponents(components.map((x) => (x === c ? { ...c, label: e.target.value } : x)))} />
            </div>
          ))}
          <Button type="button" variant="outline" onClick={addComponent} title="With nothing selected, the whole image is added">
            Add as a component
          </Button>
        </Field>
      )}

      <Section title="Settings" defaultOpen>
        <SelectField
          label="Model"
          hint="Quantized models need less GPU memory and download less, for slightly lower quality"
          value={models.variants.some((v) => v.name === s.variant) ? s.variant : ""}
          onChange={(variant) => set({ variant })}
          options={[
            { value: "", label: `Default${models.default ? ` (${models.default})` : ""}` },
            ...models.variants.map((v) => ({ value: v.name, label: v.label + (v.loaded ? " · loaded" : v.downloaded ? "" : ` · downloads ${v.approx_download_gb} GB`) })),
          ]}
          action={
            <Button type="button" variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => setManaging(true)}>
              <Settings2 className="size-3.5" /> Manage
            </Button>
          }
        />
        <Row>
          {!is(...OWN_SHAPE) && <SelectField label="Shape" hint={is("edit") && s.keepOutside ? "Automatic: like the input image. With a selection it always is, so that the rest fits around it" : "Automatic: like the input image, or square"} value={aspect} onChange={(a) => set({ aspects: { ...s.aspects, [mode.id]: a } })} options={[{ value: "auto", label: "Automatic" }, ...Object.keys(ASPECTS).map((a) => ({ value: a, label: a }))]} />}
          <SelectField label="Resolution" hint="As the side of a square. Larger is sharper but slower" value={s.resolution} onChange={(resolution) => set({ resolution })} options={RESOLUTIONS.map((r) => ({ value: r, label: r }))} />
          <NumberField label="Steps" hint="More can add detail but take longer. Turbo models always use 8" integer min={1} max={100} placeholder="40" value={s.steps} onChange={(steps) => set({ steps })} />
          <NumberField label="CFG" hint="How strictly to follow the prompt. 1 is off; higher, such as 4, takes twice as long" min={1} max={15} placeholder="1" value={s.cfg} onChange={(cfg) => set({ cfg })} />
          {!is("upscale") && <NumberField label="Images" hint="Variations to make in one go" integer min={1} max={8} placeholder="1" value={s.images} onChange={(images) => set({ images })} />}
        </Row>
        <SeedField value={s.seed} onChange={(seed) => set({ seed })} hint="The same seed and settings give the same image. Leave it empty for a new one every time" />
        {guided && <TextField label="Negative prompt" hint="What to steer away from" placeholder="blurry, extra fingers" value={s.negative} onChange={(negative) => set({ negative })} />}
        <SelectField label="Live preview" value={s.preview} onChange={(preview) => set({ preview })} options={[{ value: "fast", label: "Fast: rough, at every step" }, { value: "full", label: "Full quality: every 5 steps, a bit slower" }, { value: "off", label: "Off" }]} />
        {is("generate", "edit", "combine", "compose", "controlnet") && <SwitchField label="Transparent background" checked={s.transparent} onChange={(transparent) => set({ transparent })} />}
        {is("edit") && <SelectField label="Show the selection to the model as" value={s.maskMode} onChange={(maskMode) => set({ maskMode })} options={[{ value: "annotate", label: "A red outline on the image" }, { value: "reference", label: "A separate mask image" }]} />}
        {(is("edit", "face") || (is("controlnet") && s.inpaint)) && (
          <>
            <SwitchField label="Keep everything outside the selection as it is" checked={s.keepOutside} onChange={(keepOutside) => set({ keepOutside })} />
            {s.keepOutside && <SliderField label="Softness of the selection's edge" hint="How far the change fades into its surroundings, in pixels. 0 is a hard edge. Lower it if you see a halo, raise it if you see a seam" value={s.feather} fallback={is("face") ? 6 : 8} onChange={(feather) => set({ feather })} min={0} max={40} step={1} />}
          </>
        )}
        {is("face") && (
          <>
            <SwitchField label="Keep the hairstyle" checked={s.keepHair} onChange={(keepHair) => set({ keepHair })} />
            <SwitchField label="Keep the expression" checked={s.keepExpression} onChange={(keepExpression) => set({ keepExpression })} />
          </>
        )}
        {is("isolate") && (
          <>
            <SelectField label="Method" value={s.isolateMethod} onChange={(isolateMethod) => set({ isolateMethod })} options={[{ value: "model", label: "AI: follows the edges of the subject" }, { value: "mask", label: "The selection as it is: instant, without a model" }]} />
            <SwitchField label="Zoom in on the selection" hint="Best for small items" checked={s.crop} onChange={(crop) => set({ crop })} />
            <SwitchField label="Discard anything outside the selection" checked={s.clip} onChange={(clip) => set({ clip })} />
            <SwitchField label="Keep the original colours" checked={s.restore} onChange={(restore) => set({ restore })} />
            <SwitchField label="Keep the full size of the image" checked={s.keepCanvas} onChange={(keepCanvas) => set({ keepCanvas })} />
          </>
        )}
        {is("background") && (
          <>
            <SelectField label="Method" value={s.backgroundMethod} onChange={(backgroundMethod) => set({ backgroundMethod })} options={[{ value: "model", label: "Repaint the scene behind the subject, with matching light" }, { value: "composite", label: "Cut the subject out and paste it over the image" }]} />
            <SwitchField label="Keep the original pixels inside the selection" hint="Only for a tight selection" checked={s.keepSubject} onChange={(keepSubject) => set({ keepSubject })} />
          </>
        )}
      </Section>
    </>
  )

  const work = (id: string, file: File) => {
    set({ mode: id })
    if (id === "upscale") setSlot("upscale", file)
    else selection.open(file)
  }
  return (
    <>
      <ToolLayout
        wideResults
        settings={settings}
        onSubmit={submit}
        actions={<SubmitBar label={mode.run} queue={queue} error={error} />}
        results={
          <div className="space-y-6">
            {is("controlnet") && <ControlStage source={slots.control} control={control} onChange={setControl} options={{ type: s.controlType, isMap: s.controlIsMap, invert: s.controlInvert, hands: s.controlHands }} />}
            {usesEditor && (
              <SelectionEditor selection={selection} hint={mode.editor} onFiles={open}>
                {is("compose") && sources.length > 0 && (
                  <div className="flex flex-wrap gap-2">
                    {sources.map((file, i) => (
                      <div key={`${i} ${file.name}`} className="w-16">
                        <Thumb file={file} current={file === selection.file} onPick={() => file !== selection.file && selection.open(file)} onRemove={() => removeSource(file)} />
                      </div>
                    ))}
                  </div>
                )}
              </SelectionEditor>
            )}
            <Results queue={queue} onWork={work} onUse={(file) => take([file])} onSeed={(seed) => set({ seed })} onNewWorkspace={openWith} />
          </div>
        }
      />
      <ModelsDialog open={managing} onOpenChange={setManaging} />
    </>
  )
}

function useImageSize(file: File | null) {
  const [size, setSize] = useState<{ width: number; height: number } | null>(null)
  useEffect(() => {
    setSize(null)
    if (!file) return
    let gone = false
    createImageBitmap(file).then((b) => {
      if (!gone) setSize({ width: b.width, height: b.height })
      b.close()
    }, () => {})
    return () => {
      gone = true
    }
  }, [file])
  return size
}
