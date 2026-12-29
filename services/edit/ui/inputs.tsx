import { NumberField, SliderField } from "@/components/fields"

type Props = { label: string; hint?: React.ReactNode; value: number; min: number; max: number; onChange: (value: number) => void }

/** What is typed only counts once it is possible: the timeline is saved while someone types. */
const possible = ({ min, max, onChange }: Props) => (value: number | null) => {
  if (value != null && value >= min && value <= max) onChange(value)
}

export const Slide = ({ step, ...props }: Props & { step: number }) => <SliderField {...props} step={step} fallback={props.value} onChange={possible(props)} />
export const Num = (props: Props) => <NumberField {...props} placeholder={String(props.value)} onChange={possible(props)} />
