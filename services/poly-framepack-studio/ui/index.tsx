import { ServiceGate } from "@/components/service"
import { Workspaces } from "@/components/workspaces"
import { DataContext, load } from "./api"
import { Studio } from "./studio"

export default function Framepack() {
  return (
    <ServiceGate id="framepack" load={load}>
      {(data, reload) => (
        <DataContext value={{ ...data, reload }}>
          <Workspaces storageKey="framepack" render={Studio} />
        </DataContext>
      )}
    </ServiceGate>
  )
}
