import { ApiError, getJson } from "./api"

type Embed = { port: number; https_port: number; url: string | null }
type Services = { services: { id: string; embed: Embed | null }[] }

/** Where the gateway has it, seen from this page. */
export const addressOf = ({ port, https_port, url }: Embed, { protocol, hostname }: { protocol: string; hostname: string }) => (url ? `${url.replace(/\/+$/, "")}/` : `${protocol}//${hostname}:${protocol === "https:" ? https_port : port}/`)

/** This page over https. */
export const secureUrl = ({ hostname, hash }: { hostname: string; hash: string }, port: number) => `https://${hostname}${port === 443 ? "" : `:${port}`}/${hash}`

/** The address of a service's own web UI, which the gateway has on a port of its own. It ends with a slash. */
export async function embedUrl(id: string): Promise<string> {
  const embed = (await getJson<Services>("/api/services")).services.find((s) => s.id === id)?.embed
  if (!embed) throw new ApiError(500, "AI Studio doesn't know where its page is")
  return addressOf(embed, location)
}
