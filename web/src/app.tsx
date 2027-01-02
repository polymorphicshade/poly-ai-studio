import { cn } from "cn"
import { BookOpen, Box, CodeXml, Cpu, File, Gamepad2, Loader2, type LucideIcon, AudioLines, Clapperboard, EllipsisVertical, Image, Menu, MessageSquareText, Moon, NotebookPen, RotateCw, Settings, Sun, Unplug, Wrench } from "lucide-react"
import { useTheme } from "next-themes"
import { Component, Suspense, useEffect, useState } from "react"
import { toast } from "sonner"
import { confirm } from "./components/dialogs"
import { FilesDialog } from "./components/files"
import { JobsButton } from "./components/jobs"
import { SettingsDialog } from "./components/settings"
import { Button } from "./components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "./components/ui/dropdown-menu"
import { Popover, PopoverContent, PopoverTrigger } from "./components/ui/popover"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "./components/ui/sheet"
import { Tooltip, TooltipContent, TooltipTrigger } from "./components/ui/tooltip"
import { attempt, getJson, message, send } from "./lib/api"
import { readStored, useNarrow, Visible, writeStored } from "./lib/hooks"
import { loadLimits } from "./lib/limits"
import { type ServiceStatus, StatusProvider, useStatus } from "./lib/status"
import { groups, type Tool, tools } from "./tools"

const ICONS: Record<string, LucideIcon> = { Chat: MessageSquareText, Audio: AudioLines, Image, Video: Clapperboard, "3D": Box, Code: CodeXml, Games: Gamepad2, Notebook: NotebookPen, Utilities: Wrench }

const fromHash = () => tools.find((t) => t.id === location.hash.slice(1).split("/")[0])

export function App() {
  return (
    <StatusProvider>
      <Shell />
    </StatusProvider>
  )
}

