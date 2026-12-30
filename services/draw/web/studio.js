// Added to ExcaliDash's page. It is a file of its own because the page may only run scripts that are.

// Where Excalidraw's fonts are: here, not on the internet.
window.EXCALIDRAW_ASSET_PATH = location.origin + "/"

// Tells AI Studio, whose page this one is shown in, which drawing is open.
if (window.parent !== window) {
  const tell = () => window.parent.postMessage({ type: "ai-studio-draw", path: location.pathname }, "*")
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
