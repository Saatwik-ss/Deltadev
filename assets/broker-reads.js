// Only idempotent FYERS reads use this queue. Broker writes never enter it.
const pools = {
  quote: "data",
  history: "data",
  depth: "data",
  options: "data",
  orders: "account",
  positions: "account",
  holdings: "account",
  instruments: "directory",
  search: "directory",
}
const labels = {
  upstox: "Upstox data",
  data: "Market data",
  account: "Account data",
  directory: "Instruments",
}
const deadlines = new Map(),
  pending = new Map()
let ticker
export let staleBefore = 0

function draw() {
  const box = document.getElementById("brokerRetry")
  const names = []
  for (const [pool, until] of deadlines) {
    const seconds = Math.ceil((until - Date.now()) / 1000)
    if (seconds > 0) names.push(labels[pool] + " retries in " + seconds + "s")
    else deadlines.delete(pool)
  }
  box.hidden = !names.length
  box.textContent = names.length ? "Request limit · " + names.join(" · ") : ""
  if (!names.length) {
    clearInterval(ticker)
    ticker = null
  }
}

export function cooldown(delays) {
  for (const [pool, delay] of Object.entries(delays || {})) {
    if (!labels[pool] || !(delay > 0) || !Number.isFinite(delay)) continue
    const now = Date.now()
    const until = now + delay * 1000
    const old = deadlines.get(pool) || 0
    if (until > old + 750) {
      deadlines.set(pool, until)
      if (pool === "data" || pool === "upstox") staleBefore = now
      window.dispatchEvent(new CustomEvent("brokerwait", { detail: pool }))
    }
  }
  if (!deadlines.size) return
  if (!ticker) ticker = setInterval(draw, 250)
  draw()
}

export function waiting(pool = "data") {
  return (
    (deadlines.get(pool) || 0) > Date.now() ||
    (pool !== "directory" && (deadlines.get("upstox") || 0) > Date.now())
  )
}

export async function brokerRead(path, fetchRead, active = () => true) {
  let pool = pools[path.split("?")[0]]
  if (pool && pool !== "directory" && document.body.dataset.broker === "Upstox")
    pool = "upstox"
  if (!pool) return fetchRead()
  let failures = 0
  while (active()) {
    if (waiting(pool)) {
      const ms = deadlines.get(pool) - Date.now()
      await new Promise((resolve) => setTimeout(resolve, Math.min(ms, 1000)))
      continue
    }
    if (!pending.has(path)) {
      pending.set(
        path,
        fetchRead().finally(() => pending.delete(path)),
      )
    }
    try {
      return await pending.get(path)
    } catch (e) {
      if (e.status !== 429) throw e
      const delay =
        Number.isFinite(e.retryAfter) && e.retryAfter > 0
          ? e.retryAfter
          : Math.min(120, 5 * 2 ** Math.min(failures++, 5))
      const blocked = labels[e.pool] ? e.pool : pool
      cooldown({ [blocked]: delay })
      if (blocked !== pool)
        await new Promise((resolve) => setTimeout(resolve, delay * 1000))
    }
  }
  throw new DOMException("View changed", "AbortError")
}
