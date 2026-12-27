import { Loader2, PlugZap } from "lucide-react"
import { createContext, useCallback, useContext, useEffect, useState } from "react"
import { message } from "../lib/api"
import { useServiceStatus, useStatus } from "../lib/status"
import { tools } from "../tools"
import { Notice } from "./fields"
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

/** Settings on the left, results on the right; below each other on a narrow screen. */
export function ToolLayout({ settings, actions, results, onSubmit, wideResults }: { settings: React.ReactNode; actions: React.ReactNode; results: React.ReactNode; onSubmit: () => void; wideResults?: boolean }) {
  return (
    <div className={`grid h-full grid-cols-1 content-start overflow-y-auto lg:content-stretch lg:overflow-hidden ${wideResults ? "lg:grid-cols-[minmax(24rem,30rem)_1fr]" : "lg:grid-cols-[minmax(26rem,38rem)_1fr]"}`}>
      <form
        className="flex min-w-0 flex-col lg:min-h-0 lg:border-r"
        onSubmit={(e) => {
          e.preventDefault()
          onSubmit()
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
            e.preventDefault()
            onSubmit()
          }
        }}
      >
        {/* A list with "fill-height" gets what the other settings leave of the height, instead of scrolling in a small box. */}
        <div className="group/settings relative flex-1 space-y-5 p-4 lg:min-h-0 lg:overflow-y-auto lg:has-[>.fill-height]:flex lg:has-[>.fill-height]:flex-col lg:has-[>.fill-height]:*:not-[.fill-height]:shrink-0">{settings}</div>
        <div className="bg-card space-y-2 border-t p-4">{actions}</div>
      </form>
      <div className="min-w-0 border-t p-4 lg:min-h-0 lg:overflow-y-auto lg:border-t-0">{results}</div>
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
