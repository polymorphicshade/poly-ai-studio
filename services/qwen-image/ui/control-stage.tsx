import { Loader2 } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { Hint, Notice } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Switch } from "@/components/ui/switch"
import { form, message, request } from "@/lib/api"
import { useLatest } from "@/lib/hooks"
import { type Pose, progressOf, runJob } from "./api"
import { CONTROL_TYPES } from "./modes"
import { addFigure, drawPose, hideJoint, JOINTS, jointAt, mirrorFigure, move } from "./pose"

/** What the image has to follow: a map made from the source, or a pose. ``extracted``: the pose was found in the source, not made by hand. */
export type Control = { map: { file: Blob; type: string } | null; pose: Pose | null; extracted: boolean }
export const NO_CONTROL: Control = { map: null, pose: null, extracted: false }

/** What is left when there is another source, or none. A pose comes before a source, so one from the old source would go on being used. */
export function withSource(control: Control, source: File | null): Control {
  return source && control.extracted ? NO_CONTROL : { ...control, map: null }
}

export type ControlOptions = { type: string; isMap: boolean; invert: boolean; hands: boolean }

const hasPose = (type: string, pose: Pose | null): pose is Pose => type === "pose" && !!pose?.people.length

/** The control signal as fields of a request, or null when there is none. Without a map, the server makes it from the source. */
export function controlFields({ map, pose }: Control, source: File | null, { type, isMap, invert, hands }: ControlOptions): Record<string, unknown> | null {
  if (hasPose(type, pose)) return { pose: { ...pose, people: pose.people.map((p) => (hands ? p : { body: p.body })) } }
  if (source && isMap) return { control: source, invert }
  if (map?.type === type) return { control: map.file }
  if (source) return { source, detect_options: type === "pose" ? { hands, face: hands } : undefined }
  return null
}

function useBitmap(blob: Blob | null | undefined): ImageBitmap | null {
  const [bitmap, setBitmap] = useState<ImageBitmap | null>(null)
  useEffect(() => {
    setBitmap(null)
    if (!blob) return
    let gone = false
    createImageBitmap(blob).then((b) => (gone ? b.close() : setBitmap(b)), () => {})
    return () => {
      gone = true
    }
  }, [blob])
  return bitmap
}

