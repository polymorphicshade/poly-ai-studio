import { describe, expect, it } from "vitest"
import { addressOf, secureUrl } from "./embed"

describe("addresses", () => {
  it("leads to the same page over https", () => {
    expect(secureUrl({ hostname: "192.168.1.5", hash: "#blender/a" }, 8443)).toBe("https://192.168.1.5:8443/#blender/a")
    expect(secureUrl({ hostname: "studio.lan", hash: "" }, 443)).toBe("https://studio.lan/")
  })
  it("finds web UIs of their own", () => {
    const embed = { port: 7861, https_port: 8447, url: null }
    expect(addressOf(embed, { protocol: "https:", hostname: "studio.lan" })).toBe("https://studio.lan:8447/")
    expect(addressOf({ ...embed, url: "https://draw.example.com" }, { protocol: "http:", hostname: "studio.lan" })).toBe("https://draw.example.com/")
  })
})
