import { useEffect } from "react"
import { ServiceGate } from "@/components/service"
import { Workspaces } from "@/components/workspaces"
import { useServiceStatus } from "@/lib/status"
import { DataContext, type Data, load } from "./api"
import { Studio } from "./studio"

export default function Wan() {
  return (
    <ServiceGate id="wan" load={load}>
      {(data, reload) => <Page data={{ ...data, reload }} />}
    </ServiceGate>
  )
}

function Page({ data }: { data: Data }) {
  // The list of models says which one is loaded, and that also changes without this page.
  const loaded = useServiceStatus("wan")?.loaded?.join()
  const { reload } = data
  useEffect(() => {
    if (loaded !== undefined) reload()
  }, [loaded, reload])
  return (
    <DataContext value={data}>
      <Workspaces storageKey="wan" render={Studio} />
    </DataContext>
  )
}
