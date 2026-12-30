import { ModelSettingsDialog, type ModelWords } from "@/components/model-settings"
import type { Settings } from "./api"

const WORDS: ModelWords = {
  title: "Who builds it",
  description: "For this project, from the next request on.",
  local: "Large scenes are hard for it: ask for one thing at a time",
  sent: "The scene's pictures and code are sent there",
  effort: "More of it makes better scenes, and takes longer",
  sees: "It then looks at the scene while it builds.",
  steps: "What was built is kept",
}

export function SettingsDialog(props: { settings: Settings; onSave: (settings: Settings) => Promise<void>; onClose: () => void }) {
  return <ModelSettingsDialog words={WORDS} {...props} />
}
