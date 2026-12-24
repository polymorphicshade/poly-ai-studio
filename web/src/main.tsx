import { ThemeProvider } from "next-themes"
import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { App } from "./app"
import { Dialogs } from "./components/dialogs"
import { Toaster } from "./components/ui/sonner"
import { TooltipProvider } from "./components/ui/tooltip"
import "./index.css"

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider attribute="class" defaultTheme="dark" storageKey="ai-studio.theme" disableTransitionOnChange>
      <TooltipProvider delayDuration={400}>
        <App />
        <Dialogs />
        <Toaster position="top-right" offset={64} richColors closeButton />
      </TooltipProvider>
    </ThemeProvider>
  </StrictMode>,
)
