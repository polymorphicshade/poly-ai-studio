// Starts n8n with an owner whom nobody has to know: its password is another one each time, and only hooks.js gets it.
"use strict"
const { randomBytes } = require("node:crypto")
const { N8N, fromN8n, owner } = require("./hooks.js")

owner.password = randomBytes(24).toString("base64url")
Object.assign(process.env, {
  N8N_INSTANCE_OWNER_MANAGED_BY_ENV: "true",
  N8N_INSTANCE_OWNER_EMAIL: owner.email,
  N8N_INSTANCE_OWNER_FIRST_NAME: "AI",
  N8N_INSTANCE_OWNER_LAST_NAME: "Studio",
  N8N_INSTANCE_OWNER_PASSWORD_HASH: fromN8n("bcryptjs").hashSync(owner.password, 10),
  TZ: process.env.GENERIC_TIMEZONE || "UTC",
})
const url = (process.env.N8N_WEB_URL || "").trim().replace(/\/+$/, "")
if (url) Object.assign(process.env, { N8N_EDITOR_BASE_URL: url, WEBHOOK_URL: `${url}/` })

process.argv = [process.argv[0], `${N8N}/bin/n8n`, "start"]
require(`${N8N}/bin/n8n`)