function Shell() {
  const [current, setCurrent] = useState<Tool>(() => fromHash() ?? tools.find((t) => t.id === readStored("tool", "")) ?? tools[0])
  // Tools stay mounted once they were opened, so their work goes on while you look at another one.
  const [opened, setOpened] = useState(() => new Set([current.id]))
  const [lastOf, setLastOf] = useState<Record<string, string>>({ [current.group]: current.id })

  useEffect(() => void loadLimits(), [])
  useEffect(() => {
    const onHash = () => {
      const tool = fromHash()
      if (tool) setCurrent(tool)
    }
    addEventListener("hashchange", onHash)
    return () => removeEventListener("hashchange", onHash)
  }, [])
  useEffect(() => {
    setOpened((now) => (now.has(current.id) ? now : new Set(now).add(current.id)))
    setLastOf((now) => ({ ...now, [current.group]: current.id }))
    writeStored("tool", current.id)
    if (fromHash()?.id !== current.id) history.replaceState(null, "", `#${current.id}`)
    document.title = `${current.name} · AI Studio`
  }, [current])

  const open = (tool: Tool) => {
    location.hash = tool.id
  }
  const siblings = tools.filter((t) => t.group === current.group)

  const narrow = useNarrow()

  return (
    <div className="flex h-full flex-col">
      {narrow ? (
        <NarrowHeader current={current} onOpen={open} />
      ) : (
        <>
          <header className="bg-card flex flex-wrap items-center gap-x-6 gap-y-2 border-b px-4 py-2">
            <a href={`#${tools[0].id}`} className="flex items-center gap-2.5 font-semibold tracking-tight">
              <img src="/favicon.svg" alt="" className="size-7" />
              <span className="text-base">AI Studio</span>
            </a>
            <nav aria-label="Categories" className="flex gap-1">
              {groups.map((group) => {
                const Icon = ICONS[group] ?? Image
                const active = group === current.group
                return (
                  <button
                    key={group}
                    type="button"
                    aria-current={active ? "page" : undefined}
                    onClick={() => open(tools.find((t) => t.id === lastOf[group]) ?? tools.find((t) => t.group === group)!)}
                    className={cn(
                      "focus-visible:ring-ring/50 flex items-center gap-2 rounded-md px-3 max-sm:px-2 py-1.5 font-medium outline-none transition-colors focus-visible:ring-[3px]",
                      active ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    <Icon className={cn("size-4 max-sm:hidden", active && "text-primary")} />
                    {group}
                  </button>
                )
              })}
            </nav>
            <div className="ml-auto flex items-center gap-1">
              <GpuMeter />
              <JobsButton />
              <UnloadButton />
              <RestartButton />
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button asChild variant="ghost" size="icon">
                    <a href="/docs" target="_blank" rel="noreferrer" aria-label="API documentation">
                      <BookOpen />
                    </a>
                  </Button>
                </TooltipTrigger>
                <TooltipContent>API documentation</TooltipContent>
              </Tooltip>
              <FilesButton />
              <SettingsButton />
              <ThemeButton />
            </div>
          </header>

          <nav aria-label={`${current.group} tools`} className="bg-card flex gap-1 border-b px-4">
            {siblings.map((tool) => (
              <button
                key={tool.id}
                type="button"
                aria-current={tool === current ? "page" : undefined}
                title={tool.description}
                onClick={() => open(tool)}
                className={cn(
                  "focus-visible:ring-ring/50 -mb-px flex items-center gap-2 rounded-t border-b-2 px-3 py-2 outline-none transition-colors focus-visible:ring-[3px]",
                  tool === current ? "border-primary font-medium" : "text-muted-foreground hover:text-foreground border-transparent",
                )}
              >
                <StateDot id={tool.id} />
                {tool.name}
              </button>
            ))}
          </nav>
        </>
      )}

      <main className="relative min-h-0 flex-1">
        {tools
          .filter((t) => opened.has(t.id))
          .map((tool) => (
            <section key={tool.id} hidden={tool !== current} aria-label={tool.name} className="absolute inset-0">
              <Visible value={tool === current}>
                <Boundary name={tool.name}>
                  <Suspense fallback={<Loading />}>
                    <tool.Component />
                  </Suspense>
                </Boundary>
              </Visible>
            </section>
          ))}
      </main>
    </div>
  )
}

/** One line for phones: a menu with all tools, and the rest behind the dots. */
function NarrowHeader({ current, onOpen }: { current: Tool; onOpen: (tool: Tool) => void }) {
  const [menu, setMenu] = useState(false)
  const [dialog, setDialog] = useState<"files" | "settings" | null>(null)
  const { resolvedTheme, setTheme } = useTheme()
  const next = resolvedTheme === "dark" ? "light" : "dark"
  const unload = useUnload()
  const restart = useRestart()
  const close = (open: boolean) => !open && setDialog(null)
  return (
    <header className="bg-card flex items-center gap-1 border-b px-2 py-1">
      <Button variant="ghost" className="min-w-0 flex-1 justify-start gap-2.5 px-2" aria-label={`${current.name}. Choose another tool`} onClick={() => setMenu(true)}>
        <Menu />
        <StateDot id={current.id} />
        <span className="truncate text-base">{current.name}</span>
      </Button>
      <GpuMeter />
      <JobsButton />
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="icon" aria-label="More" title="More">
            {unload.busy || restart.busy ? <Loader2 className="animate-spin" /> : <EllipsisVertical />}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="[&_[role=menuitem]]:py-2.5">
          <DropdownMenuItem onSelect={() => setDialog("files")}>
            <File /> Files and models
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => setDialog("settings")}>
            <Settings /> Settings
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => setTheme(next)}>
            {next === "light" ? <Sun /> : <Moon />} {next === "light" ? "Light" : "Dark"} theme
          </DropdownMenuItem>
          <DropdownMenuItem asChild>
            <a href="/docs" target="_blank" rel="noreferrer">
              <BookOpen /> API documentation
            </a>
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem disabled={unload.busy} onSelect={() => void unload.run(false)}>
            <Unplug /> Unload models
          </DropdownMenuItem>
          <DropdownMenuItem disabled={restart.busy} onSelect={() => void restart.run()}>
            <RotateCw /> {restart.busy ? "Restarting…" : "Restart"}
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <FilesDialog open={dialog === "files"} onOpenChange={close} />
      <SettingsDialog open={dialog === "settings"} onOpenChange={close} />
      <Sheet open={menu} onOpenChange={setMenu}>
        <SheetContent side="left" className="w-72 max-w-[85vw] gap-0 overflow-y-auto p-0">
          <SheetHeader className="p-4 pb-1">
            <SheetTitle className="flex items-center gap-2.5">
              <img src="/favicon.svg" alt="" className="size-7" /> AI Studio
            </SheetTitle>
            <SheetDescription className="sr-only">All tools</SheetDescription>
          </SheetHeader>
          <nav aria-label="Tools" className="space-y-3 p-2 pb-6">
            {groups.map((group) => {
              const Icon = ICONS[group] ?? Image
              return (
                <section key={group} aria-label={group}>
                  <h2 className="text-muted-foreground flex items-center gap-2 px-2 py-1 text-xs font-medium">
                    <Icon className="size-3.5" /> {group}
                  </h2>
                  {tools.filter((t) => t.group === group).map((tool) => (
                    <button
                      key={tool.id}
                      type="button"
                      aria-current={tool === current ? "page" : undefined}
                      onClick={() => {
                        onOpen(tool)
                        setMenu(false)
                      }}
                      className={cn("focus-visible:ring-ring/50 flex w-full items-center gap-2.5 rounded-md px-3 py-2.5 text-left outline-none focus-visible:ring-[3px]", tool === current ? "bg-accent text-accent-foreground font-medium" : "hover:bg-accent/50")}
                    >
                      <StateDot id={tool.id} />
                      {tool.name}
                    </button>
                  ))}
                </section>
              )
            })}
          </nav>
        </SheetContent>
      </Sheet>
    </header>
  )
}

