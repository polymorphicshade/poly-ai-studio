import { MOODS } from "@services/character/ui/api"
import { cn } from "cn"
import { Film, ImagePlus, Loader2, MessageSquareText, Pencil, RefreshCw, Trash2 } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { AudioInput } from "@/components/audio-input"
import { ask, confirm } from "@/components/dialogs"
import { Field, Hint, Notice, type Option, Row, Section, SeedField, Segmented, SelectField, SwitchField, TextArea, TextField } from "@/components/fields"
import { FileArea, usePastedImages } from "@/components/images"
import { Empty, ServiceGate, ToolLayout } from "@/components/service"
import { Button } from "@/components/ui/button"
import { fetchFile } from "@/components/video"
import { VideosDialog } from "@/components/videos-dialog"
import { attempt, form, getJson, message, request, send } from "@/lib/api"
import type { Clip as Recording } from "@/lib/audio"
import { usePolling, useStored, useVisible } from "@/lib/hooks"
import { API, type Clip, type Face, faceUrl, filmUrl, isMedia, isOver, load, type Loaded, mediaForm, portraitUrl, type QualityName, stillUrl } from "./api"
import { Apps, useLoop } from "./apps"
import { ClipCard, Working } from "./clips"
import { Looks } from "./looks"
import { SquareEditor } from "./square"
import { VoiceField } from "./voice"

const EMOTIONS: Option[] = Object.entries(MOODS).map(([value, m]) => ({ value, label: `${m.emoji} ${m.label}` }))
const STRENGTHS: Option[] = [{ value: "slight", label: "Slight" }, { value: "moderate", label: "Moderate" }, { value: "strong", label: "Strong" }, { value: "extreme", label: "Extreme" }]

export default function Talk() {
  return (
    <ServiceGate id="talk" load={load}>
      {(data, reload) => <TalkPage {...data} reload={reload} />}
    </ServiceGate>
  )
}

const MEDIA = { accept: "image/*,video/*,.mkv", accepts: isMedia }

/** Takes a video that another tool here has made. */
function FinishedVideo({ children, onFile }: { children: React.ReactNode; onFile: (file: File) => Promise<unknown> }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const pick = async (url: string, name: string) => {
    setOpen(false)
    setBusy(true)
    await attempt(async () => onFile(await fetchFile(url, name)))
    setBusy(false)
  }
  return (
    <>
      <Button type="button" variant="outline" size="sm" className="justify-self-start" disabled={busy} onClick={() => setOpen(true)}>
        {busy ? <Loader2 className="animate-spin" /> : <Film />} {children}
      </Button>
      <VideosDialog open={open} onOpenChange={setOpen} onPick={(url, name) => void pick(url, name)} />
    </>
  )
}

function TalkPage({ faces, qualities, video, needs, qwen_image, reload }: Loaded & { reload: () => Promise<void> }) {
  const [selected, setSelected] = useStored("talk.selected", "")
  const [adding, setAdding] = useState(false)
  const face = faces.find((f) => f.id === selected) ?? faces[0]
  const add = async ([file]: File[]) => {
    if (adding) return
    setAdding(true)
    await attempt(async () => {
      const { id } = await send<Face>("POST", `${API}/faces`, mediaForm(file))
      await reload()
      setSelected(id)
    })
    setAdding(false)
  }
  usePastedImages((images) => void add(images))
  if (!face) return <Welcome adding={adding} onAdd={add} />

  const gallery = (
    <Field label="Face">
      <div className="grid grid-cols-[repeat(auto-fill,minmax(4.5rem,1fr))] gap-2">
        {faces.map((f) => (
          <button key={f.id} type="button" title={f.name} aria-label={f.name} aria-pressed={f.id === face.id} onClick={() => setSelected(f.id)} className={cn("focus-visible:ring-ring/50 aspect-square overflow-hidden rounded-lg border outline-none focus-visible:ring-[3px]", f.id === face.id && "ring-primary ring-2")}>
            <img src={portraitUrl(f)} alt="" className="size-full object-cover" />
          </button>
        ))}
        <FileArea label="Add a face" {...MEDIA} className="aspect-square p-1" onFiles={add}>
          {adding ? <Loader2 className="size-5 animate-spin" /> : <ImagePlus className="size-5" />} Add
        </FileArea>
      </div>
      <FinishedVideo onFile={(file) => add([file])}>Add a finished video</FinishedVideo>
    </Field>
  )
  return <Studio key={face.id} face={face} qualities={qualities} video={video} needs={needs} qwen_image={qwen_image} gallery={gallery} reload={reload} />
}

