import { Download, Images, Loader2, RefreshCw } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { Facts } from "@/components/common"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { attempt, getJson } from "@/lib/api"
import { bytes, title } from "@/lib/format"
import { API, type Output, type ServerVideo, type State } from "./api"
import { type Use, UseMenu } from "./use"

const PAGE = 60
type Info = State & { metadata: Record<string, unknown> }

const toVideo = (o: Output): ServerVideo => ({ job: o.id, url: o.url, name: o.name, lastFrame: o.last_frame, seed: o.seed, settings: o.info ? () => getJson<Info>(o.info!) : undefined })

/** Every video in the outputs folder, also those from before. ``stamp`` changes when there may be new ones. */
export function Outputs({ stamp, use }: { stamp: unknown; use: Use }) {
  const [shown, setShown] = useState(PAGE)
  const [data, setData] = useState<{ total: number; outputs: Output[] } | null>(null)
  const [open, setOpen] = useState<Output | null>(null)
  const load = useCallback(async () => {
    // The server gives at most 500 at a time.
    const starts = Array.from({ length: Math.ceil(shown / 500) }, (_, i) => i * 500)
    const pages = await Promise.all(starts.map((offset) => getJson<{ total: number; outputs: Output[] }>(`${API}/outputs?limit=${Math.min(shown - offset, 500)}&offset=${offset}`)))
    setData({ total: pages[0].total, outputs: pages.flatMap((page) => page.outputs) })
  }, [shown])
  // biome-ignore lint: a new stamp means loading again
  useEffect(() => {
    attempt(load)
  }, [load, stamp])

  if (!data) return <Loader2 className="text-muted-foreground mx-auto my-8 size-6 animate-spin" />
  if (!data.total) return <Empty icon={Images}>Every finished video is kept, and can be found again here.</Empty>
  // Using a video leads somewhere else.
  const closing = Object.fromEntries(Object.entries(use).map(([name, work]) => [name, (x: never) => {
    setOpen(null)
    work(x)
  }])) as unknown as Use
  return (
    <div className="space-y-3">
      <div className="flex min-h-8 items-center gap-2">
        <h2 className="mr-auto font-medium">
          Outputs <span className="text-muted-foreground font-normal">{data.total}</span>
        </h2>
        <Button variant="ghost" size="sm" onClick={() => attempt(load)}>
          <RefreshCw /> Refresh
        </Button>
      </div>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(9.5rem,1fr))] gap-3">
        {data.outputs.map((output) => (
          <li key={output.id}>
            <button type="button" title={output.prompt ?? output.name} className="bg-card hover:border-ring focus-visible:ring-ring/50 block w-full overflow-hidden rounded-lg border text-left outline-none transition-colors focus-visible:ring-[3px]" onClick={() => setOpen(output)}>
              <img src={output.thumbnail} alt="" loading="lazy" className="bg-muted aspect-square w-full object-cover" />
              <div className="p-2 text-xs">
                <p className="truncate">{output.prompt || output.name}</p>
                <p className="text-muted-foreground truncate">
                  {title(output.kind)} · {new Date(output.created * 1000).toLocaleDateString()}
                </p>
              </div>
            </button>
          </li>
        ))}
      </ul>
      {data.outputs.length < data.total && (
        <Button variant="outline" className="mx-auto flex" onClick={() => setShown(shown + PAGE)}>
          Show more
        </Button>
      )}
      <Dialog open={!!open} onOpenChange={(on) => !on && setOpen(null)}>
        <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-5xl">{open && <Details output={open} use={closing} />}</DialogContent>
      </Dialog>
    </div>
  )
}

const HIDDEN = ["prompt", "plot", "sequence_prompts"]
const LONG = ["sequence_image_paths", "sequence_seconds"] // of a randomized video

function Details({ output, use }: { output: Output; use: Use }) {
  const [info, setInfo] = useState<Info | null>(null)
  useEffect(() => {
    if (output.info) attempt(async () => setInfo(await getJson<Info>(output.info!)))
  }, [output])
  const facts = Object.entries(info?.metadata ?? {}).filter(([name, value]) => !HIDDEN.includes(name) && !(info?.metadata.randomize && LONG.includes(name)) && value !== null && value !== "" && !(typeof value === "object" && !Object.keys(value).length))
  return (
    <>
      <DialogTitle className="truncate pr-6">{output.name}</DialogTitle>
      <DialogDescription asChild>
        <div>
          <Facts items={[title(output.kind), output.model_type, new Date(output.created * 1000).toLocaleString(), bytes(output.size)]} />
        </div>
      </DialogDescription>
      {output.format === "gif" ? <img src={output.url} alt={output.name} className="mx-auto max-h-[60vh] rounded-md" /> : <video src={output.url} controls loop autoPlay muted className="mx-auto max-h-[60vh] rounded-md" />}
      <div className="flex flex-wrap items-center gap-1.5">
        <Button asChild variant="outline" size="sm">
          <a href={`${output.url}?download=true`} download={output.name}>
            <Download /> Download
          </a>
        </Button>
        {output.format !== "gif" && <UseMenu video={toVideo(output)} use={use} />}
      </div>
      {output.prompt && <p className="whitespace-pre-wrap">{output.prompt}</p>}
      {facts.length > 0 && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">
          {facts.map(([name, value]) => (
            <div key={name} className="contents">
              <dt className="text-muted-foreground">{title(name)}</dt>
              <dd className="min-w-0 break-words">{typeof value === "object" ? JSON.stringify(value) : String(value)}</dd>
            </div>
          ))}
        </dl>
      )}
      {!output.info && <p className="text-muted-foreground text-xs">There are no settings stored with this video.</p>}
    </>
  )
}
