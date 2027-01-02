import { cn } from "cn"
import { Gamepad2, Globe, Loader2, Pencil, Plus, Save, SquareTerminal, Trash2 } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { ask, confirm } from "@/components/dialogs"
import { Notice, Segmented } from "@/components/fields"
import { ListPage } from "@/components/panes"
import { Empty, ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, getJson, request, send } from "@/lib/api"
import { plural } from "@/lib/format"
import { usePolling, useVisible, Visible } from "@/lib/hooks"
import { API as CODE, type Options as CodeOptions, type Instance, instanceUrl, loadAll, stateDot } from "@services/code/ui/api"
import { SetupDialog } from "@services/code/ui/form"
import { InstanceView } from "@services/code/ui/instance"
import { API, type Game, gameUrl, isMaking, isWorking, load, type Options, type Row } from "./api"
import { Models } from "./models"
import { AgentDialog, NewGameDialog } from "./new-game"
import { Play } from "./play"
import { Sprites } from "./sprites"
import { Versions } from "./versions"

const HASH = "#godot"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)
const codeOptions = () => getJson<CodeOptions>(`${CODE}/options`)

export default function Godot() {
  return (
    <ServiceGate id="godot" load={async () => ({ rows: await load(), options: await getJson<Options>(`${API}/options`) })}>
      {({ rows, options }) => <GamesPage first={rows} options={options} />}
    </ServiceGate>
  )
}

