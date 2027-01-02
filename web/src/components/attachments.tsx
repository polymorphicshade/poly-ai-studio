/** Files that go with a request to a model: pictures, PDFs and any kind of text file. */
import { FileText, Paperclip, X } from "lucide-react"
import { useRef, useState } from "react"
import { toast } from "sonner"
import { bytes } from "../lib/format"
import { limits as allowed } from "../lib/limits"
import { Thumb } from "./images"
import { Button } from "./ui/button"

export const MOST_FILES = 8

export const isPicture = (file: { type: string }) => file.type.startsWith("image/")

/** Which of these files can be taken along with those that are there already, and why the others can't. */
export function fitting<T extends { name: string; type: string; size: number }>(now: T[], more: T[], { most = MOST_FILES, largest = allowed.attachment, sees = true } = {}): { files: T[]; problems: string[] } {
  const problems: string[] = []
  const large = more.filter((f) => f.size > largest)
  if (large.length) problems.push(`Too large, ${bytes(largest)} at most: ${large.map((f) => f.name).join(", ")}`)
  const blind = sees ? [] : more.filter((f) => isPicture(f) && !large.includes(f))
  if (blind.length) problems.push("The model that you chose can't see pictures")
  const good = more.filter((f) => !large.includes(f) && !blind.includes(f))
  if (now.length + good.length > most) problems.push(`${most} files at most`)
  return { files: [...now, ...good].slice(0, most), problems }
}

export function useAttachedFiles(limits: { most?: number; largest?: number; sees?: boolean } = {}) {
  const [files, setFiles] = useState<File[]>([])
  const add = (more: File[]) => {
    const { files: next, problems } = fitting(files, more, limits)
    setFiles(next)
    for (const problem of problems) toast.error(problem)
  }
  return { files, add, remove: (index: number) => setFiles((now) => now.toSpliced(index, 1)), clear: () => setFiles([]) }
}

/** The files that are attached, to look at and to take away again. */
export function AttachedFiles({ files, onRemove }: { files: File[]; onRemove: (index: number) => void }) {
  if (!files.length) return null
  return (
    <div className="flex flex-wrap items-end gap-1.5">
      {files.map((file, i) =>
        isPicture(file) ? (
          // biome-ignore lint: the same picture can be in it twice
          <div key={`${i} ${file.name}`} className="size-14">
            <Thumb file={file} onRemove={() => onRemove(i)} />
          </div>
        ) : (
          // biome-ignore lint: two files can have the same name
          <FileChip key={`${i} ${file.name}`} name={file.name} onRemove={() => onRemove(i)} />
        ),
      )}
    </div>
  )
}

/** A file by its name. */
export function FileChip({ name, icon: Icon = FileText, onRemove }: { name: string; icon?: React.ComponentType<{ className?: string }>; onRemove?: () => void }) {
  return (
    <span className="bg-muted flex max-w-full items-center gap-1.5 rounded-md border px-2 py-1 text-xs">
      <Icon className="text-muted-foreground size-3.5 shrink-0" />
      <span className="truncate" title={name}>
        {name}
      </span>
      {onRemove && (
        <button type="button" aria-label={`Remove ${name}`} title="Remove" onClick={onRemove} className="text-muted-foreground hover:text-foreground focus-visible:ring-ring/50 rounded outline-none focus-visible:ring-[3px]">
          <X className="size-3.5" />
        </button>
      )}
    </span>
  )
}

export function AttachButton({ onFiles, title = "Attach files: pictures, PDFs, text and code", accept, disabled, ...props }: { onFiles: (files: File[]) => void; accept?: string } & Omit<React.ComponentProps<typeof Button>, "onClick">) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <>
      <Button type="button" variant="ghost" size="icon" aria-label="Attach files" title={title} disabled={disabled} {...props} onClick={() => input.current?.click()}>
        <Paperclip />
      </Button>
      <input ref={input} type="file" accept={accept} multiple hidden onChange={(e) => {
        const files = [...(e.target.files ?? [])]
        e.target.value = ""
        if (files.length) onFiles(files)
      }} />
    </>
  )
}
