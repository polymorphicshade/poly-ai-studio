import { ExternalLink, RefreshCw } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { toast } from "sonner"
import { CopyButton } from "@/components/common"
import { Hint, Section } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { attempt, getJson, send } from "@/lib/api"
import { usePolling } from "@/lib/hooks"
import { API, type Clip, clipUrl, example, type Face, faceUrl, isOver, stillUrl } from "./api"
import { Working } from "./clips"

export type Loop = { making: Clip | null; make: () => Promise<unknown> }

/** The loop that a face shows while it says nothing, while it is being made. For a face in a video, that begins by itself. */
export function useLoop(face: Face, onChange: () => Promise<unknown>): Loop {
  const [making, setMaking] = useState<Clip | null>(null)
  const id = making?.id ?? face.making
  const refresh = useCallback(async () => {
    if (!id) return
    const clip = await getJson<Clip>(clipUrl(id))
    if (isOver(clip)) {
      if (clip.status === "error") toast.error(clip.error)
      await onChange()
      setMaking(null)
    } else setMaking(clip)
  }, [id, onChange])
  usePolling(refresh, 1000, !!id)
  return { making, make: () => attempt(async () => setMaking(await send<Clip>("POST", `${faceUrl(face.id)}/idle`, {}))) }
}

/** The face while it says nothing, and how other programs use it. */
export function Apps({ face, loop: { making, make } }: { face: Face; loop: Loop }) {
  const screen = `${faceUrl(face.id)}/screen`
  const code = example(location.origin, face.id)
  return (
    <Section title="For your apps" note={face.idle ? "Idle loop ready" : undefined}>
      <Hint>Give an assistant or another program of yours this face: it shows the page below, and sends what the face should say. {face.video ? "It" : "With the quality Live, it"} begins to speak while the rest is still being made.</Hint>
      <div className="flex flex-wrap items-start gap-3">
        <Idle face={face} />
        <div className="min-w-48 flex-1 space-y-2">
          <p className="font-medium">While it says nothing</p>
          <Hint>
            {face.video
              ? "The video plays without its sound, there and back again. If it ends the way it begins, it starts again instead."
              : face.idle
                ? "The face looks around and blinks between two texts."
                : "Until there is a loop of it, the page shows the picture. In the loop, the face looks around and blinks."}
          </Hint>
          {face.video ? null : making ? (
            <Working clip={making} />
          ) : (
            <Button type="button" variant="outline" size="sm" onClick={make}>
              <RefreshCw /> {face.idle ? "Make another loop" : "Make the loop"}
            </Button>
          )}
        </div>
      </div>
      <div className="space-y-2">
        <p className="font-medium">The page to show</p>
        <Hint>Nothing but the face, for a window, a web view or OBS. It speaks each text that is sent from then on, wherever it comes from.</Hint>
        <div className="flex flex-wrap gap-2">
          <Button asChild variant="outline" size="sm">
            <a href={screen} target="_blank" rel="noreferrer">
              <ExternalLink /> Open it
            </a>
          </Button>
          <CopyButton text={() => location.origin + screen} label="Copy the address" />
        </div>
      </div>
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <p className="font-medium">Have it say something</p>
          <CopyButton text={code} />
        </div>
        <pre className="bg-muted overflow-x-auto rounded-md p-3 text-xs">{code}</pre>
        <Hint>
          A program with a voice of its own sends recordings to <code>{`${API}/faces/…/clips/audio`}</code>. Everything else is in the{" "}
          <a href="/docs" target="_blank" rel="noreferrer" className="underline">
            API documentation
          </a>
          .
        </Hint>
      </div>
    </Section>
  )
}

function Idle({ face }: { face: Face }) {
  const [broken, setBroken] = useState(false)
  useEffect(() => setBroken(false), [face.idle])
  const look = "size-32 rounded-md object-contain"
  if (!face.idle || broken) return <img src={stillUrl(face)} alt={face.name} className={look} />
  return <video key={face.idle} src={`${faceUrl(face.id)}/idle?${face.idle}`} poster={stillUrl(face)} autoPlay loop muted playsInline className={look} onError={() => setBroken(true)} />
}
