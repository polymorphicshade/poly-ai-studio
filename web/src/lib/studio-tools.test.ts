import { expect, test } from "vitest"
import { given, jobsOf } from "./studio-tools"

test("the jobs that a model started", () => {
  const call = (name: string, result: string | null, error = false) => ({ name, arguments: "{}", result, error })
  const started = JSON.stringify({ job: "3f2a91c04b7d", status: "It waits" })
  expect(jobsOf([call("make_picture", started), call("studio_do", "Done."), call("studio_do", null), call("studio_do", started, true)])).toEqual(["3f2a91c04b7d"])
  expect(jobsOf([call("studio_read", started), call("read_page", started)])).toEqual([]) // it only looked at one
  expect(jobsOf([call("studio_do", '{"job": "../files"}'), call("studio_do", "null"), call("studio_do", '"text"')])).toEqual([])
})

test("what a model wrote wrong", () => {
  expect(given({ arguments: '{"a": 1}' })).toEqual({ a: 1 })
  for (const wrong of ["{", "", "null"]) expect(given({ arguments: wrong })).toEqual({})
})
