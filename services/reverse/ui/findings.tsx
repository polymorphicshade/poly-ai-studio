import { Download, FileSearch, Loader2 } from "lucide-react"
import { useEffect, useState } from "react"
import { Reply } from "@/components/markdown"
import { Notice } from "@/components/fields"
import { Empty } from "@/components/service"
import { Button } from "@/components/ui/button"
import { getJson, message } from "@/lib/api"
import { FINDINGS, fileUrl, foundAt, type Project, projectUrl } from "./api"

/** What the agent has written down so far. */
export function Findings({ project }: { project: Project }) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState("")
  const time = foundAt(project)
  useEffect(() => {
    if (time === null) return
    let current = true
    getJson<{ text: string }>(`${projectUrl(project.id)}/findings`).then(
      (found) => {
        if (!current) return
        setText(found.text)
        setError("")
      },
      (e) => current && setError(message(e)),
    )
    return () => {
      current = false
    }
  }, [project.id, time])

  if (time === null) return <Empty icon={FileSearch}>The agent writes what it finds into findings.md, and you read it here while it goes on. There is nothing yet.</Empty>
  return (
    <div className="mx-auto grid w-full max-w-4xl gap-4 p-4">
      <Notice>{error}</Notice>
      {text === null ? (
        !error && <Loader2 className="text-muted-foreground mx-auto size-6 animate-spin" />
      ) : (
        <>
          <div className="text-muted-foreground flex items-center gap-3 text-xs">
            Changed {new Date(time * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
            <Button asChild variant="ghost" size="sm" className="ml-auto">
              <a href={fileUrl(project.id, FINDINGS)} download>
                <Download /> Download
              </a>
            </Button>
          </div>
          <Reply text={text} />
        </>
      )}
    </div>
  )
}
