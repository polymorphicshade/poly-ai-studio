import { describe, expect, it } from "vitest"
import { type Build, builder, complaint, type Game, isWorking, newest, shareUrl } from "./api"

const build = (more: Partial<Build>): Build => ({ id: "x", platform: "web", version: null, time: 1, state: "ready", size: 1, error: null, errors: "", log: "", url: null, ...more })
const game = (more: Partial<Game>): Game => ({ id: "g", name: "G", created: 1, updated: 1, agent: null, assets: {}, changed: false, versions: [], models: [], sprites: [], builds: [], link: null, ...more })

describe("Godot", () => {
  it("knows when something is going on", () => {
    expect(isWorking(game({}))).toBe(false)
    expect(isWorking(game({ builds: [build({}), build({ state: "waiting" })] }))).toBe(true)
    expect(isWorking(game({ models: [{ slug: "a", name: "A", description: "", project: null, state: "building", error: null, updated: 1, file: "models/a.glb" }] }))).toBe(true)
    expect(isWorking(game({ sprites: [{ slug: "a", name: "A", description: "", project: null, state: "building", error: null, updated: 1, pictures: [], note: null }] }))).toBe(true)
  })
  it("finds the newest build", () => {
    const builds = [build({ id: "3", platform: "linux" }), build({ id: "2" }), build({ id: "1", version: "v" })]
    expect(newest(builds, "web")?.id).toBe("2")
    expect(newest(builds, "web", "v")?.id).toBe("1")
    expect(newest(builds, "macos")).toBeUndefined()
  })
  it("shares games under the address of the page", () => {
    expect(shareUrl({ origin: "https://studio.lan:8443" }, { url: "play/abc/index.html" })).toBe("https://studio.lan:8443/api/godot/play/abc/index.html")
  })
  it("tells the agent what is wrong, but not everything", () => {
    expect(complaint(build({ error: "SCRIPT ERROR: x" }))).toMatch(/for web .*\n\nSCRIPT ERROR: x$/s)
    expect(complaint(build({ errors: "y".repeat(10_000) })).length).toBeLessThan(4200)
  })
  it("fills in what isn't set about who makes things", () => {
    expect(builder({ provider: "anthropic" })).toEqual({ provider: "anthropic", model: "", effort: "medium", sees: true, steps: 40 })
  })
})
