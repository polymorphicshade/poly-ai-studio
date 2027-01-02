import "@xterm/xterm/css/xterm.css"
import { FitAddon } from "@xterm/addon-fit"
import { Terminal as Xterm } from "@xterm/xterm"
import { Loader2 } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { copyText } from "@/components/common"
import { useVisible } from "@/lib/hooks"
import { clipboardText, terminalUrl } from "./api"

const THEME = {
  background: "#0f1417", foreground: "#e3e8ea", cursor: "#5fd0c5", selectionBackground: "#35565a",
  black: "#1c2327", red: "#f07178", green: "#7fd88f", yellow: "#f0c674", blue: "#6cb6ff", magenta: "#d2a8ff", cyan: "#5fd0c5", white: "#cfd6d9",
  brightBlack: "#6b7780", brightRed: "#ff9b9f", brightGreen: "#a4ecb0", brightYellow: "#ffdf9e", brightBlue: "#9dcfff", brightMagenta: "#e4c8ff", brightCyan: "#8ee9df", brightWhite: "#ffffff",
}
const GONE = 4404

/** A window onto the terminal of an instance. It goes on without one, so the connection is only there while it can be seen. */
export function Terminal({ id }: { id: string }) {
  const box = useRef<HTMLDivElement>(null)
  const visible = useVisible()
  const [connected, setConnected] = useState(false)

  useEffect(() => {
    if (!visible || !box.current) return
    const phone = matchMedia("(pointer: coarse)").matches
    const term = new Xterm({ theme: THEME, fontSize: phone ? 11 : 13, fontFamily: 'ui-monospace, "Cascadia Mono", "JetBrains Mono", Menlo, Consolas, monospace', scrollback: 0, macOptionClickForcesSelection: true })
    const fit = new FitAddon()
    term.loadAddon(fit)
    term.open(box.current)
    fit.fit()
    if (!phone) term.focus() // there, it would open the keyboard

    // A finger scrolls like the wheel does: tmux has what was said before.
    const area = box.current
    let last = 0
    const touch = (e: TouchEvent) => {
      const at = e.touches[0]
      if (e.touches.length !== 1) return
      if (e.type === "touchstart") last = at.clientY
      else if (Math.abs(last - at.clientY) >= 16) {
        e.preventDefault()
        area.querySelector(".xterm-screen")?.dispatchEvent(new WheelEvent("wheel", { deltaY: last - at.clientY, clientX: at.clientX, clientY: at.clientY, bubbles: true, cancelable: true }))
        last = at.clientY
      }
    }
    area.addEventListener("touchstart", touch, { passive: true })
    area.addEventListener("touchmove", touch, { passive: false })

    let socket: WebSocket | undefined
    let timer: ReturnType<typeof setTimeout>
    let failures = 0
    let closed = false
    const say = (data: string | Uint8Array<ArrayBuffer>) => socket?.readyState === WebSocket.OPEN && socket.send(data)

    const connect = () => {
      const mine = new WebSocket(terminalUrl(location, id, term.cols, term.rows))
      socket = mine
      mine.binaryType = "arraybuffer"
      mine.onopen = () => term.reset() // tmux draws everything again
      mine.onmessage = (e) => {
        failures = 0
        setConnected(true)
        term.write(new Uint8Array(e.data))
      }
      mine.onclose = (e) => {
        if (closed) return
        setConnected(false)
        // It is being started again, or the network was away.
        if (e.code !== GONE) timer = setTimeout(connect, Math.min(5000, 500 * 2 ** failures++))
      }
    }
    connect()

    const bytes = new TextEncoder()
    term.onData((data) => say(bytes.encode(data)))
    term.onBinary((data) => say(Uint8Array.from(data, (c) => c.charCodeAt(0)))) // old mouse reports
    term.onResize(({ cols, rows }) => say(JSON.stringify({ cols, rows })))
    term.parser.registerOscHandler(52, (data) => {
      const text = clipboardText(data)
      if (text) void copyText(text).then(() => term.focus(), () => {})
      return true
    })
    const watch = new ResizeObserver(() => box.current?.offsetWidth && fit.fit())
    watch.observe(box.current)
    return () => {
      closed = true
      clearTimeout(timer)
      watch.disconnect()
      area.removeEventListener("touchstart", touch)
      area.removeEventListener("touchmove", touch)
      socket?.close()
      term.dispose()
      setConnected(false)
    }
  }, [id, visible])

  return (
    <div className="relative min-h-0 flex-1 p-2" style={{ background: THEME.background }}>
      <div ref={box} className="size-full touch-none overflow-hidden" />
      {!connected && (
        <p role="status" className="bg-card absolute top-3 right-4 flex items-center gap-2 rounded-md border px-2.5 py-1 text-xs">
          <Loader2 className="size-3.5 animate-spin" /> Connecting to the terminal
        </p>
      )}
    </div>
  )
}
