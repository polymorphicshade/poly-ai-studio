import { describe, expect, it } from "vitest"
import { fitting } from "./attachments"

const file = (name: string, type = "text/plain", size = 10) => ({ name, type, size })

describe("attached files", () => {
  it("adds up to a limit", () => {
    const { files, problems } = fitting([file("a"), file("b")], [file("c"), file("d")], { most: 3 })
    expect(files.map((f) => f.name)).toEqual(["a", "b", "c"])
    expect(problems).toEqual(["3 files at most"])
  })
  it("leaves out what can't be used", () => {
    const { files, problems } = fitting([], [file("big", "text/plain", 2 ** 30), file("a.png", "image/png"), file("notes.md", "")], { sees: false })
    expect(files.map((f) => f.name)).toEqual(["notes.md"])
    expect(problems).toHaveLength(2)
    expect(problems[0]).toContain("big")
  })
  it("takes pictures for models that can see", () => {
    expect(fitting([], [file("a.png", "image/png")]).files).toHaveLength(1)
  })
})
