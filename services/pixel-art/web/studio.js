// Added to SpriteKiln's page, after its app.js. The page is made for a ComfyUI that is always there and for one person. Here, the
// service has the queue and the history, so that everybody sees the same, and also what the model in AI Studio's chat makes and shows.
"use strict"

const ALPHA = "Studio_WanAlpha"
const UNTOUCHED = 20_000 // after this time without a click, what the model makes is shown at once
const known = { boot: "", version: 0, order: 0, runs: new Set() }
let touched = -UNTOUCHED
let sending = null
let syncing = null

for (const name of ["pointerdown", "keydown", "wheel"]) addEventListener(name, () => { touched = performance.now() }, { capture: true, passive: true })

// ---- the tool that SpriteKiln doesn't have: see alpha.py ----
SAMPLERS.add(ALPHA)
NODE_LABELS[ALPHA] = "Movement"
EDIT_CLASSES.add(ALPHA)
MAIN_CLASSES.add(ALPHA)
ONLY_INPUTS[ALPHA] = ["seconds", "room", "loop", "fast"]
GROUPS.find(([name]) => name === "Animate")?.[1].splice(1, 0, "10t")
NEXT_STEPS.pixel.splice(4, 0, ["10t", "Animate, transparent"])
{
  const usual = describe
  describe = (api) => (Object.values(api).some((n) => n.class_type === ALPHA) ? { noAI: false, models: ["Wan-Alpha"], eta: "~3–10 min" } : usual(api))
}

// ---- one queue and one history for all ----
function whatIsOpen() {
  const values = Object.fromEntries((state.wf?.widgets ?? []).map((w) => [w.key, w.get()]))
  const job = state.view === "result" && selJob()
  const item = job && selItem()
  const index = item ? itemsOf(job).findIndex((i) => i.key === item.key) + 1 : 1
  return {
    page: CLIENT_ID, visible: !document.hidden, tool: state.wf?.id ?? null, values,
    selected: job ? { run: job.pid, index, frame: item?.kind === "anim" && !Stage.playing && !Stage.sheet ? Stage.frame + 1 : null } : null,
  }
}

function sync() {
  syncing ??= ask().catch(() => {}).finally(() => { syncing = null }) // the pill at the top says if nobody answers
  return syncing
}

async function ask() {
  const { ok, data } = await postJSON("/studio/sync", { boot: known.boot, version: known.version, order: known.order, now: whatIsOpen() })
  if (!ok) return
  Object.assign(known, { boot: data.boot, version: data.version, order: data.order })
  if (data.all) {
    state.jobs = state.jobs.filter((j) => data.runs.some((r) => r.pid === j.pid))
    known.runs = new Set()
  }
  const gone = new Set(data.gone)
  state.jobs = state.jobs.filter((j) => !gone.has(j.pid))
  for (const pid of gone) known.runs.delete(pid)

  const others = []
  for (const run of data.runs) {
    known.runs.add(run.pid)
    const job = jobOf(run.pid)
    if (!job) {
      state.jobs.push(run)
      if (active(run)) others.push(run)
      continue
    }
    const was = active(job)
    Object.assign(job, run)
    if (was && !active(job)) over(job)
  }
  state.jobs.sort((a, b) => (b.n ?? Infinity) - (a.n ?? Infinity))
  const waiting = state.jobs.filter(active).reverse()
  waiting.forEach((job, i) => { job.ahead = i })
  state.queueRemaining = data.waiting
  paintQueue()

  if (!state.wf) return // the page is only being made
  if (state.sel && !jobOf(state.sel.pid)) state.sel = null
  if (data.runs.length || gone.size) {
    renderFeed()
    renderNav()
  }
  const newest = others.find((run) => run.by)
  if (newest && performance.now() - touched > UNTOUCHED) select(newest.pid)
  for (const order of data.orders) carryOut(order)
}

function over(job) {
  if (job.preview) URL.revokeObjectURL(job.preview)
  for (const key of ["node", "step", "max", "preview", "done"]) delete job[key]
  if (state.sel?.pid !== job.pid) return
  setStatus(job.status === "success" ? `Finished in ${fmtDur(job.finished - (job.started || job.created))}.` : job.status === "error" ? "The run failed." : "Cancelled.", job.status === "error")
}

