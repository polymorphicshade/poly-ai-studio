import { type ComponentType, lazy } from "react"
import aceStep from "@services/ace-step/service.json"
import animation from "@services/animation/service.json"
import assistant from "@services/assistant/service.json"
import blender from "@services/blender/service.json"
import browser from "@services/browser/service.json"
import character from "@services/character/service.json"
import chatterbox from "@services/chatterbox/service.json"
import code from "@services/code/service.json"
import draw from "@services/draw/service.json"
import edit from "@services/edit/service.json"
import face from "@services/face/service.json"
import framepack from "@services/framepack-studio/service.json"
import godot from "@services/godot/service.json"
import n8n from "@services/n8n/service.json"
import notebook from "@services/notebook/service.json"
import pixelArt from "@services/pixel-art/service.json"
import qwenChat from "@services/qwen-chat/service.json"
import qwenImage from "@services/qwen-image/service.json"
import qwenTts from "@services/qwen-tts/service.json"
import reverse from "@services/reverse/service.json"
import stableAudio from "@services/stable-audio-3/service.json"
import stableDiffusion from "@services/stable-diffusion-webui/service.json"
import talk from "@services/talk/service.json"
import wan from "@services/wan/service.json"

export type Tool = { id: string; name: string; group: string; order: number; description: string; Component: ComponentType }

/** The tabs. Each service brings its manifest and its part of the UI from its own folder. */
export const tools: Tool[] = [
  { ...qwenChat, Component: lazy(() => import("@services/qwen-chat/ui")) },
  { ...character, Component: lazy(() => import("@services/character/ui")) },
  { ...assistant, Component: lazy(() => import("@services/assistant/ui")) },
  { ...chatterbox, Component: lazy(() => import("@services/chatterbox/ui")) },
  { ...qwenTts, Component: lazy(() => import("@services/qwen-tts/ui")) },
  { ...stableAudio, Component: lazy(() => import("@services/stable-audio-3/ui")) },
  { ...aceStep, Component: lazy(() => import("@services/ace-step/ui")) },
  { ...qwenImage, Component: lazy(() => import("@services/qwen-image/ui")) },
  { ...stableDiffusion, Component: lazy(() => import("@services/stable-diffusion-webui/ui")) },
  { ...draw, Component: lazy(() => import("@services/draw/ui")) },
  { ...pixelArt, Component: lazy(() => import("@services/pixel-art/ui")) },
  { ...framepack, Component: lazy(() => import("@services/framepack-studio/ui")) },
  { ...wan, Component: lazy(() => import("@services/wan/ui")) },
  { ...animation, Component: lazy(() => import("@services/animation/ui")) },
  { ...face, Component: lazy(() => import("@services/face/ui")) },
  { ...talk, Component: lazy(() => import("@services/talk/ui")) },
  { ...edit, Component: lazy(() => import("@services/edit/ui")) },
  { ...blender, Component: lazy(() => import("@services/blender/ui")) },
  { ...code, Component: lazy(() => import("@services/code/ui")) },
  { ...reverse, Component: lazy(() => import("@services/reverse/ui")) },
  { ...godot, Component: lazy(() => import("@services/godot/ui")) },
  { ...notebook, Component: lazy(() => import("@services/notebook/ui")) },
  { ...n8n, Component: lazy(() => import("@services/n8n/ui")) },
  { ...browser, Component: lazy(() => import("@services/browser/ui")) },
].sort((a, b) => a.order - b.order)

export const groups = [...new Set(tools.map((t) => t.group))]
