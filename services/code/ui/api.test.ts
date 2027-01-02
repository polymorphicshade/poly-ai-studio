import { describe, expect, it } from "vitest"
import { clipboardText, freeName, isOffline, SETUP, summary, terminalUrl } from "./api"

describe("Code", () => {
  it("names new instances", () => {
    expect(freeName("claude", [])).toBe("Claude Code")
    expect(freeName("opencode", [{ name: "OpenCode" }, { name: "OpenCode 3" }])).toBe("OpenCode 2")
  })
  it("says what an instance runs with", () => {
    expect(summary(SETUP)).toBe("Claude Code · Qwen Chat")
    expect(summary({ ...SETUP, cli: "opencode", provider: "openrouter", model: "a/b" })).toBe("OpenCode · a/b")
    expect(summary({ ...SETUP, model: "owner/name-GGUF:Q4_K_M" })).toBe("Claude Code · name-GGUF:Q4_K_M")
    expect(summary({ ...SETUP, provider: "own" })).toBe("Claude Code")
    expect(summary({ ...SETUP, cli: "shell" })).toBe("Shell")
  })
  it("knows who can be offline", () => {
    const offline = { ...SETUP, offline: true }
    expect(isOffline(SETUP)).toBe(false)
    expect(isOffline(offline)).toBe(true)
    expect(isOffline({ ...offline, provider: "own" })).toBe(false)
    expect(isOffline({ ...offline, provider: "own", cli: "shell" })).toBe(true)
  })
  it("finds the terminal, also over HTTPS", () => {
    expect(terminalUrl({ protocol: "https:", host: "studio.lan:8443" }, "x", 80, 24)).toBe("wss://studio.lan:8443/api/code/instances/x/terminal?cols=80&rows=24")
    expect(terminalUrl({ protocol: "http:", host: "h" }, "x", 80, 24)).toMatch(/^ws:\/\/h\//)
  })
  it("reads what a program copies, and tells it nothing", () => {
    expect(clipboardText("c;w6nigqw=")).toBe("é€")
    expect(clipboardText(";aGk=")).toBe("hi")
    expect(clipboardText("c;?")).toBeNull()
    expect(clipboardText("c;%%%")).toBeNull()
  })
})
