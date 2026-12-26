import { describe, expect, it } from "vitest"
import { type Settings, short, shownVersion, worker } from "./api"

const settings: Settings = { provider: "local", model: "", effort: "medium", sees: true, steps: 40 }
const version = (id: string) => ({ id, time: 0, title: id, text: "" })

describe("Blender", () => {
  it("says who does the work", () => {
    expect(worker(settings)).toBe("Qwen Chat")
    expect(worker({ ...settings, provider: "anthropic", model: "claude-opus-5-6" })).toBe("claude-opus-5-6")
  })
  it("shortens numbers", () => {
    expect([999, 1000, 45_678, 1_234_567].map(short)).toEqual(["999", "1K", "46K", "1.2M"])
  })
  it("shows the newest version unless another one was picked", () => {
    const versions = [version("b"), version("a")]
    expect(shownVersion(versions, null)?.id).toBe("b")
    expect(shownVersion(versions, "a")?.id).toBe("a")
    expect(shownVersion(versions, "gone")?.id).toBe("b")
    expect(shownVersion([], "a")).toBeUndefined()
  })
})
