// What n8n does differently inside AI Studio. n8n loads this file itself (EXTERNAL_HOOK_FILES) and calls "ready" when it answers requests.
//
// Nobody signs in: n8n is only reached through AI Studio's gateway, which asks for the password, and from AI Studio's own containers.
// So every request gets the session of n8n's owner. That is also why n8n's own API needs no key here.
"use strict"
const fs = require("node:fs")
const { createRequire } = require("node:module")

const N8N = "/usr/local/lib/node_modules/n8n"
const HERE = "http://127.0.0.1:5678"
const ADDRESS = "/home/node/.n8n/ai-studio-address"      // the one that n8n was last opened with
const HEADERS = { "content-type": "application/json", "user-agent": "Mozilla/5.0 (X11; Linux x86_64) AI Studio" }  // n8n ignores what looks like a robot
const COOKIE = "n8n-auth"
const DAY = 24 * 3600 * 1000
const MODEL = { name: "AI Studio", type: "openAiApi" }   // the credential for n8n's AI nodes

const fromN8n = createRequire(`${N8N}/package.json`)
const owner = { email: "owner@ai-studio.local", password: "" }
let token = ""

const ask = (path, options = {}) => fetch(HERE + path, { ...options, headers: HEADERS, signal: AbortSignal.timeout(30_000) })

async function signIn() {
  const answer = await ask("/rest/login", { method: "POST", body: JSON.stringify({ emailOrLdapLoginId: owner.email, password: owner.password }) })
  const cookie = answer.headers.getSetCookie().find((c) => c.startsWith(`${COOKIE}=`))
  if (!answer.ok || !cookie) throw new Error(`n8n answered ${answer.status}: ${(await answer.text()).slice(0, 300)}`)
  token = cookie.slice(COOKIE.length + 1).split(";")[0]
}

/** Again every day, because a session ends after a week. */
async function staySignedIn() {
  let next = DAY
  try {
    await signIn()
  } catch (e) {
    console.error(`AI Studio can't sign in to n8n, and tries again in a minute: ${e.message}`)
    next = 60_000
  }
  setTimeout(staySignedIn, next).unref()
}

/** The chat model of AI Studio, for n8n's own AI nodes such as AI Agent. */
async function addModel() {
  const known = await (await ask("/rest/credentials")).json()
  if (known.data.some((c) => c.type === MODEL.type && c.name === MODEL.name)) return
  const data = { apiKey: "ai-studio", url: `${process.env.AI_STUDIO_URL}/v1`, header: false }
  const made = await ask("/rest/credentials", { method: "POST", body: JSON.stringify({ ...MODEL, data }) })
  if (!made.ok) throw new Error(`n8n answered ${made.status}: ${(await made.text()).slice(0, 300)}`)
}

/** n8n shows its own address in many places, such as those of webhooks. Unless N8N_WEB_URL says it, that is the one which the page was opened with. */
function addresses() {
  const service = fromN8n("@n8n/di").Container.get(fromN8n("@n8n/backend-services").UrlService)
  let now = ""
  const set = (address) => {
    if (!/^https?:\/\/[\w.:[\]-]+\/$/.test(address) || address === now) return false
    service.baseUrl = now = address
    return true
  }
  try {
    set(fs.readFileSync(ADDRESS, "utf8").trim())
  } catch {} // it was never opened
  return (req) => {
    const host = req.headers["x-forwarded-host"]
    if (host && set(`${req.headers["x-forwarded-proto"] === "https" ? "https" : "http"}://${host}/`)) fs.writeFile(ADDRESS, now, () => {})
  }
}

function addSession(req) {
  if (!token) return
  const others = (req.headers.cookie || "").split(/;\s*/).filter((c) => c && !c.startsWith(`${COOKIE}=`))
  req.headers.cookie = [...others, `${COOKIE}=${token}`].join("; ")
}

/** AI Studio shows n8n inside its own page, which has another port. */
function allowFrame(res) {
  const set = res.setHeader
  res.setHeader = function (name, value) {
    return String(name).toLowerCase() === "x-frame-options" ? this : set.call(this, name, value)
  }
}

async function ready({ server }) {
  const page = fs.readFileSync(`${__dirname}/page.js`)
  let opened = () => {}
  try {
    opened = addresses()
  } catch (e) {
    console.error(`n8n will show localhost in its addresses, unless N8N_WEB_URL is set: ${e.message}`)
  }
  const usual = server.listeners("request")
  server.removeAllListeners("request")
  server.on("request", (req, res) => {
    const path = (req.url || "").split("?")[0]
    if (path === "/ai-studio.js") return res.writeHead(200, { "content-type": "text/javascript", "cache-control": "no-cache" }).end(page)
    if (path === "/rest/logout") return res.writeHead(200, { "content-type": "application/json" }).end('{"data":{"loggedOut":true}}')
    if (path === "/rest/settings") opened(req)
    addSession(req)
    allowFrame(res)
    for (const listener of usual) listener.call(server, req, res)
  })
  server.prependListener("upgrade", addSession)
  await staySignedIn()
  if (token) await addModel().catch((e) => console.error(`The credential for AI Studio's chat model couldn't be made: ${e.message}`))
}

module.exports = { n8n: { ready: [ready] } }
// For start.js. They can't be seen by n8n, which takes everything else here for hooks.
for (const [name, value] of Object.entries({ N8N, fromN8n, owner })) Object.defineProperty(module.exports, name, { value, enumerable: false })
