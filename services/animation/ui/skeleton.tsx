import type { Person, Pose } from "@services/qwen-image/ui/api"
import { addFigure, drawPose, hideJoint, JOINTS, jointAt, mirrorFigure, move } from "@services/qwen-image/ui/pose"
import { cn } from "cn"
import { useEffect, useRef, useState } from "react"
import { Hint } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { attempt } from "@/lib/api"
import { useLatest } from "@/lib/hooks"

type Size = { width: number; height: number }
const pixels = ({ width, height }: Size, longest: number) => [width, height].map((v) => Math.round((v * longest) / Math.max(width, height)))

/** A skeleton on black, or on what is behind it. */
export function Skeleton({ person, size, className }: { person: Person; size: Size; className?: string }) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const { width, height } = size
  useEffect(() => {
    const [w, h] = pixels({ width, height }, 512)
    Object.assign(canvas.current!, { width: w, height: h })
    drawPose(canvas.current!.getContext("2d")!, { width, height, people: [person] }, -1, true)
  }, [person, width, height])
  return <canvas ref={canvas} role="img" aria-label="Skeleton" className={className} />
}

export type Subject = { title: string; description: string; size: Size; person: Person | null; edited: boolean; behind?: string; example?: string; save: (person: Person) => Promise<unknown>; reset: () => Promise<unknown> }

export function SkeletonEditor({ subject, onClose }: { subject: Subject | null; onClose: () => void }) {
  return (
    <Dialog open={!!subject} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[96dvh] overflow-y-auto sm:max-w-4xl">{subject && <Editor {...subject} onClose={onClose} />}</DialogContent>
    </Dialog>
  )
}

function Editor({ title, description, size, person, edited, behind, example, save, reset, onClose }: Subject & { onClose: () => void }) {
  const [pose, setPose] = useState<Pose>({ ...size, people: person ? [person] : [] })
  const [picture, setPicture] = useState<HTMLImageElement | null>(null)
  const [saving, setSaving] = useState(false)
  const canvas = useRef<HTMLCanvasElement>(null)
  const drag = useRef<{ joint: number | null; last: [number, number] } | null>(null)
  const latest = useLatest(pose)
  const [width, height] = pixels(size, 1024)
  const figure = pose.people.length > 0

  useEffect(() => {
    if (!behind) return
    const image = new Image()
    image.onload = () => setPicture(image)
    image.src = behind
  }, [behind])
  useEffect(() => {
    const ctx = canvas.current!.getContext("2d")!
    Object.assign(canvas.current!, { width, height })
    ctx.fillStyle = "#000"
    ctx.fillRect(0, 0, width, height)
    if (picture) {
      const k = Math.min(width / picture.naturalWidth, height / picture.naturalHeight)
      const [w, h] = [picture.naturalWidth * k, picture.naturalHeight * k]
      ctx.globalAlpha = 0.45
      ctx.drawImage(picture, (width - w) / 2, (height - h) / 2, w, h)
      ctx.globalAlpha = 1
    }
    drawPose(ctx, pose, 0, true)
  }, [pose, picture, width, height])

  const point = (e: React.MouseEvent): [number, number] => {
    const rect = canvas.current!.getBoundingClientRect()
    return [(e.clientX - rect.left) / rect.width, (e.clientY - rect.top) / rect.height]
  }
  const hit = (e: React.MouseEvent) => jointAt(pose, point(e), canvas.current!.getBoundingClientRect(), 0)
  const onPointerMove = (e: React.PointerEvent) => {
    const moving = drag.current
    if (!moving) {
      const joint = hit(e)
      canvas.current!.style.cursor = joint ? "grab" : "default"
      canvas.current!.title = joint ? JOINTS[joint.joint] : ""
      return
    }
    const [x, y] = point(e)
    const next = move(latest.current, 0, moving.joint, x - moving.last[0], y - moving.last[1])
    latest.current = next // several moves can come before the next render
    moving.last = [x, y]
    setPose(next)
  }
  const finish = async (work: () => Promise<unknown>) => {
    setSaving(true)
    if (await attempt(work)) onClose()
    else setSaving(false)
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>{title}</DialogTitle>
        <DialogDescription>{description}</DialogDescription>
      </DialogHeader>
      <div className={cn("grid gap-3", example && "sm:grid-cols-[1fr_12rem]")}>
        <div className="grid place-items-center rounded-lg border bg-black">
          <canvas
            ref={canvas}
            className="max-h-[60dvh] max-w-full touch-none rounded-lg"
            onPointerDown={(e) => {
              const joint = e.button === 0 && hit(e)
              if (!joint) return
              e.currentTarget.setPointerCapture(e.pointerId)
              drag.current = { joint: e.shiftKey ? null : joint.joint, last: point(e) }
            }}
            onPointerMove={onPointerMove}
            onPointerUp={() => (drag.current = null)}
            onPointerCancel={() => (drag.current = null)}
            onDoubleClick={(e) => {
              const joint = hit(e)
              if (joint) setPose(hideJoint(pose, 0, joint.joint))
            }}
          />
        </div>
        {example && (
          <figure className="space-y-1.5">
            <img src={example} alt="The frame of the video" className="max-h-48 rounded-lg border sm:max-h-none" />
            <figcaption className="text-muted-foreground text-xs">The frame of the video</figcaption>
          </figure>
        )}
      </div>
      <Hint>Drag a joint to move it. Hold Shift to move the whole figure. A double click hides a joint that can't be seen.</Hint>
      <DialogFooter className="sm:justify-start">
        {figure ? (
          <Button type="button" variant="outline" onClick={() => setPose(mirrorFigure(pose, 0))}>
            Mirror
          </Button>
        ) : (
          <Button type="button" variant="outline" onClick={() => setPose(addFigure(pose))}>
            Add a standing figure
          </Button>
        )}
        {edited && (
          <Button type="button" variant="outline" disabled={saving} title="Discards your changes" onClick={() => finish(reset)}>
            Use the one that was found
          </Button>
        )}
        <span className="flex-1" />
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="button" disabled={!figure || saving} onClick={() => finish(() => save(pose.people[0]))}>
          Save
        </Button>
      </DialogFooter>
    </>
  )
}
