import { ChevronDown } from "lucide-react"
import { CHANGES_SETTINGS } from "@/components/service"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import type { ServerVideo } from "./api"

/** What can be done with a video that is there. */
export type Use = Record<"extend" | "process" | "join" | "start" | "frames" | "settings", (video: ServerVideo) => void> & { seed: (seed: number) => void }

export function UseMenu({ video, use, children }: { video: ServerVideo; use: Use; children?: React.ReactNode }) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm">
          Use it <ChevronDown />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.extend(video)}>Extend it</DropdownMenuItem>
        <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.start(video)}>Start a new video from its last frame</DropdownMenuItem>
        <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.process(video)}>Upscale, convert or filter it</DropdownMenuItem>
        <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.join(video)}>Join it with others</DropdownMenuItem>
        <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.frames(video)}>Take it apart into frames</DropdownMenuItem>
        {video.settings && <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.settings(video)}>Use its prompt and settings</DropdownMenuItem>}
        {video.seed != null && <DropdownMenuItem {...CHANGES_SETTINGS} onSelect={() => use.seed(video.seed!)}>Use its seed</DropdownMenuItem>}
        <DropdownMenuItem asChild>
          <a href={video.lastFrame} target="_blank" rel="noreferrer">
            Show its last frame
          </a>
        </DropdownMenuItem>
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
