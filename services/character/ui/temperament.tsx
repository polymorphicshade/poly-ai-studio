import { RotateCcw } from "lucide-react"
import { Hint, SliderField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { MOODS } from "./api"

const LEANINGS = Object.entries(MOODS).filter(([mood]) => mood !== "neutral")

/** What the character is like at heart: a slider for each mood. */
export function TemperamentEditor({ value, onChange, name }: { value: Record<string, number>; onChange: (temperament: Record<string, number>) => void; name: string }) {
  const set = (mood: string, weight: number | null) => {
    const { [mood]: _, ...others } = value
    onChange(weight ? { ...others, [mood]: Math.min(100, Math.max(0, weight)) } : others)
  }
  return (
    <div className="space-y-4">
      <div className="flex items-start gap-3">
        <Hint className="flex-1">
          The moods {name} leans towards, whatever happens. The moment still decides what {name} feels, and this shines through, in the words and in the voice: someone sarcastic who is thrilled is thrilled with a hint of sarcasm. The stronger the feeling of the moment, the more it covers. One to three moods work best.
        </Hint>
        <Button type="button" variant="outline" size="sm" disabled={!Object.keys(value).length} onClick={() => onChange({})}>
          <RotateCcw /> None
        </Button>
      </div>
      <div className="grid gap-x-8 gap-y-4 sm:grid-cols-2">
        {LEANINGS.map(([mood, { emoji, label }]) => (
          <SliderField key={mood} label={`${emoji} ${label}`} value={value[mood] ?? 0} onChange={(weight) => set(mood, weight)} min={0} max={100} step={5} />
        ))}
      </div>
    </div>
  )
}
