// The AI Studio node: everything that AI Studio can make, as a step of a workflow. Its requests go through AI Studio's list of jobs, so that
// they take turns on the GPU and show up there, and so that nothing has to stay connected while a model works.
"use strict"

const BASE = (process.env.AI_STUDIO_URL || "http://gateway:8090").replace(/\/+$/, "")
const OVER = ["done", "error", "cancelled"]
const AWAY = 120          // seconds in which AI Studio may be gone, such as for a restart
const SHORT = 30_000      // milliseconds for an answer that no model has to give
const TYPES = { "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "video/mp4": "mp4", "video/webm": "webm", "image/gif": "gif", "audio/wav": "wav", "audio/x-wav": "wav", "audio/flac": "flac", "audio/mpeg": "mp3", "audio/ogg": "ogg", "application/zip": "zip", "application/pdf": "pdf", "text/plain": "txt" }

class AiStudioError extends Error {}

const pause = (ms, signal) =>
  new Promise((resolve, reject) => {
    const stop = () => {
      clearTimeout(timer)
      reject(new AiStudioError("Stopped"))
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", stop)
      resolve()
    }, ms)
    if (signal?.aborted) stop()
    else signal?.addEventListener("abort", stop, { once: true })
  })

async function reason(response) {
  const text = await response.text()
  try {
    const { detail } = JSON.parse(text)
    return Array.isArray(detail) ? detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ") : String(detail)
  } catch {
    return text.slice(0, 500) || `AI Studio answered ${response.status}`
  }
}

/** Answers with something that is there right away. */
async function ask(path, options = {}) {
  let response
  try {
    response = await fetch(BASE + path, { signal: AbortSignal.timeout(options.timeout ?? SHORT), ...options })
  } catch (e) {
    const gone = new AiStudioError(`AI Studio can't be reached at ${BASE}: ${e.cause?.message || e.message}`)
    gone.away = true
    throw gone
  }
  if (!response.ok) throw new AiStudioError(await reason(response))
  return response
}

/** Lets AI Studio do something that takes its time, and waits for it. path: as in its API, without /api. */
async function work(context, path, body, headers = {}) {
  const signal = context.getExecutionCancelSignal?.()
  const label = encodeURIComponent(`n8n: ${context.getWorkflow().name || "workflow"}`)
  let job = await (await ask(`/api/jobs/${path.replace(/^\/+/, "")}`, { method: "POST", body, headers: { ...headers, "x-job-label": label, "x-job-tag": "n8n" }, timeout: 600_000 })).json()
  let wait = 500
  let missed = 0
  while (!OVER.includes(job.status)) {
    try {
      await pause(wait, signal)
    } catch (e) {
      await ask(`/api/jobs/${job.id}/cancel`, { method: "POST" }).catch(() => {})
      throw e
    }
    wait = Math.min(wait * 1.3, 3000)
    try {
      job = await (await ask(`/api/jobs/${job.id}`)).json()
      missed = 0
    } catch (e) {
      missed += wait / 1000
      if (!e.away || missed > AWAY) throw e
    }
  }
  if (job.status !== "done") throw new AiStudioError(job.error || "This was cancelled in AI Studio")
  return job
}

const answerOf = (job) => ask(`/api/jobs/${job.id}/result`, { timeout: 300_000 })

function nameOf(response, path) {
  const given = /filename\*?=(?:UTF-8'')?"?([^";]+)/i.exec(response.headers.get("content-disposition") || "")
  const type = (response.headers.get("content-type") || "").split(";")[0]
  const name = given ? decodeURIComponent(given[1]) : path.split("?")[0].split("/").filter(Boolean).slice(-3).join("-")
  return /\.\w{2,5}$/.test(name) || !TYPES[type] ? name : `${name}.${TYPES[type]}`
}

/** An item with a file. */
async function fileItem(context, path, field, json) {
  const response = await ask(path, { timeout: 600_000 })
  const type = (response.headers.get("content-type") || "application/octet-stream").split(";")[0]
  const data = Buffer.from(await response.arrayBuffer())
  return { json: { ...json, url: path }, binary: { [field]: await context.helpers.prepareBinaryData(data, nameOf(response, path), type) } }
}

/** What a job made: an item for each file. */
async function made(context, job, field) {
  if (!job.outputs.length) throw new AiStudioError("AI Studio made nothing")
  const items = []
  for (const path of job.outputs) items.push(await fileItem(context, path, field, { job: job.id }))
  return items
}

