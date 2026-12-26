import { createContext, useCallback, useContext, useEffect, useState } from "react"
import { getJson } from "./api"
import { usePolling } from "./hooks"
import { JOBS_CHANGED } from "./jobs"

export type ServiceStatus = {
  id: string
  state: "online" | "offline" | "error"
  loaded: string[] | null
  vram_gb: number | null
  error: string | null
  running: number
  waiting: number
}
export type Gpu = { index: number; name: string; used_gb: number; total_gb: number; load_percent: number | null; temperature_c?: number | null }
type Status = { gpus: Gpu[]; ram?: { used_gb: number; total_gb: number } | null; services: ServiceStatus[]; jobs?: { active: number } }

const Context = createContext<{ status: Status | null; reachable: boolean; refresh: () => Promise<void> }>({ status: null, reachable: true, refresh: async () => {} })

export function StatusProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<Status | null>(null)
  const [reachable, setReachable] = useState(true)
  const refresh = useCallback(async () => {
    try {
      setStatus(await getJson<Status>("/api/status"))
      setReachable(true)
    } catch {
      setReachable(false)
    }
  }, [])
  usePolling(refresh, 4000)
  useEffect(() => {
    addEventListener(JOBS_CHANGED, refresh)
    return () => removeEventListener(JOBS_CHANGED, refresh)
  }, [refresh])
  return <Context value={{ status, reachable, refresh }}>{children}</Context>
}

export const useStatus = () => useContext(Context)

export function useServiceStatus(id: string): ServiceStatus | undefined {
  return useStatus().status?.services.find((s) => s.id === id)
}
