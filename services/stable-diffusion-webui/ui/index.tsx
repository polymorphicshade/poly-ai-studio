import { ExternalLink, RotateCw } from "lucide-react"
import { useState } from "react"
import { ServiceGate, useGpuWait } from "@/components/service"
import { Notice } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { request } from "@/lib/api"
import { embedUrl } from "@/lib/embed"

/** The WebUI brings its own interface, so it is shown as it is: the gateway serves it on a port of its own. */
async function load(): Promise<string> {
  const url = await embedUrl("stable-diffusion")
  await request("/api/stable-diffusion/memory") // it is up
  return url
}

export default function StableDiffusion() {
  return (
    <ServiceGate id="stable-diffusion" load={load}>
      {(url) => <WebUi url={url} />}
    </ServiceGate>
  )
}

function WebUi({ url }: { url: string }) {
  const [round, setRound] = useState(0)
  const wait = useGpuWait()
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b px-4 py-1.5">
        <span className="text-muted-foreground mr-auto text-xs">Generating here unloads the models of the other tools first</span>
        {wait && <Notice tone="info">{wait}</Notice>}
        <Button variant="ghost" size="sm" onClick={() => setRound((n) => n + 1)}>
          <RotateCw /> Reload
        </Button>
        <Button asChild variant="ghost" size="sm">
          <a href={url} target="_blank" rel="noreferrer">
            <ExternalLink /> Open in a new tab
          </a>
        </Button>
      </div>
      <iframe key={round} src={url} title="Stable Diffusion WebUI" allow="clipboard-read; clipboard-write; fullscreen" className="min-h-0 w-full flex-1 bg-white" />
    </div>
  )
}
