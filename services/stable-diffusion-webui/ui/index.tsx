import { ExternalLink, RotateCw } from "lucide-react"
import { useState } from "react"
import { ServiceGate, useGpuWait } from "@/components/service"
import { Notice } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { ApiError, getJson, request } from "@/lib/api"

type Embed = { port: number; https_port: number; url: string | null }
type Services = { services: { id: string; embed: Embed | null }[] }

/** The WebUI brings its own interface, so it is shown as it is: the gateway serves it on a port of its own. */
async function load(): Promise<string> {
  const embed = (await getJson<Services>("/api/services")).services.find((s) => s.id === "stable-diffusion")?.embed
  if (!embed) throw new ApiError(500, "AI Studio doesn't know where the WebUI is")
  await request("/api/stable-diffusion/memory") // it is up
  if (embed.url) return embed.url
  return `${location.protocol}//${location.hostname}:${location.protocol === "https:" ? embed.https_port : embed.port}/`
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
