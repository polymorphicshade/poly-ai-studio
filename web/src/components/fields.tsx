import { cn } from "cn"
import { ChevronRight, Dices } from "lucide-react"
import { createContext, useContext, useEffect, useId, useState } from "react"
import { Button } from "./ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "./ui/collapsible"
import { Input } from "./ui/input"
import { Label } from "./ui/label"
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from "./ui/select"
import { Slider } from "./ui/slider"
import { Switch } from "./ui/switch"
import { Textarea } from "./ui/textarea"

const FieldId = createContext<string | undefined>(undefined)
/** The id of the control in a Field, for its label. */
export const useFieldId = () => useContext(FieldId)

/** A labelled control with an optional explanation. */
export function Field({ label, hint, action, className, style, children }: { label?: React.ReactNode; hint?: React.ReactNode; action?: React.ReactNode; className?: string; style?: React.CSSProperties; children: React.ReactNode }) {
  const id = useId()
  return (
    <div className={cn("grid grid-cols-1 content-start gap-1.5", className)} style={style}>
      {(label || action) && (
        <div className="flex min-h-5 items-center justify-between gap-2">
          {label && <Label htmlFor={id}>{label}</Label>}
          {action}
        </div>
      )}
      <FieldId value={id}>{children}</FieldId>
      {hint && <Hint>{hint}</Hint>}
    </div>
  )
}

export function Hint({ className, ...props }: React.ComponentProps<"p">) {
  return <p className={cn("text-muted-foreground text-xs leading-relaxed", className)} {...props} />
}

export function Row({ className, ...props }: React.ComponentProps<"div">) {
  return <div className={cn("grid grid-cols-[repeat(auto-fit,minmax(8.5rem,1fr))] gap-x-4 gap-y-4", className)} {...props} />
}

export function TextField({ label, hint, value, onChange, ...props }: Omit<React.ComponentProps<"input">, "onChange" | "value"> & { label?: React.ReactNode; hint?: React.ReactNode; value: string; onChange: (value: string) => void }) {
  return (
    <Field label={label} hint={hint}>
      <TextInput value={value} onChange={onChange} {...props} />
    </Field>
  )
}

function TextInput({ onChange, ...props }: Omit<React.ComponentProps<"input">, "onChange"> & { onChange: (value: string) => void }) {
  return <Input id={useFieldId()} onChange={(e) => onChange(e.target.value)} {...props} />
}

export function TextArea({ label, hint, action, value, onChange, className, ...props }: Omit<React.ComponentProps<"textarea">, "onChange" | "value"> & { label?: React.ReactNode; hint?: React.ReactNode; action?: React.ReactNode; value: string; onChange: (value: string) => void }) {
  return (
    <Field label={label} hint={hint} action={action}>
      <AreaInput value={value} onChange={onChange} className={className} {...props} />
    </Field>
  )
}

function AreaInput({ onChange, className, ...props }: Omit<React.ComponentProps<"textarea">, "onChange"> & { onChange: (value: string) => void }) {
  return <Textarea id={useFieldId()} className={cn("max-h-[60dvh] min-h-20", className)} onChange={(e) => onChange(e.target.value)} {...props} />
}

export type Option = { value: string; label: string; group?: string }
const NONE = "__none" // Radix has no empty values

export function SelectField({ label, hint, action, value, onChange, options, placeholder, disabled, className }: { label?: React.ReactNode; hint?: React.ReactNode; action?: React.ReactNode; value: string; onChange: (value: string) => void; options: Option[]; placeholder?: string; disabled?: boolean; className?: string }) {
  return (
    <Field label={label} hint={hint} action={action} className={className}>
      <Picker value={value} onChange={onChange} options={options} placeholder={placeholder} disabled={disabled} />
    </Field>
  )
}

export function Picker({ value, onChange, options, placeholder, disabled, className, size, position, ...aria }: { value: string; onChange: (value: string) => void; options: Option[]; placeholder?: string; disabled?: boolean; className?: string; size?: "sm" | "default"; /** popper: next to the box, which shows more of a long list near the edge of the page. */ position?: "popper"; "aria-label"?: string }) {
  const id = useFieldId()
  const groups = [...new Set(options.map((o) => o.group))]
  const item = (o: Option) => (
    <SelectItem key={o.value} value={o.value || NONE}>
      {o.label}
    </SelectItem>
  )
  return (
    <Select value={value || NONE} onValueChange={(v) => onChange(v === NONE ? "" : v)} disabled={disabled}>
      <SelectTrigger id={id} size={size} className={cn("w-full min-w-0 [&>span]:truncate", className)} {...aria}>
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent position={position}>
        {groups.map((group) => (
          <SelectGroup key={group ?? ""}>
            {group && <SelectLabel>{group}</SelectLabel>}
            {options.filter((o) => o.group === group).map(item)}
          </SelectGroup>
        ))}
      </SelectContent>
    </Select>
  )
}

/** A number, or null while the box is empty. Out of range numbers are corrected on leaving it. */
export function NumberInput({ value, onChange, min, max, integer, ...props }: Omit<React.ComponentProps<"input">, "onChange" | "value" | "min" | "max"> & { value: number | null; onChange: (value: number | null) => void; min?: number | null; max?: number | null; integer?: boolean }) {
  const id = useFieldId()
  const [text, setText] = useState(value == null ? "" : String(value))
  useEffect(() => {
    setText((now) => (now !== "" && Number(now) === value ? now : value == null ? "" : String(value)))
  }, [value])
  const read = (s: string) => {
    const n = s.trim() === "" ? Number.NaN : Number(s)
    return Number.isNaN(n) ? null : integer ? Math.round(n) : n
  }
  return (
    <Input
      id={id}
      type="number"
      inputMode={integer ? "numeric" : "decimal"}
      min={min ?? undefined}
      max={max ?? undefined}
      step={integer ? 1 : "any"}
      value={text}
      onChange={(e) => {
        setText(e.target.value)
        onChange(read(e.target.value))
      }}
      onBlur={() => {
        const n = read(text)
        const fixed = n == null ? null : Math.min(max ?? Number.POSITIVE_INFINITY, Math.max(min ?? Number.NEGATIVE_INFINITY, n))
        setText(fixed == null ? "" : String(fixed))
        if (fixed !== value) onChange(fixed)
      }}
      {...props}
    />
  )
}