export function ControlStage({ source, control, onChange, options }: { source: File | null; control: Control; onChange: (control: Control) => void; options: ControlOptions }) {
  const { type, isMap, invert, hands } = options
  const { map, pose } = control
  const [selected, setSelected] = useState(0)
  const [showSource, setShowSource] = useState(true)
  const [status, setStatus] = useState<{ text: string; busy?: boolean; failed?: boolean } | null>(null)
  const canvas = useRef<HTMLCanvasElement>(null)
  const drag = useRef<{ person: number; joint: number | null; last: [number, number] } | null>(null)
  const latest = useLatest(control)
  const isPose = type === "pose"
  const sourceBitmap = useBitmap(source)
  const mapBitmap = useBitmap(map?.type === type ? map.file : null)
  const shownMap = mapBitmap ?? (isMap ? sourceBitmap : null)
  const size = isPose && pose ? pose : (shownMap ?? sourceBitmap ?? { width: 768, height: 1024 })
  const [width, height] = [size.width, size.height].map((v) => Math.round((v * 1024) / Math.max(size.width, size.height)))

  useEffect(() => {
    const ctx = canvas.current!.getContext("2d")!
    const [W, H] = [width, height]
    Object.assign(canvas.current!, { width, height })
    ctx.fillStyle = "#000"
    ctx.fillRect(0, 0, W, H)
    const faint = (alpha: number) => {
      if (!sourceBitmap || !showSource) return
      ctx.globalAlpha = alpha
      ctx.drawImage(sourceBitmap, 0, 0, W, H)
      ctx.globalAlpha = 1
    }
    if (isPose && pose) {
      faint(0.35)
      drawPose(ctx, pose, selected, hands)
    } else if (shownMap) {
      if (isMap && invert) ctx.filter = "invert(1)"
      ctx.drawImage(shownMap, 0, 0, W, H)
      ctx.filter = "none"
      if (!isMap) faint(0.25)
    } else faint(0.35)
  }, [width, height, isPose, pose, selected, hands, shownMap, sourceBitmap, showSource, isMap, invert])

  const extract = async () => {
    if (!source) return
    setStatus({ text: "Sending…", busy: true })
    try {
      const job = await runJob("controlnet/detect", form({ image: source, control_type: type, options: isPose ? { hands, face: hands } : undefined }), (j) => setStatus({ text: progressOf(j), busy: true }))
      const found = job.info?.pose ?? null
      const file = await (await request(job.images[0])).blob()
      onChange({ map: { file, type }, ...(isPose ? { pose: found, extracted: true } : { pose: latest.current.pose, extracted: latest.current.extracted }) })
      setSelected(0)
      const count = found?.people.length ?? 0
      setStatus(isPose ? { text: count ? `Found ${count === 1 ? "one figure" : `${count} figures`}. Drag the joints to adjust it.` : "No figure was found. Try another image, or add one by hand.", failed: !count } : null)
    } catch (e) {
      setStatus({ text: message(e), failed: true })
    }
  }

  const change = (next: Pose) => onChange({ ...latest.current, pose: next })
  const add = () => {
    const next = addFigure(pose ?? { width: sourceBitmap?.width ?? 768, height: sourceBitmap?.height ?? 1024, people: [] })
    change(next)
    setSelected(next.people.length - 1)
  }
  const figure = isPose && pose?.people[selected]

  const point = (e: React.MouseEvent): [number, number] => {
    const rect = canvas.current!.getBoundingClientRect()
    return [(e.clientX - rect.left) / rect.width, (e.clientY - rect.top) / rect.height]
  }
  const hit = (e: React.MouseEvent) => (isPose && pose ? jointAt(pose, point(e), canvas.current!.getBoundingClientRect(), selected) : null)
  const onPointerMove = (e: React.PointerEvent) => {
    const moving = drag.current
    if (!moving) {
      const joint = hit(e)
      canvas.current!.style.cursor = joint ? "grab" : "default"
      canvas.current!.title = joint ? JOINTS[joint.joint] : ""
      return
    }
    const [x, y] = point(e)
    const now = latest.current.pose
    if (now) {
      const next = { ...latest.current, pose: move(now, moving.person, moving.joint, x - moving.last[0], y - moving.last[1]) }
      latest.current = next // several moves can come before the next render
      onChange(next)
    }
    moving.last = [x, y]
  }

  const empty = !hasPose(type, pose) && !shownMap
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="mr-2 font-medium">Control map</h3>
        <Button type="button" variant="outline" size="sm" disabled={!source || isMap || status?.busy} onClick={extract}>
          Extract it from the source
        </Button>
        {isPose && (
          <>
            <Button type="button" variant="outline" size="sm" title="Add a standing figure to pose by hand" onClick={add}>
              Add a figure
            </Button>
            <Button type="button" variant="outline" size="sm" disabled={!figure} onClick={() => pose && change(mirrorFigure(pose, selected))}>
              Mirror
            </Button>
            <Button type="button" variant="outline" size="sm" disabled={!figure} onClick={() => {
              if (pose) change({ ...pose, people: pose.people.toSpliced(selected, 1) })
              setSelected(Math.max(0, selected - 1))
            }}>
              Delete the figure
            </Button>
          </>
        )}
        <Label className="ml-auto gap-2 text-xs font-normal">
          <Switch checked={showSource} onCheckedChange={setShowSource} /> Show the source
        </Label>
        <Button type="button" variant="outline" size="sm" disabled={!map && !pose} onClick={() => onChange(NO_CONTROL)}>
          Clear
        </Button>
      </div>
      <div className="bg-card relative grid place-items-center rounded-lg border">
        <canvas
          ref={canvas}
          className="max-h-[62vh] max-w-full touch-none rounded-lg"
          onPointerDown={(e) => {
            const joint = e.button === 0 && hit(e)
            if (!joint) return
            e.currentTarget.setPointerCapture(e.pointerId)
            setSelected(joint.person)
            drag.current = { person: joint.person, joint: e.shiftKey ? null : joint.joint, last: point(e) }
          }}
          onPointerMove={onPointerMove}
          onPointerUp={() => (drag.current = null)}
          onPointerCancel={() => (drag.current = null)}
          onDoubleClick={(e) => {
            const joint = hit(e)
            if (joint && pose) change(hideJoint(pose, joint.person, joint.joint))
          }}
        />
        {empty && !status?.busy && (
          <p className="text-muted-foreground bg-background/90 absolute max-w-xs rounded-md p-3 text-center text-xs">
            {source && !isMap ? "Extract the map to see it first, or just generate: it is made automatically then." : isPose ? "Add a control source and extract its pose, or add a figure and pose it yourself." : "Add a control source on the left."}
          </p>
        )}
        {status?.busy && (
          <p className="bg-background/90 absolute bottom-2 left-2 flex items-center gap-2 rounded-md px-2.5 py-1.5 text-xs">
            <Loader2 className="text-primary size-3.5 animate-spin" /> {status.text}
          </p>
        )}
      </div>
      {status && !status.busy && <Notice tone={status.failed ? "error" : "info"}>{status.text}</Notice>}
      <Hint>{CONTROL_TYPES.find((t) => t.value === type)?.hint}</Hint>
    </div>
  )
}
