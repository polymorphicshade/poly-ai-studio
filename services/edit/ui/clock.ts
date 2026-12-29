import { useSyncExternalStore } from "react"

/** Where the video is, and whether it plays. It changes with every frame, so only what shows the time listens to it. */
export class Clock {
  time = 0
  playing = false
  private listeners = new Set<() => void>()

  set(time: number) {
    if (time === this.time) return
    this.time = time
    this.tell()
  }

  play(on: boolean) {
    if (on === this.playing) return
    this.playing = on
    this.tell()
  }

  /** ``length``: of the whole video. From its end, it plays from the beginning. */
  toggle(length: number) {
    if (!this.playing && this.time >= length - 0.05) this.set(0)
    this.play(!this.playing && length > 0)
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }

  private tell() {
    for (const listener of this.listeners) listener()
  }
}

/** Something about the clock. The component is only drawn again when that changes. */
export const useClock = <T extends string | number | boolean>(clock: Clock, read: (clock: Clock) => T): T => useSyncExternalStore(clock.subscribe, () => read(clock))

/** 1:02.5 */
export function stamp(seconds: number, digits = 1): string {
  const unit = 10 ** digits
  const rounded = Math.round(seconds * unit) / unit
  const minutes = Math.floor(rounded / 60)
  return `${minutes}:${(rounded - minutes * 60).toFixed(digits).padStart(digits ? digits + 3 : 2, "0")}`
}