function GamesPage({ first, options }: { first: Row[]; options: Options }) {
  const [rows, setRows] = useState(first)
  const [openId, setOpenId] = useState<string | null>(() => idInHash() ?? first[0]?.id ?? null)
  const [agents, setAgents] = useState<Instance[] | null>(null) // null: the Code service hasn't answered yet, or isn't there
  const [creating, setCreating] = useState<CodeOptions | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [unprotected, setUnprotected] = useState(false)
  const visible = useVisible()
  const refresh = useCallback(async () => setRows(await load()), [])
  const refreshAgents = useCallback(async () => setAgents(await loadAll()), [])
  usePolling(refresh, 10_000, visible)
  usePolling(refreshAgents, 3000, visible)

  useEffect(() => {
    if (!visible) return
    codeOptions().then((o) => setProblem(o.game_problem), () => setProblem("The Code service isn't running, which runs the agents. To start it: docker compose up -d code"))
    getJson<{ password: boolean }>("/api/settings").then((s) => setUnprotected(!s.password), () => {})
  }, [visible])
  useEffect(() => {
    const read = () => {
      if (location.hash.startsWith(HASH)) setOpenId((now) => idInHash() ?? now)
    }
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [])
  const open = rows.find((r) => r.id === openId) ?? rows[0]
  useEffect(() => {
    if (visible && open && location.hash.startsWith(HASH) && idInHash() !== open.id) history.replaceState(null, "", `${HASH}/${open.id}`)
  }, [visible, open])
  const go = (id: string) => {
    location.hash = `${HASH}/${id}`
    setOpenId(id)
  }

  const create = () => attempt(async () => setCreating(await codeOptions()))
  return (
    <ListPage title={open?.name} about="Your games" list={(close) => (
      <>
        <div className="space-y-2 p-3">
          <Button className="w-full" onClick={() => {
            close()
            void create()
          }}>
            <Plus /> New game
          </Button>
          <Notice tone="warning">{problem}</Notice>
          {unprotected && <Notice tone="warning">AI Studio has no password. Anyone who can reach it can use the agents' terminals, and so can the agents. Set one in the settings at the top right.</Notice>}
        </div>
        <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-3">
          {rows.map((r) => {
            const state = agents?.find((a) => a.id === r.agent)?.state ?? "stopped"
            return (
              <li key={r.id}>
                <button
                  type="button"
                  aria-current={r === open ? "true" : undefined}
                  onClick={() => {
                    go(r.id)
                    close()
                  }}
                  className={cn("focus-visible:ring-ring/50 flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left outline-none focus-visible:ring-[3px]", r === open ? "bg-accent text-accent-foreground" : "hover:bg-accent/50")}
                >
                  <span role="img" aria-label={`Agent: ${state}`} title={`Agent: ${state}`} className={cn("size-2 shrink-0 rounded-full", stateDot(state))} />
                  <span className="min-w-0 flex-1 truncate font-medium">{r.name}</span>
                  {r.published && <Globe className="text-muted-foreground size-3.5 shrink-0" aria-label="Shared" />}
                </button>
              </li>
            )
          })}
        </ul>
      </>
    )}>
      {open ? (
        <GameView
          key={open.id}
          id={open.id}
          options={options}
          agents={agents}
          refreshAgents={refreshAgents}
          refreshList={refresh}
          onDeleted={async () => {
            const next = rows.find((r) => r.id !== open.id)
            if (next) go(next.id)
            else {
              history.replaceState(null, "", HASH)
              setOpenId(null)
            }
            await refresh()
          }}
        />
      ) : (
        <Empty icon={Gamepad2}>
          <p className="mb-4">Describe a game, and an agent writes it for you in Godot, with 3D models from Blender and pixel art from SpriteKiln. You play it right here, say what should be different, share it with a link, and export it for Windows, Linux and macOS.</p>
          <Button onClick={create}>
            <Plus /> New game
          </Button>
        </Empty>
      )}
      {creating && (
        <NewGameDialog options={creating} onClose={() => setCreating(null)} onDone={async (made) => {
          setCreating(null)
          if (made.error) toast.error(made.error)
          await refresh()
          go(made.id)
          await refreshAgents().catch(() => {})
        }} />
      )}
    </ListPage>
  )
}

type Tab = "agent" | "play" | "versions" | "models" | "sprites"

const Label = ({ text, busy }: { text: string; busy: boolean }) => (busy ? <><Loader2 className="size-3 animate-spin" /> {text}</> : text)

function GameView({ id, options, agents, refreshAgents, refreshList, onDeleted }: { id: string; options: Options; agents: Instance[] | null; refreshAgents: () => Promise<void>; refreshList: () => Promise<void>; onDeleted: () => Promise<void> }) {
  const [game, setGame] = useState<Game | null>(null)
  const [tab, setTab] = useState<Tab>("agent")
  const [playing, setPlaying] = useState(false) // whether that tab was opened: a game goes on when you look at another one
  const [version, setVersion] = useState<string | null>(null)
  const [dialog, setDialog] = useState<{ options: CodeOptions; change?: Instance } | null>(null)
  const [busy, setBusy] = useState(false)
  const turn = useRef(0) // answers can overtake each other
  const visible = useVisible()
  const url = gameUrl(id)
  const refresh = useCallback(async () => {
    const mine = ++turn.current
    const next = await getJson<Game>(url)
    if (mine === turn.current) setGame(next)
  }, [url])
  const working = !!game && isWorking(game)
  usePolling(refresh, working ? 1500 : 5000, visible || working)

  const show = (next: Tab) => {
    if (next === "play") setPlaying(true)
    setTab(next)
  }
  if (!game) return <Loader2 className="text-muted-foreground m-auto size-6 animate-spin" />

  const agent = agents?.find((a) => a.id === game.agent)
  const choose = (change?: Instance) => attempt(async () => setDialog({ options: await codeOptions(), change }))
  const tell = agent?.state === "running" && agent.setup.cli !== "shell" ? async (text: string) => {
    await send("POST", `${instanceUrl(agent.id)}/input`, { text })
    show("agent")
  } : null
  const save = async () => {
    const title = await ask({ title: "Save a version", description: "What is new in it? You can always go back to it.", placeholder: "The fox can jump", action: "Save" })
    if (!title) return
    setBusy(true)
    await attempt(async () => {
      const { saved } = await send<{ saved: object | null }>("POST", `${url}/versions`, { title })
      if (!saved) toast.info("Nothing has changed since the last version")
      await refresh()
    })
    setBusy(false)
  }
  const rename = async () => {
    const name = await ask({ title: "Rename the game", description: "In AI Studio. What the game calls itself is up to the agent.", value: game.name, action: "Rename" })
    if (name) await attempt(async () => {
      await send("PATCH", url, { name })
      await Promise.all([refresh(), refreshList()])
    })
  }
  const remove = async () => {
    const description = `The game, ${plural(game.versions.length, "version")}, everything that was exported and its link are deleted, and its agent is stopped. This can't be undone. Its 3D models stay in the 3D tab, and its pixel art in the Pixel Art tab.`
    if (!(await confirm({ title: `Delete ${game.name}?`, description, action: "Delete", destructive: true }))) return
    setBusy(true)
    if (await attempt(() => request(url, { method: "DELETE" }))) await onDeleted().catch(() => {})
    else setBusy(false)
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-col">
      <div className="bg-card flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-3 py-2">
        <h1 className="max-w-60 truncate font-medium max-md:hidden">{game.name}</h1>
        <Segmented
          aria-label="View"
          className="w-fit"
          value={tab}
          onChange={show}
          options={[{ value: "agent", label: "Agent" }, { value: "play", label: "Play & export" }, { value: "versions", label: "Versions" }, { value: "models", label: <Label text="3D models" busy={game.models.some(isMaking)} /> }, { value: "sprites", label: <Label text="Pixel art" busy={game.sprites.some(isMaking)} /> }]}
        />
        <div className="ml-auto flex items-center gap-0.5">
          {game.changed && (
            <Button type="button" variant="outline" size="sm" disabled={busy} title="There are changes that aren't in a version yet" onClick={save}>
              <Save /> Save version
            </Button>
          )}
          <Button type="button" variant="ghost" size="icon-sm" aria-label="Rename the game" title="Rename" onClick={rename}>
            <Pencil />
          </Button>
          <Button type="button" variant="ghost" size="icon-sm" aria-label="Delete the game" title="Delete" disabled={busy} onClick={remove}>
            {busy ? <Loader2 className="animate-spin" /> : <Trash2 />}
          </Button>
        </div>
      </div>
      <Visible value={visible && tab === "agent"}>
        <div className={cn("min-h-0 flex-1", tab !== "agent" && "hidden")}>
          {agent ? (
            <InstanceView key={agent.id} instance={agent} refresh={refreshAgents} onSettings={() => choose(agent)} />
          ) : agents ? (
            <Empty icon={SquareTerminal}>
              <p className="mb-4">Nobody works on this game right now.</p>
              <Button onClick={() => choose()}>
                <Plus /> Choose an agent
              </Button>
            </Empty>
          ) : (
            <Empty icon={SquareTerminal}>The agents are in the Code service, which doesn't answer. You can still play and export the game.</Empty>
          )}
        </div>
      </Visible>
      {playing && (
        <div className={cn("min-h-0 flex-1", tab !== "play" && "hidden")}>
          <Play game={game} options={options} version={version} onVersion={setVersion} refresh={refresh} onTell={tell} />
        </div>
      )}
      {tab === "versions" && (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <Versions game={game} refresh={refresh} onPlay={(v) => {
            setVersion(v)
            show("play")
          }} />
        </div>
      )}
      {tab === "models" && (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <Models game={game} refresh={refresh} />
        </div>
      )}
      {tab === "sprites" && (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <Sprites game={game} refresh={refresh} />
        </div>
      )}
      {dialog &&
        (dialog.change ? (
          <SetupDialog instance={dialog.change} options={dialog.options} onClose={() => setDialog(null)} onDone={async () => {
            setDialog(null)
            await refreshAgents()
          }} />
        ) : (
          <AgentDialog game={game} options={dialog.options} onClose={() => setDialog(null)} onDone={async (made) => {
            setDialog(null)
            if (made.error) toast.error(made.error)
            await Promise.all([refresh(), refreshAgents()])
          }} />
        ))}
    </div>
  )
}
