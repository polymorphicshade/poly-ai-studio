import { useState } from "react"
import { toast } from "sonner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { form, message } from "@/lib/api"
import { type AddOn, progressOf, runJob, useModels } from "./api"

export function ModelsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { models } = useModels()
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Models</DialogTitle>
          <DialogDescription>A model downloads by itself the first time it is used. Quantized ones need far less GPU memory: GGUF Q4_K_M is a good choice for 12 to 16 GB.</DialogDescription>
        </DialogHeader>
        <ul className="space-y-2">
          {models.variants.map((v) => (
            <Row key={v.name} name={v.label} isDefault={v.name === models.default} info={v} description={`${v.name}: ${v.description}`} download={["models/download", { variant: v.name }]} load={["models/load", { variant: v.name }]} />
          ))}
          {models.controlnet && <Row name="ControlNet-Union add-on" info={models.controlnet} description="Pose, edges, depth, line art, scribble and inpainting for ControlNet. Works with every model." download={["controlnet/download", {}]} />}
          {models.segment && models.segment.repo !== "mock" && <Row name="Auto-select (SAM 2.1)" info={models.segment} description="Selects an object with a click, for the Auto tool. Runs next to any model." download={["segment/download", {}]} />}
        </ul>
      </DialogContent>
    </Dialog>
  )
}

type Request = [path: string, fields: Record<string, unknown>]

function Row({ name, isDefault, info, description, download, load }: { name: string; isDefault?: boolean; info: Pick<AddOn, "downloaded" | "loaded" | "approx_download_gb">; description: string; download: Request; load?: Request }) {
  const { reload } = useModels()
  const [doing, setDoing] = useState("")
  const run = async ([path, fields]: Request) => {
    setDoing("Starting…")
    try {
      await runJob(path, form(fields), (job) => setDoing(progressOf(job)))
    } catch (e) {
      toast.error(`${name}: ${message(e)}`)
    }
    setDoing("")
    await reload()
  }
  return (
    <li className="flex items-start gap-3 rounded-lg border p-3">
      <div className="min-w-0 flex-1 space-y-1">
        <p className="flex flex-wrap items-center gap-2 font-medium">
          {name}
          <Badge variant={info.loaded ? "default" : "secondary"}>{info.loaded ? "Loaded" : info.downloaded ? "Downloaded" : `${info.approx_download_gb} GB`}</Badge>
          {isDefault && <Badge variant="outline">Default</Badge>}
        </p>
        <p className="text-muted-foreground text-xs">{description}</p>
        {doing && <p className="text-primary text-xs">{doing}</p>}
      </div>
      {!info.downloaded && (
        <Button variant="outline" size="sm" disabled={!!doing} onClick={() => run(download)}>
          Download
        </Button>
      )}
      {load && (
        <Button variant="outline" size="sm" disabled={!!doing || info.loaded} onClick={() => run(load)}>
          Load
        </Button>
      )}
    </li>
  )
}
