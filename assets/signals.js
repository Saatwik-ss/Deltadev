// The browser can request a read-only update. Decisions, prices and outcomes are server-owned.
import {
  $,
  esc,
  fmt,
  pct,
  grid,
  metric,
  csv,
  options,
  status,
  graph,
  resetPlots,
} from "./research-ui.js"

import { watchResearch, requestReport } from "./stream.js"

let context,
  daily,
  report,
  paused = false,
  changed = 0,
  expiry,
  error = "",
  lastDaily = 0,
  dailyWarning = ""
let receivedAt = 0,
  busy = false,
  waiting,
  paint,
  liveTicks = {}
const provider = () => context?.user.broker || "FYERS"
const lastKnown = new Map()
function lastPrice(symbol) {
  const tick = lastKnown.get(symbol)
  return tick
    ? priceText(tick.price) + ' <small class="stalePrice">Stale</small>'
    : "—"
}
const clock = (t) =>
  t
    ? new Date(t * 1000).toLocaleTimeString("en-GB", {
        timeZone: "Asia/Kolkata",
      })
    : "—"
const currentTime = () =>
  report
    ? (report.priceAt ?? report.asOf) +
      Math.max(0, Math.floor((Date.now() - receivedAt) / 1000))
    : 0
const name = (s) => context.title(s)
const show = () => document.querySelector('[data-tool="signals"]').click()
const priceText = (n) => (n == null ? "—" : fmt(n, 2))
const livePanel = () => $("signalBoard") && !$("research").hidden
const tag = (s) =>
  '<b class="' +
  (s === "Up" ? "up" : s === "Down" ? "down" : "muted") +
  '">' +
  esc(s) +
  "</b>"
const active = () => !paused && !error && report?.marketOpen

function latest(index) {
  const t = currentTime()
  if (
    !active() ||
    !index.tick ||
    t - index.tick.stamp > 10 ||
    index.tick.stamp > t
  )
    return null
  return report.calls.find(
    (r) =>
      r.symbol === index.symbol && r.minute === t - (t % 60) && r.target > t,
  )
}

export function startMonitor(ctx, dailyUpdate) {
  context = ctx
  daily = dailyUpdate
  if (!ctx.user.connected) return
  if (!paused) watchResearch(onUpdate)
  renderStrip()
}

function syncDaily() {
  if (Date.now() - lastDaily < 300000) return
  lastDaily = Date.now()
  daily()
    .then(() => {
      dailyWarning = ""
    })
    .catch(() => {
      dailyWarning =
        "Daily forecast sync unavailable. Retrying in five minutes."
    })
}

function complete() {
  busy = false
  clearTimeout(waiting)
  if (livePanel()) $("compute").disabled = paused
}

function onUpdate({ type, data, message, asOf }) {
  if (paused) return
  if (type === "offline" || type === "expired" || type === "warning") {
    error = message || data.message
    liveTicks = {}
    if (type === "expired") {
      lastKnown.clear()
      paused = true
      report = null
      watchResearch(null)
    }
    complete()
    render()
    return
  }
  if (type === "ticks") {
    for (const [symbol, q] of Object.entries(data)) {
      if (!["NSE:NIFTY50-INDEX", "NSE:NIFTYBANK-INDEX"].includes(symbol))
        continue
      if (!(q.price > 0) || !(q.stamp <= asOf) || asOf - q.stamp > 10) continue
      if (!liveTicks[symbol] || liveTicks[symbol].stamp <= q.stamp) {
        liveTicks[symbol] = q
        lastKnown.set(symbol, q)
      }
    }
  }
  if (type === "report") {
    report = data
    error = ""
    complete()
    syncDaily()
  }
  if (!report) return
  if (type === "heartbeat") {
    report.feed = data.feed
    report.marketOpen = data.marketOpen
    if (!data.marketOpen) liveTicks = {}
  }
  report.priceAt = asOf
  receivedAt = Date.now()
  for (const item of report.indices) {
    const q = liveTicks[item.symbol]
    if (q && q.stamp >= (item.tick?.stamp ?? 0)) item.tick = q
    if (
      item.tick &&
      item.tick.price > 0 &&
      item.tick.stamp <= asOf &&
      item.tick.stamp >= (lastKnown.get(item.symbol)?.stamp ?? 0)
    )
      lastKnown.set(item.symbol, item.tick)
    if (
      !report.marketOpen ||
      (item.tick &&
        (asOf - item.tick.stamp > 10 ||
          item.tick.stamp > asOf ||
          !(item.tick.price > 0)))
    )
      item.tick = null
  }
  if (type === "ticks" && report.indices.some((i) => i.tick))
    report.feed = "Streaming"
  expireQuote()
  if (type === "report") render()
  else if (!paint && !$("research").hidden) {
    paint = requestAnimationFrame(() => {
      paint = 0
      renderStrip()
      if (report && livePanel() && $("signalsNow")) renderPrices()
    })
  }
}

