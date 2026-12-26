import { Loader2 } from "lucide-react"
import { useCallback, useEffect, useState } from "react"
import { Notice, SwitchField } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { getJson, message as reason, send } from "@/lib/api"
import { API, type Me } from "./api"
import { VoiceEditor } from "./voice"

const NOBODY: Me = { voice: null, speak: false }

/** Your own voice, which is the same in every chat. */
export function useMe() {
  const [me, setMe] = useState<Me>(NOBODY)
  const reload = useCallback(async () => setMe(await getJson<Me>(`${API}/me`)), [])
  useEffect(() => {
    reload().catch(() => {})
  }, [reload])
  return { me, reload }
}

export function MeEditor({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: () => Promise<void> }) {
  return (
    <Dialog open={open} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] flex-col gap-0 p-0 sm:max-w-3xl" onInteractOutside={(e) => e.preventDefault()}>
        <Fields onClose={onClose} onSaved={onSaved} />
      </DialogContent>
    </Dialog>
  )
}

function Fields({ onClose, onSaved }: { onClose: () => void; onSaved: () => Promise<void> }) {
  const [me, setMe] = useState<Me | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  useEffect(() => {
    getJson<Me>(`${API}/me`).then(setMe, (e) => setError(reason(e)))
  }, [])

  const save = async () => {
    if (me?.voice && !me.voice.id) return setError("This voice has no voice file yet: choose or make one, or pick \"No voice\"")
    setBusy(true)
    setError("")
    try {
      await send("PUT", `${API}/me`, me)
      await onSaved()
      onClose()
    } catch (e) {
      setError(reason(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(e) => {
        e.preventDefault()
        save()
      }}
    >
      <DialogHeader className="p-6 pb-3">
        <DialogTitle>Your voice</DialogTitle>
        <DialogDescription>Speaks your own messages, in every chat. The speaker button under a message records it, and the sound waves next to it change its mood.</DialogDescription>
      </DialogHeader>
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-6 py-4">
        {!me && !error && <Loader2 className="text-muted-foreground mx-auto size-5 animate-spin" />}
        {me && (
          <>
            {me.voice && <SwitchField label="Speak my messages when I send them" hint="The character answers after that, so replies take longer. The speaker button at the top of a chat turns this off too." checked={me.speak} onChange={(speak) => setMe({ ...me, speak })} />}
            <VoiceEditor value={me.voice} onChange={(voice) => setMe({ ...me, voice })} name="My voice" use="me" />
          </>
        )}
      </div>
      <DialogFooter className="flex-row flex-wrap items-center justify-end border-t p-4">
        <Notice className="mr-auto">{error}</Notice>
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy || !me}>
          {busy && <Loader2 className="animate-spin" />} Save
        </Button>
      </DialogFooter>
    </form>
  )
}
