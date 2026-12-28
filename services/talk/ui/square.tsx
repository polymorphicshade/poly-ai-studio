import { useCallback, useEffect, useRef, useState } from "react"
import { SliderField } from "@/components/fields"
import { attempt } from "@/lib/api"
import { useLatest } from "@/lib/hooks"
import { type Face, largest, moved, pictureUrl, resized, SMALLEST, type Square } from "./api"

const STEPS: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }

/** The picture, and the square in it that speaks. It is stored a moment after it was changed. */
export function SquareEditor({ face, onChange }: { face: Face; onChange: (square: Square) => Promise<unknown> }) {
  const [square, setSquare] = useState(face.square)
  const box = useRef<HTMLDivElement>(null)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const from = useRef<{ x: number; y: number; square: Square } | null>(null)
  const unsaved = useRef<Square | null>(null)
  const latest = useLatest({ face, onChange })

  const save = useCallback(async () => {
    clearTimeout(timer.current)
    const next = unsaved.current
    if (!next) return
    unsaved.current = null
    if (!(await attempt(() => latest.current.onChange(next))) && !unsaved.current) setSquare(latest.current.face.square)
  }, [latest])
  useEffect(() => () => void save(), [save]) // another face was chosen
  // It was changed somewhere else.
  useEffect(() => {
    if (!unsaved.current) setSquare(latest.current.face.square)
  }, [face.version, latest])

  const change = (next: Square) => {
    setSquare(next)
    unsaved.current = next
    clearTimeout(timer.current)
    if (!from.current) timer.current = setTimeout(save, 500) // else when it is let go
  }
  const drop = () => {
    from.current = null
    void save()
  }
  const share = (n: number, of: number) => `${(100 * n) / of}%`

  return (
    <div className="space-y-3">
      <div ref={box} className="relative mx-auto w-fit overflow-hidden rounded-lg">
        <img src={pictureUrl(face)} alt={face.name} draggable={false} className="max-h-72 w-auto max-w-full" />
        {/* biome-ignore lint: there is no element for something that is moved */}
        <div
          role="application"
          tabIndex={0}
          aria-label="The part that speaks. Move it with the arrow keys"
          className="focus-visible:ring-ring absolute cursor-move touch-none border-2 border-white shadow-[0_0_0_9999px_#0009] outline-none focus-visible:ring-[3px]"
          style={{ left: share(square.x, face.width), top: share(square.y, face.height), width: share(square.size, face.width), height: share(square.size, face.height) }}
          onPointerDown={(e) => {
            e.currentTarget.setPointerCapture(e.pointerId)
            from.current = { x: e.clientX, y: e.clientY, square }
          }}
          onPointerMove={(e) => {
            if (!from.current || !box.current) return
            const pixels = face.width / box.current.clientWidth
            const { x, y, square: start } = from.current
            change(moved(start, start.x + (e.clientX - x) * pixels, start.y + (e.clientY - y) * pixels, face))
          }}
          onPointerUp={drop}
          onPointerCancel={drop}
          onKeyDown={(e) => {
            const step = STEPS[e.key]
            if (!step) return
            e.preventDefault()
            const by = Math.max(1, Math.round(square.size / 50))
            change(moved(square, square.x + step[0] * by, square.y + step[1] * by, face))
          }}
        />
      </div>
      <SliderField
        label="Size of the square"
        hint={`Drag the square to move it. The whole head and a little of the shoulders should be in it. ${face.whole ? "Only this part moves" : "The videos show only this part"}`}
        value={square.size}
        min={Math.min(SMALLEST, largest(face))}
        max={largest(face)}
        step={1}
        onChange={(size) => size && change(resized(square, size, face))}
      />
    </div>
  )
}
