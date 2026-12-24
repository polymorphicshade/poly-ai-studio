import { ServiceGate } from "@/components/service"
import { Workspaces } from "@/components/workspaces"
import { DataContext, load } from "./api"
import { Workspace } from "./workspace"

export default function Chatterbox() {
  return (
    <ServiceGate id="chatterbox" load={load}>
      {(data, reload) => (
        <DataContext value={{ ...data, reload }}>
          <Workspaces storageKey="chatterbox" render={Workspace} />
        </DataContext>
      )}
    </ServiceGate>
  )
}
