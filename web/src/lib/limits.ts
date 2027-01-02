import { getJson } from "./api"

/** What AI Studio's settings allow. The server holds to them, too: this is only to say it before a file is uploaded. */
export const limits = { /** bytes of a file that goes with a message to a model */ attachment: 100 * 2 ** 20 }

/** The settings came from the server, or were changed. */
export function setLimits({ attachment_mb }: { attachment_mb: number }) {
  limits.attachment = attachment_mb * 2 ** 20
}

export const loadLimits = () => getJson<{ attachment_mb: number }>("/api/settings").then(setLimits, () => {})
