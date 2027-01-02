/** Parts of a page that are next to each other on a wide screen. On a narrow one, such as a phone's, one of them fills the page. */
import { cn } from "cn"
import { PanelLeft } from "lucide-react"
import { useState } from "react"
import { Segmented } from "./fields"
import { Button } from "./ui/button"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "./ui/sheet"

/** Chooses the part that a narrow screen shows. It isn't there on a wide one. */
export function PaneSwitch<T extends string>({ value, onChange, options }: { value: T; onChange: (value: T) => void; options: { value: T; label: React.ReactNode }[] }) {
  return (
    <div className="bg-card shrink-0 border-b px-3 py-1.5 lg:hidden">
      <Segmented aria-label="What to show" className="flex-nowrap" value={value} onChange={onChange} options={options} />
    </div>
  )
}

/** For the page around the parts. Add the columns, such as lg:grid-cols-[22rem_1fr]. */
export const PANES = "grid h-full min-h-0 grid-cols-1 grid-rows-[auto_minmax(0,1fr)] overflow-hidden lg:grid-rows-1"

/** For a part. On a narrow screen, all are in the same place, and those that aren't shown keep their size, because a page that is shown inside of one needs it. */
export const pane = (shown: boolean, ...more: (string | false | undefined)[]) => cn("min-h-0 min-w-0 max-lg:col-start-1 max-lg:row-start-2", ...more, !shown && "max-lg:invisible")

/** A list on the left, which is behind a button on a narrow screen. ``list`` gets what closes it again. */
export function ListPage({ title, about, list, children }: { title: React.ReactNode; about: string; list: (close: () => void) => React.ReactNode; children: React.ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="flex h-full min-h-0 flex-col md:grid md:grid-cols-[17rem_1fr] md:grid-rows-1">
      <aside className="flex min-h-0 flex-col border-r max-md:hidden">{list(() => {})}</aside>
      <div className="bg-card flex shrink-0 items-center gap-2 border-b px-2 py-1 md:hidden">
        <Button type="button" variant="ghost" size="icon" aria-label={about} title={about} onClick={() => setOpen(true)}>
          <PanelLeft />
        </Button>
        <span className="truncate">{title}</span>
      </div>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="left" className="w-80 max-w-[85vw] gap-0 p-0">
          <SheetHeader className="sr-only">
            <SheetTitle>{about}</SheetTitle>
            <SheetDescription>Choose one to open it</SheetDescription>
          </SheetHeader>
          <div className="flex min-h-0 flex-1 flex-col pt-10">{list(() => setOpen(false))}</div>
        </SheetContent>
      </Sheet>
      <div className="flex min-h-0 min-w-0 flex-col max-md:flex-1 [&>*]:min-h-0 [&>*]:flex-1">{children}</div>
    </div>
  )
}
