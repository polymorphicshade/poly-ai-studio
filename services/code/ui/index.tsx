import { cn } from "cn"
import { Plus, SquareTerminal } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { toast } from "sonner"
import { Notice } from "@/components/fields"
import { ListPage } from "@/components/panes"
import { Empty, ServiceGate } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, getJson } from "@/lib/api"
import { usePolling, useVisible } from "@/lib/hooks"
import { API, type Instance, load, type Options, stateDot, summary } from "./api"
import { CreateDialog, SetupDialog } from "./form"
import { InstanceView } from "./instance"

const HASH = "#code"
const idInHash = () => (location.hash.startsWith(`${HASH}/`) ? decodeURIComponent(location.hash.slice(HASH.length + 1)) : null)

export default function Code() {
  return (
    <ServiceGate id="code" load={load}>
      {(instances) => <CodePage first={instances} />}
    </ServiceGate>
  )
}

function CodePage({ first }: { first: Instance[] }) {
  const [instances, setInstances] = useState(first)
  const [openId, setOpenId] = useState(() => idInHash() ?? first[0]?.id ?? null)
  const [dialog, setDialog] = useState<{ options: Options; change?: Instance } | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [unprotected, setUnprotected] = useState(false)
  const visible = useVisible()
  const refresh = useCallback(async () => setInstances(await load()), [])
  usePolling(refresh, 3000, visible)

  useEffect(() => {
    if (!visible) return
    getJson<Options>(`${API}/options`).then((o) => setProblem(o.problem), () => {})
    getJson<{ password: boolean }>("/api/settings").then((s) => setUnprotected(!s.password), () => {})
  }, [visible])
  useEffect(() => {
    const read = () => {
      if (location.hash.startsWith(HASH)) setOpenId((now) => idInHash() ?? now)
    }
    addEventListener("hashchange", read)
    return () => removeEventListener("hashchange", read)
  }, [])
  const open = instances.find((i) => i.id === openId) ?? instances[0]
  useEffect(() => {
    if (visible && open && location.hash.startsWith(HASH) && idInHash() !== open.id) history.replaceState(null, "", `${HASH}/${open.id}`)
  }, [visible, open])

  const show = (change?: Instance) => attempt(async () => setDialog({ options: await getJson<Options>(`${API}/options`), change }))
  const go = (id: string) => {
    location.hash = `${HASH}/${id}`
    setOpenId(id)
  }

  return (
    <ListPage title={open?.name} about="The instances" list={(close) => (
      <>
        <div className="space-y-2 p-3">
          <Button className="w-full" onClick={() => {
            close()
            void show()
          }}>
            <Plus /> New instance
          </Button>
          <Notice tone="warning">{problem}</Notice>
          {unprotected && <Notice tone="warning">AI Studio has no password. Anyone who can reach it can use these terminals, and so can the agents in them. Set one in the settings at the top right.</Notice>}
        </div>
        <ul className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-3">
          {instances.map((i) => (
            <li key={i.id}>
              <button
                type="button"
                aria-current={i === open ? "true" : undefined}
                onClick={() => {
                    go(i.id)
                    close()
                  }}
                className={cn("focus-visible:ring-ring/50 flex w-full items-start gap-2.5 rounded-md px-2.5 py-2 text-left outline-none focus-visible:ring-[3px]", i === open ? "bg-accent text-accent-foreground" : "hover:bg-accent/50")}
              >
                <span role="img" aria-label={i.state} title={i.state} className={cn("mt-1.5 size-2 shrink-0 rounded-full", stateDot(i.state))} />
                <span className="min-w-0">
                  <span className="block truncate font-medium">{i.name}</span>
                  <span className="text-muted-foreground block truncate text-xs">{summary(i.setup)}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </>
    )}>
      {open ? (
        <InstanceView key={open.id} instance={open} refresh={refresh} onSettings={() => show(open)} />
      ) : (
        <Empty icon={SquareTerminal}>Start Claude Code or OpenCode in a container of its own. It works with the model on this machine, with your Anthropic or OpenRouter key, or with a sign-in of its own, and goes on when you close the page.</Empty>
      )}
      {dialog &&
        (dialog.change ? (
          <SetupDialog instance={dialog.change} options={dialog.options} onClose={() => setDialog(null)} onDone={async () => {
            setDialog(null)
            await refresh()
          }} />
        ) : (
          <CreateDialog instances={instances} options={dialog.options} onClose={() => setDialog(null)} onDone={async (made) => {
            setDialog(null)
            if (made.error) toast.error(made.error)
            await refresh()
            go(made.id)
          }} />
        ))}
    </ListPage>
  )
}
