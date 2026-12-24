type Mode = { id: string; label: string; help: string; promptLabel: string; placeholder: string; run: string; imagesLabel?: string; min?: number; editor?: string }

/** ``editor`` explains what to select, for the modes that work on an open image. */
export const MODES: Mode[] = [
  {
    id: "generate", label: "Generate", run: "Generate",
    help: "Creates an image from a prompt. Add reference images to borrow a subject, style or layout.",
    promptLabel: "Prompt", placeholder: "A ceramic teapot on a wooden table, soft morning light…", imagesLabel: "Reference images (optional, up to 10)",
  },
  {
    id: "edit", label: "Edit", run: "Apply the edit",
    help: "Describe a change. Select a region first to confine the edit to it.",
    promptLabel: "What to change", placeholder: "Change the background to a sunset beach…", editor: "Optional: select the area to change. With nothing selected, the whole image is edited.",
  },
  {
    id: "controlnet", label: "ControlNet", run: "Generate",
    help: "Guides the layout with a pose, edges, depth, line art, a scribble and more. Add subject references to keep a character's look.",
    promptLabel: "Describe the image to create", placeholder: "A knight in silver armour in a misty forest, cinematic light…", imagesLabel: "Subject references (optional), to keep a character's look",
    editor: "Open the image to repaint and select the region to change; the rest is kept. The repainted part follows the control map too, if there is one.",
  },
  {
    id: "face", label: "Face", run: "Apply the face",
    help: "Gives the person in the open image the face from the reference, to keep a character the same across images.",
    promptLabel: "Extra instructions (optional)", placeholder: "Keep the scar over the left eye…", editor: "Open the image whose face should change. With several people in it, outline the face (and the hair, if that comes along).",
  },
  {
    id: "combine", label: "Combine", run: "Combine", min: 2,
    help: "Puts subjects from several images into one new scene. Refer to them in order: first image, second image…",
    promptLabel: "Prompt", placeholder: "The character from the first image holding the lamp from the second image, in a forest at night…", imagesLabel: "Subject images (2 to 10, in order)",
  },
  {
    id: "compose", label: "Compose", run: "Compose",
    help: "Builds a new image from parts of several images. Open images, select a part of each, and add it as a component.",
    promptLabel: "Scene (optional)", placeholder: "On a wooden table in warm evening light, the lamp next to the cat…",
    editor: "Open the images to take parts from, and click a thumbnail to switch between them. Select a part and add it as a component; with nothing selected, the whole image is added. One image can supply several components.",
  },
  {
    id: "isolate", label: "Isolate", run: "Isolate the subject",
    help: "Outline a subject, such as a character, something it holds or any item. Everything else is removed.",
    promptLabel: "What did you select? (optional, but more accurate)", placeholder: "The red-haired girl / the sword she holds / the lamp on the table",
    editor: "Draw around the subject with the lasso, or paint over it. A loose outline is fine; for a small item, outline just that item.",
  },
  {
    id: "background", label: "Background", run: "Replace the background",
    help: "Swaps the background of the open image for the one in another image, and keeps the subject.",
    promptLabel: "Extra instructions, or what the subject is (optional)", placeholder: "The woman in the red coat / late afternoon light…",
    editor: "Open the image whose subject you want to keep. With several subjects in it, outline the one to keep.",
  },
  {
    id: "upscale", label: "Upscale", run: "Upscale",
    help: "Enlarges an image with an AI upscaler, by a factor or to an exact size. Qwen can restore detail first.",
    promptLabel: "Describe the image (optional, used to enhance it)", placeholder: "A portrait of an old fisherman, weathered skin…",
  },
]

export const MAX_IMAGES = 10
export const ASPECTS: Record<string, number> = { "1:1": 1, "4:3": 4 / 3, "3:4": 3 / 4, "3:2": 3 / 2, "2:3": 2 / 3, "16:9": 16 / 9, "9:16": 9 / 16 }

export const CONTROL_TYPES: { value: string; label: string; hint: string }[] = [
  { value: "pose", label: "Pose (skeleton)", hint: "Extract a skeleton from a photo or drawing, or add a figure. Drag the joints to adjust it, Shift-drag moves the whole figure, and a double click hides a joint." },
  { value: "canny", label: "Canny edges", hint: "Sharp edges from the source. Good for keeping exact outlines and details." },
  { value: "depth", label: "Depth", hint: "Near is bright, far is dark. Keeps the 3D layout while everything else changes." },
  { value: "lineart", label: "Line art", hint: "A clean line drawing of the source. Good for colouring sketches." },
  { value: "softedge", label: "Soft edges (HED)", hint: "Soft outlines. Looser than Canny: keeps shapes but allows new details." },
  { value: "mlsd", label: "Straight lines (MLSD)", hint: "Straight lines only. Good for architecture and interiors." },
  { value: "scribble", label: "Scribble", hint: "Rough strokes. For a quick sketch of your own, turn on \"already a control map\", and \"invert\" if it is black on white." },
  { value: "grayscale", label: "Grayscale", hint: "The source's brightness. Gives an image other colours or another style while keeping its tones." },
]

export const UPSCALERS = [
  { value: "realesrgan-x4plus", label: "Real-ESRGAN x4+ (general)" },
  { value: "nomos-webphoto", label: "Nomos WebPhoto 4× (photos)" },
  { value: "realesrgan-x4plus-anime", label: "Real-ESRGAN x4+ Anime (anime, cartoons)" },
  { value: "realesrgan-x2", label: "Real-ESRGAN x2 (gentle)" },
]

/** The size an upscale gives, worked out as the server does it: the aspect stays, and with both sides given it fits inside. */
export function upscaleTarget(source: { width: number; height: number }, by: { scale: number | null } | { width: number | null; height: number | null }) {
  const k = "scale" in by ? (by.scale ?? 0) : Math.min(by.width ? by.width / source.width : Number.POSITIVE_INFINITY, by.height ? by.height / source.height : Number.POSITIVE_INFINITY)
  if (!(k > 0) || !Number.isFinite(k)) return null
  const width = Math.max(1, Math.round(source.width * k))
  const height = Math.max(1, Math.round(source.height * k))
  return { k, width, height, tooBig: Math.max(width, height) > 16384 || k > 16 }
}
