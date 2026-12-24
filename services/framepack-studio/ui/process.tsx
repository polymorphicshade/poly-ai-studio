import { ArrowDown, ArrowUp, RotateCcw, X } from "lucide-react"
import { Hint, NumberField, Picker, Row, Section, SelectField, SliderField, SwitchField, TextField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { title, uid } from "@/lib/format"
import { API, type Options, useData } from "./api"
import { SavedBar } from "./saved"
import { operations, type Step } from "./settings"

const NAMES: Record<string, string> = { upscale: "Upscale", interpolate: "Smooth or change speed", filters: "Colours and filters", loop: "Loop", export: "Convert" }

export function newStep(op: string, post: Options["postprocess"]): Step {
  const start: Record<string, object> = {
    upscale: { model: Object.keys(post.upscale_models)[0], tile: 0 },
    interpolate: { interpolation: "2x", speed: 1 },
    loop: { type: "loop", loops: 1 },
    export: { format: "mp4", quality: 85, max_width: 1024 },
  }
  return { key: uid(), op, ...start[op] }
}

/** What is done to a video, one step after another. */
export function Steps({ steps, onChange }: { steps: Step[]; onChange: (steps: Step[]) => void }) {
  const { options: { postprocess: post }, workflows } = useData()
  const change = (i: number) => (patch: Record<string, unknown>) => onChange(steps.map((s, at) => (at === i ? { ...s, ...patch } : s)))
  const swap = (a: number, b: number) => onChange(steps.map((s, i) => (i === a ? steps[b] : i === b ? steps[a] : s)))
  return (
    <div className="space-y-3">
      <SavedBar label="Saved workflows" what="these steps" names={Object.keys(workflows)} path={`${API}/workflows`} make={() => operations(steps)} onLoad={(name) => onChange(workflows[name].map((step) => ({ key: uid(), ...step })))} />
      {steps.map((step, i) => (
        <section key={step.key} aria-label={NAMES[step.op]} className="space-y-4 rounded-lg border p-3">
          <div className="flex items-center gap-1">
            <h3 className="mr-auto font-medium">
              {i + 1}. {NAMES[step.op]}
            </h3>
            <Button type="button" variant="ghost" size="icon" className="size-7" aria-label="Move up" disabled={i === 0} onClick={() => swap(i, i - 1)}>
              <ArrowUp />
            </Button>
            <Button type="button" variant="ghost" size="icon" className="size-7" aria-label="Move down" disabled={i === steps.length - 1} onClick={() => swap(i, i + 1)}>
              <ArrowDown />
            </Button>
            <Button type="button" variant="ghost" size="icon" className="size-7" aria-label="Remove this step" onClick={() => onChange(steps.toSpliced(i, 1))}>
              <X />
            </Button>
          </div>
          <StepFields step={step} change={change(i)} post={post} />
        </section>
      ))}
      <Picker aria-label="Add a step" value="" onChange={(op) => op && onChange([...steps, newStep(op, post)])} options={[{ value: "", label: "Add a step…" }, ...Object.entries(NAMES).map(([value, label]) => ({ value, label }))]} />
      {steps.length > 0 && (
        <Button type="button" variant="ghost" size="sm" onClick={() => onChange([])}>
          <RotateCcw /> Remove all steps
        </Button>
      )}
      <Section title="Tips">
        <ul className="text-muted-foreground list-disc space-y-1.5 pl-4 text-xs leading-relaxed">
          <li>The steps run from top to bottom. Smoothing before upscaling is much faster, as there are fewer pixels to work on.</li>
          <li>If the GPU runs out of memory while upscaling, choose smaller tiles.</li>
          <li>"Use less memory" works frame by frame, for videos that don't fit into the computer's memory. It is slower, and can't change the speed.</li>
          <li>For 4x as many frames of a long video, add two smoothing steps of 2x that use less memory.</li>
          <li>Put Convert last. A GIF gets big quickly: a smaller width helps most.</li>
        </ul>
      </Section>
    </div>
  )
}

function StepFields({ step, change, post }: { step: Step; change: (patch: Record<string, unknown>) => void; post: Options["postprocess"] }) {
  const text = (key: string) => String(step[key] ?? "")
  const number = (key: string) => (typeof step[key] === "number" ? step[key] : null)
  const on = (key: string) => step[key] === true
  const streaming = <SwitchField label="Use less memory" hint="For long or large videos" checked={on("streaming")} onChange={(streaming) => change({ streaming })} />
  switch (step.op) {
    case "upscale": {
      const model = post.upscale_models[text("model")]
      return (
        <>
          <SelectField label="Model" hint={model?.description} value={text("model")} onChange={(model) => change({ model, scale: null })} options={Object.keys(post.upscale_models).map((m) => ({ value: m, label: m }))} />
          <SliderField label="Scale" value={number("scale")} fallback={model?.scale ?? 4} min={1} max={model?.scale ?? 4} step={0.1} onChange={(scale) => change({ scale })} />
          {text("model").includes("general-x4v3") && <SliderField label="Denoise" value={number("denoise")} fallback={0.5} min={0} max={1} step={0.05} onChange={(denoise) => change({ denoise })} />}
          <SelectField label="Tiles" hint="Smaller tiles need less GPU memory" value={text("tile")} onChange={(tile) => change({ tile: Number(tile) })} options={post.tile_sizes.map((t) => ({ value: String(t), label: t ? `${t} pixels` : "None" }))} />
          <SwitchField label="Restore faces" checked={on("enhance_face")} onChange={(enhance_face) => change({ enhance_face })} />
          {streaming}
        </>
      )
    }
    case "interpolate":
      return (
        <>
          <SelectField label="Extra frames" hint="Frames made in between, for smoother motion" value={text("interpolation")} onChange={(interpolation) => change({ interpolation })} options={post.interpolation.map((v) => ({ value: v, label: v === "none" ? "None" : `${v} as many` }))} />
          {!on("streaming") && <SliderField label="Speed" hint="Below 1 slows the video down" value={number("speed")} fallback={1} min={0.25} max={4} step={0.05} onChange={(speed) => change({ speed })} />}
          {streaming}
        </>
      )
    case "filters":
      return <Filters step={step} change={change} post={post} />
    case "loop":
      return (
        <Row>
          <SelectField label="How" value={text("type")} onChange={(type) => change({ type })} options={post.loop_types.map((v) => ({ value: v, label: v === "loop" ? "Start again" : "Back and forth" }))} />
          <NumberField label="Repeats" integer min={1} max={10} placeholder="1" value={number("loops")} onChange={(loops) => change({ loops })} />
        </Row>
      )
    default:
      return (
        <>
          <Row>
            <SelectField label="Format" value={text("format")} onChange={(format) => change({ format })} options={post.export_formats.map((v) => ({ value: v, label: v.toUpperCase() }))} />
            <NumberField label="Largest width" integer min={256} max={2048} placeholder="1024" value={number("max_width")} onChange={(max_width) => change({ max_width })} />
          </Row>
          <SliderField label="Quality" value={number("quality")} fallback={85} min={0} max={100} step={1} onChange={(quality) => change({ quality })} />
          <TextField label="File name (optional)" value={text("name")} onChange={(name) => change({ name })} />
        </>
      )
  }
}

function Filters({ step, change, post }: { step: Step; change: (patch: Record<string, unknown>) => void; post: Options["postprocess"] }) {
  const presets = post.filter_presets
  const none = Object.fromEntries(Object.keys(post.filters).map((name) => [name, null]))
  return (
    <>
      <SavedBar label="Look" what="these filters" instant names={Object.keys(presets).filter((name) => name !== "none")} path={`${API}/filter-presets`} make={() => Object.fromEntries(Object.keys(none).flatMap((name) => (typeof step[name] === "number" ? [[name, step[name]]] : [])))} onLoad={(name) => change({ ...none, ...presets[name] })} />
      <Section title="Adjust" defaultOpen>
        <Hint>An empty box leaves that part of the video as it is.</Hint>
        {Object.entries(post.filters).map(([name, limits]) => (
          <SliderField key={name} label={title(name)} value={(step[name] as number | null) ?? null} fallback={limits.default} min={limits.min} max={limits.max} step={limits.max > 10 ? 1 : 0.1} onChange={(value) => change({ [name]: value })} />
        ))}
        <Button type="button" variant="ghost" size="sm" className="justify-self-start" onClick={() => change(none)}>
          <RotateCcw /> Reset all
        </Button>
      </Section>
    </>
  )
}
