import { cpSync, mkdirSync } from "node:fs"
import { createRequire } from "node:module"
import { dirname, resolve } from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig, type Plugin } from "vite"

const root = import.meta.dirname
const require = createRequire(import.meta.url)

/** The API documentation page (/docs, served by the gateway) works without internet, so it needs its own Swagger UI. */
function swaggerUi(): Plugin {
  return {
    name: "swagger-ui",
    apply: "build",
    closeBundle() {
      const from = dirname(require.resolve("swagger-ui-dist/package.json"))
      const to = resolve(root, "dist/swagger")
      mkdirSync(to, { recursive: true })
      for (const file of ["swagger-ui.css", "swagger-ui-bundle.js", "LICENSE"]) cpSync(resolve(from, file), resolve(to, file))
    },
  }
}

// `npm run dev` shows the web UI with live reload and passes API requests on to a running gateway.
const gateway = process.env.GATEWAY_URL ?? "http://127.0.0.1:8080"

export default defineConfig({
  root: resolve(root, "web"),
  plugins: [react(), tailwindcss(), swaggerUi()],
  resolve: {
    alias: { "@": resolve(root, "web/src"), "@services": resolve(root, "services") },
  },
  build: { outDir: resolve(root, "dist"), emptyOutDir: true, chunkSizeWarningLimit: 900 },
  server: {
    fs: { allow: [root] },
    proxy: Object.fromEntries(["/api", "/v1", "/docs", "/openapi.json", "/swagger"].map((path) => [path, { target: gateway, ws: path === "/api" }])),
  },
})
