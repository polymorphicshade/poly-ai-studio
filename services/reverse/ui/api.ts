import { getJson } from "@/lib/api"
import type { Setup } from "@services/code/ui/api"

export const API = "/api/reverse"

export type Row = { id: string; name: string; created: number; updated: number; question: string; /** An instance of the Code service */ agent: string | null }
export type Entry = { path: string; size: number; time: number }
export type Project = Row & { /** The files to look into */ targets: Entry[]; /** Those that the agent made */ files: Entry[] }
/** ``start: false``: it waits for files */
export type NewProject = { name: string; question: string; agent: Setup; start: boolean }

export const FINDINGS = "findings.md"
/** What a project begins with, which nobody has to see. */
const GIVEN = new Set([FINDINGS, "AGENTS.md", "CLAUDE.md"])

export const load = () => getJson<Row[]>(`${API}/projects`)
export const projectUrl = (id: string) => `${API}/projects/${id}`

const inPath = (path: string) => path.split("/").map(encodeURIComponent).join("/")
export const fileUrl = (id: string, path: string) => `${projectUrl(id)}/files/${inPath(path)}`
export const targetUrl = (id: string, path: string) => `${projectUrl(id)}/targets/${inPath(path)}`

export const made = (project: Project) => project.files.filter((f) => !GIVEN.has(f.path))

/** When the findings were last changed, or null if there are none. */
export const foundAt = (project: Project) => project.files.find((f) => f.path === FINDINGS && f.size > 0)?.time ?? null

/** What to call a project that nobody gave a name. */
export const usualName = (files: { name: string }[]) => files[0]?.name.replace(/\.[^.]+$/, "").slice(0, 60).trim() || "My project"
