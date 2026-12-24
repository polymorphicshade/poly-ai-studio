"""What a browser gets instead of a page while it isn't signed in. Complete in itself: everything else needs the password."""

LOGIN_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI Studio</title>
<style>
  :root { color-scheme: dark; --bg: oklch(0.165 0.008 235); --card: oklch(0.2 0.009 235); --text: oklch(0.95 0.004 220); --border: oklch(0.36 0.012 235);
    --primary: oklch(0.72 0.11 185); --on-primary: oklch(0.17 0.02 200); --error: oklch(0.68 0.18 23) }
  .light { color-scheme: light; --bg: oklch(0.985 0.002 220); --card: oklch(1 0 0); --text: oklch(0.21 0.012 240); --border: oklch(0.87 0.01 220);
    --primary: oklch(0.51 0.095 187); --on-primary: oklch(0.99 0.005 187); --error: oklch(0.56 0.2 25) }
  * { box-sizing: border-box }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 1rem; background: var(--bg); color: var(--text); font: 14px/1.5 system-ui, sans-serif }
  form { width: 100%; max-width: 20rem; display: grid; gap: .75rem; padding: 1.5rem; background: var(--card); border: 1px solid var(--border); border-radius: .75rem }
  h1 { display: flex; align-items: center; gap: .6rem; margin: 0 0 .25rem; font-size: 1.1rem; font-weight: 600 }
  label { font-weight: 500 }
  input, button { width: 100%; height: 2.25rem; padding: 0 .75rem; border-radius: .5rem; font: inherit }
  input { border: 1px solid var(--border); background: transparent; color: inherit }
  button { border: 0; background: var(--primary); color: var(--on-primary); font-weight: 500; cursor: pointer }
  button:disabled { opacity: .6 }
  :focus-visible { outline: 3px solid color-mix(in oklch, var(--primary) 50%, transparent) }
  p { margin: 0; color: var(--error) }
  p:empty { display: none }
</style>
</head>
<body>
<form>
  <h1><svg width="28" height="28" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="#0f766e"/><path d="M8 20v-4M13 24V12M18 21V8M24 18v-5" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/></svg>AI Studio</h1>
  <label for="password">Password</label>
  <input id="password" type="password" autocomplete="current-password" required autofocus>
  <p role="alert"></p>
  <button>Sign in</button>
</form>
<script>
  try { if (localStorage.getItem("ai-studio.theme") === "light") document.documentElement.className = "light" } catch {}
  const form = document.querySelector("form"), input = form.querySelector("input"), button = form.querySelector("button"), error = form.querySelector("p")
  form.onsubmit = async (event) => {
    event.preventDefault()
    button.disabled = true
    error.textContent = ""
    try {
      const answer = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password: input.value }) })
      if (answer.ok) return location.reload()
      error.textContent = answer.status === 401 ? "That password is wrong." : "Something went wrong (" + answer.status + ")."
    } catch {
      error.textContent = "AI Studio can't be reached."
    }
    button.disabled = false
    input.select()
  }
</script>
</body>
</html>
"""
