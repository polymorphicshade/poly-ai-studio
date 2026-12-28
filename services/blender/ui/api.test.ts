import { describe, expect, it } from "vitest"
import { type Desktop, desktopView, secureUrl, type Settings, short, shownVersion, worker } from "./api"

const settings: Settings = { provider: "local", model: "", effort: "medium", sees: true, steps: 40 }
const version = (id: string) => ({ id, time: 0, title: id, text: "" })

describe("Blender", () => {
  it("says who does the work", () => {
    expect(worker(settings)).toBe("Qwen Chat")
    expect(worker({ ...settings, model: "https://huggingface.co/owner/name/blob/main/big%20one.gguf" })).toBe("big one")
    expect(worker({ ...settings, provider: "anthropic", model: "claude-opus-5-6" })).toBe("claude-opus-5-6")
  })
  it("shortens numbers", () => {
    expect([999, 1000, 45_678, 1_234_567].map(short)).toEqual(["999", "1K", "46K", "1.2M"])
  })
  it("knows what to show of Blender", () => {
    const desktop: Desktop = { problem: null, running: true, starting: false, busy: false, project: "a", changed: false, saving: false, https_port: 8443 }
    expect(desktopView(desktop, "a", true)).toBe("open")
    expect(desktopView(desktop, "b", true)).toBe("other")
    expect(desktopView({ ...desktop, running: false }, "a", true)).toBe("closed")
    expect(desktopView(desktop, "a", false)).toBe("insecure")
    expect(secureUrl({ hostname: "192.168.1.5", hash: "#blender/a" }, 8443)).toBe("https://192.168.1.5:8443/#blender/a")
    expect(secureUrl({ hostname: "studio.lan", hash: "" }, 443)).toBe("https://studio.lan/")
  })
  it("shows the newest version unless another one was picked", () => {
    const versions = [version("b"), version("a")]
    expect(shownVersion(versions, null)?.id).toBe("b")
    expect(shownVersion(versions, "a")?.id).toBe("a")
    expect(shownVersion(versions, "gone")?.id).toBe("b")
    expect(shownVersion([], "a")).toBeUndefined()
  })
})