function Loading() {
  return (
    <div className="text-muted-foreground grid h-full place-items-center">
      <Loader2 className="size-6 animate-spin" />
    </div>
  )
}

/** One tool that breaks doesn't take the others with it. */
class Boundary extends Component<{ name: string; children: React.ReactNode }, { error: unknown }> {
  state = { error: null }
  static getDerivedStateFromError(error: unknown) {
    return { error }
  }
  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="grid h-full place-items-center p-8 text-center">
        <div className="space-y-3">
          <p className="font-medium">{this.props.name} ran into a problem</p>
          <p className="text-muted-foreground max-w-prose">{message(this.state.error)}</p>
          <Button variant="outline" onClick={() => this.setState({ error: null })}>
            Try again
          </Button>
        </div>
      </div>
    )
  }
}

function describeState(s: ServiceStatus | undefined): { text: string; dot: string } {
  if (!s) return { text: "Checking…", dot: "bg-muted-foreground/40" }
  if (s.state === "offline") return { text: "Not running", dot: "bg-muted-foreground/40" }
  if (s.state === "error") return { text: s.error ?? "Error", dot: "bg-warning" }
  if (s.running) return { text: "Working", dot: "bg-primary animate-pulse" }
  if (s.waiting) return { text: "Waiting for the GPU", dot: "bg-warning animate-pulse" }
  if (s.loaded?.length) return { text: `${s.loaded.join(", ")} loaded`, dot: "bg-success" }
  if (s.vram_gb && s.vram_gb > 0.5) return { text: `${s.vram_gb} GB in use`, dot: "bg-success" }
  return { text: "Ready, nothing loaded", dot: "border-muted-foreground border" }
}

function StateDot({ id }: { id: string }) {
  const { status } = useStatus()
  const state = describeState(status?.services.find((s) => s.id === id))
  return <span role="img" aria-label={state.text} title={state.text} className={cn("size-2 shrink-0 rounded-full", state.dot)} />
}

