import { AppWindow, Calculator, FileText, Globe, Image, type LucideIcon, NotebookText, Wrench } from "lucide-react"
import { useEffect, useState } from "react"
import { Hint, SwitchField } from "@/components/fields"
import { getJson } from "@/lib/api"
import { toolAbility, toolText, type ToolUse } from "./api"

const ICONS: Record<string, LucideIcon> = { web_search: Globe, read_page: FileText, calculate: Calculator, notebook_search: NotebookText, notebook_read: NotebookText, notebook_write: NotebookText, make_picture: Image, studio_help: AppWindow, studio_read: AppWindow, studio_do: AppWindow }

/** Whether a character can use the chat model's tools, and which there are. */
export function AgentField({ value, onChange }: { value: boolean; onChange: (agent: boolean) => void }) {
  const [names, setNames] = useState<string[] | null>(null)
  useEffect(() => {
    getJson<{ function: { name: string } }[]>("/api/qwen-chat/tools").then((tools) => setNames(tools.map((t) => t.function.name)), () => {})
  }, [])
  return (
    <div className="space-y-1.5">
      <SwitchField label="Agent" hint="Can use every tool that Qwen Chat has, by itself, before it answers. Replies that need one take longer." checked={value} onChange={onChange} />
      {value && names && (
        <Hint className="pl-11">
          {names.length ? `Now: ${[...new Set(names.map(toolAbility))].join(", ")}.` : "Qwen Chat has no tools at the moment."}
          {!names.includes("web_search") && " To search the web, set a SearXNG address in Qwen Chat's settings."}
        </Hint>
      )}
    </div>
  )
}

/** What a character looked up for a reply. */
export function ToolList({ tools }: { tools: ToolUse[] }) {
  return (
    <ul aria-label="Tools used" className="text-muted-foreground space-y-0.5 text-xs">
      {tools.map((tool, i) => {
        const Icon = ICONS[tool.name] ?? Wrench
        const { text, url } = toolText(tool)
        return (
          // biome-ignore lint: the tools of a message never change places
          <li key={i} className="flex items-start gap-1.5" title={tool.result}>
            <Icon className="mt-0.5 size-3 shrink-0" />
            <span className="min-w-0 break-words">
              {url ? (
                <a href={url} target="_blank" rel="noreferrer" className="hover:text-foreground underline underline-offset-2">
                  {text}
                </a>
              ) : (
                text
              )}
              {tool.error && " (didn't work)"}
            </span>
          </li>
        )
      })}
    </ul>
  )
}
