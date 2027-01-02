// Added to n8n's page: tells AI Studio, whose page this one is shown in, which workflow is open.
if (window.parent !== window) {
  const tell = () => window.parent.postMessage({ type: "ai-studio-n8n", path: location.pathname }, "*")
  for (const name of ["pushState", "replaceState"]) {
    const change = history[name]
    history[name] = function (...given) {
      change.apply(this, given)
      tell()
    }
  }
  addEventListener("popstate", tell)
  addEventListener("DOMContentLoaded", tell)
}
