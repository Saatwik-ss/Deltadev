// One same-origin read-only connection per signed-in terminal.
let scope, market, research, socket, retry, watchdog, subscribeTimer
let symbols = [],
  attempts = 0,
  stopped = false,
  lastWatch = ""

function notify(frame) {
  market?.(frame)
  research?.(frame)
}

function watch() {
  if (socket?.readyState !== WebSocket.OPEN) return
  const request = JSON.stringify({
    type: "watch",
    scope,
    symbols,
    research: !!research,
  })
  if (request !== lastWatch) {
    socket.send(request)
    lastWatch = request
  }
}

function alive(ws) {
  clearTimeout(watchdog)
  watchdog = setTimeout(() => {
    if (socket === ws) ws.close(4000, "Heartbeat timeout")
  }, 25000)
}

function open() {
  if (stopped || socket || !scope) return
  clearTimeout(retry)
  const url = new URL("/ws/terminal", location.origin)
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:"
  const ws = (socket = new WebSocket(url))
  alive(ws)
  ws.onopen = () => {
    if (socket !== ws) return
    lastWatch = ""
    watch()
  }
  ws.onmessage = (event) => {
    if (socket !== ws) return
    let message
    try {
      message = JSON.parse(event.data)
    } catch {
      ws.close(4000)
      return
    }
    if (!["heartbeat", "ticks", "warning", "report"].includes(message.type))
      return
    if (message.type === "heartbeat") {
      attempts = 0
      alive(ws)
    }
    notify(message)
  }
  ws.onclose = async ({ code }) => {
    if (socket !== ws) return
    socket = null
    clearTimeout(watchdog)
    if (stopped) return
    if (code === 4401) return expired()
    if (code === 4400) {
      stopped = true
      notify({
        type: "offline",
        message: "Subscription rejected. Reload the terminal.",
      })
      return
    }
    notify({
      type: "offline",
      message:
        code === 4429
          ? "Socket limit reached. Retrying shortly."
          : "WebSocket disconnected. Reconnecting…",
    })
    // A rejected upgrade exposes no HTTP status to the browser.
    if (code === 1006) {
      try {
        const status = await fetch("/api/status", {
          cache: "no-store",
          signal: AbortSignal.timeout(4000),
        })
        if (status.ok && (await status.json()).journalScope !== scope)
          return expired()
      } catch {
        /* The server may still be restarting. */
      }
    }
    if (!stopped && !socket) {
      const delay =
        code === 4429 ? 15000 : Math.min(15000, 1000 * 2 ** attempts++)
      retry = setTimeout(open, delay + Math.random() * 250)
    }
  }
}

function expired() {
  stopped = true
  clearTimeout(retry)
  notify({
    type: "expired",
    message: "Broker session ended. Reconnect to continue.",
  })
}

export function connectTerminal(user, listener) {
  scope = user.journalScope
  market = listener
  open()
}

export function watchMarket(names) {
  symbols = [...new Set(names)].slice(0, 21)
  clearTimeout(subscribeTimer)
  subscribeTimer = setTimeout(watch, 200)
}

export function watchResearch(listener) {
  research = listener
  watch()
}

export function requestReport() {
  if (socket?.readyState === WebSocket.OPEN && research) {
    socket.send(JSON.stringify({ type: "refresh" }))
    return true
  }
  open()
  return false
}

window.addEventListener("pagehide", () => {
  clearTimeout(retry)
  clearTimeout(watchdog)
  const ws = socket
  socket = null
  ws?.close()
})
window.addEventListener("pageshow", (event) => {
  if (event.persisted) open()
})
window.addEventListener("online", open)
