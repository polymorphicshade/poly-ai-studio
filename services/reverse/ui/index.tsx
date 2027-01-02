import { cn } from "cn"
import { FileSearch, Loader2, Pencil, Plus, SquareTerminal, Trash2 } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { ask, confirm } from "@/components/dialogs"
import { Notice, Segmented } from "@/components/fields"
import { ListPage } from "@/components/panes"
import { Empty, ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, getJson, request, send } from "@/lib/api"
import { usePolling, useVisible, Visible } from "@/lib/hooks"
import { API as CODE, type Instance, loadAll, type Options, stateDot } from "@services/code/ui/api"
import { SetupDialog } from "@services/code/ui/form"
import { InstanceView } from "@services/code/ui/instance"
import { load, type Project, projectUrl, type Row } from "./api"
import { Files } from "./files"
import { Findings } from "./findings"
import { AgentDialog, NewProjectDialog } from "./new-project"

const HASH = "#reverse"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)
const codeOptions = () => getJson<Options>(`${CODE}/options`)

export default function ReverseEngineer() {
  return (
    <ServiceGate id="reverse" load={load}>
      {(rows) => <ProjectsPage first={rows} />}
    </ServiceGate>
  )
}

function ProjectsPage({ first }: { first: Row[] }) {
  const [rows, setRows] = useState(first)
  const [openId, setOpenId] = useState<string | null>(() => idInHash() ?? first[0]?.id ?? null)
  const [agents, setAgents] = useState<Instance[] | null>(null) // null: the Code service hasn't answered yet, or isn't there
  const [creating, setCreating] = useState<Options | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [unprotected, setUnprotected] = useState(false)
  const visible = useVisible()
  const refresh = useCallback(async () => setRows(await load()), [])
  const refreshAgents = useCallback(async () => setAgents(await loadAll()), [])
  usePolling(refresh, 10_000, visible)
  usePolling(refreshAgents, 3000, visible)

  useEffect(() => {
    if (!visible) return
    codeOptions().then((o) => setProblem(o.reverse_problem), () => setProblem("The Code service isn't running, which runs the agents. To start it: docker compose up -d code"))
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
    <ListPage title={open?.name} about="Your projects" list={(close) => (
      <>
        <div className="space-y-2 p-3">
          <Button className="w-full" onClick={() => {
            close()
            void create()
          }}>
            <Plus /> New project
          </Button>
          <Notice tone="warning">{problem}</Notice>
          {unprotected && <Notice tone="warning">AI Studio has no password. Anyone who can reach it can use the agents' terminals, and so can agents that aren't offline. Set one in the settings at the top right.</Notice>}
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
                </button>
              </li>
            )
          })}
        </ul>
      </>
    )}>
      {open ? (
        <ProjectView
          key={open.id}
          id={open.id}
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
        <Empty icon={FileSearch}>
          <p className="mb-4">Add a program, and ask what you want to know about it. An agent reads it with REA and Ghidra, follows its code, and writes down what it finds and where. It works with the model on this machine, or with your Anthropic or OpenRouter key.</p>
          <Button onClick={create}>
            <Plus /> New project
          </Button>
        </Empty>
      )}
      {creating && (
        <NewProjectDialog options={creating} onClose={() => setCreating(null)} onDone={async (made) => {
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

type Tab = "agent" | "findings" | "files"

function ProjectView({ id, agents, refreshAgents, refreshList, onDeleted }: { id: string; agents: Instance[] | null; refreshAgents: () => Promise<void>; refreshList: () => Promise<void>; onDeleted: () => Promise<void> }) {
  const [project, setProject] = useState<Project | null>(null)
  const [tab, setTab] = useState<Tab>("agent")
  const [dialog, setDialog] = useState<{ options: Options; change?: Instance } | null>(null)
  const [busy, setBusy] = useState(false)
  const turn = useRef(0) // answers can overtake each other
  const visible = useVisible()
  const url = projectUrl(id)
  const refresh = useCallback(async () => {
    const mine = ++turn.current
    const next = await getJson<Project>(url)
    if (mine === turn.current) setProject(next)
  }, [url])
  usePolling(refresh, 5000, visible)
  if (!project) return <Loader2 className="text-muted-foreground m-auto size-6 animate-spin" />

  const agent = agents?.find((a) => a.id === project.agent)
  const choose = (change?: Instance) => attempt(async () => setDialog({ options: await codeOptions(), change }))
  const rename = async () => {
    const name = await ask({ title: "Rename the project", value: project.name, action: "Rename" })
    if (name) await attempt(async () => {
      await send("PATCH", url, { name })
      await Promise.all([refresh(), refreshList()])
    })
  }
  const remove = async () => {
    const description = "The files to look into, the findings and everything else that the agent made are deleted, and the agent is stopped. This can't be undone."
    if (!(await confirm({ title: `Delete ${project.name}?`, description, action: "Delete", destructive: true }))) return
    setBusy(true)
    if (await attempt(() => request(url, { method: "DELETE" }))) await onDeleted().catch(() => {})
    else setBusy(false)
  }

  return (
    <div className="flex min-h-0 min-w-0 flex-col">
      <div className="bg-card flex flex-wrap items-center gap-x-3 gap-y-2 border-b px-3 py-2">
        <h1 className="max-w-60 truncate font-medium max-md:hidden">{project.name}</h1>
        <Segmented aria-label="View" className="w-fit" value={tab} onChange={setTab} options={[{ value: "agent", label: "Agent" }, { value: "findings", label: "Findings" }, { value: "files", label: "Files" }]} />
        <div className="ml-auto flex items-center gap-0.5">
          <Button type="button" variant="ghost" size="icon-sm" aria-label="Rename the project" title="Rename" onClick={rename}>
            <Pencil />
          </Button>
          <Button type="button" variant="ghost" size="icon-sm" aria-label="Delete the project" title="Delete" disabled={busy} onClick={remove}>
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
              <p className="mb-4">Nobody works on this project right now.</p>
              <Button onClick={() => choose()}>
                <Plus /> Choose an agent
              </Button>
            </Empty>
          ) : (
            <Empty icon={SquareTerminal}>The agents are in the Code service, which doesn't answer. You can still read the findings.</Empty>
          )}
        </div>
      </Visible>
      {tab !== "agent" && <div className="min-h-0 flex-1 overflow-y-auto">{tab === "findings" ? <Findings project={project} /> : <Files project={project} refresh={refresh} />}</div>}
      {dialog &&
        (dialog.change ? (
          <SetupDialog instance={dialog.change} options={dialog.options} onClose={() => setDialog(null)} onDone={async () => {
            setDialog(null)
            await refreshAgents()
          }} />
        ) : (
          <AgentDialog project={project} options={dialog.options} onClose={() => setDialog(null)} onDone={async (made) => {
            setDialog(null)
            if (made.error) toast.error(made.error)
            await Promise.all([refresh(), refreshAgents()])
          }} />
        ))}
    </div>
  )
}
