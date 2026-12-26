import { Loader2 } from "lucide-react"
import { useEffect, useState } from "react"
import { Notice } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { getJson, message } from "@/lib/api"
import { bytes } from "@/lib/format"

type Entry = { path: string; name: string; service: string; size: number; modified: number }
type Listing = { total: number; services: { id: string; name: string }[]; files: Entry[] }
const PAGE = 24
const urlOf = ({ path, modified }: Entry) => `/api/files/content/${path.split("/").map(encodeURIComponent).join("/")}?v=${modified}`

/** The videos that all tools have made, to go on with one. */
export function VideosDialog({ open, onOpenChange, onPick }: { open: boolean; onOpenChange: (open: boolean) => void; onPick: (url: string, name: string) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>Finished videos</DialogTitle>
          <DialogDescription>What the tools here have made, the newest first.</DialogDescription>
        </DialogHeader>
        <List onPick={onPick} />
      </DialogContent>
    </Dialog>
  )
}

function List({ onPick }: { onPick: (url: string, name: string) => void }) {
  const [list, setList] = useState<Listing | null>(null)
  const [shown, setShown] = useState(PAGE)
  const [error, setError] = useState("")
  useEffect(() => {
    getJson<Listing>(`/api/files?kind=video&sort=newest&limit=${Math.min(1000, shown)}`).then(setList, (e) => setError(message(e)))
  }, [shown])
  if (error) return <Notice>{error}</Notice>
  if (!list) return <Loader2 className="text-muted-foreground mx-auto my-10 size-6 animate-spin" />
  if (!list.files.length) return <p className="text-muted-foreground p-8 text-center">There are no videos yet.</p>
  return (
    <>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(11rem,1fr))] gap-3">
        {list.files.map((file) => (
          <li key={file.path}>
            <button type="button" title={file.path} className="hover:border-ring focus-visible:ring-ring/50 w-full overflow-hidden rounded-lg border text-left outline-none focus-visible:ring-[3px]" onClick={() => onPick(urlOf(file), file.name)}>
              <video
                src={`${urlOf(file)}#t=0.1`}
                muted
                loop
                preload="metadata"
                className="bg-muted aspect-video w-full object-contain"
                onMouseEnter={(e) => e.currentTarget.play().catch(() => {})}
                onMouseLeave={(e) => e.currentTarget.pause()}
              />
              <span className="block truncate px-2 pt-1.5 text-xs font-medium">{file.name}</span>
              <span className="text-muted-foreground block truncate px-2 pb-1.5 text-xs">{`${list.services.find((s) => s.id === file.service)?.name ?? file.service} · ${bytes(file.size)}`}</span>
            </button>
          </li>
        ))}
      </ul>
      {list.files.length < Math.min(1000, list.total) && (
        <Button type="button" variant="ghost" onClick={() => setShown(shown + PAGE)}>
          Show more
        </Button>
      )}
    </>
  )
}
