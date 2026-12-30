import { describe, expect, it } from "vitest"
import { nameFor } from "./api"

describe("Pixel Art", () => {
  it("names projects after what was asked for", () => {
    expect(nameFor("Please make a red potion.")).toBe("A red potion")
    expect(nameFor("A knight\nwith a blue cape")).toBe("A knight")
    expect(nameFor(`Draw ${"very ".repeat(20)}much`).length).toBeLessThan(42)
    expect(nameFor("?")).toBe("Project")
  })
})
