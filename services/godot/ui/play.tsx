import { Download, ExternalLink, Gamepad2, Globe, Loader2, Maximize, Play as PlayIcon, RotateCw, Volume2, VolumeX, Wrench } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { CopyButton } from "@/components/common"
import { Hint, Notice, Picker, Section } from "@/components/fields"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { attempt, send } from "@/lib/api"
import { bytes } from "@/lib/format"
import { useStored } from "@/lib/hooks"
import { API, type Build, complaint, type Game, gameUrl, isBusy, newest, type Options, type Platform, shareUrl } from "./api"

const NOW = "now"
const ABOUT: Record<Platform, string> = {
  web: "For itch.io or your own web server",
  windows: "One .exe file. Windows warns about it, because nobody has signed it",
  linux: "One file, for 64-bit PCs",
  macos: "Not notarized by Apple: right-click it and choose Open the first time",
}
// The server says the same in a header. Without allow-same-origin, a game can't touch AI Studio.
const SANDBOX = "allow-scripts allow-pointer-lock allow-orientation-lock allow-forms allow-modals allow-popups allow-downloads"

/** The game in the browser, and what can be made of it for others. ``version``: the one that was picked in the list of versions. */
export function Play({ game, options, version, onVersion, refresh, onTell }: { game: Game; options: Options; version: string | null; onVersion: (version: string | null) => void; refresh: () => Promise<void>; onTell: ((text: string) => Promise<void>) | null }) {
  const [wanted, setWanted] = useState<string | null>(null) // the build to play
  const [round, setRound] = useState(0)
  const [muted, setMuted] = useStored("godot.muted", false)
  const frame = useRef<HTMLIFrameElement>(null)
  const build = game.builds.find((b) => b.id === wanted)
  const src = build?.url && `${API}/${build.url}`
  const page = src && `${src}?${round}` // a new address each time, so that the browser doesn't show an old page that can't be muted yet

  const make = async (platform: Platform) => {
    const made = await send<Build>("POST", `${gameUrl(game.id)}/builds`, { platform, version: version ?? "" })
    if (platform === "web") setWanted(made.id)
    await refresh()
  }
  useEffect(() => {
    if (src) frame.current?.focus() // so that the keys go to the game
  }, [src])
  // mute.js in the game listens for this. The game has no origin that could be named here, and this is no secret.
  const tell = () => frame.current?.contentWindow?.postMessage({ muted }, "*")
  useEffect(() => tell(), [muted])

  return (
    <div className="grid h-full min-h-0 grid-cols-1 overflow-y-auto lg:grid-cols-[1fr_19rem] lg:overflow-hidden">
      <div className="flex min-h-0 min-w-0 flex-col max-lg:h-[75dvh]">
        <div className="bg-card flex flex-wrap items-center gap-2 border-b px-3 py-1.5">
          <Picker aria-label="What to play" className="w-64 max-w-full" size="sm" value={version ?? NOW} onChange={(v) => onVersion(v === NOW ? null : v)} options={[{ value: NOW, label: "The game as it is now" }, ...game.versions.map((v) => ({ value: v.id, label: v.title }))]} />
          <Button size="sm" disabled={!!build && isBusy(build)} onClick={() => attempt(async () => {
            await make("web")
            setRound((n) => n + 1)
          })}>
            <PlayIcon /> Play
          </Button>
          {src && (
            <div className="ml-auto flex gap-0.5">
              <Button type="button" variant="ghost" size="icon-sm" aria-label={muted ? "Sound on" : "Sound off"} title={muted ? "Sound on" : "Sound off"} aria-pressed={muted} onClick={() => {
                setMuted(!muted)
                frame.current?.focus()
              }}>
                {muted ? <VolumeX /> : <Volume2 />}
              </Button>
              <Button type="button" variant="ghost" size="icon-sm" aria-label="Start it again" title="Start it again" onClick={() => setRound((n) => n + 1)}>
                <RotateCw />
              </Button>
              <Button type="button" variant="ghost" size="icon-sm" aria-label="Fill the screen" title="Fill the screen" onClick={() => attempt(async () => {
                await frame.current?.requestFullscreen()
                frame.current?.focus()
              })}>
                <Maximize />
              </Button>
              <Button asChild variant="ghost" size="icon-sm">
                <a href={src} target="_blank" rel="noreferrer" aria-label="Open it in a tab of its own" title="Open it in a tab of its own">
                  <ExternalLink />
                </a>
              </Button>
            </div>
          )}
        </div>
        {src ? (
          <iframe ref={frame} key={page} src={page ?? undefined} onLoad={tell} title={game.name} sandbox={SANDBOX} allow="autoplay *; fullscreen *; gamepad *" className="min-h-0 w-full flex-1 border-0 bg-black" />
        ) : build && isBusy(build) ? (
          <Empty icon={Gamepad2}>
            <p className="flex items-center justify-center gap-2">
              <Loader2 className="size-4 animate-spin" /> {build.state === "waiting" ? "It waits for another export." : "Godot is preparing it for the browser. This takes a minute or so, longer for games with many models."}
            </p>
          </Empty>
        ) : build?.state === "failed" ? (
          <div className="min-h-0 flex-1 overflow-y-auto p-4">
            <Failure build={build} onTell={onTell} />
          </div>
        ) : (
          <Empty icon={Gamepad2}>Press Play to try the game right here.</Empty>
        )}
        {build?.state === "ready" && build.errors && (
          <div className="max-h-52 overflow-y-auto border-t p-2">
            <Section title="Godot found errors in it" note="It may work anyway">
              <Failure build={build} onTell={onTell} />
            </Section>
          </div>
        )}
      </div>
      <aside className="space-y-6 border-t p-4 lg:overflow-y-auto lg:border-t-0 lg:border-l">
        <Notice tone="warning">{options.problem}</Notice>
        <Share game={game} build={build} refresh={refresh} />
        <section className="space-y-2">
          <h2 className="font-medium">Export</h2>
          <Hint>{version ? "The version chosen on the left." : "The game as it is now."}</Hint>
          <ul className="space-y-2">
            {options.platforms.map((p) => (
              <Export key={p.id} game={game} platform={p} version={version} onMake={() => attempt(() => make(p.id))} onTell={onTell} />
            ))}
          </ul>
        </section>
      </aside>
    </div>
  )
}

