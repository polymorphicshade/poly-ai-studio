import type { Data, Models } from "@services/wan/ui/api"
import { Eye, FlaskConical, FolderOpen, Loader2, ScanFace, Square, Users, X } from "lucide-react"
import { useEffect, useState } from "react"
import { Field, Hint, Notice, NumberField, Row, Section, SeedField, Segmented, SelectField, SliderField, SwitchField, TextArea } from "@/components/fields"
import { usePastedImages } from "@/components/images"
import { Empty, ToolLayout, useGpuWait } from "@/components/service"
import { Button } from "@/components/ui/button"
import { Progress } from "@/components/ui/progress"
import { ClipInput, fetchFile } from "@/components/video"
import { VideosDialog } from "@/components/videos-dialog"
import { attempt, form, getJson } from "@/lib/api"
import { seconds } from "@/lib/format"
import { useStored } from "@/lib/hooks"
import { API, checkUrl, doing, type Project, type Settings, verdict, videoUrl } from "./api"
import { ExtractFaces, Faces, MakeFace } from "./faces"
import { People } from "./people"
import { useProject } from "./project"
import { Results } from "./results"

/** Loaded once. Without an answer, there is nothing to say about it. */
function useOnce<T>(path: string): T | null {
  const [value, setValue] = useState<T | null>(null)
  useEffect(() => {
    getJson<T>(path).then(setValue, () => {})
  }, [path])
  return value
}

