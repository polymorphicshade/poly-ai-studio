/** The image being worked on, and the selection on it: drawn by hand, or made by the server from a click on an object. */
import { ApiError, form, message, request } from "@/lib/api"
import { API } from "./api"

export type Tool = "auto" | "lasso" | "box" | "brush" | "erase"
type Point = { x: number; y: number }
type Drawing = { tool: Tool; points: Point[]; start: Point; last: Point; subtract: boolean }
/** The object being selected with clicks, on top of the selection there was before. */
type Auto = { points: [number, number][]; labels: number[]; base: ImageData; subtract: boolean }

export const ZOOM_STEP = 1.25
const ZOOM_MAX = 32
const UNDO_BYTES = 256 * 1024 * 1024
export const BRUSH = { min: 4, max: 200 }

export class Selection {
  file: File | null = null
  tool: Tool = "lasso"
  method: "ai" | "color" = "ai"
  subtract = false
  brush = 40
  busy = false
  error = ""
  zoom = 1

  private bitmap: ImageBitmap | null = null
  private mask = document.createElement("canvas")
  private tint = document.createElement("canvas")
  private pan = { x: 0, y: 0 }
  private undos: ImageData[] = []
  private auto: Auto | null = null
  private imageId: string | null = null // the server's name for the image, so that a click doesn't upload it again
  private drawing: Drawing | null = null
  private pointer: Point | null = null
  private spaceDown = false
  private canvas: HTMLCanvasElement | null = null
  private ring: HTMLElement | null = null
  private wrap: HTMLElement | null = null

