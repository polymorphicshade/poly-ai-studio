import { cn } from "cn"
import { Loader2, PlugZap } from "lucide-react"
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react"
import { message } from "../lib/api"
import { useServiceStatus, useStatus } from "../lib/status"
import { tools } from "../tools"
import { Notice } from "./fields"
import { PaneSwitch, PANES, pane } from "./panes"
import { Button } from "./ui/button"

/** The service that the page waits for: see useGpuWait. */
export const Service = createContext<string>("")

/**
 * Loads what a tool needs from its service before showing it, and keeps trying while the service isn't there.
 * A tool that was shown stays, with a note, when its service stops.
 */
export function ServiceGate<T>({ id, load, children }: { id: string; load: () => Promise<T>; children: (data: T, reload: () => Promise<void>) => React.ReactNode }) {
  const status = useServiceStatus(id)
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const name = tools.find((t) => t.id === id)?.name ?? id
  const reload = useCallback(async () => {
    try {
      setData(await load())
      setError(null)
    } catch (e) {
      setError(message(e))
    }
    // ``load`` is written inline: it only depends on the service
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])
  const state = status?.state
  useEffect(() => {
    if (state !== "offline") reload()
  }, [state, reload])

  if (!data) {
    if (state === "offline" || error) {
      return (
        <div className="grid h-full place-items-center p-8 text-center">
          <div className="max-w-md space-y-3">
            <PlugZap className="text-muted-foreground mx-auto size-8" />
            <p className="text-base font-medium">{name} is not running</p>
            <p className="text-muted-foreground">
              This page opens by itself once the service is up. The first start can take a few minutes. To start it:
            </p>
            <code className="bg-muted inline-block rounded-md px-3 py-1.5 font-mono text-xs">docker compose up -d {id}</code>
            {error && state !== "offline" && <Notice>{error}</Notice>}
            <div>
              <Button variant="outline" onClick={reload}>
                Try again
              </Button>
            </div>
          </div>
        </div>
      )
    }
    return (
      <div className="text-muted-foreground grid h-full place-items-center">
        <Loader2 className="size-6 animate-spin" />
      </div>
    )
  }
  return (
    <Service value={id}>
      <div className="flex h-full flex-col">
        {state === "offline" && <Notice tone="warning" className="rounded-none border-x-0 border-t-0">{`${name} has stopped. What you see here stays, but new work fails until it runs again.`}</Notice>}
        <div className="min-h-0 flex-1">{children(data, reload)}</div>
      </div>
    </Service>
  )
}

/** Why a request of this tool isn't getting anywhere yet, or null when it is. */
export function useGpuWait(): string | null {
  const id = useContext(Service)
  const { status } = useStatus()
  const own = status?.services.find((s) => s.id === id)
  if (!own?.waiting || own.running) return null
  const others = status?.services.filter((s) => s.id !== id && s.running).map((s) => tools.find((t) => t.id === s.id)?.name)
  return others?.length ? `Waiting for ${others.join(" and ")} to finish with the GPU` : "Waiting for the GPU"
}

/** For buttons in the results that change the settings: a narrow screen shows these then. */
export const CHANGES_SETTINGS = { "data-changes-settings": "" }

/** Settings on the left, results on the right. A narrow screen has one of them at a time, and the results once something was started. ``resultsName``: if there is more than results. */
export function ToolLayout({ settings, actions, results, onSubmit, wideResults, resultsName = "Results" }: { settings: React.ReactNode; actions: React.ReactNode; results: React.ReactNode; onSubmit: () => void; wideResults?: boolean; resultsName?: string }) {
  const [shown, setShown] = useState<"settings" | "results">("settings")
  const form = useRef<HTMLFormElement>(null)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => () => clearTimeout(timer.current), [])
  const submit = () => {
    onSubmit()
    clearTimeout(timer.current)
    // What is missing is said next to the settings.
    timer.current = setTimeout(() => !form.current?.querySelector('[role="alert"]') && setShown("results"), 600)
  }
  return (
    <div className={cn(PANES, wideResults ? "lg:grid-cols-[minmax(24rem,30rem)_1fr]" : "lg:grid-cols-[minmax(26rem,38rem)_1fr]")}>
      <PaneSwitch value={shown} onChange={setShown} options={[{ value: "settings", label: "Settings" }, { value: "results", label: resultsName }]} />
      <form
        ref={form}
        className={pane(shown === "settings", "flex flex-col max-lg:overflow-y-auto lg:border-r")}
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
            e.preventDefault()
            submit()
          }
        }}
      >
        {/* A list with "fill-height" gets what the other settings leave of the height, instead of scrolling in a small box. */}
        <div className="group/settings relative space-y-5 p-4 max-lg:shrink-0 max-lg:grow lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:has-[>.fill-height]:flex lg:has-[>.fill-height]:flex-col lg:has-[>.fill-height]:*:not-[.fill-height]:shrink-0">{settings}</div>
        {/* Always there on a phone that is held upright, but not when its keyboard leaves little room. */}
        <div className="bg-card z-10 space-y-2 border-t p-4 max-lg:shrink-0 max-lg:py-3 max-lg:[@media(min-height:34rem)]:sticky max-lg:[@media(min-height:34rem)]:bottom-0">{actions}</div>
      </form>
      {/* biome-ignore lint: the buttons in it do the work, this only follows them */}
      <div className={pane(shown === "results", "overflow-y-auto p-4")} onClick={(e) => (e.target as Element).closest("[data-changes-settings]") && setShown("settings")}>
        {results}
      </div>
    </div>
  )
}

export function Empty({ icon: Icon, children }: { icon: React.ComponentType<{ className?: string }>; children: React.ReactNode }) {
  return (
    <div className="text-muted-foreground grid h-full min-h-48 place-items-center text-center">
      <div className="max-w-sm space-y-3">
        <Icon className="mx-auto size-8 opacity-50" />
        <div>{children}</div>
      </div>
    </div>
  )
}
