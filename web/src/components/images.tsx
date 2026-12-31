import { cn } from "cn"
import { ImagePlus, X } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { useLatest, useObjectUrl, useVisible } from "../lib/hooks"
import { Field, Hint } from "./fields"
import { Button } from "./ui/button"
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "./ui/dialog"

const isImage = (file: File) => file.type.startsWith("image/")

/** A picture that opens large with a click. */
export function Picture({ src, alt, className, imgClassName }: { src: string | undefined; alt: string; className?: string; imgClassName?: string }) {
  const [open, setOpen] = useState(false)
  if (!src) return null
  return (
    <>
      <button type="button" title="Show it large" onClick={() => setOpen(true)} className={cn("focus-visible:ring-ring/50 block outline-none focus-visible:ring-[3px]", className)}>
        <img src={src} alt={alt} className={imgClassName} />
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="w-auto max-w-[96vw] gap-0 overflow-hidden border-0 p-0 sm:max-w-[96vw]">
          <DialogTitle className="sr-only">{alt}</DialogTitle>
          <DialogDescription className="sr-only">The picture in full</DialogDescription>
          <img src={src} alt={alt} className="checkerboard max-h-[94vh] max-w-[96vw] object-contain" onClick={() => setOpen(false)} />
        </DialogContent>
      </Dialog>
    </>
  )
}

/** Takes files dropped on ``props``' element; ``over`` while they hover above it. */
export function useDrop(onFiles: (files: File[]) => void, accept: (file: File) => boolean = isImage) {
  const [over, setOver] = useState(false)
  return {
    over,
    props: {
      onDragOver: (e: React.DragEvent) => {
        if (!e.dataTransfer.types.includes("Files")) return
        e.preventDefault()
        setOver(true)
      },
      onDragLeave: (e: React.DragEvent) => !e.currentTarget.contains(e.relatedTarget as Node) && setOver(false),
      onDrop: (e: React.DragEvent) => {
        setOver(false)
        if (!e.dataTransfer.files.length) return // text that is dragged into a text box
        e.preventDefault()
        const files = [...e.dataTransfer.files].filter(accept)
        if (files.length) onFiles(files)
      },
    },
  }
}

/** Pictures pasted anywhere in the tool, except into a text box that takes the text. */
export function usePastedImages(onFiles: (files: File[]) => void) {
  const visible = useVisible()
  const latest = useLatest(onFiles)
  useEffect(() => {
    if (!visible) return
    const paste = (e: ClipboardEvent) => {
      const files = [...(e.clipboardData?.files ?? [])].filter(isImage)
      if (!files.length) return
      e.preventDefault()
      latest.current(files)
    }
    addEventListener("paste", paste)
    return () => removeEventListener("paste", paste)
  }, [visible, latest])
}

/** A button-like area to choose files with. */
export function FileArea({ onFiles, accept = "image/*", accepts, multiple, label, className, children }: { onFiles: (files: File[]) => void; accept?: string; accepts?: (file: File) => boolean; multiple?: boolean; label: string; className?: string; children: React.ReactNode }) {
  const input = useRef<HTMLInputElement>(null)
  const { over, props } = useDrop((files) => onFiles(multiple ? files : files.slice(0, 1)), accepts)
  return (
    <>
    <button type="button" aria-label={label} onClick={() => input.current?.click()} className={cn("text-muted-foreground hover:border-ring hover:text-foreground focus-visible:ring-ring/50 grid place-items-center gap-1.5 rounded-lg border border-dashed p-4 text-center text-xs outline-none transition-colors focus-visible:ring-[3px]", over && "border-primary bg-primary/5", className)} {...props}>
      {children}
    </button>
    <input ref={input} type="file" accept={accept} multiple={multiple} hidden onChange={(e) => {
      const files = [...(e.target.files ?? [])]
      e.target.value = ""
      if (files.length) onFiles(files)
    }} />
    </>
  )
}

/** One picture: choose, drop, look at, take away. */
export function ImageInput({ label, hint, file, onChange, empty = "Drop a picture or click to choose one", action }: { label: string; hint?: React.ReactNode; file: File | null; onChange: (file: File | null) => void; empty?: string; action?: React.ReactNode }) {
  const url = useObjectUrl(file)
  const { over, props } = useDrop(([dropped]) => onChange(dropped))
  return (
    <Field label={label} hint={hint} action={action}>
      {file ? (
        <div className={cn("relative rounded-lg border", over && "border-primary")} {...props}>
          <Picture src={url} alt={file.name} className="w-full" imgClassName="checkerboard mx-auto max-h-56 rounded-lg object-contain" />
          <Remove label="Remove the picture" onClick={() => onChange(null)} />
        </div>
      ) : (
        <FileArea label={label} onFiles={([picked]) => onChange(picked)}>
          <ImagePlus className="size-5" /> {empty}
        </FileArea>
      )}
    </Field>
  )
}

/** Several pictures, in order. */
export function ImageList({ label, hint, files, onChange, max }: { label: string; hint?: React.ReactNode; files: File[]; onChange: (files: File[]) => void; max: number }) {
  return (
    <Field label={label}>
      <div className="grid grid-cols-[repeat(auto-fill,minmax(5.5rem,1fr))] gap-2">
        {files.map((file, i) => (
          // biome-ignore lint: the same picture can be in it twice
          <Thumb key={`${i} ${file.name} ${file.size}`} file={file} index={i + 1} onRemove={() => onChange(files.toSpliced(i, 1))} />
        ))}
        {files.length < max && (
          <FileArea multiple label={label} className="aspect-square p-1" onFiles={(added) => onChange([...files, ...added].slice(0, max))}>
            <ImagePlus className="size-5" /> Add
          </FileArea>
        )}
      </div>
      {hint && <Hint>{hint}</Hint>}
    </Field>
  )
}

export function Thumb({ file, index, onRemove, onPick, current }: { file: Blob; index?: number; onRemove?: () => void; onPick?: () => void; current?: boolean }) {
  const url = useObjectUrl(file)
  const name = file instanceof File ? file.name : `Picture ${index ?? ""}`
  const image = "checkerboard aspect-square size-full rounded-lg object-cover"
  return (
    <div className={cn("relative aspect-square rounded-lg border", current && "ring-primary ring-2")}>
      {onPick ? (
        <button type="button" title={name} aria-pressed={current} className="size-full" onClick={onPick}>
          {url && <img src={url} alt={name} className={image} />}
        </button>
      ) : (
        <Picture src={url} alt={name} className="size-full" imgClassName={image} />
      )}
      {index != null && <span className="bg-background/80 absolute bottom-1 left-1 rounded px-1.5 text-xs font-medium tabular-nums">{index}</span>}
      {onRemove && <Remove label={`Remove ${name}`} onClick={onRemove} />}
    </div>
  )
}

function Remove({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Button type="button" variant="secondary" size="icon" className="absolute top-1 right-1 size-6 opacity-80 hover:opacity-100" aria-label={label} title={label} onClick={onClick}>
      <X />
    </Button>
  )
}
