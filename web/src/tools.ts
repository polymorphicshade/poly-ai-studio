import { type ComponentType, lazy } from "react"
import character from "@services/poly-character/service.json"
import chatterbox from "@services/poly-chatterbox/service.json"
import framepack from "@services/poly-framepack-studio/service.json"
import qwenChat from "@services/poly-qwen-chat/service.json"
import qwenImage from "@services/poly-qwen-image/service.json"
import qwenTts from "@services/poly-qwen-tts/service.json"
import stableDiffusion from "@services/poly-stable-diffusion-webui/service.json"

export type Tool = { id: string; name: string; group: string; order: number; description: string; Component: ComponentType }

/** The tabs. Each service brings its manifest and its part of the UI from its own folder. */
export const tools: Tool[] = [
  { ...qwenChat, Component: lazy(() => import("@services/poly-qwen-chat/ui")) },
  { ...character, Component: lazy(() => import("@services/poly-character/ui")) },
  { ...chatterbox, Component: lazy(() => import("@services/poly-chatterbox/ui")) },
  { ...qwenTts, Component: lazy(() => import("@services/poly-qwen-tts/ui")) },
  { ...qwenImage, Component: lazy(() => import("@services/poly-qwen-image/ui")) },
  { ...stableDiffusion, Component: lazy(() => import("@services/poly-stable-diffusion-webui/ui")) },
  { ...framepack, Component: lazy(() => import("@services/poly-framepack-studio/ui")) },
].sort((a, b) => a.order - b.order)

export const groups = [...new Set(tools.map((t) => t.group))]