function Failure({ build, onTell }: { build: Build; onTell: ((text: string) => Promise<void>) | null }) {
  return (
    <div className="space-y-3">
      <pre className="border-destructive/40 bg-destructive/10 max-h-72 overflow-auto rounded-md border p-3 text-xs whitespace-pre-wrap">{build.error || build.errors}</pre>
      {onTell && (
        <Button type="button" size="sm" onClick={() => attempt(() => onTell(complaint(build)))}>
          <Wrench /> Let the agent fix it
        </Button>
      )}
      {build.log && (
        <details>
          <summary className="text-muted-foreground cursor-pointer text-xs">Everything Godot said</summary>
          <pre className="bg-muted mt-2 max-h-96 overflow-auto rounded-md p-3 text-xs">{build.log}</pre>
        </details>
      )}
    </div>
  )
}

/** One address for everyone. Which build is there only changes when you say so. */
function Share({ game, build, refresh }: { game: Game; build: Build | undefined; refresh: () => Promise<void> }) {
  const { link } = game
  const act = (method: string, body?: object) => attempt(async () => {
    await send(method, `${gameUrl(game.id)}/link`, body)
    await refresh()
  })
  const shared = game.builds.find((b) => b.id === link?.build)
  const title = game.versions.find((v) => v.id === shared?.version)?.title
  const other = build?.state === "ready" && build.id !== link?.build
  const url = link && shareUrl(location, link)
  return (
    <section className="space-y-2">
      <h2 className="font-medium">Share</h2>
      {url ? (
        <>
          <Hint>Everyone who has this link and can reach this server can play it, without a password{title ? `: “${title}”` : ""}.</Hint>
          <a href={url} target="_blank" rel="noreferrer" className="text-primary block truncate text-xs underline-offset-2 hover:underline">
            {url}
          </a>
          <div className="flex flex-wrap gap-2">
            <CopyButton text={url} label="Copy the link" />
            <Button type="button" variant="outline" size="sm" onClick={() => act("DELETE")}>
              Take it back
            </Button>
          </div>
        </>
      ) : (
        <Hint>{other ? "Put what you are playing online, at an address of its own." : "Play the game first. Then you can put it online with a link."}</Hint>
      )}
      {other && (
        <Button type="button" size="sm" onClick={() => act("PUT", { build: build.id })}>
          <Globe /> {link ? "Share what you are playing instead" : "Share it"}
        </Button>
      )}
    </section>
  )
}

function Export({ game, platform, version, onMake, onTell }: { game: Game; platform: { id: Platform; name: string }; version: string | null; onMake: () => void; onTell: ((text: string) => Promise<void>) | null }) {
  // Without a version, the last one that was made: pressing the button again makes another if the game is different since.
  const build = newest(game.builds, platform.id, version ?? undefined)
  const busy = !!build && isBusy(build)
  return (
    <li className="space-y-2 rounded-lg border p-3">
      <div className="flex items-center gap-2">
        <span className="font-medium">{platform.name}</span>
        <Button type="button" variant="outline" size="sm" className="ml-auto" disabled={busy} onClick={onMake}>
          {busy && <Loader2 className="animate-spin" />} {busy ? (build.state === "waiting" ? "Waiting" : "Exporting") : "Export"}
        </Button>
      </div>
      <Hint>{ABOUT[platform.id]}</Hint>
      {build?.state === "ready" && (
        <a href={`${gameUrl(game.id)}/builds/${build.id}/file`} download className="text-primary flex items-center gap-1.5 text-xs underline-offset-2 hover:underline">
          <Download className="size-3.5" /> Download ({bytes(build.size)}, {new Date(build.time * 1000).toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" })})
        </a>
      )}
      {build?.state === "failed" && <Failure build={build} onTell={onTell} />}
    </li>
  )
}