  // ---------------------------------------------------------------- for React: tells it when something shown has changed
  private listeners = new Set<() => void>()
  private version = 0
  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }
  getVersion = () => this.version
  private changed() {
    this.version++
    for (const listener of this.listeners) listener()
  }

  set(patch: Partial<Pick<Selection, "tool" | "method" | "subtract" | "brush">>) {
    Object.assign(this, patch)
    this.showBrush("brush" in patch ? this.centre() : this.pointer)
    this.render()
    this.changed()
  }

  // ---------------------------------------------------------------- the image and its selection
  async open(file: File | null) {
    const bitmap = file && (await createImageBitmap(file))
    this.bitmap?.close()
    this.file = file
    this.bitmap = bitmap
    for (const c of [this.mask, this.tint]) Object.assign(c, { width: bitmap?.width ?? 1, height: bitmap?.height ?? 1 })
    this.undos = []
    this.auto = null
    this.imageId = null
    this.error = ""
    this.fitCanvas()
    this.resetZoom()
    this.changed()
  }

  private maskContext = () => this.mask.getContext("2d", { willReadFrequently: true })!
  private maskData = () => this.maskContext().getImageData(0, 0, this.mask.width, this.mask.height)

  /** The box around the selection, or null when nothing is selected. */
  private bounds() {
    if (!this.bitmap) return null
    const { data, width, height } = this.maskData()
    let [x0, y0, x1, y1] = [width, height, 0, 0]
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        if (data[(y * width + x) * 4 + 3] <= 127) continue
        if (x < x0) x0 = x
        if (x >= x1) x1 = x + 1
        if (y < y0) y0 = y
        if (y >= y1) y1 = y + 1
      }
    }
    return x1 ? { x: x0, y: y0, width: x1 - x0, height: y1 - y0 } : null
  }

  /** The selection as a picture, or null when nothing is selected. */
  async maskBlob(): Promise<Blob | null> {
    return this.bounds() ? toBlob(this.mask) : null
  }

  /** The selected part on white, small, for a list. */
  async cutout(): Promise<Blob> {
    const selected = this.bounds()
    const { x, y, width, height } = selected ?? { x: 0, y: 0, width: this.mask.width, height: this.mask.height }
    const k = Math.min(1, 160 / Math.max(width, height))
    const make = () => Object.assign(document.createElement("canvas"), { width: Math.max(1, Math.round(width * k)), height: Math.max(1, Math.round(height * k)) })
    const [layer, out] = [make(), make()]
    const lc = layer.getContext("2d")!
    lc.drawImage(this.bitmap!, x, y, width, height, 0, 0, layer.width, layer.height)
    if (selected) {
      lc.globalCompositeOperation = "destination-in"
      lc.drawImage(this.mask, x, y, width, height, 0, 0, layer.width, layer.height)
    }
    const oc = out.getContext("2d")!
    oc.fillStyle = "#fff"
    oc.fillRect(0, 0, out.width, out.height)
    oc.drawImage(layer, 0, 0)
    return toBlob(out)
  }

  private pushUndo() {
    this.undos.push(this.maskData())
    const size = this.mask.width * this.mask.height * 4
    while (this.undos.length > 1 && this.undos.length * size > UNDO_BYTES) this.undos.shift()
  }
  get canUndo() {
    return this.undos.length > 0
  }
  undo() {
    const before = this.undos.pop()
    if (!before) return
    this.auto = null
    this.maskContext().putImageData(before, 0, 0)
    this.render()
    this.changed()
  }
  clear() {
    if (!this.bitmap) return
    this.pushUndo()
    this.auto = null
    this.maskContext().clearRect(0, 0, this.mask.width, this.mask.height)
    this.render()
    this.changed()
  }

  // ---------------------------------------------------------------- selecting an object with a click
  /** Shift-click adds a part of the same object and Alt-click takes one away; any other click starts a new object. */
  private async select(p: Point, e: PointerEvent) {
    if (this.busy) return
    const refine = this.auto && (e.shiftKey || e.altKey)
    if (!refine) {
      this.pushUndo()
      this.auto = { points: [], labels: [], base: this.maskData(), subtract: this.subtract || e.altKey }
    }
    const auto = this.auto!
    const { file } = this
    auto.points.push([Math.round(p.x), Math.round(p.y)])
    auto.labels.push(refine && e.altKey ? 0 : 1)
    this.busy = true
    this.error = ""
    this.render()
    this.changed()
    try {
      const found = await createImageBitmap(await this.segment(auto))
      if (this.file !== file || this.auto !== auto) return // another image, or the selection was changed meanwhile
      const ctx = this.maskContext()
      ctx.putImageData(auto.base, 0, 0)
      ctx.globalCompositeOperation = auto.subtract ? "destination-out" : "source-over"
      ctx.drawImage(found, 0, 0, this.mask.width, this.mask.height)
      ctx.globalCompositeOperation = "source-over"
    } catch (e) {
      auto.points.pop()
      auto.labels.pop()
      if (!auto.points.length && this.auto === auto) {
        this.auto = null
        this.undos.pop()
      }
      this.error = `Nothing was selected: ${message(e)}`
    } finally {
      this.busy = false
      this.render()
      this.changed()
    }
  }

  private async segment(auto: Auto): Promise<Blob> {
    const ask = (image: { image: File } | { image_id: string }) =>
      request(`${API}/segment${this.method === "color" ? "/color" : ""}`, { method: "POST", body: form({ ...image, points: auto.points, labels: auto.labels, output: "alpha" }) })
    let response: Response
    try {
      response = await ask(this.imageId ? { image_id: this.imageId } : { image: this.file! })
    } catch (e) {
      if (!(this.imageId && e instanceof ApiError && e.status === 404)) throw e
      response = await ask({ image: this.file! }) // the server has forgotten the image
    }
    this.imageId = response.headers.get("x-image-id") ?? this.imageId
    return response.blob()
  }

  // ---------------------------------------------------------------- zoom: a transform about the canvas's top left corner
  private applyZoom() {
    const { canvas, zoom, pan } = this
    if (!canvas) return
    // The zoomed image keeps covering its place, so that it can't be moved out of view.
    pan.x = Math.min(0, Math.max(canvas.offsetWidth * (1 - zoom), pan.x))
    pan.y = Math.min(0, Math.max(canvas.offsetHeight * (1 - zoom), pan.y))
    canvas.style.transform = zoom === 1 ? "" : `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`
  }
  /** Zooms, keeping the point of the image under ``at`` (or the centre) where it is. */
  zoomBy(factor: number, at = this.centre()) {
    if (!this.canvas || !this.bitmap || !at) return
    const rect = this.canvas.getBoundingClientRect()
    const zoom = Math.min(ZOOM_MAX, Math.max(1, this.zoom * factor))
    this.pan.x = at.x - (rect.left - this.pan.x) - ((at.x - rect.left) / this.zoom) * zoom
    this.pan.y = at.y - (rect.top - this.pan.y) - ((at.y - rect.top) / this.zoom) * zoom
    this.zoom = zoom
    this.applyZoom()
    this.render()
    this.changed()
  }
  resetZoom() {
    this.zoom = 1
    this.pan = { x: 0, y: 0 }
    this.applyZoom()
    this.render()
    this.changed()
  }

  // ---------------------------------------------------------------- the canvas on the page
  /** Image pixels per pixel on the screen. */
  private scale() {
    const width = this.canvas?.getBoundingClientRect().width
    return width ? this.canvas!.width / width : 1
  }
  private toImage(e: PointerEvent): Point {
    const rect = this.canvas!.getBoundingClientRect()
    return { x: (e.clientX - rect.left) * (this.canvas!.width / rect.width), y: (e.clientY - rect.top) * (this.canvas!.height / rect.height) }
  }
  private centre(): Point | null {
    const rect = this.canvas?.getBoundingClientRect()
    return rect ? { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 } : null
  }
  private isBrush = () => this.tool === "brush" || this.tool === "erase"

  /** The outline of the brush, so that its size shows before a click. It is as many screen pixels across at any zoom. */
  private showBrush(at: Point | null) {
    if (!this.ring || !this.wrap) return
    this.ring.hidden = !(at && this.bitmap && this.isBrush())
    if (!at || this.ring.hidden) return
    const box = this.wrap.getBoundingClientRect()
    this.ring.style.width = this.ring.style.height = `${this.brush}px`
    this.ring.style.left = `${at.x - box.left - this.wrap.clientLeft}px`
    this.ring.style.top = `${at.y - box.top - this.wrap.clientTop}px`
  }

  private fitCanvas() {
    if (this.canvas) Object.assign(this.canvas, { width: this.mask.width, height: this.mask.height })
  }

  /** Puts the image on a canvas of the page. ``ring`` is shown around the pointer, as the brush. */
  attach(canvas: HTMLCanvasElement, wrap: HTMLElement, ring: HTMLElement) {
    this.canvas = canvas
    this.wrap = wrap
    this.ring = ring
    this.fitCanvas()
    this.applyZoom()
    this.render()

    const stop = new AbortController()
    const { signal } = stop
    let panning: Point | null = null
    canvas.addEventListener("mousedown", (e) => e.button === 1 && e.preventDefault(), { signal }) // no autoscroll
    canvas.addEventListener("pointerdown", (e) => {
      if (!this.bitmap) return
      if (e.button === 1 || (e.button === 0 && this.spaceDown)) {
        e.preventDefault()
        canvas.setPointerCapture(e.pointerId)
        panning = { x: e.clientX - this.pan.x, y: e.clientY - this.pan.y }
        return
      }
      if (e.button !== 0) return
      const p = this.toImage(e)
      if (this.tool === "auto") return void this.select(p, e)
      canvas.setPointerCapture(e.pointerId)
      this.auto = null
      this.pushUndo()
      this.drawing = { tool: this.tool, points: [p], start: p, last: p, subtract: this.subtract }
      if (this.isBrush()) this.dab(p, p)
      this.render()
    }, { signal })
    canvas.addEventListener("pointermove", (e) => {
      this.pointer = { x: e.clientX, y: e.clientY }
      this.showBrush(this.pointer)
      if (panning) {
        this.pan = { x: e.clientX - panning.x, y: e.clientY - panning.y }
        return this.applyZoom()
      }
      const { drawing } = this
      if (!drawing) return
      const p = this.toImage(e)
      if (drawing.tool === "lasso") drawing.points.push(p)
      else if (drawing.tool !== "box") this.dab(drawing.last, p)
      drawing.last = p
      this.render()
    }, { signal })
    const finish = () => {
      panning = null
      if (this.drawing) this.finish(this.drawing)
    }
    canvas.addEventListener("pointerup", finish, { signal })
    canvas.addEventListener("pointercancel", finish, { signal })
    canvas.addEventListener("pointerleave", () => {
      this.pointer = null
      this.showBrush(null)
    }, { signal })
    wrap.addEventListener("wheel", (e) => {
      if (!this.bitmap) return
      e.preventDefault()
      const pixels = e.deltaY * (e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? 800 : 1)
      this.zoomBy(Math.exp(-pixels * 0.0015), { x: e.clientX, y: e.clientY })
    }, { signal, passive: false })
    const resized = new ResizeObserver(() => {
      this.applyZoom()
      this.render()
    })
    resized.observe(canvas)
    return () => {
      stop.abort()
      resized.disconnect()
      this.canvas = this.wrap = this.ring = null
    }
  }

  /** The keys of the editor. True when the key was one of them. */
  key(e: KeyboardEvent): boolean {
    const key = e.key.toLowerCase()
    if (e.type === "keyup") {
      if (e.code === "Space") this.spaceDown = false
      return false
    }
    if (e.ctrlKey || e.metaKey) {
      if (key !== "z") return false
      this.undo()
      return true
    }
    if (e.altKey) return false
    const tools: Record<string, Tool> = { a: "auto", l: "lasso", r: "box", b: "brush", e: "erase" }
    if (tools[key]) this.set({ tool: tools[key] })
    else if (key === "[" || key === "]") {
      const step = Math.max(1, Math.round(this.brush * 0.15))
      this.set({ brush: Math.min(BRUSH.max, Math.max(BRUSH.min, this.brush + (key === "]" ? step : -step))) })
    } else if (key === "+" || key === "=") this.zoomBy(ZOOM_STEP)
    else if (key === "-") this.zoomBy(1 / ZOOM_STEP)
    else if (key === "0") this.resetZoom()
    else if (e.code === "Space" && this.bitmap) this.spaceDown = true
    else return false
    return true
  }

  private dab(from: Point, to: Point) {
    const ctx = this.maskContext()
    const radius = (this.brush / 2) * this.scale()
    ctx.save()
    ctx.globalCompositeOperation = this.drawing?.tool === "erase" || (this.drawing?.subtract ?? false) ? "destination-out" : "source-over"
    ctx.strokeStyle = ctx.fillStyle = "#fff"
    ctx.lineCap = ctx.lineJoin = "round"
    ctx.lineWidth = radius * 2
    ctx.beginPath()
    if (from.x === to.x && from.y === to.y) {
      ctx.arc(to.x, to.y, radius, 0, Math.PI * 2) // a line without a length draws nothing
      ctx.fill()
    } else {
      ctx.moveTo(from.x, from.y)
      ctx.lineTo(to.x, to.y)
      ctx.stroke()
    }
    ctx.restore()
  }

  private finish(drawing: Drawing) {
    const ctx = this.maskContext()
    ctx.save()
    ctx.globalCompositeOperation = drawing.subtract ? "destination-out" : "source-over"
    ctx.fillStyle = "#fff"
    if (drawing.tool === "box" || (drawing.tool === "lasso" && drawing.points.length > 2)) {
      outline(ctx, drawing)
      ctx.fill()
    }
    ctx.restore()
    this.drawing = null
    this.render()
    this.changed()
  }

  private render() {
    const ctx = this.canvas?.getContext("2d")
    if (!ctx) return
    const { width, height } = this.mask
    ctx.clearRect(0, 0, width, height)
    if (!this.bitmap) return
    ctx.drawImage(this.bitmap, 0, 0)

    const tint = this.tint.getContext("2d")!
    tint.globalCompositeOperation = "copy"
    tint.drawImage(this.mask, 0, 0)
    tint.globalCompositeOperation = "source-in"
    tint.fillStyle = "rgb(255, 40, 80)"
    tint.fillRect(0, 0, width, height)
    ctx.globalAlpha = 0.45
    ctx.drawImage(this.tint, 0, 0)
    ctx.globalAlpha = 1

    const scale = this.scale()
    const { drawing, auto } = this
    if (drawing && (drawing.tool === "lasso" || drawing.tool === "box")) {
      ctx.save()
      ctx.lineWidth = Math.max(2, 2 * scale)
      ctx.setLineDash([8 * scale, 6 * scale])
      ctx.strokeStyle = drawing.subtract ? "#00d0ff" : "#ff2850"
      outline(ctx, drawing)
      ctx.stroke()
      ctx.restore()
    }
    if (this.tool === "auto" && auto) {
      ctx.lineWidth = Math.max(1.5, 1.5 * scale)
      ctx.strokeStyle = "#fff"
      auto.points.forEach(([x, y], i) => {
        ctx.fillStyle = auto.labels[i] ? "#22c55e" : "#ef4444"
        ctx.beginPath()
        ctx.arc(x, y, Math.max(4, 5 * scale), 0, Math.PI * 2)
        ctx.fill()
        ctx.stroke()
      })
    }
  }
}

function outline(ctx: CanvasRenderingContext2D, { tool, points, start: a, last: b }: Drawing) {
  ctx.beginPath()
  if (tool === "box") ctx.rect(Math.min(a.x, b.x), Math.min(a.y, b.y), Math.abs(b.x - a.x), Math.abs(b.y - a.y))
  else for (const p of points) ctx.lineTo(p.x, p.y)
}

const toBlob = (canvas: HTMLCanvasElement) => new Promise<Blob>((resolve, reject) => canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("The picture could not be made"))), "image/png"))
