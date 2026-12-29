import { useRef, useState } from "react"
import { Segmented } from "./fields"

type View = "after" | "before" | "side"

/** A video and what it was made from. ``start``: where it begins there. Another view goes on at the same moment. */
export function Compare({ after, before, start, length }: { after: string; before: string; start: number; length: number }) {
  const [view, setView] = useState<View>("after")
  const time = useRef(0)
  const playing = useRef(false)
  const follower = useRef<HTMLVideoElement>(null)
  const offset = view === "before" ? start : 0

  /** Keeps the video on the left where the one on the right is. */
  const follow = (lead: HTMLVideoElement) => {
    const other = follower.current
    if (!other) return
    const want = lead.currentTime + start
    if (Math.abs(other.currentTime - want) > (lead.paused ? 0.01 : 0.15)) other.currentTime = want
    other.playbackRate = lead.playbackRate
    if (lead.paused) other.pause()
    else if (other.paused) other.play().catch(() => {})
  }
  const changed = (e: React.SyntheticEvent<HTMLVideoElement>) => {
    const video = e.currentTarget
    // Of the whole video, only the part that was tried is shown.
    if (view === "before" && start + length > 0 && (video.currentTime < start - 0.3 || video.currentTime > start + length + 0.1)) video.currentTime = start
    time.current = Math.max(0, video.currentTime - offset)
    playing.current = !video.paused
    follow(video)
  }
  const player = (
    <video
      key={view}
      src={view === "before" ? before : after}
      controls
      loop
      muted
      preload="metadata"
      className={view === "side" ? "w-full rounded-md" : "mx-auto max-h-[60vh] rounded-md"}
      onLoadedMetadata={(e) => {
        const video = e.currentTarget
        if (time.current + offset) video.currentTime = time.current + offset
        if (playing.current) video.play().catch(() => {})
      }}
      onPlay={changed}
      onPause={changed}
      onSeeking={changed}
      onTimeUpdate={changed}
      onRateChange={changed}
    />
  )
  return (
    <div className="space-y-2">
      {view === "side" ? (
        <div className="grid grid-cols-2 gap-2">
          <video ref={follower} src={before} muted preload="auto" className="w-full rounded-md" aria-label="Before" />
          {player}
        </div>
      ) : (
        player
      )}
      <Segmented aria-label="Compare" className="mx-auto w-fit" value={view} onChange={setView} options={[{ value: "after", label: "After" }, { value: "before", label: "Before" }, { value: "side", label: "Side by side" }]} />
    </div>
  )
}
