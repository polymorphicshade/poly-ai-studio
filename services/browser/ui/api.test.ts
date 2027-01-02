import { describe, expect, it } from "vitest"
import { arrived, type Download, fileUrl, type State, viewOf } from "./api"

const file = (name: string, done = true, time = 1): Download => ({ name, size: 1, time, done })

describe("Browser", () => {
  it("knows what to show", () => {
    const state: State = { problem: null, running: true, starting: false, https_port: 8443 }
    expect(viewOf(state, true)).toBe("open")
    expect(viewOf({ ...state, running: false }, true)).toBe("closed")
    expect(viewOf(state, false)).toBe("insecure")
  })
  it("says which files have arrived", () => {
    expect(arrived(null, [file("a")])).toEqual([])
    expect(arrived([file("a"), file("b", false)], [file("a"), file("b"), file("c", false)])).toEqual([file("b")])
    expect(arrived([file("a")], [file("a", true, 2)])).toEqual([file("a", true, 2)])
  })
  it("escapes the names of files", () => {
    expect(fileUrl("a #1?.pdf")).toBe("/api/browser/files/a%20%231%3F.pdf")
  })
})