function Studio({ face, qualities, video, needs, qwen_image, gallery, reload }: Omit<Loaded, "faces"> & { face: Face; gallery: React.ReactNode; reload: () => Promise<void> }) {
  const [source, setSource] = useState<"text" | "recording">("text")
  const [text, setText] = useStored("talk.text", "")
  const [recording, setRecording] = useState<Recording | null>(null)
  const [emotion, setEmotion] = useState("neutral")
  const [intensity, setIntensity] = useState("moderate")
  const [direction, setDirection] = useState("")
  const [silent, setSilent] = useState(false)
  const [toEnd, setToEnd] = useState(false)
  const [seed, setSeed] = useState<number | null>(null)
  const [clips, setClips] = useState<Clip[] | null>(null)
  const [mine, setMine] = useState<string[]>([]) // those that were asked for here, which play by themselves
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const visible = useVisible()
  const url = faceUrl(face.id)
  const quality = qualities.find((q) => q.id === face.quality)
  const speechRuns = Object.values(needs).some(Boolean)

  const refresh = useCallback(async () => setClips(await getJson<Clip[]>(`${API}/clips?face=${face.id}`)), [face.id])
  const working = !!clips?.some((c) => !isOver(c))
  usePolling(refresh, working ? 1000 : 5000, visible || working)
  useEffect(() => setError(""), [text, recording, source])
  const loop = useLoop(face, reload)

  const change = async (what: Partial<Face>) => {
    await send("PATCH", url, what)
    await reload()
  }
  const say = async () => {
    if (busy) return
    if (source === "text" && !text.trim()) return setError("Write what the face should say")
    if (source === "recording" && !recording) return setError("Choose or make a recording first")
    setBusy(true)
    setError("")
    try {
      const clip = source === "text"
        ? await send<Clip>("POST", `${url}/clips`, { text, emotion, intensity, direction: face.voice?.engine === "qwen-tts" ? direction : "", seed, silent, to_end: toEnd })
        : await send<Clip>("POST", `${url}/clips/audio`, form({ audio: recording!.file, seed, silent, to_end: toEnd }))
      setMine((now) => [...now, clip.id])
      setClips((now) => [clip, ...(now ?? []).filter((c) => c.id !== clip.id)])
    } catch (e) {
      setError(message(e))
    }
    setBusy(false)
  }
  const rename = async () => {
    const name = await ask({ title: "Rename the face", value: face.name, action: "Rename" })
    if (name) await attempt(() => change({ name }))
  }
  const replace = async ([file]: File[]) => {
    if (face.looks.length > 0 && !(await confirm({ title: "Use another picture or video?", description: "The looks were made from this picture, and are deleted with it. This can't be undone.", action: "Replace", destructive: true }))) return
    await attempt(async () => {
      const body = mediaForm(file)
      await send("PUT", `${url}/${body.has("video") ? "video" : "picture"}`, body)
      await reload()
    })
  }
  const remove = async () => {
    if (!(await confirm({ title: `Delete ${face.name}?`, description: "Its picture with all its looks or its video, its voice settings and its idle loop are deleted. The videos stay in the outputs. This can't be undone.", action: "Delete", destructive: true }))) return
    await attempt(async () => {
      await request(url, { method: "DELETE" })
      await reload()
    })
  }

  const settings = (
    <>
      {gallery}
      <div className="flex items-center gap-1.5">
        <p className="min-w-0 flex-1 truncate font-medium">{face.name}</p>
        <Button type="button" variant="ghost" size="icon" aria-label="Rename the face" title="Rename" onClick={rename}>
          <Pencil />
        </Button>
        <Button type="button" variant="ghost" size="icon" aria-label="Delete the face" title="Delete" onClick={remove}>
          <Trash2 />
        </Button>
      </div>
      {!face.found && !face.video && <Notice tone="warning">No face was found in this picture. Put the square around the head yourself. The mouths of simple cartoon characters often stay shut: realistic ones work best.</Notice>}
      {face.video && !face.idle && (loop.making || face.making ? (
        <div className="space-y-2">
          <Hint>The face is followed through the video once. You can write what it says in the meantime.</Hint>
          {loop.making && <Working clip={loop.making} />}
        </div>
      ) : (
        <Notice tone="warning">
          The face has not been found in this video yet. It has to be seen from the front, and be large enough.
          <Button type="button" variant="outline" size="sm" className="mt-2 flex" onClick={loop.make}>
            <RefreshCw /> Look for it again
          </Button>
        </Notice>
      ))}
      <Section key={`${face.found}${!!face.video}`} title={face.video ? "Video" : "Picture"} defaultOpen={!face.found && !face.video}>
        {face.video ? (
          <>
            <video key={face.version} src={filmUrl(face)} poster={stillUrl(face)} controls muted loop playsInline preload="metadata" className="mx-auto max-h-72 max-w-full rounded-lg" />
            <Hint>Only the mouth and the chin are made anew. If there are several people, the one with the largest face at the beginning speaks.</Hint>
          </>
        ) : (
          <SquareEditor key={face.picture} face={face} onChange={(square) => change({ square })} />
        )}
        <FileArea label="Use another picture or video" {...MEDIA} className="p-2" onFiles={replace}>
          Use another picture or video for this face
        </FileArea>
        <FinishedVideo onFile={(file) => replace([file])}>Use a finished video</FinishedVideo>
      </Section>
      {!face.video && <Looks face={face} running={qwen_image} onChange={reload} />}

      <Segmented aria-label="What it says" value={source} onChange={setSource} options={[{ value: "text", label: "Say a text" }, { value: "recording", label: "Say a recording" }]} />
      {source === "text" ? (
        <>
          {!speechRuns && <Notice tone="warning">Neither Qwen TTS nor Chatterbox is running. A text needs one of them, also without a voice, because the mouth follows the sound.</Notice>}
          <TextArea label="What it says" className="min-h-28" maxLength={8000} value={text} onChange={setText} placeholder="Good morning! You have two meetings today, and it looks like rain." />
          <VoiceField face={face} onSave={(voice) => change({ voice })} />
          {face.voice && (
            <>
              <Row>
                <SelectField label="Mood" value={emotion} onChange={setEmotion} options={EMOTIONS} />
                {emotion !== "neutral" && <SelectField label="How much of it" value={intensity} onChange={setIntensity} options={STRENGTHS} />}
              </Row>
              {face.voice.engine === "qwen-tts" && <TextField label="How to say it (optional)" placeholder="Slowly, as if telling a secret" maxLength={400} value={direction} onChange={setDirection} />}
            </>
          )}
        </>
      ) : (
        <AudioInput label="Recording" hint="Clear speech by one person, without music" clip={recording} onChange={setRecording} />
      )}
      {!face.video && (
        <Field label="The videos show" hint={face.whole ? "Only the head and the shoulders move. The rest of the picture stays still." : undefined}>
          <Segmented aria-label="What the videos show" value={face.whole ? "whole" : "square"} onChange={(what: "square" | "whole") => void attempt(() => change({ whole: what === "whole" }))} options={[{ value: "square", label: "Only the head" }, { value: "whole", label: "The whole picture" }]} />
        </Field>
      )}
      {face.video && !video.downloaded && <Hint>{`What makes faces in videos speak downloads the first time (${video.download_gb} GB).`}</Hint>}
      {!face.video && (
        <Field label="Quality" hint={quality && `${quality.description}.${quality.downloaded ? "" : ` It downloads ${quality.download_gb} GB the first time.`}`}>
          <Segmented aria-label="Quality" value={face.quality} onChange={(q: QualityName) => void attempt(() => change({ quality: q }))} options={qualities.map((q) => ({ value: q.id, label: q.label }))} />
        </Field>
      )}
      <Section title="More">
        {face.video ? (
          <SwitchField label="Go on to the end of the video" hint="If everything is said before that. Otherwise, the video ends with the last word. If the text is longer, the video goes back and forth" checked={toEnd} onChange={setToEnd} />
        ) : (
          <SeedField value={seed} onChange={setSeed} hint="The same one moves the head the same way again. Empty: another one every time" />
        )}
        {(source === "recording" || face.voice) && <SwitchField label="Leave the sound out" hint="Only the mouth moves" checked={silent} onChange={setSilent} />}
      </Section>
      <Apps face={face} loop={loop} />
    </>
  )

  const actions = (
    <>
      <Notice>{error}</Notice>
      <Button type="submit" title="Ctrl+Enter" disabled={busy}>
        {busy && <Loader2 className="animate-spin" />} {working ? "Add to queue" : "Speak"}
      </Button>
    </>
  )

  return (
    <ToolLayout
      settings={settings}
      actions={actions}
      onSubmit={say}
      results={
        clips?.length ? (
          <ul className="mx-auto max-w-2xl space-y-4">
            {clips.map((clip) => (
              <ClipCard key={clip.id} clip={clip} plays={mine.includes(clip.id)} onChange={refresh} />
            ))}
          </ul>
        ) : (
          clips && (
            <Empty icon={MessageSquareText}>
              <img src={stillUrl(face)} alt={face.name} className="mx-auto mb-3 max-h-64 max-w-full rounded-lg" />
              Write something, and {face.name} says it. {face.video ? "The mouth follows the words. Everything else moves as in the video." : "The mouth follows the words, and the head moves with them."}
            </Empty>
          )
        )
      }
    />
  )
}

function Welcome({ adding, onAdd }: { adding: boolean; onAdd: (files: File[]) => void }) {
  return (
    <div className="grid h-full place-items-center overflow-y-auto p-6">
      <div className="w-full max-w-lg space-y-6 text-center">
        <div className="space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight">Make a face speak</h1>
          <p className="text-muted-foreground">The face in a picture or a video says what you write, with a voice or without one. For videos, and for assistants in your own apps.</p>
        </div>
        <FileArea label="Choose a picture or a video of a face" {...MEDIA} className="min-h-48 w-full" onFiles={onAdd}>
          {adding ? <Loader2 className="size-8 animate-spin" /> : <ImagePlus className="size-8 opacity-50" />}
          {adding ? "Looking for the face" : "Drop a picture or a video of a face, or click to choose one"}
        </FileArea>
        <FinishedVideo onFile={async (file) => onAdd([file])}>Use a video that a tool here has made</FinishedVideo>
        <Hint>In a picture, the head moves too. In a video, only the mouth changes: for someone who walks or gestures. Best sharp and from the front, with the whole head, and the mouth closed. Photos and realistic pictures work best: the mouths of simple cartoon characters often stay shut. Only use people who agreed to it.</Hint>
      </div>
    </div>
  )
}
