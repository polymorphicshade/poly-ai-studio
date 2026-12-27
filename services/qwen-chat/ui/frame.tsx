import { cn } from "cn"
import { PanelLeft } from "lucide-react"
import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import type { Attachments } from "./composer"

/** The page around a chat: the list next to it, or behind a button on a small screen, and files that are dropped on it. */
export function ChatFrame({ sidebar, title, files, children }: { sidebar: (onOpen?: () => void) => React.ReactNode; title: string; files: Attachments; children: React.ReactNode }) {
  const [menuOpen, setMenuOpen] = useState(false)
  const [dropping, setDropping] = useState(false)
  return (
    <div className="flex h-full">
      <aside className="bg-card hidden w-72 shrink-0 border-r md:block">{sidebar()}</aside>
      <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
        <SheetContent side="left" className="w-80 gap-0 p-0">
          <SheetHeader className="sr-only">
            <SheetTitle>Chats</SheetTitle>
            <SheetDescription>Your chats and the chat settings</SheetDescription>
          </SheetHeader>
          <div className="min-h-0 flex-1 pt-8">{sidebar(() => setMenuOpen(false))}</div>
        </SheetContent>
      </Sheet>
      <div
        className={cn("relative flex min-w-0 flex-1 flex-col", dropping && "ring-primary ring-2 ring-inset")}
        onDragOver={(e) => {
          if (!e.dataTransfer.types.includes("Files")) return
          e.preventDefault()
          setDropping(true)
        }}
        onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node) && setDropping(false)}
        onDrop={(e) => {
          setDropping(false)
          if (!e.dataTransfer.files.length) return
          e.preventDefault()
          files.add([...e.dataTransfer.files])
        }}
      >
        <div className="flex items-center gap-2 border-b px-2 py-1 md:hidden">
          <Button variant="ghost" size="icon" aria-label="Show the chats" onClick={() => setMenuOpen(true)}>
            <PanelLeft />
          </Button>
          <span className="truncate">{title}</span>
        </div>
        {children}
      </div>
    </div>
  )
}
