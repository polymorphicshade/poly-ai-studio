import { describe, expect, it } from "vitest"
import { DEFAULTS, fields, fullPrompt, type Model } from "./api"

const model: Model = { id: "small-sfx", label: "Small SFX", description: "", max_seconds: 120, download_gb: 3.5, page: "", downloaded: true, token: true }

describe("the description", () => {
  it("gets the kind of sound in front, once", () => {
    expect(fullPrompt("TrackType: SFX", " rain ")).toBe("TrackType: SFX, rain")
    expect(fullPrompt("TrackType: SFX", "TrackType: Music, piano")).toBe("TrackType: Music, piano")
    expect(fullPrompt("", "rain")).toBe("rain")
    expect(fullPrompt("TrackType: SFX", "")).toBe("TrackType: SFX")
  })
})

describe("a request", () => {
  it("from text has a length, and each take its own seed", () => {
    const s = { ...DEFAULTS, prompt: "rain", options: { seed: 5 } }
    expect(fields(s, model, null, 2)).toMatchObject({ prompt: "rain", model: "small-sfx", duration: 5, seed: 7 })
    expect(fields(DEFAULTS, model, null, 2).seed).toBeUndefined()
    expect(() => fields({ ...s, prompt: " " }, model, null)).toThrow("Describe")
  })
  it("from a recording needs one that the model can do", () => {
    const s = { ...DEFAULTS, mode: "transform" as const, prompt: "" }
    expect(fields(s, model, { seconds: 10 })).toMatchObject({ prompt: "", strength: 0.6 })
    expect(() => fields(s, model, null)).toThrow("recording")
    expect(() => fields(s, model, { seconds: 130 })).toThrow("120 seconds")
    expect(() => fields({ ...s, mode: "extend", added: 30 }, model, { seconds: 100 })).toThrow("would be 130")
  })
  it("replaces parts up to the end of the recording", () => {
    const s = { ...DEFAULTS, mode: "inpaint" as const, parts: [{ start: null, end: 1 }, { start: 3, end: null }] }
    expect(fields(s, model, { seconds: 4 }).regions).toEqual([{ start: 0, end: 1 }, { start: 3, end: 4 }])
    expect(() => fields({ ...s, parts: [{ start: 3, end: 2 }] }, model, { seconds: 4 })).toThrow("end after")
  })
})
