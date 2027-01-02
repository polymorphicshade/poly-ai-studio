import { describe, expect, it } from "vitest"
import { nameFor, pageOf, workflowAt } from "./api"

describe("n8n", () => {
  it("knows which workflow is open", () => {
    expect(workflowAt(`/${pageOf("aB3-x")}`)).toBe("aB3-x")
    expect(workflowAt("/workflow/aB3/executions/12")).toBe("aB3")
    for (const path of ["/", `/${pageOf(null)}`, "/workflow/new", "/workflow/", "/settings/api", "/workflows/x"]) expect(workflowAt(path)).toBeNull()
  })
  it("names workflows after what was asked for", () => {
    expect(nameFor("Please send me the news every morning.")).toBe("Send me the news every morning")
    expect(nameFor("?")).toBe("Workflow")
  })
})
