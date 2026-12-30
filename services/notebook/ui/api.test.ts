import { describe, expect, it } from "vitest"
import { formulas } from "@/lib/math"
import { diffLines, find, linkTo, pageAt, withLinks, withTask } from "./api"

describe("links to pages", () => {
  it("become ordinary links", () => {
    expect(withLinks("See [[Ideas]] and [[The plan#Part 1|the *first* part]].")).toBe("See [Ideas](Ideas.md) and [the \\*first\\* part](The%20plan.md#Part%201).")
    expect(withLinks("[[The plan#Part 1]]")).toBe("[The plan › Part 1](The%20plan.md#Part%201)")
    expect(withLinks("| [[Ideas\\|these]] |")).toBe("| [these](Ideas.md) |")
  })
  it("stay as they are in code and formulas", () => {
    for (const text of ["`[[Ideas]]`", "```\n[[Ideas]]\n```", "$$[[a]]$$", "[[]]", "[Ideas]"]) expect(withLinks(text)).toBe(text)
    expect(withLinks(formulas("$[[a]]$ and [[Ideas]]"))).toBe("$$[[a]]$$ and [Ideas](Ideas.md)")
  })
  it("lead back to the page", () => {
    for (const name of ["Ideas", "50% (a & b)", "Äpfel's"]) {
      const href = /\]\((.*)\)$/.exec(withLinks(`[[${name}#Top]]`))![1]
      expect(pageAt(href)).toEqual({ name, heading: "Top" })
    }
    for (const href of [undefined, "", "https://example.com/a.md", "folder/a.md", "#top", "a.txt", "%.md"]) expect(pageAt(href)).toBeNull()
  })
  it("find a page however it is spelled", () => {
    const rows = [{ name: "Plan" }, { name: "The  Plan" }]
    expect(find(rows, "plan")).toBe("Plan")
    expect(find(rows, "the plan")).toBe("The  Plan")
    expect(find(rows, "x")).toBeUndefined()
  })
  it("are written with other words", () => {
    expect(linkTo("Plan")).toBe("[[Plan]]")
    expect(linkTo("Plan", " this ")).toBe("[[Plan|this]]")
    expect(linkTo("Plan", "a\nb")).toBe("[[Plan]]")
  })
})

describe("tasks", () => {
  const text = "- [ ] one\n```\n- [ ] none\n```\n  1. [x] two\n> - [ ] three\n- [ ]no"
  it("are ticked off, and back", () => {
    expect(withTask(text, 0, 3)).toBe(text.replace("[ ] one", "[x] one"))
    expect(withTask(text, 1, 3)).toBe(text.replace("[x] two", "[ ] two"))
    expect(withTask(text, 2, 3)).toBe(text.replace("[ ] three", "[x] three"))
  })
  it("stay if the page shows others", () => expect(withTask(text, 0, 4)).toBe(text))
})

it("shows what is different", () => {
  const diff = "diff --git a/My plan.md b/My plan.md\nindex 1..2 100644\n--- a/My plan.md\n+++ b/My plan.md\n@@ -1,2 +1,2 @@\n one\n-two\n+three\n@@ -9 +9 @@\n--- old\n\\ No newline at end of file\n"
  expect(diffLines(diff)).toEqual([
    { kind: "file", text: "My plan" },
    { kind: "same", text: "one" },
    { kind: "removed", text: "two" },
    { kind: "added", text: "three" },
    { kind: "place", text: "…" },
    { kind: "removed", text: "-- old" },
  ])
})