export function syncMonitor() {
  if (!context?.user.connected || busy || paused) return
  if (!requestReport()) {
    error = "Waiting for the WebSocket. Start DeltaDesk with the ASGI launcher."
    render()
    return
  }
  busy = true
  if (livePanel()) $("compute").disabled = true
  waiting = setTimeout(() => {
    error = "Report delayed. Waiting for a fresh update."
    complete()
    render()
  }, 15000)
}

// Invalidate marks at the ten-second age limit even if the next request stalls.
function expireQuote() {
  clearTimeout(expiry)
  if (!active()) return
  const left = report.indices
    .map((i) => i.tick?.stamp + 11 - currentTime())
    .filter((t) => t > 0)
  if (left.length)
    expiry = setTimeout(
      () => {
        render()
        expireQuote()
      },
      Math.min(...left) * 1000,
    )
}

function renderStrip() {
  const strip = $("liveStrip")
  strip.hidden = !context.user.connected
  if (strip.hidden) return
  strip.innerHTML =
    '<button id="toSignals">Live signals</button>' +
    (report?.indices || [])
      .map((i) => {
        const call = latest(i)
        return (
          "<span>" +
          esc(name(i.symbol)) +
          " " +
          (active() &&
          i.tick &&
          i.tick.stamp <= currentTime() &&
          currentTime() - i.tick.stamp <= 10
            ? priceText(i.tick.price)
            : lastPrice(i.symbol)) +
          " " +
          (call ? tag(call.direction) : "") +
          "</span>"
        )
      })
      .join("") +
    '<span class="monitorState">' +
    esc(error || (paused ? "Paused" : report?.feed || "Connecting…")) +
    "</span>"
  $("toSignals").onclick = show
}
export function refreshJournal() {
  const box = $("indexJournal")
  if (!box || !context.user.connected) return
  const scored = report?.indices.reduce((n, i) => n + i.stats.scored, 0) || 0
  const hits = report?.indices.reduce((n, i) => n + i.stats.hits, 0) || 0
  box.innerHTML =
    '<div class="actions"><button type="button" id="goLive">Index forecasts &amp; broker fills</button><span>' +
    esc(
      report
        ? hits +
            " / " +
            scored +
            " hits over 30 days · " +
            report.trades.rows.length +
            " fills today"
        : error || "Connecting…",
    ) +
    "</span></div><p>" +
    esc(
      dailyWarning ||
        "Daily forecasts and terminal paper trades are tracked separately below.",
    ) +
    "</p>"
  $("goLive").onclick = show
}

const filtered = (value) =>
  !$("signalFilter").value || value.symbol === $("signalFilter").value

