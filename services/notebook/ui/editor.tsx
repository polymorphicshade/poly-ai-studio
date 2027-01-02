import { cn } from "cn"
import { FileQuestion, History, Link2, Loader2, Pencil, Shield, ShieldCheck, Sparkles, Trash2 } from "lucide-react"
import { useCallback, useDeferredValue, useEffect, useImperativeHandle, useRef, useState } from "react"
import { DictationButton, useDictation } from "@/components/dictation"
import { Notice, Segmented } from "@/components/fields"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { ApiError, attempt, message } from "@/lib/api"
import { useLatest, useStored } from "@/lib/hooks"
import { API, getJson, linkTo, type Page, pageUrl, type Row, send, withSaid, withTask } from "./api"
import { type Open, PageView } from "./view"

const PAUSE = 800 // ms without a change, after which it is saved

/** ``text`` is what is in the box; ``saved`` is what the server has, as ``version``. */
type Draft = { name: string; text: string; saved: string; version: string; linked: string[] }
const draftOf = (page: Page): Draft => ({ name: page.name, text: page.text, saved: page.text, version: page.version, linked: page.linked_from })

/** The page as it is now somewhere else, or null if it is gone. */
type Conflict = { theirs: Page | null }

export type Handle = {
  /** Saves what isn't yet. False: it can't be, and the page says why */
  flush: () => Promise<boolean>
  /** Somebody may have changed it */
  refresh: () => Promise<void>
}

/** What is written is saved after a short pause. Never over what somebody else wrote. */
function useDraft(name: string, onSaved: () => void) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [conflict, setConflict] = useState<Conflict | null>(null)
  const [missing, setMissing] = useState(false)
  const [error, setError] = useState<string>()
  // The newest, for what goes on between two renders.
  const now = useRef<{ draft: Draft | null; conflict: Conflict | null; saving: Promise<void> | null }>({ draft: null, conflict: null, saving: null })
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const told = useLatest(onSaved)
  const put = useCallback((draft: Draft | null) => {
    now.current.draft = draft
    setDraft(draft)
  }, [])
  const dispute = useCallback((conflict: Conflict | null) => {
    now.current.conflict = conflict
    setConflict(conflict)
  }, [])

  const refresh = useCallback(async () => {
    const before = now.current.draft
    let page: Page | null = null
    try {
      page = await getJson<Page>(pageUrl(name))
    } catch (e) {
      if (!(e instanceof ApiError) || e.status !== 404) throw e
    }
    const { draft, conflict, saving } = now.current
    if (saving || draft?.version !== before?.version) return // it was saved in the meantime
    if (page && page.version === draft?.version) {
      if (conflict) dispute(null)
      if (page.linked_from.join("\n") !== draft.linked.join("\n")) put({ ...draft, linked: page.linked_from })
    } else if (draft && draft.text !== draft.saved) dispute({ theirs: page })
    else {
      put(page && draftOf(page))
      setMissing(!page)
    }
  }, [name, put, dispute])

  const save = useCallback(async () => {
    clearTimeout(timer.current)
    while (now.current.saving) await now.current.saving
    const { draft, conflict } = now.current
    if (!draft || draft.text === draft.saved || conflict) return
    const work = async () => {
      try {
        const page = await send<Page>("PUT", pageUrl(draft.name), { text: draft.text, base: draft.version })
        const newest = now.current.draft
        if (newest) put({ ...newest, saved: draft.text, version: page.version, linked: page.linked_from })
        setError(undefined)
        told.current()
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) dispute({ theirs: await getJson<Page>(pageUrl(draft.name)).catch(() => null) })
        else if (e instanceof ApiError && e.status === 404) dispute({ theirs: null })
        else setError(message(e))
      }
    }
    now.current.saving = work()
    await now.current.saving
    now.current.saving = null
  }, [put, dispute, told])

  const flush = useCallback(async () => {
    await save()
    const { draft } = now.current
    return !draft || draft.text === draft.saved
  }, [save])

  const write = useCallback(
    (text: string) => {
      if (!now.current.draft) return
      put({ ...now.current.draft, text })
      clearTimeout(timer.current)
      timer.current = setTimeout(save, PAUSE)
    },
    [put, save],
  )

  /** Ends a conflict. ``mine``: with what is in the box. */
  const settle = async (mine: boolean) => {
    const { draft, conflict } = now.current
    if (!draft || !conflict) return
    const { theirs } = conflict
    if (!mine) {
      put(theirs && draftOf(theirs))
      setMissing(!theirs)
      dispute(null)
    } else if (theirs) {
      put({ ...draft, saved: theirs.text, version: theirs.version })
      dispute(null)
      await save()
    } else
      await attempt(async () => {
        const made = await send<Page>("POST", `${API}/pages`, { name: draft.name, text: draft.text })
        put({ ...draft, saved: made.text, version: made.version, linked: made.linked_from })
        dispute(null)
        told.current()
      })
  }

  useEffect(() => {
    void refresh().catch((e) => setError(message(e)))
    const leave = (e: BeforeUnloadEvent) => {
      if (now.current.draft && now.current.draft.text !== now.current.draft.saved) e.preventDefault()
    }
    const hide = () => document.hidden && void save()
    addEventListener("beforeunload", leave)
    document.addEventListener("visibilitychange", hide)
    return () => {
      removeEventListener("beforeunload", leave)
      document.removeEventListener("visibilitychange", hide)
      void save()
    }
  }, [refresh, save])
  return { draft, conflict, missing, error, write, save, flush, refresh, settle }
}

