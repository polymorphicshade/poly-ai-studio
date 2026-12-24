import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"

/** A moment of silence. Playing it with a click is what lets phones play the replies that come later without one. */
const SILENCE = "data:audio/wav;base64,UklGRkwAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YSgAAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICA"

type Clip = { id: number; url: string }

/** Plays voice messages one after the other. New ones wait while ``on`` is false. */
export function usePlayer(on: boolean) {
  const audio = useRef<HTMLAudioElement | null>(null)
  const queue = useRef<Clip[]>([])
  const [playing, setPlaying] = useState<number | null>(null)
  const ready = useRef(on)
  ready.current = on

  const next = useCallback(() => {
    const clip = ready.current ? queue.current.shift() : undefined
    if (!clip) return setPlaying(null)
    setPlaying(clip.id)
    const element = audio.current!
    element.src = clip.url
    element.play().catch((e: DOMException) => {
      if (e.name === "AbortError") return // another one was started
      setPlaying(null)
      if (e.name === "NotAllowedError") toast.info("Your browser doesn't let the voice play by itself. Press play on the message, and allow sound for this page.")
      else toast.error("The recording can't be played")
    })
  }, [])

  useEffect(() => {
    const element = new Audio()
    audio.current = element
    element.addEventListener("ended", next)
    return () => {
      element.removeEventListener("ended", next)
      element.pause()
    }
  }, [next])

  const idle = playing === null
  useEffect(() => {
    if (on && idle && queue.current.length) next()
  }, [on, idle, next])

  const stop = useCallback(() => {
    queue.current = []
    audio.current?.pause()
    setPlaying(null)
  }, [])
  const play = useCallback((clip: Clip) => {
    queue.current = [clip]
    next()
  }, [next])
  const add = useCallback((clip: Clip) => {
    queue.current.push(clip)
    if (audio.current?.paused || audio.current?.ended || audio.current?.src === SILENCE) next()
  }, [next])
  const unlock = useCallback(() => {
    const element = audio.current
    if (!element || element.src) return
    element.src = SILENCE
    element.play().catch(() => {})
  }, [])
  return { playing, play, add, stop, unlock }
}
export type Player = ReturnType<typeof usePlayer>