export function Studio({ id, picker, onChange }: { id: string; picker: React.ReactNode; onChange: () => void }) {
  const { project, change, act, busy } = useProject(id, onChange)
  const [sending, setSending] = useState<string | null>(null) // the name of a video on its way
  const [adding, setAdding] = useState(false)
  const [choosing, setChoosing] = useState(false)
  const [trySeconds, setTrySeconds] = useState<number | null>(2)
  const [cutout, setCutout] = useStored("face.cutout", false)
  const needs = useOnce<Record<string, boolean>>(`${API}/needs`)
  const models = useOnce<Models>("/api/wan/models")
  const loras = useOnce<Data["loras"]>("/api/wan/loras")
  const addFaces = async (images: File[]) => {
    setAdding(true)
    await attempt(async () => {
      for (const image of images) await act("POST", "/faces", form({ image }))
    })
    setAdding(false)
  }
  usePastedImages((images) => void addFaces(images))
  if (!project) return <Loader2 className="text-muted-foreground m-auto mt-20 size-6 animate-spin" />

  const { settings: s, video, check, spot, run } = project
  const canCut = needs?.["qwen-image"] !== false
  const set = <K extends keyof Settings>(name: K) => (value: Settings[K]) => change({ [name]: value })
  const setVideo = async (name: string, get: () => Promise<File>) => {
    setChoosing(false)
    setSending(name)
    await attempt(async () => act("PUT", "/video", form({ file: await get() })))
    setSending(null)
  }
  const start = (path: string, body: object = {}) => attempt(() => act("POST", path, body))
  const choose = (
    <Button type="button" variant="ghost" size="sm" className="h-6 px-2 text-xs" disabled={busy} onClick={() => setChoosing(true)}>
      <FolderOpen /> Finished videos
    </Button>
  )

  const settings = (
    <>
      {picker}
      {needs?.wan === false && <Notice tone="warning">Wan is not running. This page needs it.</Notice>}
      {sending ? (
        <Field label="Video">
          <p className="text-muted-foreground flex items-center justify-center gap-2 rounded-lg border border-dashed p-6 text-xs">
            <Loader2 className="size-4 animate-spin" /> Reading {sending}
          </p>
        </Field>
      ) : (
        <ClipInput
          key={video?.version}
          label="Video"
          hint="Everything but the face stays as it is"
          action={choose}
          video={video && { url: videoUrl(project, video.version), name: video.name }}
          part={{ from: s.start, to: s.end }}
          onPart={({ from, to }) => change({ start: from, end: to })}
          onFile={(file) => !busy && void setVideo(file.name, async () => file)}
          extra={(now) => (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Button type="button" variant="outline" size="sm" disabled={busy} title="Where the video is now: to choose a person, or to take a picture of a face" onClick={() => start("/people", { at: now() })}>
                  <Users /> Find the faces here
                </Button>
                <Button type="button" variant="outline" size="sm" disabled={busy} title="Where the video is now: every face becomes a picture that you can use or download" onClick={() => attempt(() => act("POST", "/faces/extract", form({ at: now(), cutout: cutout && canCut })))}>
                  <ScanFace /> Extract the faces here
                </Button>
                <Button type="button" variant="outline" size="sm" disabled={busy || !project.face} title="From where the video is now" onClick={() => start("/try", { at: now(), seconds: Math.min(10, Math.max(0.5, trySeconds ?? 2)) })}>
                  <FlaskConical /> Try it here
                </Button>
                <div className="flex items-center gap-1.5 text-xs">
                  for
                  <NumberField className="w-16" aria-label="Seconds to try" min={0.5} max={10} value={trySeconds} onChange={setTrySeconds} />
                  seconds
                </div>
              </div>
              <Hint>From and To limit where the face changes. What is outside stays in the video as it is. Drop another video here to replace this one.</Hint>
            </>
          )}
        />
      )}
      <Faces project={project} act={act} busy={busy} adding={adding} onAdd={(files) => void addFaces(files)} />
      <ExtractFaces project={project} act={act} busy={busy} running={canCut} cutout={cutout} onCutout={setCutout} />
      <MakeFace project={project} act={act} busy={busy} running={canCut} />
      {spot ? (
        <Field label="Whose face">
          <div className="flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs">
            <span className="min-w-0 flex-1">{`The one you pointed at, at ${seconds(spot.at)}`}</span>
            <Button type="button" variant="ghost" size="sm" onClick={() => attempt(() => act("DELETE", "/person"))}>
              <X /> Forget it
            </Button>
          </div>
        </Field>
      ) : (
        <SelectField label="Whose face" hint="Find the faces, to point at one instead" value={s.person} onChange={(v) => change({ person: v as Settings["person"] })} options={[{ value: "largest", label: "The largest person" }, { value: "left", label: "The one furthest left" }, { value: "right", label: "The one furthest right" }]} />
      )}
      <Field label="What changes" hint={s.area === "head" ? "With the hair, which is then that of the picture. For another person" : "Up to the hairline. The hair stays that of the video"}>
        <Segmented aria-label="What changes" value={s.area} onChange={set("area")} options={[{ value: "face", label: "The face" }, { value: "head", label: "The head" }]} />
      </Field>
      <Row>
        <Field label="Speed" hint={s.fast ? "6 steps" : "20 steps: more exact, and three times slower"}>
          <Segmented aria-label="Speed" value={s.fast ? "fast" : "normal"} onChange={(v) => change({ fast: v === "fast", steps: null })} options={[{ value: "fast", label: "Fast" }, { value: "normal", label: "Quality" }]} />
        </Field>
        <Field label="Detail" hint={s.resolution === "720p" ? "For close-ups. About three times slower" : "Enough unless the face fills much of the video"}>
          <Segmented aria-label="Detail" value={s.resolution} onChange={set("resolution")} options={[{ value: "480p", label: "Normal" }, { value: "720p", label: "High" }]} />
        </Field>
      </Row>
      <TextArea label="Description (optional)" className="min-h-16" placeholder="A man with a short beard and round glasses" hint="Helps with what the picture doesn't show well" value={s.prompt} onChange={set("prompt")} />
      <SeedField value={s.seed} onChange={set("seed")} />

      <Section title="Movement and light">
        <SwitchField label="Follow the expression" hint="Off: the face only turns with the head. For videos in which the face is too broken to follow" checked={s.expressions} onChange={set("expressions")} />
        <SliderField label="Smoothing" hint="Takes shaking out of the movement" value={s.smooth} fallback={0.3} min={0} max={0.95} step={0.05} onChange={(v) => change({ smooth: v ?? 0.3 })} />
        <SwitchField label="Match the light" hint="Gives the face the light of the video" checked={s.relight} onChange={set("relight")} />
        {s.relight && <SliderField label="Strength of the light" value={s.relight_strength} fallback={1} min={0} max={2} step={0.05} onChange={(v) => change({ relight_strength: v ?? 1 })} />}
        <SwitchField label="Match the colours" hint="Gives the face the colours of what is around it" checked={s.colour} onChange={set("colour")} />
      </Section>
      <Section title="Area">
        <SliderField label="Room around the face" hint="More if an edge can be seen, less if too much around it changes" value={s.margin} fallback={0.08} min={0} max={0.5} step={0.01} onChange={(v) => change({ margin: v ?? 0.08 })} />
        <SliderField label="How close" hint="Higher: more detail. Lower: the model sees more of what is around the head" value={s.share} fallback={0.45} min={0.2} max={0.8} step={0.05} onChange={(v) => change({ share: v ?? 0.45 })} />
      </Section>
      <Section title="LoRAs" note={Object.keys(s.loras).length ? `${Object.keys(s.loras).length} in use` : undefined}>
        <Hint>{loras && !loras.loras.length ? "None found. Add LoRA files for Wan 2.1 or 2.2 (14B) with the file button at the top right, under Models." : "One that was trained on the person helps most."}</Hint>
        {[...new Set([...(loras?.loras ?? []), ...Object.keys(s.loras)])].map((name) => {
          const { [name]: weight, ...others } = s.loras
          return (
            <div key={name} className="space-y-2">
              <SwitchField label={!loras || loras.loras.includes(name) ? name : `${name} (no longer in the folder)`} checked={weight !== undefined} onChange={(on) => change({ loras: on ? { ...s.loras, [name]: 1 } : others })} />
              {weight !== undefined && <SliderField label="Strength" value={weight} min={-2} max={2} step={0.05} onChange={(next) => change({ loras: { ...s.loras, [name]: next ?? 1 } })} />}
            </div>
          )
        })}
      </Section>
      <Section title="Model and sampling" note="Wan">
        {models && (
          <SelectField
            label="Model"
            value={s.model}
            onChange={set("model")}
            options={[{ value: "", label: `Default (${models.variants.find((v) => v.name === models.default)?.label ?? models.default})` }, ...models.variants.map((v) => ({ value: v.name, label: v.downloaded ? v.label : `${v.label} (downloads ${v.approx_download_gb} GB)` }))]}
          />
        )}
        <Row>
          <NumberField label="Steps" integer min={1} max={60} placeholder={s.fast ? "6" : "20"} value={s.steps} onChange={set("steps")} />
          <NumberField label="Guidance (CFG)" min={1} max={10} value={s.guidance} onChange={(v) => change({ guidance: v ?? 1 })} />
        </Row>
        {s.guidance > 1 && <TextArea label="Negative prompt" className="min-h-16" hint="Empty: Wan's own" value={s.negative_prompt} onChange={set("negative_prompt")} />}
        <SliderField label="Frames per part" hint="Longer videos are made in parts. Fewer frames need less GPU memory; the model was trained with 77" value={s.segment_frames} fallback={77} min={17} max={121} step={4} onChange={(v) => change({ segment_frames: v ?? 77 })} />
        <Field label="Frames taken over from the part before" hint="5 follows fast movements better where the parts meet">
          <Segmented aria-label="Frames taken over from the part before" value={String(s.context_frames)} onChange={(n) => change({ context_frames: Number(n) as Settings["context_frames"] })} options={[{ value: "1", label: "1" }, { value: "5", label: "5" }]} />
        </Field>
      </Section>
    </>
  )

  const actions = (
    <>
      <Notice>{!busy && run.error}</Notice>
      <div className="flex flex-wrap items-center gap-2">
        {busy ? (
          <Button type="button" variant="destructive" onClick={() => attempt(() => act("POST", "/stop"))}>
            <Square /> Stop
          </Button>
        ) : (
          <>
            <Button type="submit" title="Ctrl+Enter">
              Change the face
            </Button>
            <Button type="button" variant="outline" disabled={!video} title="Shows in seconds whom it follows and what will be made anew" onClick={() => start("/check")}>
              <Eye /> Check the area
            </Button>
          </>
        )}
      </div>
    </>
  )

  const said = check && verdict(check)
  return (
    <>
      <ToolLayout
        settings={settings}
        onSubmit={() => !busy && void start("/run")}
        actions={actions}
        results={
          <div className="mx-auto max-w-4xl space-y-6">
            {busy && <Working project={project} />}
            {check && said && (
              <section className="space-y-3">
                <h2 className="flex items-center gap-2 font-medium">
                  <Eye className="size-4" /> What will be made anew
                </h2>
                {check.stale ? <Notice tone="info">You have changed something since. Check it again to see how it is now.</Notice> : said.bad ? <Notice tone="warning">{`${said.text} If you see the face there too, point at the person, or choose a part of the video.`}</Notice> : <Hint>{said.text}</Hint>}
                <video key={check.version} src={checkUrl(project)} controls loop muted preload="metadata" className="mx-auto max-h-[50vh] rounded-md" />
              </section>
            )}
            <People project={project} act={act} busy={busy} />
            <Results project={project} act={act} busy={busy} onSettings={change} />
            {!busy && !check && !project.people && !project.results.length && (
              <Empty icon={ScanFace}>Add a video and a picture of a face. The face is made anew in every frame, close up, with the expression and the light of the video. Everything else stays as it is, with the sound.</Empty>
            )}
          </div>
        }
      />
      <VideosDialog open={choosing} onOpenChange={setChoosing} onPick={(url, name) => void setVideo(name, () => fetchFile(url, name))} />
    </>
  )
}

function Working({ project: { run } }: { project: Project }) {
  const wait = useGpuWait()
  const { step, total } = run.progress
  return (
    <div className="bg-card space-y-2 rounded-lg border p-3" aria-live="polite">
      <p className="flex items-center gap-2 font-medium">
        <Loader2 className="text-primary size-4 animate-spin" /> {doing(run)}
      </p>
      {total > 0 && <Progress value={(100 * step) / total} />}
      <p className="text-muted-foreground text-xs">
        {run.message || wait || "This goes on when you close the page"}
        {total > 0 && ` · ${step} of ${total}`}
      </p>
      {run.preview && <img src={run.preview} alt="How it looks so far" className="mx-auto max-h-[40vh] rounded-md" />}
    </div>
  )
}
