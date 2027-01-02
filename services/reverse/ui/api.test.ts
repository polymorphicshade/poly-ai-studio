import { expect, test } from "vitest"
import { fileUrl, foundAt, made, type Project, targetUrl, usualName } from "./api"

const entry = (path: string, size = 1) => ({ path, size, time: 5 })
const project = (...files: Project["files"]): Project => ({ id: "x", name: "X", created: 0, updated: 0, question: "", agent: null, targets: [], files })

test("the addresses of files", () => {
  expect(fileUrl("x", "out/a b#1.txt")).toBe("/api/reverse/projects/x/files/out/a%20b%231.txt")
  expect(targetUrl("x", "100%.exe")).toBe("/api/reverse/projects/x/targets/100%25.exe")
})

test("what the agent has made", () => {
  const now = project(entry("AGENTS.md"), entry("CLAUDE.md"), entry("findings.md"), entry("out/findings.md"))
  expect(made(now).map((f) => f.path)).toEqual(["out/findings.md"])
  expect(foundAt(now)).toBe(5)
  expect(foundAt(project(entry("findings.md", 0)))).toBeNull()
  expect(foundAt(project())).toBeNull()
})

test("a name for a project", () => {
  expect(usualName([{ name: "setup.v2.exe" }, { name: "b.dll" }])).toBe("setup.v2")
  expect(usualName([{ name: ".exe" }])).toBe("My project")
  expect(usualName([])).toBe("My project")
})
