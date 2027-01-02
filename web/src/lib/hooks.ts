import { createContext, useCallback, useContext, useEffect, useRef, useState, useSyncExternalStore } from "react"

/** Whether the tab (and workspace) a component is in can be seen. Hidden ones stay mounted, so their work goes on. */
export const Visible = createContext(true)
export const useVisible = () => useContext(Visible)

const PREFIX = "ai-studio."

export function readStored<T>(key: string, fallback: T): T {
  try {
    const text = localStorage.getItem(PREFIX + key)
    if (text === null) return fallback
    const value = JSON.parse(text)
    // Settings added since it was stored get their default.
    return fallback && typeof fallback === "object" && !Array.isArray(fallback) ? { ...fallback, ...value } : value
  } catch {
    return fallback
  }
}

export function writeStored(key: string, value: unknown) {
  try {
    if (value === undefined) localStorage.removeItem(PREFIX + key)
    else localStorage.setItem(PREFIX + key, JSON.stringify(value))
  } catch {
    // Storage is full or turned off: the settings just aren't remembered.
  }
}

/** useState that survives a reload. */
export function useStored<T>(key: string, initial: T): [T, React.Dispatch<React.SetStateAction<T>>] {
  const [value, setValue] = useState<T>(() => readStored(key, initial))
  const first = useRef(true)
  useEffect(() => {
    if (first.current) {
      first.current = false
      return
    }
    writeStored(key, value)
  }, [key, value])
  return [value, setValue]
}

/** Stored settings with a setter for a few of them at a time. */
export function useSettings<T extends object>(key: string, initial: T): [T, (patch: Partial<T> | ((now: T) => Partial<T>)) => void] {
  const [value, setValue] = useStored(key, initial)
  const patch = useCallback((change: Partial<T> | ((now: T) => Partial<T>)) => setValue((now) => ({ ...now, ...(typeof change === "function" ? change(now) : change) })), [setValue])
  return [value, patch]
}

/** An address for a blob or file, released when it changes. */
export function useObjectUrl(blob: Blob | null | undefined): string | undefined {
  const [url, setUrl] = useState<string>()
  useEffect(() => {
    if (!blob) return setUrl(undefined)
    const made = URL.createObjectURL(blob)
    setUrl(made)
    return () => URL.revokeObjectURL(made)
  }, [blob])
  return url
}

/** Whether the page is too narrow for two columns, as on a phone or a tablet that is held upright: below "lg" in the classes. */
export function useNarrow() {
  const query = "(max-width: 1023.98px)"
  return useSyncExternalStore(
    (changed) => {
      const media = matchMedia(query)
      media.addEventListener("change", changed)
      return () => media.removeEventListener("change", changed)
    },
    () => matchMedia(query).matches,
  )
}

/** The newest value, for callbacks that outlive a render. */
export function useLatest<T>(value: T) {
  const ref = useRef(value)
  useEffect(() => {
    ref.current = value
  })
  return ref
}

/** Calls ``work`` now and then again ``ms`` after it is done, while ``on``. */
export function usePolling(work: () => Promise<unknown>, ms: number, on = true) {
  const latest = useLatest(work)
  useEffect(() => {
    if (!on) return
    let timer: ReturnType<typeof setTimeout>
    let stopped = false
    const tick = async () => {
      if (!document.hidden) await latest.current().catch(() => {})
      if (!stopped) timer = setTimeout(tick, ms)
    }
    tick()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [ms, on, latest])
}
