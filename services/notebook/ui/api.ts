import type { AgentEntry, AgentRun, AgentSettings } from "@/lib/agent"
import { getJson } from "@/lib/api"
import { outsideCode } from "@/lib/math"

export const API = "/api/notebook"

export type Row = { name: string; version: string; updated: number }
export type Page = Row & { text: string; linked_from: string[] }
export type Found = { name: string; lines: { line: number; text: string }[]; more: number }
export type Change = { name: string; change: "added" | "deleted" | "renamed" | "changed"; before?: string }
/** ``model``: which one did it; null if it was a person. */
export type Version = { id: string; time: number; title: string; text: string; model: string | null; pages: Change[] }
export type Difference = Version & { diff: string; cut: boolean }
export type Entry = AgentEntry & {
  /** In the history: what it changed, and in which pages */
  version?: string
  pages?: string[]
  renamed?: Record<string, string>
  undone?: boolean
}
export type Chat = { settings: AgentSettings; chat: Entry[]; run: AgentRun }

export const load = () => getJson<Row[]>(`${API}/pages`)
export const pageUrl = (name: string) => `${API}/pages/${encodeURIComponent(name)}`

/** What two spellings of a page's name have in common. */
export const same = (name: string) => name.trim().replace(/\s+/g, " ").toLowerCase()

/** The page's name as it is written, if it is there. */
export const find = (rows: { name: string }[], name: string) => (rows.find((r) => r.name === name) ?? rows.find((r) => same(r.name) === same(name)))?.name

// Formulas are looked for, too, to leave alone what is in them.
const WIKI = /\$\$[\s\S]*?\$\$|\[\[([^[\]|#\\\n]+)(#[^[\]|\\\n]*)?(?:\\?\|([^[\]\n]*))?\]\]/g

/** [[Page#Heading|words]] as an ordinary link, [words](Page.md#Heading). Not in code, and not in formulas. */
export const withLinks = (text: string) =>
  outsideCode(text, (part) =>
    part.replace(WIKI, (all, name?: string, heading = "", words?: string) => {
      if (!name?.trim()) return all
      const shown = (words?.trim() || name.trim() + (heading.length > 1 ? ` › ${heading.slice(1)}` : "")).replace(/[\\`*_[\]<>~|$]/g, "\\$&")
      return `[${shown}](${address(name.trim())}${heading.length > 1 ? `#${encode(heading.slice(1))}` : ""})`
    }),
  )

const encode = (text: string) => encodeURIComponent(text).replace(/[()'*!]/g, (c) => `%${c.charCodeAt(0).toString(16)}`)
const address = (name: string) => `${encode(name)}.md`

/** The page and the heading that a link in a page leads to; null if it leads somewhere else. */
export function pageAt(href: string | undefined): { name: string; heading: string } | null {
  const m = /^(?:\.\/)?([^/:?#]+)\.md(?:#(.*))?$/i.exec(href ?? "")
  if (!m) return null
  try {
    return { name: decodeURIComponent(m[1]), heading: decodeURIComponent(m[2] ?? "") }
  } catch {
    return null // a lonely %
  }
}

const TASK = /(^|\n)([ \t]*(?:>[ \t]*)*(?:[-*+]|\d{1,9}[.)])[ \t]+\[)([ xX])(?=\][ \t])/g

/** Ticks a task off, or not any more. ``count``: how many boxes the page shows. If they aren't those in the text, nothing happens. */
export function withTask(text: string, index: number, count: number): string {
  let n = 0
  const changed = outsideCode(text, (part) => part.replace(TASK, (_, start: string, before: string, box: string) => start + before + (n++ !== index ? box : box === " " ? "x" : " ")))
  return n === count ? changed : text
}

export type Line = { kind: "file" | "place" | "added" | "removed" | "same"; text: string }

/** Git's diff, without what only programs need. */
export function diffLines(diff: string): Line[] {
  const out: Line[] = []
  let inside = false
  for (const line of diff.replace(/\n$/, "").split("\n")) {
    const file = /^diff --git (?:"?a\/.*?"?) "?b\/(.*?)"?$/.exec(line)
    if (file) {
      inside = false
      out.push({ kind: "file", text: file[1].replace(/\.md$/, "") })
    } else if (line.startsWith("@@")) {
      if (inside) out.push({ kind: "place", text: "…" })
      inside = true
    } else if (inside && line.startsWith("+")) out.push({ kind: "added", text: line.slice(1) })
    else if (inside && line.startsWith("-")) out.push({ kind: "removed", text: line.slice(1) })
    else if (inside && line.startsWith(" ")) out.push({ kind: "same", text: line.slice(1) })
  }
  return out
}

/** A link to a page, as it is written. */
export const linkTo = (name: string, words = "") => (words.trim() && !/[[\]\n|]/.test(words) ? `[[${name}|${words.trim()}]]` : `[[${name}]]`)
