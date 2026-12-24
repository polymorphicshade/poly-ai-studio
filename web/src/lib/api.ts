import { toast } from "sonner"

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

type FieldError = { loc?: (string | number)[]; msg?: string }

/** The reason in an error answer, whichever service it comes from. */
function reason(body: unknown): string | null {
  if (!body || typeof body !== "object") return null
  const { detail, error, errors } = body as { detail?: unknown; error?: unknown; errors?: unknown }
  if (Array.isArray(detail)) {
    return detail.map((d: FieldError) => [d.loc?.slice(1).join("."), d.msg].filter(Boolean).join(": ")).join("\n")
  }
  if (error && typeof error === "object" && "message" in error) return String(error.message)
  for (const value of [detail, error, errors]) if (value) return typeof value === "string" ? value : JSON.stringify(value)
  return null
}

/** fetch() that throws an ApiError with the service's own explanation, and says when other models had to make room. */
export async function request(path: string, init?: RequestInit): Promise<Response> {
  let response: Response
  try {
    response = await fetch(path, init)
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e
    throw new ApiError(0, "AI Studio can't be reached. Is it still running?")
  }
  const freed = response.headers.get("x-gpu-freed")
  if (freed) toast.info(`Unloaded ${freed} to make room on the GPU`)
  const warning = response.headers.get("x-gpu-warning")
  if (warning) toast.warning(warning)
  if (response.ok) return response
  const body = await response.json().catch(() => null)
  throw new ApiError(response.status, reason(body) ?? `${response.status} ${response.statusText}`)
}

export async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  return (await request(path, init)).json()
}

/** Sends a FormData as it is, and anything else as JSON. */
export async function send<T = unknown>(method: string, path: string, body?: unknown, init?: RequestInit): Promise<T> {
  const response = await request(path, {
    ...init,
    method,
    ...(body instanceof FormData ? { body } : body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  })
  return (response.status === 204 ? undefined : await response.json()) as T
}

/** A form from the fields that are set. Files, strings, numbers and booleans; objects are sent as JSON. */
export function form(fields: Record<string, unknown>): FormData {
  const data = new FormData()
  for (const [key, value] of Object.entries(fields)) {
    if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) continue
    for (const item of Array.isArray(value) && value.some((v) => v instanceof Blob) ? value : [value]) {
      if (item instanceof File) data.append(key, item, item.name)
      else if (item instanceof Blob) data.append(key, item, `${key}.png`)
      else data.append(key, typeof item === "object" ? JSON.stringify(item) : String(item))
    }
  }
  return data
}

export const message = (e: unknown) => (e instanceof Error ? e.message : String(e))

/** Run something a button does, and show what went wrong. */
export async function attempt(work: () => Promise<unknown>): Promise<boolean> {
  try {
    await work()
    return true
  } catch (e) {
    toast.error(message(e))
    return false
  }
}
