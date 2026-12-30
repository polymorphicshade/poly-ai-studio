import { cn } from "cn"
import { Bot, Loader2, RotateCcw, Undo2, UserRound } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { Notice, Segmented } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { attempt, getJson, message, send } from "@/lib/api"
import { API, type Difference, diffLines, pageUrl, type Version } from "./api"

const MANY = 100
const when = (time: number) => new Date(time * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })

/** The versions of a page, or of all, and what is different in each. ``first``: the one to show at the beginning. */
export function HistoryDialog({ page, first, busy, onClose, onChanged }: { page: string | null; first?: string; busy: boolean; onClose: () => void; onChanged: () => Promise<unknown> }) {
  const [all, setAll] = useState(!page || !!first)
  const [versions, setVersions] = useState<Version[] | null>(null)
  const [more, setMore] = useState(false)
  const [picked, setPicked] = useState(first)
  const [found, setFound] = useState<Difference | null>(null)
  const [error, setError] = useState<string>()
  const [working, setWorking] = useState(false)
  const load = useCallback(
    async (skip: number) => {
      const next = await getJson<Version[]>(`${API}/history?most=${MANY}&skip=${skip}${all || !page ? "" : `&page=${encodeURIComponent(page)}`}`)
      setVersions((now) => (skip ? [...(now ?? []), ...next] : next))
      setMore(next.length === MANY)
    },
    [all, page],
  )
  useEffect(() => {
    setVersions(null)
    void load(0).catch((e) => setError(message(e)))
  }, [load])
  const open = versions?.find((v) => v.id === picked) ?? (picked && picked === first ? undefined : versions?.[0])
  const id = open?.id ?? (versions && picked)
  useEffect(() => {
    if (!id) return
    let gone = false
    setFound(null)
    setError(undefined)
    getJson<Difference>(`${API}/history/${id}`).then(
      (next) => gone || setFound(next),
      (e) => gone || setError(message(e)),
    )
    return () => {
      gone = true
    }
  }, [id])
  const act = async (work: () => Promise<unknown>) => {
    setWorking(true)
    if (await attempt(work)) {
      setPicked(undefined)
      await attempt(() => Promise.all([load(0), onChanged()]))
    }
    setWorking(false)
  }
  const newest = versions?.[0]?.id === id
  const then = open?.pages[0] // in the history of one page, there is no other
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="flex h-[85dvh] flex-col sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle>History</DialogTitle>
          <DialogDescription>Every version is kept in Git. What you write becomes one after a pause, and what a model does for a request is one.</DialogDescription>
        </DialogHeader>
        {page && <Segmented aria-label="Which pages" className="w-fit" value={all ? "all" : "page"} onChange={(v) => setAll(v === "all")} options={[{ value: "page", label: <span className="max-w-60 truncate">{page}</span> }, { value: "all", label: "All pages" }]} />}
        {error && <Notice>{error}</Notice>}
        <div className="grid min-h-0 flex-1 gap-3 max-md:grid-rows-[12rem_1fr] md:grid-cols-[18rem_1fr]">
          <div className="min-h-0 space-y-0.5 overflow-y-auto">
            {!versions && !error && <Loader2 className="text-muted-foreground mx-auto mt-4 size-5 animate-spin" />}
            {versions?.map((v) => (
              <button key={v.id} type="button" aria-current={v.id === id} onClick={() => setPicked(v.id)} className={cn("focus-visible:ring-ring/50 block w-full rounded-md px-2.5 py-1.5 text-left outline-none focus-visible:ring-[3px]", v.id === id ? "bg-accent text-accent-foreground" : "hover:bg-muted")}>
                <span className="line-clamp-2 text-sm break-words">{v.title}</span>
                <span className="text-muted-foreground flex items-center gap-1 text-xs">
                  {v.model ? <Bot className="size-3 shrink-0" /> : <UserRound className="size-3 shrink-0" />}
                  <span className="truncate">{v.model ? `${v.model} · ${when(v.time)}` : when(v.time)}</span>
                </span>
              </button>
            ))}
            {versions && !versions.length && <p className="text-muted-foreground p-2 text-sm">There are no versions yet.</p>}
            {more && (
              <Button type="button" variant="ghost" size="sm" className="w-full" onClick={() => attempt(() => load(versions?.length ?? 0))}>
                Show more
              </Button>
            )}
          </div>
          <div className="flex min-h-0 flex-col rounded-lg border">
            {found ? (
              <>
                <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2">
                  <p className="min-w-40 flex-1 text-sm">{when(found.time)}</p>
                  {page && !all && then && !newest && then.change !== "deleted" && (
                    <Button type="button" variant="outline" size="xs" disabled={busy || working} title="The page becomes what it was after this change. That is a new version, so nothing is lost" onClick={() => act(() => send("POST", `${pageUrl(page)}/restore`, { version: found.id, name: then.name }))}>
                      <RotateCcw /> Go back to this version
                    </Button>
                  )}
                  <Button type="button" variant="outline" size="xs" disabled={busy || working} title="Only this change is taken back, in all of its pages. What came later stays" onClick={() => act(() => send("POST", `${API}/history/${found.id}/undo`))}>
                    <Undo2 /> Undo this change
                  </Button>
                </div>
                <Diff found={found} />
              </>
            ) : (
              !error && versions?.length !== 0 && <Loader2 className="text-muted-foreground m-auto size-5 animate-spin" />
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

const TONES = {
  file: "bg-muted mt-3 px-3 py-1 font-sans font-medium first:mt-0",
  place: "text-muted-foreground px-3",
  added: "bg-emerald-500/15 px-3",
  removed: "bg-destructive/10 text-muted-foreground px-3 line-through decoration-1",
  same: "px-3",
}
const DONE = { added: "added", deleted: "deleted", renamed: "renamed", changed: "" }

function Diff({ found }: { found: Difference }) {
  return (
    <div className="min-h-0 flex-1 overflow-y-auto py-2 font-mono text-xs leading-relaxed">
      {diffLines(found.diff).map((line, i) => {
        const page = line.kind === "file" ? found.pages.find((p) => p.name === line.text) : undefined
        const what = page && (page.before ? `, called ${page.before} before` : DONE[page.change] && `, ${DONE[page.change]}`)
        return (
          // biome-ignore lint: the lines never change
          <p key={i} className={cn("min-h-5 break-words whitespace-pre-wrap", TONES[line.kind])}>
            {line.text}
            {what && <span className="text-muted-foreground font-normal">{what}</span>}
          </p>
        )
      })}
      {found.cut && <p className="text-muted-foreground px-3 pt-2">… and more than can be shown here</p>}
    </div>
  )
}
