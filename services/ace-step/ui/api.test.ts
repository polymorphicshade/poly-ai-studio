import { describe, expect, it } from "vitest"
import { DEFAULTS, fields, fromSong, type Info, modelFor, optionsFor } from "./api"

const option = { label: "", description: "", min: 1, max: 100, step: 1 }
const songs = ["generate", "cover", "repaint", "extend"] as const
const info: Info = {
  default_model: "turbo",
  main_download_gb: 10,
  models: [
    { id: "turbo", label: "Turbo", description: "", download_gb: 0, downloaded: true, turbo: true, tasks: [...songs], defaults: { steps: 8, guidance: null, shift: 3 } },
    { id: "base", label: "Base", description: "", download_gb: 5, downloaded: true, turbo: false, tasks: [...songs, "extract", "add", "complete"], defaults: { steps: 50, guidance: 7, shift: 1 } },
  ],
  languages: { en: "English" },
  tracks: { vocals: "Vocals", drums: "Drums" },
  keys: ["C major"],
  time_signatures: { "4": "4/4" },
  limits: { min_seconds: 10, max_seconds: 600, min_bpm: 30, max_bpm: 300, caption: 512, lyrics: 4096 },
  generation_options: { steps: option, guidance: option, shift: option, seed: option },
}
const clip = { seconds: 60 }

describe("the model", () => {
  it("is one that can do the task", () => {
    expect(modelFor(info, "generate", "").id).toBe("turbo")
    expect(modelFor(info, "generate", "base").id).toBe("base")
    expect(modelFor(info, "extract", "turbo").id).toBe("base")
  })
  it("decides which options there are", () => {
    expect(Object.keys(optionsFor(info, info.models[0]))).toEqual(["steps", "shift", "seed"])
    expect(optionsFor(info, info.models[0]).steps).toMatchObject({ max: 8, default: 8 })
    expect(optionsFor(info, info.models[1]).guidance.default).toBe(7)
  })
})

describe("a request", () => {
  it("for a song", () => {
    const s = { ...DEFAULTS, caption: " folk ", lyrics: "la", options: { steps: 50, guidance: 5, seed: 3 } }
    expect(fields(s, info, null, 1)).toEqual({
      model: "turbo", steps: 8, seed: 4, caption: "folk", lyrics: "la", instrumental: undefined, language: "", bpm: null, key: "", time_signature: "", duration: null, plan: true,
    })
    expect(fields({ ...s, instrumental: true }, info, null)).toMatchObject({ lyrics: undefined, instrumental: true, language: undefined })
    expect(() => fields({ ...s, caption: "", instrumental: true }, info, null)).toThrow("Describe")
  })
  it("for a recording", () => {
    expect(() => fields({ ...DEFAULTS, mode: "cover" }, info, null)).toThrow("recording")
    expect(() => fields({ ...DEFAULTS, mode: "extend" }, info, { seconds: 590 })).toThrow("10 minutes")
    expect(() => fields({ ...DEFAULTS, mode: "repaint", start: 5, end: 5.5 }, info, clip)).toThrow("1 second")
    expect(fields({ ...DEFAULTS, mode: "repaint", start: 5 }, info, clip)).toMatchObject({ start: 5, end: null, freedom: 0.5 })
    expect(fields({ ...DEFAULTS, mode: "extract" }, info, clip)).toEqual({ model: "base", track: "vocals" })
    expect(fields({ ...DEFAULTS, mode: "complete" }, info, clip)).toMatchObject({ tracks: "drums,bass" })
    expect(() => fields({ ...DEFAULTS, mode: "complete", tracks: [] }, info, clip)).toThrow("track")
  })
})

it("takes over what the planner wrote", () => {
  const song = { caption: "c", lyrics: "l", language: "en", bpm: 90, key: "C major", time_signature: "4", duration: 61.4, instrumental: false }
  expect(fromSong(song)).toEqual({ caption: "c", lyrics: "l", language: "en", instrumental: false, bpm: 90, key: "C major", timeSignature: "4", duration: 61 })
  expect(fromSong({ ...song, lyrics: "[Instrumental]", instrumental: true })).not.toHaveProperty("lyrics") // yours stay for later
})
