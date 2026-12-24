import { cn } from "cn"
import { FolderOpen, ImagePlus, Loader2, Undo2, ZoomIn, ZoomOut } from "lucide-react"
import { useEffect, useRef, useSyncExternalStore } from "react"
import { Hint, Notice, Picker, Segmented } from "@/components/fields"
import { FileArea, useDrop } from "@/components/images"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Slider } from "@/components/ui/slider"
import { Switch } from "@/components/ui/switch"
import { useVisible } from "@/lib/hooks"
import { useModels } from "./api"
import { BRUSH, type Selection, type Tool, ZOOM_STEP } from "./selection"

const TOOLS: { value: Tool; label: string; title: string }[] = [
  { value: "auto", label: "Auto", title: "Auto (A): click an object to select it" },
  { value: "lasso", label: "Lasso", title: "Lasso (L)" },
  { value: "box", label: "Box", title: "Rectangle (R)" },
  { value: "brush", label: "Brush", title: "Brush (B)" },
  { value: "erase", label: "Erase", title: "Eraser (E)" },
]

/** Whether a key belongs to what has the focus: text, a slider, or a dialog. */
function isTaken(e: KeyboardEvent) {
  const target = e.target instanceof HTMLElement ? e.target : null
  if (document.querySelector("[role=dialog], [role=alertdialog], [role=listbox]") || target?.isContentEditable) return true
  return ["INPUT", "TEXTAREA"].includes(target?.tagName ?? "") || target?.getAttribute("role") === "slider" || (e.code === "Space" && target?.tagName === "BUTTON")
}

/** The open image with the tools to select a part of it. ``children`` go above the image. */
export function SelectionEditor({ selection, hint, onFiles, children }: { selection: Selection; hint?: string; onFiles: (files: File[]) => void; children?: React.ReactNode }) {
  useSyncExternalStore(selection.subscribe, selection.getVersion)
  const { segment } = useModels().models
  const canvas = useRef<HTMLCanvasElement>(null)
  const wrap = useRef<HTMLDivElement>(null)
  const ring = useRef<HTMLDivElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const visible = useVisible()
  const { over, props } = useDrop(onFiles)
  const { tool, file } = selection

  useEffect(() => selection.attach(canvas.current!, wrap.current!, ring.current!), [selection])
  useEffect(() => {
    if (!visible) return
    const onKey = (e: KeyboardEvent) => {
      if ((e.type === "keyup" || !isTaken(e)) && selection.key(e)) e.preventDefault()
    }
    addEventListener("keydown", onKey)
    addEventListener("keyup", onKey)
    return () => {
      removeEventListener("keydown", onKey)
      removeEventListener("keyup", onKey)
    }
  }, [visible, selection])

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <Segmented aria-label="Selection tool" value={tool} onChange={(tool) => selection.set({ tool })} options={TOOLS} />
        {tool === "auto" && <Picker aria-label="How Auto finds the region" size="sm" className="w-40" value={selection.method} onChange={(method) => selection.set({ method: method as Selection["method"] })} options={[{ value: "ai", label: "By object (AI)" }, { value: "color", label: "By colour" }]} />}
        {(tool === "brush" || tool === "erase") && (
          <span className="flex w-32 items-center gap-2 text-xs" title="[ and ] change it too">
            Size <Slider aria-label="Brush size" min={BRUSH.min} max={BRUSH.max} value={[selection.brush]} onValueChange={([brush]) => selection.set({ brush })} />
          </span>
        )}
        {tool !== "erase" && (
          <Label className="gap-2 text-xs font-normal" title="Take what you select away from the selection">
            <Switch checked={selection.subtract} onCheckedChange={(subtract) => selection.set({ subtract })} /> Subtract
          </Label>
        )}
        <span className="ml-auto flex items-center">
          <Button type="button" variant="ghost" size="icon" className="size-8" aria-label="Zoom out" title="Zoom out (−)" disabled={!file} onClick={() => selection.zoomBy(1 / ZOOM_STEP)}>
            <ZoomOut />
          </Button>
          <Button type="button" variant="ghost" size="sm" className="w-14 px-0 text-xs tabular-nums" title="Show all of it (0)" disabled={!file} onClick={() => selection.resetZoom()}>
            {Math.round(selection.zoom * 100)}%
          </Button>
          <Button type="button" variant="ghost" size="icon" className="size-8" aria-label="Zoom in" title="Zoom in (+)" disabled={!file} onClick={() => selection.zoomBy(ZOOM_STEP)}>
            <ZoomIn />
          </Button>
        </span>
        <Button type="button" variant="outline" size="sm" title="Undo (Ctrl+Z)" disabled={!selection.canUndo} onClick={() => selection.undo()}>
          <Undo2 /> Undo
        </Button>
        <Button type="button" variant="outline" size="sm" disabled={!file} onClick={() => selection.clear()}>
          Clear selection
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={() => input.current?.click()}>
          <FolderOpen /> Open image
        </Button>
        <input ref={input} type="file" accept="image/*" multiple hidden onChange={(e) => {
          const files = [...(e.target.files ?? [])]
          e.target.value = ""
          if (files.length) onFiles(files)
        }} />
      </div>
      {children}
      <div ref={wrap} className={cn("bg-card relative grid min-h-64 place-items-center overflow-hidden rounded-lg border", over && "border-primary")} {...props}>
        <canvas ref={canvas} hidden={!file} className={cn("checkerboard max-h-[62vh] max-w-full origin-top-left touch-none", selection.busy ? "cursor-progress" : tool === "brush" || tool === "erase" ? "cursor-none" : "cursor-crosshair")} />
        <div ref={ring} hidden className={cn("pointer-events-none absolute -translate-1/2 rounded-full border-2 shadow-[0_0_0_1px_rgb(0_0_0/0.6)]", tool === "erase" || selection.subtract ? "border-sky-400" : "border-white")} />
        {!file && (
          <FileArea label="Open an image" multiple onFiles={onFiles} className="absolute inset-3 text-sm">
            <span className="space-y-1">
              <ImagePlus className="mx-auto mb-2 size-7" />
              <span className="text-foreground block font-medium">Drop an image here</span>
              <span className="block">or click to choose one</span>
            </span>
          </FileArea>
        )}
        {selection.busy && (
          <p className="bg-background/90 absolute bottom-2 left-2 flex items-center gap-2 rounded-md px-2.5 py-1.5 text-xs">
            <Loader2 className="text-primary size-3.5 animate-spin" />
            {selection.method === "ai" && segment && !segment.loaded ? `Selecting… The first time loads a model${segment.downloaded ? "" : `, and downloads ${segment.approx_download_gb} GB`}` : "Selecting…"}
          </p>
        )}
      </div>
      <Notice>{selection.error}</Notice>
      <Hint>
        {tool === "auto" ? "Click an object to select it. Shift-click adds more of the same object, Alt-click leaves a part of it out. With Subtract on, a click takes an object out of the selection." : hint} Scroll to zoom; drag with the middle button, or hold Space, to move around.
      </Hint>
    </div>
  )
}
