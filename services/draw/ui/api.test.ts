import { describe, expect, it } from "vitest"
import { addressOf } from "@/lib/embed"
import { drawingAt, nameFor, pageOf } from "./api"

describe("Draw", () => {
  it("knows which drawing is open", () => {
    expect(drawingAt(`/${pageOf("0b1c-2d")}`)).toBe("0b1c-2d")
    for (const path of ["/", "/collections", "/settings", "/editor/", "/editor/a/b"]) expect(drawingAt(path)).toBeNull()
  })
  it("names drawings after what was asked for", () => {
    expect(nameFor("draw a login screen.")).toBe("Draw a login screen")
    expect(nameFor("Please draw a flowchart\nwith five steps")).toBe("Draw a flowchart")
    expect(nameFor(`Draw ${"very ".repeat(20)}much`).length).toBeLessThan(50)
    expect(nameFor("?")).toBe("Drawing")
  })
  it("finds ExcaliDash next to this page", () => {
    const embed = { port: 7861, https_port: 8447, url: null }
    expect(addressOf(embed, { protocol: "http:", hostname: "studio.lan" })).toBe("http://studio.lan:7861/")
    expect(addressOf(embed, { protocol: "https:", hostname: "studio.lan" })).toBe("https://studio.lan:8447/")
    expect(addressOf({ ...embed, url: "https://draw.example.com" }, { protocol: "https:", hostname: "x" })).toBe("https://draw.example.com/")
  })
})
