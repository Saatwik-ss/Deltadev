const title = document.querySelector("h1")
const note = document.querySelector("p")
const retry = document.querySelector("button")
const original = [title.textContent, note.textContent]
let active

function display(state, heading, description) {
  document.body.dataset.state = state
  title.textContent = heading
  note.textContent = description
  retry.hidden = state !== "error"
}

async function launch() {
  active?.abort()
  const controller = active = new AbortController()
  const end = Date.now() + 120000
  display("loading", ...original)
  while (!controller.signal.aborted && Date.now() < end) {
    try {
      const deadline = AbortSignal.timeout(Math.max(1, Math.min(16000, end - Date.now())))
      const response = await fetch("/api/wake", {
        credentials: "omit", cache: "no-store", redirect: "error",
        signal: AbortSignal.any([controller.signal, deadline]),
      })
      if (response.ok && (await response.json()).ready === true && !controller.signal.aborted) {
        display("ready", "Terminal ready", "Opening DeltaDesk…")
        location.replace("https://deltadev-zwrd.onrender.com/")
        return
      }
    } catch {
      // A gateway timeout should leave the visitor on the launch page.
    }
    if (controller.signal.aborted) return
    display("loading", "Starting the server…", "Keep this tab open. DeltaDesk will open automatically when the server is ready.")
    await new Promise(resolve => setTimeout(resolve, Math.min(3500, end - Date.now())))
  }
  if (!controller.signal.aborted) {
    display("error", "Connection timed out", "DeltaDesk is taking longer than usual to start. Check your connection and try again.")
  }
}

retry.addEventListener("click", launch)
window.addEventListener("pagehide", () => active?.abort())
window.addEventListener("pageshow", event => { if (event.persisted) launch() })
launch()