type Mode = "edit" | "split" | "view"

/** One page. It is another component for each: what is written in one never gets into another. */
export function Editor({ name, rows, jump, busy, ref, onOpen, onCreate, onSaved, onSelect, onRename, onPrivate, onDelete, onHistory, extra }: {
  name: string
  rows: Row[]
  jump: { heading: string } | null
  busy: boolean
  ref: React.Ref<Handle>
  onOpen: Open
  onCreate: (name: string) => void
  onSaved: () => void
  onSelect: (text: string) => void
  onRename: () => void
  onPrivate: (on: boolean) => void
  onDelete: () => void
  onHistory: () => void
  extra: React.ReactNode
}) {
  const { draft, conflict, missing, error, write, save, flush, refresh, settle } = useDraft(name, onSaved)
  const [mode, setMode] = useStored<Mode>("notebook.mode", "split")
  const box = useRef<HTMLTextAreaElement>(null)
  useImperativeHandle(ref, () => ({ flush, refresh }), [flush, refresh])
  // What was said goes to where the cursor is. If the page isn't shown as text, or not shown any more, it goes to its end.
  const insert = useLatest((said: string) => {
    if (!draft) return
    const area = box.current
    const [start, end] = area ? [area.selectionStart, area.selectionEnd] : [draft.text.length, draft.text.length]
    const [text, cursor] = withSaid(draft.text, start, end, said)
    write(text)
    if (area)
      requestAnimationFrame(() => {
        area.focus()
        area.setSelectionRange(cursor, cursor)
      })
  })
  const [tidy, setTidy] = useStored("notebook.tidy", true)
  const dictation = useDictation({ api: `${API}/transcribe`, fields: { tidy }, onText: (said) => insert.current(said) })
  const now = draft?.text ?? ""
  const shown = useDeferredValue(now) || now // writing stays quick, however long the page is
  const names = rows.map((r) => r.name).join("\n")

  if (missing)
    return (
      <Empty icon={FileQuestion}>
        <p className="mb-4">There is no page called {name}.</p>
        <Button type="button" onClick={() => onCreate(name)}>
          Make it
        </Button>
      </Empty>
    )
  if (!draft) return error ? <Notice className="m-4">{error}</Notice> : <Loader2 className="text-muted-foreground m-auto size-6 animate-spin" />

  const link = (page: string) => {
    const area = box.current
    if (!area) return
    const [start, end] = [area.selectionStart, area.selectionEnd]
    const made = linkTo(page, draft.text.slice(start, end))
    write(draft.text.slice(0, start) + made + draft.text.slice(end))
    requestAnimationFrame(() => {
      area.focus()
      area.setSelectionRange(start + made.length, start + made.length)
    })
  }
  const isPrivate = rows.find((r) => r.name === draft.name)?.private ?? false
  const state = dictation.state ?? (conflict ? "Not saved" : draft.text === draft.saved ? "Saved" : error ? "Not saved" : "Saving…")
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="bg-card flex flex-wrap items-center gap-x-2 gap-y-1 border-b px-3 py-2">
        <h2 className="min-w-24 flex-1 truncate font-medium max-lg:sr-only" title={draft.name}>
          {draft.name}
        </h2>
        <span className="text-muted-foreground text-xs" aria-live="polite">
          {state}
        </span>
        <Segmented aria-label="View" value={mode} onChange={setMode} options={[{ value: "edit", label: "Edit" }, { value: "split", label: "Split" }, { value: "view", label: "View" }]} />
        <div className="flex flex-wrap">
          <DictationButton dictation={dictation} className={cn("h-8", !dictation.since && "w-8 rounded-md")} />
          <Button type="button" variant={tidy ? "secondary" : "ghost"} size="icon-sm" aria-label="Clean up what I say" aria-pressed={tidy} title={tidy ? "What you say is cleaned up: without um, uh and words said twice" : "What you say is written as it was said. Clean it up?"} onClick={() => setTidy(!tidy)}>
            <Sparkles />
          </Button>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button type="button" variant="ghost" size="icon-sm" aria-label="Link to a page" title="Link to a page" disabled={mode === "view" || rows.length < 2}>
                <Link2 />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="max-h-80 max-w-72 overflow-y-auto" onCloseAutoFocus={(e) => e.preventDefault()}>
              {rows.filter((r) => r.name !== draft.name).map((r) => (
                <DropdownMenuItem key={r.name} onSelect={() => link(r.name)}>
                  <span className="truncate">{r.name}</span>
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
          <Button type="button" variant="ghost" size="icon-sm" aria-label="History" title="History" onClick={onHistory}>
            <History />
          </Button>
          <Button type="button" variant="ghost" size="icon-sm" aria-label="Rename the page" title="Rename" disabled={busy} onClick={onRename}>
            <Pencil />
          </Button>
          <Button type="button" variant={isPrivate ? "secondary" : "ghost"} size="icon-sm" aria-label="Keep this page from AI" aria-pressed={isPrivate} title={isPrivate ? "AI can't see this page. Let it?" : "AI can see this page. Keep it from it?"} disabled={busy} onClick={() => onPrivate(!isPrivate)}>
            {isPrivate ? <ShieldCheck /> : <Shield />}
          </Button>
          <Button type="button" variant="ghost" size="icon-sm" aria-label="Delete the page" title="Delete" disabled={busy} onClick={onDelete}>
            <Trash2 />
          </Button>
          {extra}
        </div>
      </div>
      {conflict && (
        <Notice tone="warning" className="rounded-none border-x-0 border-t-0">
          <p>{conflict.theirs ? "This page was changed somewhere else while you wrote. Which one should stay? The other one goes." : "This page was deleted or renamed somewhere else while you wrote."}</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button type="button" size="xs" variant="outline" onClick={() => settle(true)}>
              {conflict.theirs ? "Keep mine" : "Make it again with what I wrote"}
            </Button>
            <Button type="button" size="xs" variant="outline" onClick={() => settle(false)}>
              {conflict.theirs ? "Take the other one" : "Drop what I wrote"}
            </Button>
          </div>
        </Notice>
      )}
      {error && !conflict && (
        <Notice className="rounded-none border-x-0 border-t-0">
          {error}{" "}
          <button type="button" className="underline" onClick={() => void save()}>
            Try again
          </button>
        </Notice>
      )}
      {dictation.error && <Notice className="rounded-none border-x-0 border-t-0">{dictation.error}</Notice>}
      <div className={cn("grid min-h-0 flex-1", mode === "split" && "max-md:grid-rows-2 md:grid-cols-2")}>
        {mode !== "view" && (
          <textarea
            ref={box}
            aria-label={`${draft.name}, in Markdown`}
            className={cn("h-full min-h-0 w-full resize-none bg-transparent p-4 sm:p-6 font-mono text-[0.85rem] leading-relaxed outline-none", mode === "split" ? "max-md:border-b md:border-r" : "mx-auto max-w-4xl")}
            placeholder="Write here, or ask the model to"
            value={draft.text}
            onChange={(e) => {
              write(e.target.value)
              onSelect("")
            }}
            onSelect={(e) => onSelect(e.currentTarget.value.slice(e.currentTarget.selectionStart, e.currentTarget.selectionEnd))}
            onBlur={() => void save()}
            onKeyDown={(e) => {
              if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "s") return
              e.preventDefault()
              void save()
            }}
          />
        )}
        {mode !== "edit" && (
          <div className="min-h-0 overflow-y-auto">
            <PageView
              text={shown}
              names={names}
              jump={jump}
              onOpen={onOpen}
              onSelect={onSelect}
              onTask={(index, count) => {
                write(withTask(draft.text, index, count))
                void save()
              }}
            />
          </div>
        )}
      </div>
      {draft.linked.length > 0 && (
        <p className="text-muted-foreground flex flex-wrap gap-x-2 border-t px-4 py-2 text-xs">
          Linked from
          {draft.linked.map((other) => (
            <button key={other} type="button" className="text-primary hover:underline" onClick={() => onOpen(other)}>
              {other}
            </button>
          ))}
        </p>
      )}
    </div>
  )
}