/** What the model wants the user to see. */
function carryOut(order) {
  if (order.show) {
    const job = jobOf(order.show)
    if (job) select(job.pid, itemsOf(job)[(order.index ?? 1) - 1]?.key)
  } else if (order.open) {
    const form = { values: order.values, seedRandom: true, fps: order.fps ?? undefined }
    store.set(`sk.form.${order.open}`, form)
    if (location.hash === `#/${order.open}`) selectWorkflow(order.open, form)
    else location.hash = `#/${order.open}`
  }
}

poll = sync

{
  const usual = postJSON
  postJSON = (url, body) => usual(url, url === "/prompt" ? { ...body, studio: { wf: sending } } : body)
}
{
  const usual = queueOne
  queueOne = async (w, i) => {
    sending = w.id
    const job = await usual(w, i)
    state.jobs = state.jobs.filter((j) => j.pid !== job.pid) // the list may have come in the meantime
    return job
  }
}

cancelJob = async (job) => {
  job.message = "Stopping"
  delete job.node
  renderJob(job)
  try { await postJSON(`/studio/cancel/${job.pid}`, {}) } catch { /* the pill at the top says so */ }
  await sync()
}

// The page calls this after every change of its list. Only what somebody has removed there is new to the service.
saveJobs = () => {
  const there = new Set(state.jobs.map((j) => j.pid))
  const removed = [...known.runs].filter((pid) => !there.has(pid))
  if (!removed.length) return
  for (const pid of removed) known.runs.delete(pid)
  postJSON("/studio/forget", { runs: removed }).catch(() => {})
}

// ---- what is said about it ----
{
  const usual = paintRun
  paintRun = (job) => {
    usual(job)
    const box = $("#run-panel")
    if (box.hidden || !job.message || job.node || job.status !== "running") return
    const { step, total } = job.progress ?? {}
    $(".run-text", box).textContent = [job.message, total > 1 ? `${Math.floor((100 * step) / total)} %` : null, fmtTime(Date.now() - (job.started || job.created))].filter(Boolean).join(" · ")
    if (total > 1) $("progress", box).value = step / total
  }
}
{
  const usual = fillStrip // with the numbers that the model uses
  fillStrip = (box, job) => {
    usual(box, job)
    const cap = $(".cap", box)
    if (!cap || !job.n || cap.dataset.n) return
    cap.dataset.n = job.n
    cap.prepend(el("b", { text: `${job.n} ` }))
    if (job.by) cap.append(el("span", { class: "by-model", title: "Made by the model in the chat", text: " ✦" }))
  }
}
{
  const usual = refreshStage
  refreshStage = (force) => {
    usual(force)
    const job = state.view === "result" && selJob()
    const item = job && selItem()
    const title = $("#ws-title")
    const name = item && job.n ? `${job.n}.${itemsOf(job).findIndex((i) => i.key === item.key) + 1}` : ""
    if (name && !title.textContent.startsWith(`${name} · `)) title.textContent = `${name} · ${title.textContent.replace(/^\d+\.\d+ · /, "")}`
  }
}

// Models are downloaded by the service, so there is nothing to do by hand for most tools.
requirements = (api) => {
  if (state.online === false) return el("div", { class: "banner", role: "note" }, el("b", { text: "Pixel Art doesn't answer" }), el("p", { text: "This page goes on by itself as soon as it does." }))
  const box = el("div", { class: "banner", role: "note", hidden: true })
  const wan = Object.values(api).some((n) => n.class_type === ALPHA)
  getJSON(`/studio/needs/${encodeURIComponent(state.wf.id)}`).then(({ gb, files, by_hand }) => {
    const parts = []
    if (by_hand.length) {
      parts.push(el("b", { text: "This tool needs a file that you have to download" }), el("p", { text: "Only people with an account at Civitai can. Add it in AI Studio's list of models, to the LoRAs of Pixel Art, under exactly this name:" }),
        el("ul", {}, by_hand.map((m) => el("li", {}, m.page ? el("a", { href: m.page, target: "_blank", rel: "noreferrer", text: m.name }) : m.name))))
    }
    if (files.length) parts.push(el("p", { text: `The first run downloads ${gb >= 1 ? Math.round(gb) : gb} GB of models. They stay for the next time.`, title: files.join("\n") }))
    if (wan) parts.push(el("p", { text: "AI Studio's Wan service makes the movement. If it hasn't made transparent videos before, it downloads its models first, about 38 GB." }))
    box.append(...parts)
    box.hidden = !parts.length
  }).catch(() => {})
  return box
}

// ---- go ----
if (window.parent !== window) window.parent.postMessage({ type: "ai-studio-pixel-art" }, "*")
state.jobs = []
sync().then(boot)
