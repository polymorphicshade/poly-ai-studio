import { afterEach, expect, test, vi } from "vitest"
import { runJob } from "./api"

const answer = (status: number, body: unknown) => new Response(JSON.stringify(body), { status })

afterEach(() => vi.unstubAllGlobals())

test.each([404, 502, 503])("says so when the service dies during a job (%i)", async (status) => {
  const job = { id: "a", status: "running", progress: { step: 0, total: 0 } }
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(answer(202, job)).mockResolvedValueOnce(answer(status, { detail: "No such job" })))
  await expect(runJob("generate", new FormData(), () => {})).rejects.toThrow("ran out of memory")
})