/** A file from the item that comes in. */
async function attached(context, i, field) {
  const about = context.helpers.assertBinaryData(i, field)
  const data = await context.helpers.getBinaryDataBuffer(i, field)
  return { data, type: about.mimeType || "application/octet-stream", name: about.fileName || `file.${about.fileExtension || "bin"}` }
}

function formOf(fields, files = []) {
  const form = new FormData()
  for (const [name, value] of Object.entries(fields)) if (value !== "" && value !== undefined && value !== null) form.append(name, String(value))
  for (const [name, file] of files) form.append(name, new Blob([file.data], { type: file.type }), file.name)
  return form
}

const json = (value) => [JSON.stringify(value), { "content-type": "application/json" }]
const filled = (fields) => Object.fromEntries(Object.entries(fields).filter(([, value]) => value !== "" && value !== undefined && value !== null))
const fieldNames = (text) => String(text || "").split(",").map((s) => s.trim()).filter(Boolean)

const OPERATIONS = {
  async chat(context, i, get) {
    const { system, pictures, ...options } = get("chatOptions", {})
    const prompt = get("prompt")
    const content = [{ type: "text", text: prompt }]
    for (const field of fieldNames(pictures)) {
      const file = await attached(context, i, field)
      content.push({ type: "image_url", image_url: { url: `data:${file.type};base64,${file.data.toString("base64")}` } })
    }
    const messages = [...(system ? [{ role: "system", content: system }] : []), { role: "user", content: content.length > 1 ? content : prompt }]
    const job = await work(context, "v1/chat/completions", ...json({ messages, stream: false, ...filled(options) }))
    const answer = await (await answerOf(job)).json()
    return [{ json: { text: (answer.choices?.[0]?.message?.content || "").trim(), model: answer.model, usage: answer.usage } }]
  },

  async makeImage(context, i, get) {
    return made(context, await work(context, "qwen-image/generate", formOf({ prompt: get("prompt"), ...get("imageOptions", {}) })), get("output"))
  },

  async editImage(context, i, get) {
    const files = [["image", await attached(context, i, get("input"))]]
    return made(context, await work(context, "qwen-image/edit", formOf({ prompt: get("prompt"), ...get("imageOptions", {}) }, files)), get("output"))
  },

  async speak(context, i, get) {
    const [text, language, voice, field] = [get("text"), get("language"), get("voice"), get("output")]
    if (get("engine") === "qwen-tts") {
      const about = voice ? { voice_id: voice } : { voice_description: get("voiceDescription") || "A calm, friendly voice" }
      return made(context, await work(context, "qwen-tts/tts/control", ...json({ text, language, ...about })), field)
    }
    const english = language === "English"
    return made(context, await work(context, `chatterbox/tts/${english ? "turbo" : "multilingual"}`, formOf({ text, voice_id: voice, ...(english ? {} : { language }) })), field)
  },

  async transcribe(context, i, get) {
    const job = await work(context, `${get("engine")}/transcribe`, formOf({}, [["audio", await attached(context, i, get("input"))]]))
    return [{ json: await (await answerOf(job)).json() }]
  },

  async makeSound(context, i, get) {
    return made(context, await work(context, "stable-audio/audio/generate", new URLSearchParams({ prompt: `TrackType: SFX ${get("prompt")}`, duration: String(get("duration")) })), get("output"))
  },

  async makeMusic(context, i, get) {
    const lyrics = get("lyrics", "")
    return made(context, await work(context, "ace-step/music/generate", formOf({ caption: get("prompt"), lyrics, instrumental: !lyrics, duration: get("musicLength") || "" })), get("output"))
  },

  async makeVideo(context, i, get) {
    const files = get("fromPicture") ? [["image", await attached(context, i, get("input"))]] : []
    return made(context, await work(context, "framepack/generate", formOf({ prompt: get("prompt"), seconds: get("duration"), ...get("videoOptions", {}) }, files)), get("output"))
  },

  async searchNotebook(context, i, get) {
    const pages = await (await ask(`/api/notebook/search?q=${encodeURIComponent(get("query"))}`)).json()
    return pages.map((page) => ({ json: page }))
  },

  async readPage(context, i, get) {
    return [{ json: await (await ask(`/api/notebook/pages/${encodeURIComponent(get("page"))}`)).json() }]
  },

  async writePage(context, i, get) {
    const [body, headers] = json({ page: get("page"), text: get("text"), whole: get("whole"), by: "n8n" })
    return [{ json: await (await ask("/api/notebook/write", { method: "POST", body, headers })).json() }]
  },

  async request(context, i, get) {
    const [method, path, kind, field] = [get("method"), `/${get("path").replace(/^\/+/, "")}`, get("bodyType"), get("output")]
    if (!/^\/(api|v1)\//.test(path)) throw new AiStudioError("The path has to begin with /api/ or /v1/")
    let [body, headers] = [undefined, {}]
    if (method !== "GET" && kind !== "none") {
      const given = get("body", "{}")
      const fields = typeof given === "string" ? JSON.parse(given || "{}") : given
      if (kind === "json") [body, headers] = json(fields)
      else {
        const files = []
        for (const pair of fieldNames(get("files", ""))) {
          const [name, from] = pair.includes("=") ? pair.split("=") : [pair, pair]
          files.push([name.trim(), await attached(context, i, from.trim())])
        }
        body = formOf(Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, v && typeof v === "object" ? JSON.stringify(v) : v])), files)
      }
    }
    if (method === "POST" && get("wait")) {
      const job = await work(context, path.replace(/^\/api\//, ""), body, headers)
      if (job.outputs.length) return made(context, job, field)
      return [await itemOf(context, `/api/jobs/${job.id}/result`, await answerOf(job), field)]
    }
    return [await itemOf(context, path, await ask(path, { method, body, headers, timeout: 600_000 }), field)]
  },
}

