import { Field, Hint, Picker, TextArea, TextField } from "@/components/fields"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { plural, title } from "@/lib/format"
import { useData } from "./api"
import { type Axis, axisValues, countValues } from "./settings"

const PLACES = ["Columns", "Rows", "Blocks of rows"]
const NAMES: Record<string, string> = { magcache: "MagCache", teacache: "TeaCache", none: "None", f1: "F1", green: "Green screen" }

/** What changes from video to video in a plot. */
export function Axes({ axes, onChange, hasImage, hasEnd, hasFace }: { axes: Axis[]; onChange: (axes: Axis[]) => void; hasImage: boolean; hasEnd: boolean; hasFace: boolean }) {
  const { options: { plot, latent_types, caches } } = useData()
  const choices: Record<string, string[]> = { model: ["original", "f1"], latent_type: latent_types, cache: caches }
  const count = axes.reduce((n, a) => n * countValues(axisValues(a, plot.axes)), axes.length ? 1 : 0)
  const start = (axis: string): Axis => {
    const { example } = plot.axes[axis]
    return { axis, values: Array.isArray(example) ? example.join("\n") : example }
  }
  return (
    <div className="space-y-4 rounded-lg border p-3">
      {[...axes, ...(axes.length < PLACES.length ? [null] : [])].map((axis, i) => {
        const usedElsewhere = (name: string) => axes.some((a, at) => at !== i && a.axis === name && plot.axes[name].kind !== "text")
        const options = Object.entries(plot.axes)
          .filter(([name]) => name === axis?.axis || (!usedElsewhere(name) && (name !== "latent_type" || !hasImage) && (name !== "end_frame_strength" || hasEnd) && (name !== "face_strength" || hasFace)))
          .map(([value, { label }]) => ({ value, label }))
        const set = (values: string) => onChange(axes.map((a, at) => (at === i ? { ...a, values } : a)))
        const known = axis && plot.axes[axis.axis]
        const picked = axis ? axis.values.split("\n") : []
        return (
          <div key={PLACES[i]} className="space-y-2">
            <Field label={PLACES[i]}>
              <Picker aria-label={PLACES[i]} value={axis?.axis ?? ""} onChange={(name) => onChange(name ? [...axes.slice(0, i), start(name), ...axes.slice(i + 1)] : axes.toSpliced(i, 1))} options={[{ value: "", label: "Nothing" }, ...options]} />
            </Field>
            {axis && known?.kind === "number" && <TextField aria-label={`Values for the ${PLACES[i].toLowerCase()}`} hint="15, 20, 30 are three values, and 15-30 [4] four from 15 to 30" value={axis.values} onChange={set} />}
            {axis && known?.kind === "text" && (
              <TextArea aria-label={`Values for the ${PLACES[i].toLowerCase()}`} className="min-h-20" placeholder={axis.axis === "prompt_replace" ? "red\nblue\ngreen" : "at night\nin the rain"} hint={axis.axis === "prompt_replace" ? "One on each line. The first is what the prompt says now, and is replaced by the others" : "One on each line. Each is added to the end of the prompt"} value={axis.values} onChange={set} />
            )}
            {axis && known?.kind === "choice" && (
              <div className="flex flex-wrap gap-x-5 gap-y-2">
                {choices[axis.axis]?.map((choice) => (
                  <Label key={choice} className="font-normal">
                    <Switch checked={picked.includes(choice)} onCheckedChange={(on) => set((on ? [...picked.filter(Boolean), choice] : picked.filter((v) => v !== choice)).join("\n"))} />
                    {NAMES[choice] ?? title(choice)}
                  </Label>
                ))}
              </div>
            )}
          </div>
        )
      })}
      <Hint className={count > plot.max_videos ? "text-destructive" : undefined}>
        {count > plot.max_videos ? `That would be ${count} videos. A plot can have ${plot.max_videos}.` : `Makes ${plural(count, "video")}, and one with all of them side by side.`}
      </Hint>
    </div>
  )
}
