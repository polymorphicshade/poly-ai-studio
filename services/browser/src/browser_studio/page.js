// Runs in each web page, in a world of its own: the page can't see or change it. It says what there is as text, with a number for everything
// that can be used. What is in fields for passwords and cards is never read.
(() => {
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "HEAD", "META", "LINK", "IFRAME", "FRAME", "OBJECT", "EMBED", "CANVAS", "AUDIO", "MAP"])
  const ROLES = new Set(["button", "link", "checkbox", "radio", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "option", "switch", "combobox", "textbox", "searchbox", "slider", "spinbutton", "treeitem", "gridcell"])
  const TYPED = new Set(["text", "search", "email", "url", "tel", "number", "password", "date", "time", "datetime-local", "month", "week", "color", "range"])
  const found = [] // the elements by number
  const numbers = new WeakMap()
  const number = (el) => {
    if (!numbers.has(el)) numbers.set(el, found.push(new WeakRef(el)))
    return numbers.get(el)
  }
  const get = (n) => {
    const el = found[n - 1]?.deref()
    return el?.isConnected ? el : null
  }
  const clean = (text, most = 200) => {
    const one = String(text ?? "").replace(/[\s\u200b\u00ad]+/g, " ").trim()
    return one.length > most ? `${one.slice(0, most)}…` : one
  }
  const isPassword = (el) => el.type === "password" || /password/i.test(el.autocomplete ?? "")
  const isSecret = (el) => isPassword(el) || /\b(cc-(number|csc|exp)|one-time-code)/i.test(el.autocomplete ?? "") || /(^|[^a-z])(cvv|cvc|csc|card-?_?number|cardnumber|iban|passwd|pwd)([^a-z]|$)/i.test(`${el.name ?? ""} ${el.id ?? ""}`)
  // A field whose text was hidden once stays secret when a page shows it
  const secrets = new WeakSet()
  const secret = (el) => {
    if (isSecret(el)) secrets.add(el)
    return secrets.has(el)
  }
  const style = (el) => getComputedStyle(el)
  const shown = (el) => el.checkVisibility() || style(el).display === "contents"
  const text = (el) => clean(el.innerText ?? el.textContent)
  const root = (el) => el.getRootNode()

  function name(el) {
    const by = el.getAttribute("aria-labelledby")?.split(/\s+/).map((id) => root(el).getElementById?.(id)).filter(Boolean).map(text).join(" ")
    const label = el.labels?.length ? [...el.labels].map(text).join(" ") : ""
    const image = el.querySelector?.("img[alt]:not([alt='']), svg[aria-label]")
    return clean(by || el.getAttribute("aria-label") || label || (isField(el) ? el.placeholder : text(el)) || el.title || image?.alt || image?.getAttribute("aria-label") || (isField(el) ? el.name : ""))
  }
  const isField = (el) => /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)
  const isTyped = (el) => el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && TYPED.has(el.type)) || (el.isContentEditable && !el.parentElement?.isContentEditable)

  function usable(el) {
    if (el.tagName === "INPUT") return el.type !== "hidden"
    if (/^(BUTTON|SELECT|TEXTAREA|SUMMARY)$/.test(el.tagName) || (el.tagName === "A" && el.href) || ROLES.has(el.getAttribute("role")) || isTyped(el)) return true
    // What looks like it can be clicked, as many pages make their buttons
    return (el.onclick || style(el).cursor === "pointer") && el.parentElement && style(el.parentElement).cursor !== "pointer" && !el.querySelector("a[href], button, input, select, textarea, [role=button], [role=link]")
  }

  function described(el) {
    const is = `[${number(el)}]`, called = JSON.stringify(name(el)), more = []
    const role = el.getAttribute("role"), type = el.type
    if (el.disabled || el.getAttribute("aria-disabled") === "true") more.push("disabled")
    for (const [key, word] of [["aria-expanded", "open"], ["aria-selected", "selected"], ["aria-checked", "checked"], ["aria-pressed", "pressed"]]) if (el.getAttribute(key) === "true") more.push(word)
    let what = role && ROLES.has(role) ? role : "button"
    if (el.tagName === "SELECT") {
      what = "list"
      const all = [...el.options].map((o) => clean(o.text, 60))
      more.push(`chosen: ${[...el.selectedOptions].map((o) => clean(o.text, 60)).join(", ") || "nothing"}`, `of: ${all.slice(0, 30).join(" / ")}${all.length > 30 ? ` and ${all.length - 30} more` : ""}`)
    } else if (type === "checkbox" || type === "radio") {
      what = type
      more.push(el.checked ? "on" : "off")
    } else if (type === "file") {
      what = "field for files"
      more.push(el.files.length ? `has ${[...el.files].map((f) => f.name).join(", ")}` : "empty")
    } else if (isTyped(el)) {
      what = isPassword(el) ? "password field" : "field"
      const value = el.isContentEditable ? el.innerText : el.value
      more.push(secret(el) ? (value ? "filled in" : "empty") : value ? `contains ${JSON.stringify(clean(value, 500))}` : "empty")
      if (el.required) more.push("required")
      if (el.validationMessage && value) more.push(clean(el.validationMessage))
    } else if (el.tagName === "A" && !role) {
      what = "link"
      const to = el.protocol.startsWith("http") ? (el.origin === location.origin ? el.pathname + el.search : el.origin + el.pathname) : el.protocol
      more.push(`to ${clean(to, 120)}`)
    } else if (el.tagName === "INPUT") return `${is} button ${JSON.stringify(clean(el.value || el.alt || name(el)))}`
    return `${is} ${what} ${called}${more.length ? ` (${more.join(", ")})` : ""}`
  }

  function read() {
    if (document.querySelector('meta[name="application-name"][content="AI Studio"]')) return { studio: true }
    const lines = []
    let line = "", left = 200_000
    const end = () => {
      if (line.trim()) lines.push(line.replace(/ {2,}/g, " ").trim())
      line = ""
    }
    const add = (said) => {
      if (left <= 0) return
      left -= said.length
      line += said
    }
    const walk = (node) => {
      if (left <= 0) return
      if (node.nodeType === Node.TEXT_NODE) {
        const said = node.data.replace(/[\s\u200b\u00ad]+/g, " ")
        if (said !== " " ? said && style(node.parentElement ?? document.body).visibility !== "hidden" : line) add(said)
        return
      }
      if (node.nodeType === Node.DOCUMENT_FRAGMENT_NODE) return node.childNodes.forEach(walk)
      if (node.nodeType !== Node.ELEMENT_NODE) return
      const el = node, tag = el.tagName
      if (SKIP.has(tag)) return
      if (tag === "INPUT" && el.type === "file") return add(` ${described(el)} `) // pages hide them behind a button
      if (!shown(el)) return
      if (tag === "BR" || tag === "HR") return end()
      const block = !/^(inline|contents|ruby)/.test(style(el).display)
      if (block) end()
      if (usable(el) && style(el).visibility !== "hidden") {
        add(` ${described(el)} `)
        // Something else to use can be inside, such as a button in a card that is a link
        if (!isField(el) && !isTyped(el)) for (const inner of el.querySelectorAll("button, a[href], input, select, textarea")) if (inner !== el && shown(inner) && inner.type !== "hidden") add(` ${described(inner)} `)
        if (block) end()
        return
      }
      if (/^H[1-6]$/.test(tag)) add(`${"#".repeat(Number(tag[1]))} `)
      else if (tag === "LI") add("- ")
      else if (tag === "DIALOG" || el.getAttribute("aria-modal") === "true") add("(a window over the page:) ")
      else if (tag === "IMG" || (tag === "svg" && el.getAttribute("aria-label"))) {
        const alt = clean(el.alt || el.getAttribute("aria-label"))
        if (alt) add(` (picture: ${alt}) `)
        return
      } else if (tag === "VIDEO") add(` (a video${el.paused ? "" : " that plays"}) `)
      if (tag === "svg") return
      if (el.shadowRoot) walk(el.shadowRoot)
      if (tag === "SLOT" && el.assignedNodes().length) el.assignedNodes().forEach(walk)
      else el.childNodes.forEach(walk)
      if (tag === "TD" || tag === "TH") add(" | ")
      if (block) end()
    }
    if (document.body) walk(document.body)
    end()
    return { title: clean(document.title), type: document.contentType, lines: lines.filter((l, i) => l !== lines[i - 1]), cut: left <= 0, y: Math.round(scrollY), height: Math.round(innerHeight), all: Math.round(document.scrollingElement?.scrollHeight ?? 0) }
  }

  // What is in the way at the middle of an element, if that isn't the element itself.
  function covered(n, x, y) {
    const el = get(n)
    let top = document.elementFromPoint(x, y)
    while (top?.shadowRoot?.elementFromPoint(x, y) && top.shadowRoot.elementFromPoint(x, y) !== top) top = top.shadowRoot.elementFromPoint(x, y)
    for (let up = top; up; up = up.parentNode ?? up.host) if (up === el) return ""
    if (!top || el.contains(top) || [...(el.labels ?? [])].some((l) => l.contains(top)) || top.contains(el)) return ""
    const window = top.closest?.("dialog, [role=dialog], [aria-modal=true]") ?? top
    return text(window) ? `${clean(text(window), 150)}` : `a ${top.tagName.toLowerCase()} element`
  }

  // Gets a field ready for text. Returns why not, if so.
  function prepare(n, replace) {
    const el = get(n)
    if (isPassword(el) || secret(el)) return "secret"
    if (!isTyped(el)) return "other"
    if (el.disabled || el.readOnly) return "locked"
    el.focus()
    if (/^(date|time|datetime-local|month|week|color|range)$/.test(el.type)) return "set"
    if (el.isContentEditable) {
      const range = document.createRange()
      range.selectNodeContents(el)
      if (!replace) range.collapse(false)
      const now = getSelection()
      now.removeAllRanges()
      now.addRange(range)
    } else if (replace) el.select()
    else if (/^(text|search|url|tel)$/.test(el.type) || el.tagName === "TEXTAREA") el.setSelectionRange(el.value.length, el.value.length)
    return ""
  }

  const changed = (el) => ["input", "change"].forEach((kind) => el.dispatchEvent(new Event(kind, { bubbles: true, composed: true })))
  function set(n, value) {
    const el = get(n)
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, value)
    changed(el)
    return el.value === value
  }
  function choose(n, wanted) {
    const el = get(n)
    if (el.tagName !== "SELECT") return { no: true }
    const same = (a, b) => clean(a).toLowerCase() === clean(b).toLowerCase()
    const chosen = wanted.map((w) => [...el.options].find((o) => same(o.text, w) || o.value === w))
    if (chosen.some((o) => !o)) return { missing: wanted.filter((_, i) => !chosen[i]) }
    for (const o of el.options) o.selected = chosen.includes(o)
    changed(el)
    return {}
  }

  // Has the browser download what a link or a picture leads to, or the page itself.
  function download(n) {
    const el = n ? get(n) : null
    const from = el ? el.closest("a[href]")?.href ?? el.querySelector?.("a[href]")?.href ?? el.currentSrc ?? el.src : location.href
    if (!/^(https?|blob|data):/.test(from ?? "")) return false
    const a = document.createElement("a")
    a.href = from
    a.download = ""
    a.click()
    return true
  }

  // For a picture: what a page shows in such fields, as "show password" does, becomes dots for a moment.
  function dots(on) {
    for (const el of document.querySelectorAll("input")) {
      if (on && secret(el) && el.value) el.style.setProperty("-webkit-text-security", "disc", "important")
      else if (!on && secrets.has(el)) el.style.removeProperty("-webkit-text-security")
    }
  }

  globalThis.aiStudio = {
    read,
    dots,
    get,
    covered,
    prepare,
    set,
    choose,
    download,
    kind: (n) => (get(n) ? (get(n).tagName === "INPUT" && get(n).type === "file" ? "file" : isTyped(get(n)) ? "typed" : "other") : "gone"),
    has: (words) => clean(document.body?.innerText, 1e7).toLowerCase().includes(clean(words).toLowerCase()),
    state: () => `${document.readyState} ${performance.getEntriesByType("resource").length} ${location.href}`,
    // Whether this is the tab that people see, and whether it is AI Studio itself
    look: () => ({ shown: document.visibilityState === "visible", studio: !!document.querySelector('meta[name="application-name"][content="AI Studio"]'), width: innerWidth, height: innerHeight }),
  }
})()
