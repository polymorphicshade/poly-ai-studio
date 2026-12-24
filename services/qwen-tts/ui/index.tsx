import { ServiceGate } from "@/components/service"
import { Workspaces } from "@/components/workspaces"
import { DataContext, load } from "./api"
import { Workspace } from "./workspace"

export default function QwenTts() {
  return (
    <ServiceGate id="qwen-tts" load={load}>
      {(data, reload) => (
        <DataContext value={{ ...data, reload }}>
          <Workspaces storageKey="qwen-tts" render={Workspace} />
        </DataContext>
      )}
    </ServiceGate>
  )
}
