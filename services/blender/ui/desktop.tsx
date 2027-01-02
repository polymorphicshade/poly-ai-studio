import { cn } from "cn"
import { Loader2, Lock, Maximize, MonitorPlay, Save, X } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { Notice } from "@/components/fields"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, getJson, request } from "@/lib/api"
import { secureUrl } from "@/lib/embed"
import { usePolling, useVisible } from "@/lib/hooks"
import { API, type Desktop, desktopView, type Project, projectUrl } from "./api"
import type { Act } from "./project"

/** The Blender that people see: whether it runs, and what is open in it. */
export function useDesktop(active: boolean) {
  const [desktop, setDesktop] = useState<Desktop | null>(null)
  const visible = useVisible()
  const refresh = useCallback(async () => setDesktop(await getJson<Desktop>(`${API}/desktop`)), [])
  usePolling(refresh, active ? 2500 : 15_000, visible)
  return { desktop, refresh }
}

/** Blender itself, once this project is open in it. */
export function DesktopView({ project, desktop, refresh, act, busy, tabs }: { project: Project; desktop: Desktop | null; refresh: () => Promise<void>; act: Act; busy: boolean; tabs: React.ReactNode }) {
  const visible = useVisible()
  const [doing, setDoing] = useState<"" | "open" | "save" | "close">("")
  const frame = useRef<HTMLIFrameElement>(null)
  const saving = !!desktop?.saving
  const wasSaving = useRef(false)
  useEffect(() => {
    if (wasSaving.current && !saving) void act("GET", "").catch(() => {}) // Ctrl+S in Blender has made a version
    wasSaving.current = saving
  }, [saving, act])

  const run = async (what: "open" | "save" | "close", work: () => Promise<unknown>) => {
    setDoing(what)
    await attempt(async () => {
      await work()
      await refresh()
    })
    setDoing("")
  }
  const open = () => run("open", () => request(`${projectUrl(project.id)}/desktop`, { method: "POST" }))
  const save = () => run("save", () => act("POST", "/save"))
  const close = () =>
    run("close", async () => {
      await request(`${API}/desktop`, { method: "DELETE" })
      await act("GET", "") // it may have made a version
    })

  if (!desktop) {
    return (
      <Framed tabs={tabs}>
        <Loader2 className="text-muted-foreground mx-auto mt-20 size-6 animate-spin" />
      </Framed>
    )
  }
  const what = desktopView(desktop, project.id, isSecureContext)
  if (what === "insecure") {
    const url = desktop.https_port ? secureUrl(location, desktop.https_port) : null
    return (
      <Framed tabs={tabs}>
        <Empty icon={Lock}>
          <p>Browsers only show Blender's picture on a page that came over https.</p>
          {url ? (
            <>
              <p className="my-3">The first time, your browser warns that it doesn't know the certificate. That is because this machine made it itself. Continue anyway.</p>
              <Button asChild>
                <a href={url}>Open AI Studio over https</a>
              </Button>
            </>
          ) : (
            <p className="mt-3">Set HTTPS=1 in the .env file, run docker compose up -d, and open AI Studio with https and the port in HTTPS_PORT.</p>
          )}
        </Empty>
      </Framed>
    )
  }
  if (what !== "open") {
    return (
      <Framed tabs={tabs}>
        <Empty icon={MonitorPlay}>
          <p className="mb-4">
            {what === "other"
              ? "Another project is open in Blender. If you open this one, the changes in the other become a version first."
              : "Open the project in Blender, right here. You can work in it with mouse and keyboard, and the model works in the same scene: you see each of its steps, and can take them back with Ctrl+Z."}
          </p>
          <Notice tone="warning">{desktop.problem}</Notice>
          <Button className="my-4" disabled={!!desktop.problem || !!doing || desktop.starting || busy} onClick={open}>
            {doing === "open" || desktop.starting ? <Loader2 className="animate-spin" /> : <MonitorPlay />} {doing === "open" || desktop.starting ? "Blender is starting" : "Open in Blender"}
          </Button>
          <p className="text-xs">It needs up to 1 GB of the GPU's memory, more for large scenes. Close it to give that back to the models.</p>
        </Empty>
      </Framed>
    )
  }
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="bg-card flex flex-wrap items-center gap-2 border-b px-4 py-2">
        {tabs}
        <p className="text-muted-foreground mr-auto min-w-40 flex-1 text-xs" aria-live="polite">
          {saving ? "Saving this version" : busy ? "The model is working in this scene. You can go on, too" : desktop.changed ? "There are changes that aren't a version yet. They become one before the model begins, too" : "Everything is saved"}
        </p>
        <Button type="button" variant={desktop.changed ? "default" : "outline"} size="sm" disabled={!desktop.changed || busy || saving || !!doing} title="Make a version of your changes. Ctrl+S in Blender does the same" onClick={save}>
          {doing === "save" || saving ? <Loader2 className="animate-spin" /> : <Save />} Save version
        </Button>
        <Button type="button" variant="outline" size="sm" title="Full screen. Esc leaves it" onClick={() => attempt(() => goFull(frame.current!))}>
          <Maximize /> Full screen
        </Button>
        <Button type="button" variant="ghost" size="sm" disabled={busy || !!doing} title="Frees its GPU memory. Your changes become a version first" onClick={close}>
          {doing === "close" ? <Loader2 className="animate-spin" /> : <X />} Close Blender
        </Button>
      </div>
      <div className={cn("min-h-0 flex-1 bg-black", doing === "close" && "opacity-50")}>
        {visible && ( // on another tab, it would go on using the GPU
          <iframe
            ref={frame}
            title="Blender"
            src={`${API}/desktop/view/`}
            // It gets nothing of your computer but mouse and keyboard.
            allow="fullscreen; keyboard-map; clipboard-read 'none'; clipboard-write 'none'; microphone 'none'; camera 'none'; geolocation 'none'"
            className="size-full"
          />
        )}
      </div>
    </div>
  )
}

function Framed({ tabs, children }: { tabs: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="bg-card border-b px-4 py-2">{tabs}</div>
      <div className="min-h-0 flex-1 overflow-y-auto p-4">{children}</div>
    </div>
  )
}

/** Esc is an important key in Blender: in full screen, it is Blender's where browsers allow that, and holding it leaves. */
async function goFull(frame: HTMLIFrameElement) {
  await frame.requestFullscreen()
  frame.contentWindow?.focus()
  await (navigator as { keyboard?: { lock?: (keys: string[]) => Promise<void> } }).keyboard?.lock?.(["Escape"]).catch(() => {})
}
