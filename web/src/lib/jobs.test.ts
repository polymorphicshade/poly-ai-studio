import { afterEach, beforeEach, expect, test, vi } from "vitest"
import { answerOf, doing, startJob, submitJob } from "./jobs"

const job = { id: "a", status: "queued", jobs: [], error: null, message: "", progress: { step: 0, total: 0 } }
const answer = (body: unknown, status = 200) => new Response(status === 204 ? null : JSON.stringify(body), { status })
const calls = () => vi.mocked(fetch).mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${url}`)
const answers = (...list: Response[]) => {
  const mock = vi.fn()
  for (const r of list) mock.mockResolvedValueOnce(r)
  vi.stubGlobal("fetch", mock)
}

beforeEach(() => {
  vi.stubGlobal("dispatchEvent", () => true)
  vi.useFakeTimers({ shouldAdvanceTime: true, advanceTimeDelta: 200 })
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

test("a job is the same request with another address", async () => {
  answers(answer(job, 202))
  await startJob("/api/chatterbox/tts/turbo", { text: "Hi" }, { label: "Gr\u00fc\u00dfe", text: "\u{1f98a}".repeat(501), tag: "me" })
  const [url, init] = vi.mocked(fetch).mock.calls[0]
  expect(url).toBe("/api/jobs/chatterbox/tts/turbo")
  expect(init?.headers).toEqual({ "Content-Type": "application/json", "X-Job-Label": "Gr%C3%BC%C3%9Fe", "X-Job-Text": encodeURIComponent("\u{1f98a}".repeat(500)), "X-Job-Tag": "me" })
})

test("what a service refuses at once is an error, and leaves the list", async () => {
  answers(answer(job, 202), answer({ ...job, status: "error", error: "Write a prompt" }), answer(null, 204))
  await expect(submitJob("/api/wan/animate", new FormData())).rejects.toThrow("Write a prompt")
  expect(calls()).toEqual(["POST /api/jobs/wan/animate", "GET /api/jobs/a", "DELETE /api/jobs/a"])
})

test("one that waits for the GPU isn't waited for", async () => {
  answers(...Array.from({ length: 11 }, () => answer(job)))
  await submitJob("/api/wan/animate", new FormData())
  expect(calls()).toHaveLength(11)
})

test("an answer is passed on, and then its job goes", async () => {
  answers(new Response("data: hi"), answer(null, 204))
  const response = await answerOf("a", new AbortController().signal)
  expect(await response.text()).toBe("data: hi")
  expect(calls()).toEqual(["GET /api/jobs/a/result?wait=true", "DELETE /api/jobs/a"])
})

test("taking a request back cancels its job, a broken connection doesn't", async () => {
  const control = new AbortController()
  control.abort()
  answers(answer(null, 204))
  await expect(answerOf("a", control.signal)).rejects.toThrow()
  expect(calls()).toEqual(["DELETE /api/jobs/a"])
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")))
  await expect(answerOf("a", new AbortController().signal)).rejects.toThrow("can't be reached")
  expect(calls()).toHaveLength(1)
})

test("what it is doing, in words", () => {
  expect(doing({ status: "queued", message: "Waiting for the GPU", progress: { step: 0, total: 0 } })).toBe("Waiting for the GPU")
  expect(doing({ status: "running", message: "Speaking", progress: { step: 2, total: 5 } })).toBe("Speaking \u00b7 step 2 of 5")
  expect(doing({ status: "running", message: "", progress: { step: 0, total: 0 } })).toBe("")
})