function renderPrices() {
  const indices = report.indices.filter(filtered)
  $("provenance").textContent =
    provider() +
    " · " +
    clock(report.priceAt ?? report.asOf) +
    " IST · " +
    report.feed
  const blocks = indices.map((index) => {
    const signal = latest(index),
      q = index.tick,
      s = index.stats
    const age = q ? currentTime() - q.stamp : null
    const fresh = active() && age != null && age >= 0 && age <= 10
    const state = !active()
      ? paused
        ? "Paused"
        : error
          ? "Feed unavailable"
          : "Market closed"
      : !fresh
        ? "Waiting for a fresh tick"
        : index.status === "Recorded"
          ? "Waiting for the next decision"
          : index.status
    return (
      '<article><div class="row"><h2>' +
      esc(name(index.symbol)) +
      '</h2><div class="spacer"></div><strong>' +
      (fresh ? priceText(q.price) : lastPrice(index.symbol)) +
      "</strong></div>" +
      '<div class="signalNow">' +
      (signal
        ? tag(signal.direction) +
          "<span>" +
          fmt(signal.forecast * 10000) +
          " bp · until " +
          clock(signal.target) +
          "</span>"
        : "<span>" + esc(state) + "</span>") +
      "</div>" +
      "<p>" +
      esc(
        signal
          ? signal.regime +
              " · " +
              (signal.direction === "Flat"
                ? ""
                : "Open " +
                  fmt(
                    (q.price - signal.entry) *
                      (signal.direction === "Up" ? 1 : -1),
                  ) +
                  " pts · ")
          : "",
      ) +
      (fresh
        ? "Exchange " + clock(q.stamp) + " IST"
        : lastKnown.has(index.symbol)
          ? "Last exchange " + clock(lastKnown.get(index.symbol).stamp) + " IST"
          : "No current mark") +
      "</p>" +
      metric(
        ["Hits / scored", s.hits + " / " + s.scored],
        ["Accuracy", pct(s.accuracy)],
        ["Open", s.pending],
        ["Paper pts", fmt(s.points), s.points],
      ) +
      "</article>"
    )
  })
  $("signalsNow").innerHTML = blocks.join("")
  context.exportLive(
    { source: provider(), ...report },
    report.calls.filter(filtered),
  )
}

function render() {
  renderStrip()
  refreshJournal()
  if (!livePanel()) return
  $("pauseMonitor").textContent = paused
    ? "Resume monitoring"
    : "Pause monitoring"
  $("provenance").textContent = report
    ? provider() + " · " + clock(report.asOf) + " IST · " + report.feed
    : provider() + " · Read only"
  status(
    error ||
      (paused
        ? "Paused. No new predictions from this tab."
        : !report
          ? "Connecting to the broker…"
          : dailyWarning),
    !!error,
  )
  const board = $("signalBoard")
  if (!report) {
    changed = 0
    board.replaceChildren()
    for (const id of ["snapshot", "reportCsv", "fillsExport"]) {
      $(id).disabled = true
      $(id).onclick = null
    }
    return
  }
  const calls = report.calls.filter(filtered)
  const tableRows = calls.map((r) => [
    esc(name(r.symbol)),
    esc(context.iso(r.issued * 1000).slice(0, 10)),
    clock(r.issued),
    clock(r.target),
    tag(r.direction),
    fmt(r.forecast * 10000),
    priceText(r.entry),
    priceText(r.close),
    pct(r.actual),
    priceText(r.points),
    esc(r.state),
  ])
  const oldScroll = [...board.querySelectorAll(".grid")].map((g) => [
    g.scrollLeft,
    g.scrollTop,
  ])
  const book = report.trades
  const scored = calls.filter((x) => x.correct != null).reverse()
  const key = JSON.stringify([
    scored.map((r) => [r.symbol, r.minute, r.correct]),
    tableRows,
    book,
  ])
  const update = key !== changed
  if (update) {
    resetPlots()
    board.innerHTML =
      '<div id="signalsNow"></div><p>30-day stats · One virtual index unit per direction call. Flat calls have no position. Overlapping trades can be open together.</p>' +
      (scored.length > 1
        ? '<h2>Accuracy · recent scored calls</h2><figure id="hitHistory"></figure>'
        : "") +
      "<h2>Forecasts and paper outcomes</h2><p>Latest 120 decisions across both indices. Targets use completed broker candles.</p>" +
      grid(
        [
          "Index",
          "IST date",
          "Issued",
          "Target",
          "Call",
          "Est. bp",
          "Entry",
          "Close",
          "Move",
          "Paper pts",
          "Status",
        ],
        tableRows,
        true,
      ) +
      "<h2>" +
      provider() +
      " executions · today</h2><p>" +
      esc(book.error || "Read at " + clock(book.asOf) + " IST") +
      (book.skipped
        ? " · " + book.skipped + " incomplete records skipped"
        : "") +
      " · FIFO by contract and product. Signal context is time-based. It does not attribute a fill to a forecast.</p>" +
      (book.rows.length
        ? grid(
            [
              "Time IST",
              "Instrument",
              "Product",
              "Side",
              "Qty",
              "Fill",
              "Slip bp",
              "Closed",
              "Net today",
              "Gross P&L",
              "Index call",
              "Issued",
            ],
            [...book.rows]
              .reverse()
              .map((r) => [
                clock(r.time),
                r.symbol,
                r.product,
                r.side === 1 ? "Buy" : "Sell",
                r.qty,
                fmt(r.price),
                fmt(r.slippageBp),
                r.matchedQty,
                r.balance,
                priceText(r.realized),
                r.context,
                clock(r.signalTime),
              ]),
          )
        : "<p>" +
          (book.asOf
            ? "No executions in the last successful trade book."
            : "No confirmed execution data.") +
          "</p>")
    changed = key
    if (scored.length > 1) {
      let n = 0
      graph(
        "hitHistory",
        scored.map((r) => clock(r.issued)),
        [
          [
            "Hit rate",
            scored.map((r, i) => (n += Number(r.correct)) / (i + 1)),
          ],
        ],
        pct,
        140,
      )
    }
    board.querySelectorAll(".grid").forEach((g, i) => {
      if (oldScroll[i]) g.scrollTo(...oldScroll[i])
    })
  }
  renderPrices()
  $("fillsExport").disabled = !book.rows.length
  $("fillsExport").onclick = () => csv(provider().toLowerCase()+"-executions", book.rows)
}