export function NumberField({ label, hint, className, ...props }: React.ComponentProps<typeof NumberInput> & { label?: React.ReactNode; hint?: React.ReactNode }) {
  return (
    <Field label={label} hint={hint} className={className}>
      <NumberInput {...props} />
    </Field>
  )
}

export function SeedField({ value, onChange, hint = "Leave it empty for a new result every time" }: { value: number | null; onChange: (value: number | null) => void; hint?: string }) {
  return (
    <Field label="Seed" hint={hint}>
      <div className="flex gap-1.5">
        <NumberInput integer min={0} max={2 ** 31 - 1} value={value} onChange={onChange} placeholder="Random" />
        <Button type="button" variant="outline" size="icon" title="Pick a random seed and keep it" onClick={() => onChange(Math.floor(Math.random() * 2 ** 31))}>
          <Dices />
        </Button>
      </div>
    </Field>
  )
}

/** A slider with its number in a box. ``fallback`` is what applies, greyed, while the value is null. */
export function SliderField({ label, hint, value, fallback, onChange, min, max, step, disabled }: { label: React.ReactNode; hint?: React.ReactNode; value: number | null; fallback?: number; onChange: (value: number | null) => void; min: number; max: number; step: number; disabled?: boolean }) {
  const shown = value ?? fallback ?? min
  const decimals = (String(step).split(".")[1] ?? "").length
  return (
    <Field
      label={label}
      hint={hint}
      action={
        <NumberInput
          value={value}
          placeholder={fallback == null ? undefined : String(fallback)}
          onChange={onChange}
          min={min}
          max={max}
          integer={decimals === 0}
          disabled={disabled}
          className="h-7 w-20 px-2 text-right text-xs tabular-nums [appearance:textfield] md:text-xs [&::-webkit-inner-spin-button]:appearance-none"
        />
      }
    >
      <Slider aria-label={typeof label === "string" ? label : undefined} value={[shown]} min={min} max={max} step={step} disabled={disabled} onValueChange={([v]) => onChange(Number(v.toFixed(decimals)))} className="py-1.5" />
    </Field>
  )
}

export function SwitchField({ label, hint, checked, onChange, disabled }: { label: React.ReactNode; hint?: React.ReactNode; checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean }) {
  const id = useId()
  return (
    <div className="flex items-start gap-3">
      <Switch id={id} checked={checked} onCheckedChange={onChange} disabled={disabled} className="mt-0.5" />
      <div className="grid grid-cols-1 gap-1">
        <Label htmlFor={id} className="leading-snug">
          {label}
        </Label>
        {hint && <Hint>{hint}</Hint>}
      </div>
    </div>
  )
}

/** A few choices next to each other. */
export function Segmented<T extends string>({ value, onChange, options, className, ...aria }: { value: T; onChange: (value: T) => void; options: { value: T; label: React.ReactNode; title?: string; disabled?: boolean }[]; className?: string; "aria-label"?: string }) {
  return (
    <div role="radiogroup" className={cn("bg-muted flex flex-wrap gap-0.5 rounded-lg p-0.5", className)} {...aria}>
      {options.map((o) => (
        // biome-ignore lint: a button with the radio role, so that it can hold anything
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          title={o.title}
          disabled={o.disabled}
          onClick={() => onChange(o.value)}
          className={cn(
            "focus-visible:ring-ring/50 inline-flex min-h-7 pointer-coarse:min-h-8 flex-1 items-center justify-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium whitespace-nowrap outline-none transition-colors focus-visible:ring-[3px] disabled:opacity-50",
            o.value === value ? "bg-background text-foreground shadow-sm dark:bg-accent" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

/** Settings most people leave alone. */
export function Section({ title, note, defaultOpen = false, children }: { title: React.ReactNode; note?: React.ReactNode; defaultOpen?: boolean; children: React.ReactNode }) {
  return (
    <Collapsible defaultOpen={defaultOpen} className="rounded-lg border">
      <CollapsibleTrigger className="group focus-visible:ring-ring/50 flex w-full items-center gap-2 rounded-lg px-3 py-2.5 text-left font-medium outline-none focus-visible:ring-[3px]">
        <ChevronRight className="text-muted-foreground size-4 transition-transform group-data-[state=open]:rotate-90" />
        {title}
        {note && <span className="text-muted-foreground ml-auto truncate text-xs font-normal">{note}</span>}
      </CollapsibleTrigger>
      <CollapsibleContent className="grid grid-cols-1 gap-4 border-t p-3">{children}</CollapsibleContent>
    </Collapsible>
  )
}

export function Notice({ tone = "error", className, children }: { tone?: "error" | "warning" | "info"; className?: string; children: React.ReactNode }) {
  if (!children) return null
  const tones = {
    error: "border-destructive/40 bg-destructive/10 text-destructive",
    warning: "border-warning/40 bg-warning/10 text-warning",
    info: "border-border bg-muted text-muted-foreground",
  }
  return (
    <div role={tone === "error" ? "alert" : "status"} className={cn("rounded-md border px-3 py-2 text-xs leading-relaxed break-words whitespace-pre-line", tones[tone], className)}>
      {children}
    </div>
  )
}
