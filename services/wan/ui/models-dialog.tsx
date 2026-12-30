import { useState } from "react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { attempt, form, getJson, send } from "@/lib/api"
import { API, isOver, type Job, useData } from "./api"

export function ModelsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { models } = useData()
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Models</DialogTitle>
          <DialogDescription>Everything downloads by itself the first time it is used. All of these are Wan 2.2 with 14B, compressed more or less: Wan-Animate for characters that move like the person in a video, and I2V for videos from a picture. They share 13 GB, which download only once.</DialogDescription>
        </DialogHeader>
        <ul className="space-y-2">
          {models.variants.map((v) => (
            <Row key={v.name} name={v.name} label={v.label} description={v.description} size={v.approx_download_gb} downloaded={v.downloaded} loaded={v.loaded} isDefault={v.name === models.default} canLoad />
          ))}
          {models.variants.filter((v) => v.approx_download_gb > 0).map((v) => (
            <Row key={v.name} name={v.name} label={`From a picture, ${v.label}`} description="Two models of this size that take turns. The one in use is loaded from the disk each time." size={v.image_to_video.approx_download_gb} downloaded={v.image_to_video.downloaded} loaded={v.image_to_video.loaded} imageToVideo />
          ))}
          {models.addons.map((a) => (
            <Row key={a.name} name={a.name} label={a.label} description={a.description} size={a.size_gb} downloaded={a.downloaded} />
          ))}
        </ul>
      </DialogContent>
    </Dialog>
  )
}

function Row({ name, label, description, size, downloaded, loaded, isDefault, canLoad, imageToVideo }: { name: string; label: string; description: string; size: number; downloaded: boolean; loaded?: boolean; isDefault?: boolean; canLoad?: boolean; imageToVideo?: boolean }) {
  const { reload } = useData()
  const [doing, setDoing] = useState("")
  const run = async (path: string, fields: Record<string, unknown>) => {
    setDoing("Starting…")
    await attempt(async () => {
      let job = await send<Job>("POST", `${API}/models/${path}`, form(fields))
      while (!isOver(job)) {
        setDoing(job.status === "queued" ? "Waiting for the videos before it" : job.message || "Working…")
        await new Promise((resolve) => setTimeout(resolve, 1000))
        job = await getJson<Job>(`${API}/jobs/${job.id}`)
      }
      if (job.status === "error") throw new Error(`${label}: ${job.error}`)
    })
    setDoing("")
    await reload()
  }
  return (
    <li className="flex items-start gap-3 rounded-lg border p-3">
      <div className="min-w-0 flex-1 space-y-1">
        <p className="flex flex-wrap items-center gap-2 font-medium">
          {label}
          <Badge variant={loaded ? "default" : "secondary"}>{loaded ? "Loaded" : downloaded ? "Downloaded" : `${size} GB`}</Badge>
          {isDefault && <Badge variant="outline">Default</Badge>}
        </p>
        <p className="text-muted-foreground text-xs">{description}</p>
        {doing && <p className="text-primary text-xs">{doing}</p>}
      </div>
      {!downloaded && (
        <Button variant="outline" size="sm" disabled={!!doing} onClick={() => run("download", { name, ...(imageToVideo && { image_to_video: true }) })}>
          Download
        </Button>
      )}
      {canLoad && (
        <Button variant="outline" size="sm" disabled={!!doing || loaded} title="Load it, and use it from now on" onClick={() => run("load", { variant: name })}>
          Load
        </Button>
      )}
    </li>
  )
}