export function showSignals(ctx, exportsFor) {
  changed = 0
  if (!ctx.user.connected) {
    $("provenance").textContent = "NIFTY 50 · BANK NIFTY · Live"
    $("compute").disabled = true
    $("inputs").innerHTML =
      "<p>Connect a broker to monitor both indices. This view never uses simulated prices.</p>"
    $("output").innerHTML =
      "<h2>Waiting for a broker</h2><p>" +
      esc(
        ctx.user.configured || ctx.user.upstox || ctx.user.upstoxAnalytics
          ? "Sign in through the terminal to receive exchange ticks and reconcile today’s executions."
          : "This deployment has no broker app configured. Set up the broker connection in the README before signing in.",
      ) +
      '</p><button id="signalLogin" type="button">Connection settings</button><h2>What the monitor records</h2>' +
      grid(
        ["Index", "Horizon", "Execution"],
        [
          ["NIFTY 50", "5 minutes", "Paper only"],
          ["BANK NIFTY", "5 minutes", "Paper only"],
        ],
      )
    $("signalLogin").onclick = () => $("settings").click()
    return
  }
  context.exportLive = exportsFor
  $("inputs").innerHTML =
    '<label>Index<select id="signalFilter">' +
    options([
      ["", "Both indices"],
      ["NSE:NIFTY50-INDEX", "NIFTY 50"],
      ["NSE:NIFTYBANK-INDEX", "BANK NIFTY"],
    ]) +
    "</select></label>"
  $("labNotes").innerHTML =
    '<button id="pauseMonitor" type="button">Pause monitoring</button><button id="fillsExport" disabled type="button">Export fills CSV</button>' +
    "<p>One decision per minute from 09:36 to 15:25 IST, after warm-up. Calls below one basis point in magnitude are flat. A stale tick blocks a new call.</p>" +
    "<p>Prices and open paper points update as broker ticks arrive over WebSocket. The recorded forecast stays fixed until settlement. No orders are submitted.</p>" +
    "<p>Fill slippage uses the reviewed limit for known DeltaDesk orders. Gross P&amp;L excludes costs and overnight holdings.</p>"
  $("output").innerHTML = '<div id="signalBoard"></div>'
  $("compute").disabled = paused || busy
  $("signalFilter").onchange = () => {
    changed = 0
    render()
  }
  $("pauseMonitor").onclick = () => {
    paused = !paused
    clearTimeout(expiry)
    complete()
    liveTicks = {}
    error = paused ? "" : "Waiting for a fresh report…"
    watchResearch(paused ? null : onUpdate)
    render()
  }
  render()
}
