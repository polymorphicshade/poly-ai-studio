import { ServiceGate } from "@/components/service"
import { Workspaces } from "@/components/workspaces"
import { DataContext, load } from "./api"
import { Workspace } from "./workspace"

export default function StableAudio() {
  return (
    <ServiceGate id="stable-audio" load={load}>
      {(info, reload) => (
        <DataContext value={{ info, reload }}>
          <Workspaces storageKey="stable-audio" render={Workspace} />
        </DataContext>
      )}
    </ServiceGate>
  )
}
