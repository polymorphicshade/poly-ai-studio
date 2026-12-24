export function seconds(value: number | null | undefined): string {
  if (value == null) return "?"
  if (value < 60) return `${Number(value.toFixed(1))} s`
  const total = Math.round(value)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  return h ? `${h} h ${m} min` : `${m} min ${total % 60} s`
}

export function bytes(value: number): string {
  if (value < 1024) return `${value} B`
  const units = ["KB", "MB", "GB"]
  let n = value / 1024
  let i = 0
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024
    i++
  }
  return `${n < 10 ? n.toFixed(1) : Math.round(n)} ${units[i]}`
}

/** "very_slow" -> "Very slow" */
export const title = (text: string) => (text.charAt(0).toUpperCase() + text.slice(1)).replaceAll("_", " ")

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/** A short id. crypto.randomUUID isn't there on plain http pages. */
export const uid = () => Array.from(crypto.getRandomValues(new Uint8Array(6)), (b) => b.toString(36).padStart(2, "0")).join("")
