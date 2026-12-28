import { Loader2 } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"
import { confirm } from "@/components/dialogs"
import { Notice } from "@/components/fields"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { attempt, message as reason, send } from "@/lib/api"
import { API, avatarUrl, type Character, profileOf, type SystemMessage } from "./api"
import { Avatar } from "./avatar"
import { MessageFields, useSystemMessage } from "./system-message"

type TemplateProps = { open: boolean; people: Character[]; onClose: () => void; onSaved: () => Promise<unknown> }

/** The system message of every character that has none of its own. */
export function TemplateEditor({ open, onClose, ...props }: TemplateProps) {
  return (
    <Dialog open={open} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex h-[calc(100dvh-2rem)] flex-col gap-0 p-0 sm:max-w-4xl" onInteractOutside={(e) => e.preventDefault()}>
        <DialogHeader className="p-6 pb-3">
          <DialogTitle>System message for all characters</DialogTitle>
          <DialogDescription>What the chat model is told before every reply. A change counts for all characters, those you have and new ones, from their next reply on.</DialogDescription>
        </DialogHeader>
        <Fields onClose={onClose} {...props} />
      </DialogContent>
    </Dialog>
  )
}

function Fields({ people, onClose, onSaved }: Omit<TemplateProps, "open">) {
  const { shared, error: missing } = useSystemMessage()
  const [draft, setDraft] = useState<string | null>(null) // null: as it is stored
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const own = people.filter((p) => p.system_message)
  const text = draft ?? shared?.text ?? ""

  const save = async () => {
    setBusy(true)
    setError("")
    try {
      await send<SystemMessage>("PUT", `${API}/system-message`, { text })
      onClose()
    } catch (e) {
      setError(reason(e))
    } finally {
      setBusy(false)
    }
  }
  const share = async (character: Character) => {
    if (!(await confirm({ title: `Use the shared message for ${character.name}?`, description: `The system message that you wrote only for ${character.name} is removed. This can't be undone.`, action: "Use the shared one", destructive: true }))) return
    await attempt(async () => {
      await send("PUT", `${API}/characters/${character.id}`, { ...profileOf(character), system_message: "" })
      await onSaved()
      toast.success(`${character.name} uses the shared message now`)
    })
  }

  return (
    <form
      className="flex min-h-0 flex-1 flex-col"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-6 pb-4">
        <Notice>{missing}</Notice>
        {own.length > 0 && (
          <div className="space-y-2 rounded-lg border p-3">
            <p className="text-sm">These characters have a system message of their own, so what you change here doesn't reach them:</p>
            <ul className="space-y-1">
              {own.map((p) => (
                <li key={p.id} className="flex items-center gap-2">
                  <Avatar name={p.name} src={avatarUrl(p)} className="size-6 text-[0.6rem]" />
                  <span className="min-w-0 flex-1 truncate">{p.name}</span>
                  <Button type="button" variant="outline" size="sm" onClick={() => share(p)}>
                    Use the shared one
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        )}
        {shared && (
          <MessageFields
            text={text}
            places={shared}
            onChange={setDraft}
            warn={!!text.trim()}
            action={text.trim() && text.trim() !== shared.original ? (
              <Button type="button" variant="link" size="sm" className="h-auto p-0" onClick={() => setDraft(shared.original)}>
                Back to the original
              </Button>
            ) : (
              <span className="text-muted-foreground text-xs">{text.trim() ? "The original" : "Empty: the original is used"}</span>
            )}
          />
        )}
      </div>
      <DialogFooter className="flex-row flex-wrap items-center justify-end border-t p-4">
        <Notice className="mr-auto">{error}</Notice>
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy || !shared || draft === null}>
          {busy && <Loader2 className="animate-spin" />} Save
        </Button>
      </DialogFooter>
    </form>
  )
}