/** An answer of any kind: JSON as it is, and everything else as a file. */
async function itemOf(context, path, response, field) {
  const type = (response.headers.get("content-type") || "").split(";")[0]
  if (response.status === 204) return { json: { ok: true } }
  if (type === "application/json") {
    const value = await response.json()
    return { json: value && typeof value === "object" && !Array.isArray(value) ? value : { value } }
  }
  const data = Buffer.from(await response.arrayBuffer())
  return { json: { url: path }, binary: { [field]: await context.helpers.prepareBinaryData(data, nameOf(response, path), type) } }
}

// ------------------------------------------------------------------ what it looks like

const shownFor = (...operations) => ({ displayOptions: { show: { operation: operations } } })
const option = (name, value, action, description) => ({ name, value, action, description })
const text = (displayName, name, rows, rest) => ({ displayName, name, type: "string", default: "", ...(rows ? { typeOptions: { rows } } : {}), ...rest })
const number = (displayName, name, description, rest = {}) => ({ displayName, name, type: "number", default: 0, description, ...rest })
const MAKES_FILES = ["makeImage", "editImage", "speak", "makeSound", "makeMusic", "makeVideo", "request"]
const SEED = number("Seed", "seed", "The same seed with the same settings gives the same result")

class AiStudio {
  constructor() {
    this.methods = {
      loadOptions: {
        async getVoices() {
          const engine = this.getCurrentNodeParameter("engine") || "chatterbox"
          const found = await (await ask(`/api/${engine}/voices`)).json()
          const voices = Array.isArray(found) ? found : found.voices || []
          return [{ name: "The Usual One", value: "" }, ...voices.map((v) => ({ name: v.name || v.id, value: v.id }))]
        },
      },
    }
    this.description = {
      displayName: "AI Studio",
      name: "aiStudio",
      icon: "file:aistudio.svg",
      group: ["transform"],
      version: 1,
      subtitle: '={{ $parameter["operation"].replace(/([A-Z])/g, " $1").toLowerCase() }}',
      description: "Write, make pictures, speech, sounds, music and videos, transcribe, and use the notebook, with the models on this machine",
      defaults: { name: "AI Studio" },
      inputs: ["main"],
      outputs: ["main"],
      usableAsTool: true,
      codex: { categories: ["AI", "Miscellaneous"], alias: ["LLM", "chat", "image", "picture", "speech", "TTS", "transcribe", "music", "video", "sound", "notebook", "Qwen"] },
      properties: [
        {
          displayName: "Operation",
          name: "operation",
          type: "options",
          noDataExpression: true,
          default: "chat",
          options: [
            option("Ask the Chat Model", "chat", "Ask the chat model", "Writes, summarizes, translates, decides or looks at pictures. The answer is in text"),
            option("Change a Picture", "editImage", "Change a picture", "Changes a picture in the way that you describe"),
            option("Make a Picture", "makeImage", "Make a picture", "Makes a picture from a description"),
            option("Make a Sound", "makeSound", "Make a sound", "Makes a sound effect from a description"),
            option("Make a Video", "makeVideo", "Make a video", "Makes a short video from a description, with or without a picture to begin with. It takes minutes"),
            option("Make Music", "makeMusic", "Make music", "Makes a song or a piece of music"),
            option("Read a Page of the Notebook", "readPage", "Read a page of the notebook"),
            option("Search the Notebook", "searchNotebook", "Search the notebook", "Finds the pages with all of the words"),
            option("Send Any Request", "request", "Send any request", "Uses anything else that a tool of AI Studio can do. They are described at /docs"),
            option("Speak", "speak", "Speak a text", "Turns a text into speech"),
            option("Transcribe", "transcribe", "Transcribe a recording", "Turns speech into a text"),
            option("Write to the Notebook", "writePage", "Write to the notebook", "Adds to a page, or makes a new one"),
          ],
        },

        text("Prompt", "prompt", 4, { required: true, description: "What to write, or what the result should look or sound like", ...shownFor("chat", "makeImage", "editImage", "makeSound", "makeMusic", "makeVideo") }),
        text("Text", "text", 4, { required: true, description: "What is said or written", ...shownFor("speak", "writePage") }),
        text("Lyrics", "lyrics", 4, { description: "With a tag such as [Verse] or [Chorus] above each part. Empty: no singing", ...shownFor("makeMusic") }),

        {
          displayName: "Engine", name: "engine", type: "options", default: "chatterbox", ...shownFor("speak", "transcribe"),
          options: [{ name: "Chatterbox", value: "chatterbox" }, { name: "Qwen TTS", value: "qwen-tts" }],
        },
        {
          displayName: "Language", name: "language", type: "options", default: "English", ...shownFor("speak"),
          options: ["Chinese", "English", "French", "German", "Italian", "Japanese", "Korean", "Portuguese", "Russian", "Spanish"].map((name) => ({ name, value: name })),
        },
        { displayName: "Voice Name or ID", name: "voice", type: "options", default: "", typeOptions: { loadOptionsMethod: "getVoices", loadOptionsDependsOn: ["engine"] }, description: 'One of the voices that you saved in AI Studio. Choose from the list, or specify an ID using an <a href="https://docs.n8n.io/code/expressions/">expression</a>', ...shownFor("speak") },
        text("Voice Description", "voiceDescription", 0, { placeholder: "e.g. An old man with a deep, slow voice", description: "What the voice is like, if you choose none", displayOptions: { show: { operation: ["speak"], engine: ["qwen-tts"], voice: [""] } } }),

        number("Length in Seconds", "duration", "How long it should be", { default: 5, typeOptions: { minValue: 1, maxValue: 120 }, ...shownFor("makeSound", "makeVideo") }),
        number("Length in Seconds", "musicLength", "How long it should be, from 10 to 600. 0: what suits the song", { typeOptions: { minValue: 0, maxValue: 600 }, ...shownFor("makeMusic") }),

        { displayName: "Begin with a Picture", name: "fromPicture", type: "boolean", default: false, description: "Whether the video begins with a picture from the item that comes in", ...shownFor("makeVideo") },
        text("Input Binary Field", "input", 0, { default: "data", required: true, hint: "The name of the field with the file", ...shownFor("editImage", "transcribe") }),
        text("Input Binary Field", "input", 0, { default: "data", required: true, hint: "The name of the field with the picture", displayOptions: { show: { operation: ["makeVideo"], fromPicture: [true] } } }),

        text("Words", "query", 0, { description: "They all have to be in the page. Empty: all pages", ...shownFor("searchNotebook") }),
        text("Page", "page", 0, { required: true, description: "The page's name", ...shownFor("readPage", "writePage") }),
        { displayName: "Replace the Whole Page", name: "whole", type: "boolean", default: false, description: "Whether the text takes the place of everything in the page, instead of going to its end", ...shownFor("writePage") },

        { displayName: "Method", name: "method", type: "options", default: "POST", options: ["DELETE", "GET", "PATCH", "POST", "PUT"].map((name) => ({ name, value: name })), ...shownFor("request") },
        text("Path", "path", 0, { required: true, placeholder: "e.g. /api/qwen-image/upscale", description: "As in AI Studio's API documentation, which is at /docs of its address", ...shownFor("request") }),
        {
          displayName: "Body", name: "bodyType", type: "options", default: "json",
          options: [{ name: "Form, Also with Files", value: "form" }, { name: "JSON", value: "json" }, { name: "None", value: "none" }],
          displayOptions: { show: { operation: ["request"], method: ["DELETE", "PATCH", "POST", "PUT"] } },
        },
        { displayName: "Fields", name: "body", type: "json", default: "{}", displayOptions: { show: { operation: ["request"], method: ["DELETE", "PATCH", "POST", "PUT"], bodyType: ["json", "form"] } } },
        text("Files", "files", 0, { placeholder: "e.g. image=data", description: "Which field of the form gets which binary field, separated by commas", displayOptions: { show: { operation: ["request"], method: ["DELETE", "PATCH", "POST", "PUT"], bodyType: ["form"] } } }),
        { displayName: "Wait for the Result", name: "wait", type: "boolean", default: true, description: "Whether it goes through AI Studio's list of jobs and the next step gets the finished files, instead of only the first answer", displayOptions: { show: { operation: ["request"], method: ["POST"] } } },

        text("Put Output File in Field", "output", 0, { default: "data", required: true, hint: "The name of the output binary field to put the file in", ...shownFor(...MAKES_FILES) }),

        {
          displayName: "Options", name: "chatOptions", type: "collection", placeholder: "Add option", default: {}, ...shownFor("chat"),
          options: [
            number("Maximum Number of Tokens", "max_tokens", "The longest answer, thinking included", { default: 4000, typeOptions: { minValue: 1 } }),
            text("Model", "use_model", 0, { description: "Another one than the Chat tab uses, such as owner/name:QUANT of Hugging Face. Loading it takes a while" }),
            text("Pictures", "pictures", 0, { placeholder: "e.g. data", description: "Binary fields with pictures that the model looks at, separated by commas" }),
            text("System Message", "system", 3, { description: "Who the model is, and how it should answer" }),
            number("Temperature", "temperature", "Lower is more predictable", { default: 0.7, typeOptions: { minValue: 0, maxValue: 2, numberPrecision: 2 } }),
            { displayName: "Thinking", name: "reasoning_effort", type: "options", default: "off", description: "How much the model thinks before it answers", options: [{ name: "Extra High", value: "xhigh" }, { name: "High", value: "high" }, { name: "Low", value: "low" }, { name: "Off", value: "off" }] },
          ],
        },
        {
          displayName: "Options", name: "imageOptions", type: "collection", placeholder: "Add option", default: {}, ...shownFor("makeImage", "editImage"),
          options: [
            number("Height", "height", "In pixels", { default: 1024 }),
            number("Number of Pictures", "num_images", "Each one becomes an item", { default: 1, typeOptions: { minValue: 1, maxValue: 8 } }),
            SEED,
            number("Steps", "steps", "More can add detail, and take longer", { default: 40, typeOptions: { minValue: 1 } }),
            { displayName: "Transparent", name: "transparent", type: "boolean", default: true, description: "Whether it has no background" },
            number("Width", "width", "In pixels", { default: 1024 }),
          ],
        },
        {
          displayName: "Options", name: "videoOptions", type: "collection", placeholder: "Add option", default: {}, ...shownFor("makeVideo"),
          options: [
            number("Height", "height", "In pixels. With a picture, its shape counts", { default: 640 }),
            { displayName: "Model", name: "model", type: "options", default: "original", options: [{ name: "F1", value: "f1" }, { name: "Original", value: "original" }] },
            SEED,
            number("Width", "width", "In pixels. With a picture, its shape counts", { default: 640 }),
          ],
        },
      ],
    }
  }

  async execute() {
    const items = this.getInputData()
    const out = []
    for (let i = 0; i < items.length; i++) {
      const get = (name, otherwise) => this.getNodeParameter(name, i, otherwise)
      try {
        for (const item of await OPERATIONS[get("operation")](this, i, get)) out.push({ ...item, pairedItem: { item: i } })
      } catch (e) {
        if (!this.continueOnFail()) throw e
        out.push({ json: { error: e.message }, pairedItem: { item: i } })
      }
    }
    return [out]
  }
}

module.exports = { AiStudio }
