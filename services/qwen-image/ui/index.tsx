import { useEffect } from "react"
import { ServiceGate } from "@/components/service"
import { Workspaces } from "@/components/workspaces"
import { useServiceStatus } from "@/lib/status"
import { load, type Models, ModelsContext } from "./api"
import { Workspace } from "./workspace"

export default function QwenImage() {
  return (
    <ServiceGate id="qwen-image" load={load}>
      {(models, reload) => <Page models={models} reload={reload} />}
    </ServiceGate>
  )
}

function Page({ models, reload }: { models: Models; reload: () => Promise<void> }) {
  // The list says which model is loaded, and that also changes without this page.
  const loaded = useServiceStatus("qwen-image")?.loaded?.join()
  useEffect(() => {
    if (loaded !== undefined) reload()
  }, [loaded, reload])
  return (
    <ModelsContext value={{ models, reload }}>
      <Workspaces storageKey="qwen-image" render={Workspace} />
    </ModelsContext>
  )
}
