import { Download, MessageSquarePlus, Pencil, Plus, ScrollText, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { avatarUrl, type Character } from "./api"
import { Avatar } from "./avatar"
import { characterFile, LoadButton } from "./saved"

type PeopleProps = {
  open: boolean
  people: Character[]
  onClose: () => void
  onNew: () => void
  onEdit: (character: Character) => void
  onChat: (character: Character) => void
  onDelete: (character: Character) => void
  onLoaded: (chat: string) => Promise<void>
  /** To change the system message for all characters. */
  onTemplate: () => void
}

/** Every character, whichever chats it is in. */
export function People({ open, people, onClose, onNew, onEdit, onChat, onDelete, onLoaded, onTemplate }: PeopleProps) {
  /** What opens something else takes the place of this. */
  const instead = (then: () => void) => () => {
    onClose()
    then()
  }
  return (
    <Dialog open={open} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] flex-col gap-4 sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Characters</DialogTitle>
          <DialogDescription>Everyone who can be in a chat. Each can be in any number of them.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-wrap gap-2">
          <Button onClick={instead(onNew)}>
            <Plus /> New character
          </Button>
          <LoadButton onLoaded={async (chat) => {
            await onLoaded(chat)
            onClose()
          }} />
          <Button variant="outline" className="sm:ml-auto" title="What the chat model is told about every character" onClick={instead(onTemplate)}>
            <ScrollText /> System message for all
          </Button>
        </div>
        <ul className="min-h-0 flex-1 divide-y overflow-y-auto rounded-lg border empty:hidden">
          {people.map((p) => (
            <li key={p.id} className="flex items-center gap-3 p-2.5">
              <Avatar name={p.name} src={avatarUrl(p)} className="size-10" />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{p.name}</span>
                <span className="text-muted-foreground block truncate text-xs">{[p.tagline, p.chats.length === 1 ? "1 chat" : `${p.chats.length || "No"} chats`].filter(Boolean).join(" · ")}</span>
              </span>
              <span className="flex shrink-0">
                <Button variant="ghost" size="icon" className="size-8" aria-label={`New chat with ${p.name}`} title="New chat" onClick={instead(() => onChat(p))}>
                  <MessageSquarePlus />
                </Button>
                <Button variant="ghost" size="icon" className="size-8" aria-label={`Edit ${p.name}`} title="Edit: personality, temperament, voice, memories, picture" onClick={instead(() => onEdit(p))}>
                  <Pencil />
                </Button>
                <Button variant="ghost" size="icon" className="size-8" asChild>
                  <a href={characterFile(p.id)} download aria-label={`Save ${p.name}`} title="Save as a file: the settings, the picture and the general memories">
                    <Download />
                  </a>
                </Button>
                <Button variant="ghost" size="icon" className="text-destructive size-8" aria-label={`Delete ${p.name}`} title="Delete" onClick={() => onDelete(p)}>
                  <Trash2 />
                </Button>
              </span>
            </li>
          ))}
        </ul>
      </DialogContent>
    </Dialog>
  )
}
