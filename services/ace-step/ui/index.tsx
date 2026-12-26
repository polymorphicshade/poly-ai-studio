import { ServiceGate } from "@/components/service"
import { Workspaces } from "@/components/workspaces"
import { DataContext, load } from "./api"
import { Workspace } from "./workspace"

export default function AceStep() {
  return (
    <ServiceGate id="ace-step" load={load}>
      {(info, reload) => (
        <DataContext value={{ info, reload }}>
          <Workspaces storageKey="ace-step" render={Workspace} />
        </DataContext>
      )}
    </ServiceGate>
  )
}
