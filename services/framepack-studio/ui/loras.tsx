import { Hint, Section, SliderField, SwitchField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { attempt } from "@/lib/api"
import { useData } from "./api"

export function Loras({ values, onChange }: { values: Record<string, number>; onChange: (values: Record<string, number>) => void }) {
  const { loras, reload } = useData()
  const names = [...new Set([...loras.loras, ...Object.keys(values)])]
  const chosen = Object.keys(values).length
  return (
    <Section title="LoRAs" note={chosen ? `${chosen} in use` : undefined}>
      {!names.length && <Hint>None found. Add LoRA files with the file button at the top right, under Models.</Hint>}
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
