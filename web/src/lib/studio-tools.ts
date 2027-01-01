/** What a model did with AI Studio itself, as a tool. The gateway has these tools: see gateway/src/gateway/studio.py. */

export type StudioCall = { name: string; arguments: string; result?: string | null; error?: boolean }

/** What a model gave a tool. Nothing if it wrote that wrong. */
export function given(call: Pick<StudioCall, "arguments">): Record<string, unknown> {
  try {
    return Object(JSON.parse(call.arguments || "{}"))
  } catch {
    return {}
  }
}

/** The job that a call started: its result says so. */
export function jobOf({ name, result, error }: StudioCall): string | null {
  if (!result || error || ["web_search", "read_page", "calculate", "studio_help", "studio_read"].includes(name)) return null
  try {
    const { job } = Object(JSON.parse(result))
    return typeof job === "string" && /^[0-9a-f]{12}$/.test(job) ? job : null
  } catch {
    return null // it was done at once
  }
}

export const jobsOf = (calls: StudioCall[]) => calls.map(jobOf).filter((job) => job !== null)