function GpuMeter() {
  const { status, reachable } = useStatus()
  const gpu = status?.gpus[0]
  const used = gpu ? gpu.used_gb / gpu.total_gb : 0
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="sm" className="gap-2.5" title="GPU memory and loaded models">
          <Cpu className="text-muted-foreground" />
          {!reachable ? (
            <span className="text-destructive">Disconnected</span>
          ) : gpu ? (
            <>
              <span className="bg-muted hidden h-1.5 w-20 overflow-hidden rounded-full sm:block">
                <span className={cn("block h-full rounded-full", used > 0.9 ? "bg-warning" : "bg-primary")} style={{ width: `${used * 100}%` }} />
              </span>
              <span className="tabular-nums">
                {gpu.used_gb.toFixed(1)} <span className="text-muted-foreground">/ {Math.round(gpu.total_gb)} GB</span>
              </span>
            </>
          ) : (
            <span className="text-muted-foreground">Services</span>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-96 space-y-3">
        {status?.gpus.map((g) => (
          <div key={g.index}>
            <p className="font-medium">{g.name}</p>
            <p className="text-muted-foreground text-xs">
              {g.used_gb} of {g.total_gb} GB used by all programs{g.load_percent != null && ` · ${g.load_percent}% busy`}{g.temperature_c != null && ` · ${g.temperature_c} °C`}
            </p>
          </div>
        ))}
        {status?.ram && (
          <p className="text-muted-foreground text-xs">
            {status.ram.used_gb} of {status.ram.total_gb} GB of the computer's memory used
          </p>
        )}
        <ul className="space-y-2">
          {tools.map((tool) => {
            const row = status?.services.find((s) => s.id === tool.id)
            const canUnload = row?.state === "online" && (row.loaded === null ? (row.vram_gb ?? 0) > 0.5 : row.loaded.length > 0)
            return (
              <li key={tool.id} className="flex min-h-8 items-center gap-2.5">
                <StateDot id={tool.id} />
                <div className="min-w-0 flex-1">
                  <p>{tool.name}</p>
                  <p className="text-muted-foreground truncate text-xs">{describeState(row).text}</p>
                </div>
                {canUnload && <UnloadOne tool={tool} />}
              </li>
            )
          })}
        </ul>
      </PopoverContent>
    </Popover>
  )
}

function UnloadOne({ tool }: { tool: Tool }) {
  const { refresh } = useStatus()
  const [busy, setBusy] = useState(false)
  const unload = async () => {
    setBusy(true)
    await attempt(() => send("POST", `/api/services/${tool.id}/unload`))
    await refresh()
    setBusy(false)
  }
  return (
    <Button variant="outline" size="sm" disabled={busy} onClick={unload}>
      {busy && <Loader2 className="animate-spin" />} Unload
    </Button>
  )
}

type Unloaded = { services: { id: string; unloaded: string[]; error?: string; busy?: boolean }[] }

function useUnload() {
  const { refresh } = useStatus()
  const [busy, setBusy] = useState(false)
  const nameOf = (id: string) => tools.find((t) => t.id === id)?.name ?? id

  const unload = async (wait: boolean) => {
    setBusy(true)
    try {
      const { services } = await send<Unloaded>("POST", `/api/unload?wait=${wait}`)
      const names = services.flatMap((s) => (s.unloaded.length ? [nameOf(s.id)] : []))
      const working = services.filter((s) => s.busy).map((s) => nameOf(s.id))
      for (const s of services) if (s.error && !s.busy) toast.error(`${nameOf(s.id)}: ${s.error}`)
      if (names.length) toast.success(`Unloaded ${names.join(", ")}`)
      else if (!working.length) toast.info("No models were loaded")
      await refresh()
      if (working.length) {
        const ok = await confirm({
          title: `${working.join(" and ")} ${working.length > 1 ? "are" : "is"} still working`,
          description: "Unload the models as soon as the current work is done?",
          action: "Unload when done",
        })
        if (ok) await unload(true)
      }
    } catch (e) {
      toast.error(message(e))
    } finally {
      setBusy(false)
    }
  }
  return { busy, run: unload }
}

function UnloadButton() {
  const { busy, run } = useUnload()
  return (
    <Button variant="outline" size="sm" disabled={busy} onClick={() => run(false)} title="Take every model off the GPU. They load again when they are needed.">
      {busy ? <Loader2 className="animate-spin" /> : <Unplug />} <span className="max-sm:sr-only">Unload models</span>
    </Button>
  )
}

const LONGEST_RESTART = 10 * 60_000
const pause = (ms: number) => new Promise((done) => setTimeout(done, ms))

function useRestart() {
  const { status, refresh } = useStatus()
  const [busy, setBusy] = useState(false)

  const restart = async () => {
    const ok = await confirm({
      title: "Restart all containers?",
      description: "Whatever is being worked on stops, and what it has made so far may be lost. Jobs that wait go on afterwards. Coding agents keep running, and open web pages reconnect. It takes a minute or more.",
      action: "Restart",
      destructive: true,
    })
    if (!ok) return
    setBusy(true)
    const before = new Set(status?.services.filter((s) => s.state !== "offline").map((s) => s.id))
    const until = Date.now() + LONGEST_RESTART
    try {
      const { started } = await getJson<{ started: number }>("/api/health")
      await send("POST", "/api/restart")
      toast.info("The containers are restarting")
      // The gateway is the last one but one. It is another one when it says so.
      for (;;) {
        await pause(2000)
        const now = await getJson<{ started: number }>("/api/health").catch(() => null)
        if (now && now.started !== started) break
        if (Date.now() > until) throw new Error("The restart takes longer than it should. docker compose ps shows what is going on")
      }
      let missing: string[] = []
      do {
        await pause(2000)
        const now = await getJson<{ services: ServiceStatus[] }>("/api/status").catch(() => null)
        if (now) missing = now.services.filter((s) => before.has(s.id) && s.state === "offline").map((s) => tools.find((t) => t.id === s.id)?.name ?? s.id)
      } while (missing.length && Date.now() < until)
      if (missing.length) toast.warning(`Not running again: ${missing.join(", ")}`)
      else toast.success("All containers have restarted")
    } catch (e) {
      toast.error(message(e))
    } finally {
      await refresh()
      setBusy(false)
    }
  }
  return { busy, run: restart }
}

function RestartButton() {
  const { busy, run } = useRestart()
  return (
    <Button variant="outline" size="sm" disabled={busy} onClick={run} title="Restart every container of AI Studio">
      {busy ? <Loader2 className="animate-spin" /> : <RotateCw />} <span className="max-sm:sr-only">{busy ? "Restarting…" : "Restart"}</span>
    </Button>
  )
}

function FilesButton() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button variant="ghost" size="icon" aria-label="Files" onClick={() => setOpen(true)}>
            <File />
          </Button>
        </TooltipTrigger>
        <TooltipContent>Files and models</TooltipContent>
      </Tooltip>
      <FilesDialog open={open} onOpenChange={setOpen} />
    </>
  )
}

function SettingsButton() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Tooltip>
        <TooltipTrigger asChild>
          <Button variant="ghost" size="icon" aria-label="Settings" onClick={() => setOpen(true)}>
            <Settings />
          </Button>
        </TooltipTrigger>
        <TooltipContent>Settings</TooltipContent>
      </Tooltip>
      <SettingsDialog open={open} onOpenChange={setOpen} />
    </>
  )
}

function ThemeButton() {
  const { resolvedTheme, setTheme } = useTheme()
  const next = resolvedTheme === "dark" ? "light" : "dark"
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={`Switch to the ${next} theme`} onClick={() => setTheme(next)}>
          {resolvedTheme === "dark" ? <Sun /> : <Moon />}
        </Button>
      </TooltipTrigger>
      <TooltipContent>Switch to the {next} theme</TooltipContent>
    </Tooltip>
  )
}
