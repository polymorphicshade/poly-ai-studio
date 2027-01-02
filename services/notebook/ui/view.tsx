import { useEffect, useMemo, useRef } from "react"
import type { Components } from "react-markdown"
import { Reply } from "@/components/markdown"
import { useLatest } from "@/lib/hooks"
import { find, pageAt, same, withLinks } from "./api"

/** Opens a page, and shows the part under a heading. */
export type Open = (name: string, heading?: string) => void

/**
 * A page as people read it. ``names``: of all pages, with a line for each. ``jump``: a heading to show; a new object shows it again.
 * ``onTask`` gets which box was clicked, and how many there are.
 */
export function PageView({ text, names, jump, onOpen, onTask, onSelect }: {
  text: string
  names: string
  jump: { heading: string } | null
  onOpen: Open
  onTask: (index: number, count: number) => void
  onSelect: (text: string) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const open = useLatest(onOpen)
  const more = useMemo<Components>(() => {
    const there = names.split("\n").map((name) => ({ name }))
    return {
      a: ({ href, children }) => {
        const page = pageAt(href)
        if (page) {
          const name = find(there, page.name)
          return (
            <a
              href={`#notebook/${encodeURIComponent(name ?? page.name)}`}
              title={name ?? `${page.name} doesn't exist yet: click to make it`}
              className={name ? "text-primary underline underline-offset-2" : "text-muted-foreground underline decoration-dashed underline-offset-2"}
              onClick={(e) => {
                if (e.ctrlKey || e.metaKey || e.shiftKey) return
                e.preventDefault()
                open.current(page.name, page.heading)
              }}
            >
              {children}
            </a>
          )
        }
        if (href?.startsWith("#")) // a footnote. The address of this page says something else already
          return (
            <a href={href} className="text-primary underline underline-offset-2" onClick={(e) => {
              e.preventDefault()
              box.current?.querySelector(`[id="${CSS.escape(decodeURIComponent(href.slice(1)))}"]`)?.scrollIntoView({ block: "center" })
            }}>
              {children}
            </a>
          )
        return (
          <a href={href} target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2">
            {children}
          </a>
        )
      },
      input: ({ checked }) => <input type="checkbox" checked={!!checked} onChange={() => {}} className="accent-primary mr-1.5 size-3.5 translate-y-0.5 cursor-pointer" />,
    }
  }, [names, open])
  useEffect(() => {
    if (jump) [...(box.current?.querySelectorAll("h2, h3, h4, h5, h6") ?? [])].find((h) => same(h.textContent ?? "") === same(jump.heading))?.scrollIntoView({ block: "start" })
  }, [jump])
  const select = () => {
    const chosen = getSelection()
    onSelect(chosen && box.current?.contains(chosen.anchorNode) && box.current.contains(chosen.focusNode) ? chosen.toString() : "")
  }
  return (
    // biome-ignore lint: it only notices what is selected, and which box was clicked
    <div
      ref={box}
      className="mx-auto w-full max-w-3xl p-4 sm:p-6 [&_.task-list-item]:-ml-5 [&_.task-list-item]:list-none"
      onMouseUp={() => setTimeout(select)}
      onKeyUp={select}
      onClick={(e) => {
        if (!(e.target instanceof HTMLInputElement) || e.target.type !== "checkbox") return
        const all = [...(box.current?.querySelectorAll("input[type=checkbox]") ?? [])]
        onTask(all.indexOf(e.target), all.length)
      }}
    >
      {text.trim() ? <Reply text={text} more={more} change={withLinks} /> : <p className="text-muted-foreground">This page is empty.</p>}
    </div>
  )
}
