import "./icons.js"
import { chart } from "./chart.js"
import { positions } from "./paper.js"
import * as demo from "./demo.js"
import { openLab, recordFill } from "./research.js"
import { connectTerminal, watchMarket } from "./stream.js"
import { brokerRead, cooldown, waiting, staleBefore } from "./broker-reads.js"

const $ = (id) => document.getElementById(id)
const csrf = document.querySelector("[name=csrfmiddlewaretoken]").value
const fmt = (n) =>
  n == null
    ? "—"
    : Number(n).toLocaleString("en-IN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      })
const digits = (n) => (n == null ? "—" : Number(n).toLocaleString("en-IN"))
const signed = (x) => (x == null ? "—" : (x > 0 ? "+" : "") + fmt(x))
const color = (n) => (n >= 0 ? "up" : "down")
const safe = (s) =>
  String(s ?? "—")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll('"', "&quot;")
const title = (s) =>
  s === "NSE:NIFTY50-INDEX"
    ? "NIFTY 50"
    : s === "NSE:NIFTYBANK-INDEX"
      ? "BANK NIFTY"
      : s
          .split(":")
          .at(-1)
          .replace(/-(EQ|A)$/, "")
const iso = (t) =>
  new Date(t + 19800000).toISOString().slice(0, 16).replace("T", " ")
const ist = (t) =>
  new Date(t).toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata" })
const money = (n) => "₹" + fmt(n)
let user = {},
  catalog = {},
  bySymbol = new Map(),
  extra = [],
  filtered = [],
  scope = "all",
  query = "",
  selected,
  prices = {},
  quotedAt = {},
  bars = [],
  timer,
  scrollTimer,
  renderRaf = 0,
  renderedKey = "",
  renderedRange = [-1, -1],
  mobileLimit = 60,
  lastQuoteAt = 0,
  quoteBusy = false,
  panelAt = 0,
  frame = "5m",
  tab = "depth",
  view = "market",
  cycle = 0,
  nonce = 0,
  historyAt = 0,
  local = [],
  account = false,
  armed = false,
  received = 0,
  mark = {},
  busy = false
const ROW_H = 60
const OVERSCAN = 8
const provider = () => user.broker || "FYERS"
const connected = () => user.connected === true
const live = () =>
  connected() && armed && Date.parse(user.armedUntil) > Date.now()
const optionIndex = () =>
  selected.symbol === "NSE:NIFTYBANK-INDEX" ||
  selected.symbol.startsWith("NSE:BANKNIFTY")
    ? "NSE:NIFTYBANK-INDEX"
    : "NSE:NIFTY50-INDEX"
function api(path, data, active) {
  if (data) return request(path, data)
  return brokerRead(path, () => request(path), active)
}
async function request(path, data) {
  const options = { cache: "no-store", credentials: "same-origin" }
  if (data)
    Object.assign(options, {
      method: "POST",
      headers: { "X-CSRFToken": csrf, "Content-Type": "application/json" },
      body: JSON.stringify(data),
    })
  const res = await fetch("/api/" + path, options)
  const isJSON = res.headers.get("content-type")?.includes("application/json")
  if (!isJSON && res.status !== 429)
    throw Error(
      "Server unavailable. Check your broker before repeating an order.",
    )
  const json = isJSON ? await res.json() : { error: "Request limit reached." }
  if (!res.ok) {
    const error = Error(json.error || "Request failed.")
    error.status = res.status
    error.pool = json.pool
    const retry = json.retryAfter || res.headers.get("Retry-After")
    error.retryAfter =
      Number(retry) || Math.ceil((Date.parse(retry) - Date.now()) / 1000)
    throw error
  }
  return json
}
function notice(msg = "") {
  $("alert").hidden = !msg
  $("alert").textContent = msg
}
function issue(e) {
  $("error").textContent = e.message || String(e)
}
function modal(caption, html) {
  $("title").textContent = caption
  $("body").innerHTML = html
  $("error").textContent = ""
  if (!$("dialog").open) $("dialog").showModal()
}
function close() {
  if (!busy) $("dialog").close()
}
$("close").onclick = close
$("dialog").oncancel = (e) => {
  if (busy) e.preventDefault()
}
$("dialog").onclose = () => {
  if (!$("dialog").open) $("body").replaceChildren()
}
function controls() {
  $("mode").textContent = live()
    ? "LIVE · Lock"
    : connected()
      ? "Paper trading"
      : "Demo · Paper"
  $("mode").classList.toggle("live", live())
  $("connect").textContent = connected()
    ? provider() + " · •" + user.suffix
    : "Connect broker"
  $("orderMode").textContent = live() ? "LIVE" : "PAPER"
  $("orderMode").classList.toggle("live", live())
  $("limit").disabled = !live()
  $("type").textContent = live() ? "Limit" : "Paper fill"
  $("review").textContent = live() ? "Review live order" : "Review paper order"
  $("explain").textContent =
    selected.kind === "INDEX"
      ? "Indices are view only. Choose a stock, future or option to trade."
      : live()
        ? "Real FYERS intraday order. Value excludes margin and fees."
        : "Simulated fill. No broker order is sent."
}
async function lock() {
  armed = false
  user.armedUntil = null
  controls()
  close()
  try {
    await api("disarm", {})
  } catch {
    notice("Trading locked here. Reload to check the server session.")
  }
}
function settings() {
  modal(
    connected() ? provider() + " account" : "Connect broker",
    $("account").innerHTML,
  )
  const select = $("brokerSelect")
  $("copyCallback").onclick = async () => {
    const field = $("upstoxCallback")
    field.select()
    try {
      await navigator.clipboard.writeText(field.value)
      $("copyCallback").textContent = "Copied"
    } catch {
      $("copyCallback").textContent = "URL selected · press Ctrl+C"
    }
  }
  $("brokerChoice").hidden = connected()
  select.value = connected()
    ? provider()
    : (user.upstox || user.upstoxAnalytics) && !user.configured
      ? "Upstox"
      : "FYERS"
  function describe() {
    const up = select.value === "Upstox"
    const analytics = up && user.upstoxAnalytics
    const connectedAnalytics = connected() && up && user.upstoxMode === "analytics"
    $("upstoxSetup").hidden = !up || connected()
    if ($("upstoxOauth")) $("upstoxOauth").hidden = !up || connected() || (analytics && !user.upstox)
    const available = up ? user.upstox : user.configured
    $("detailsText").textContent = connected()
      ? "Connected to " +
        provider() +
        (connectedAnalytics ? " Analytics" : "") +
        " •" +
        user.suffix +
        ". " +
        (connectedAnalytics
          ? "Market data and research only; orders stay simulated and account views are skipped. "
          : up
            ? "Read-only access and paper trading. "
            : "") +
        "Disconnect to switch brokers."
      : available
        ? "Sign in on " +
          select.value +
          ". " +
          (up
            ? "Live data, research and account reads only. Orders stay simulated."
            : "Your password and PIN stay with FYERS.")
        : analytics
          ? "Enter owner credentials and authenticator code below to connect read-only Upstox market data."
          : up
            ? "Set UPSTOX_ANALYTICS_TOKEN + OWNER_TOTP_SECRET (market data only), or UPSTOX_CLIENT_ID, UPSTOX_CLIENT_SECRET and UPSTOX_OWNER_ID on the server."
            : "Configure a FYERS app on the server to sign in."
    $("authBtn").hidden = up && !connected() && !user.upstox && analytics
    $("authBtn").disabled = !connected() && !available
    $("authBtn").textContent = connected()
      ? "Disconnect"
      : "Continue to " + select.value
  }
  select.onchange = describe
  describe()
  $("authBtn").onclick = async () => {
    try {
      if (connected()) {
        await api("logout", {})
        location.replace("/")
        return
      }
      const r = await api("login", { broker: select.value })
      location.assign(r.url)
    } catch (e) {
      issue(e)
    }
  }
  const p = user.policy
  $("toggle").textContent = live()
    ? "Lock live orders"
    : p
      ? "Review live limits"
      : "Live trading locked"
  $("toggle").disabled = !p
  $("toggle").onclick = () => {
    if (live()) {
      lock()
      return
    }
    modal(
      "Enable live orders",
      "<p>FYERS •" +
        safe(user.suffix) +
        " · Real orders for the next 10 minutes. Returning to paper does not cancel open orders.</p><p>Up to " +
        p.units +
        " units and ₹" +
        fmt(p.value) +
        " per order. " +
        p.orders +
        " submissions per day. Position loss guard ₹" +
        fmt(p.loss) +
        '. These controls cannot limit realized losses.</p><label>Type LIVE to enable<input id="phrase" autocomplete="off"></label><button id="arm" class="wide live">Enable live trading</button>',
    )
    $("arm").onclick = async () => {
      try {
        const r = await api("arm", { confirm: $("phrase").value })
        user.armedUntil = r.until
        armed = true
        account = true
        close()
        controls()
        choose(selected)
      } catch (e) {
        issue(e)
      }
    }
  }
  if ($("upstoxAnalytics"))
    $("upstoxAnalytics").onsubmit = async (e) => {
      e.preventDefault()
      const form = e.currentTarget
      try {
        await api("upstox-analytics", Object.fromEntries(new FormData(form)))
        location.replace("/")
      } catch (err) {
        form.reset()
        issue(err)
      }
    }
  if ($("setup"))
    $("setup").onsubmit = async (e) => {
      e.preventDefault()
      const form = e.currentTarget
      try {
        await api("setup", Object.fromEntries(new FormData(form)))
        location.replace("/")
      } catch (err) {
        form.reset()
        issue(err)
      }
    }
}
$("connect").onclick = $("settings").onclick = settings
$("mode").onclick = () => (live() ? lock() : settings())

function spark(points, c) {
  if (!points || points.length < 2) return ""
  const hi = Math.max(...points),
    lo = Math.min(...points)
  const d = points
    .map(
      (x, i) =>
        (i ? "L" : "M") +
        (i * 74) / (points.length - 1) +
        " " +
        (32 - (29 * (x - lo)) / (hi - lo || 1)),
    )
    .join(" ")
  return (
    '<svg viewBox="0 0 74 36" class="' +
    c +
    '" aria-hidden="true"><path d="' +
    d +
    '" stroke="currentColor" fill="none" stroke-width="1.5"/></svg>'
  )
}
function indexItem(s) {
  const item = {
    ...s,
    _title: title(s.symbol).toUpperCase(),
    _sym: s.symbol.toUpperCase(),
    _name: (s.name || "").toUpperCase(),
    _ticker: (s.ticker || "").toUpperCase(),
  }
  bySymbol.set(item.symbol, item)
  return item
}
function normalizeItems(items) {
  return items.map(indexItem)
}
function scopeItems() {
  return catalog[scope] || []
}
function applyFilter() {
  const base = scopeItems()
  const seen = new Set(base.map((x) => x.symbol))
  const combined = extra.filter((x) => !seen.has(x.symbol)).concat(base)
  const q = query.trim().toUpperCase()
  if (!q) {
    filtered = combined
  } else {
    const tokens = q.split(/\s+/).filter(Boolean)
    const scored = []
    for (const s of combined) {
      if (
        !tokens.every(
          (t) =>
            s._sym.includes(t) || s._name.includes(t) || s._ticker.includes(t),
        )
      )
        continue
      let rank = 4
      if (s._ticker === q || s._title === q) rank = 0
      else if (s._ticker.startsWith(q) || s._title.startsWith(q)) rank = 1
      else if (s._name.startsWith(q) || s._name.includes(" " + q)) rank = 2
      else if (s._sym.includes(":" + q)) rank = 3
      scored.push([rank, s])
    }
    scored.sort((a, b) => a[0] - b[0])
    filtered = scored.map((x) => x[1])
  }
  mobileLimit = 60
  $("count").textContent = q
    ? filtered.length.toLocaleString("en-IN") +
      " / " +
      base.length.toLocaleString("en-IN")
    : base.length.toLocaleString("en-IN")
  renderedKey = ""
  renderedRange = [-1, -1]
}
function rowMeta(s) {
  const tag =
    s.asset && s.asset !== "STOCK" && s.asset !== "CASH" ? " · " + s.asset : ""
  return s.venue + tag + (s.name ? " · " + s.name : "")
}
function renderRow(s) {
  const q = displayQuote(s.symbol),
    c = color(q?.pct)
  return (
    '<button type="button" data-symbol="' +
    safe(s.symbol) +
    '" title="' +
    safe(s.symbol + (s.name ? " — " + s.name : "")) +
    '" class="ticker' +
    (selected?.symbol === s.symbol ? " active" : "") +
    '"><span><b>' +
    safe(title(s.symbol)) +
    "</b><em>" +
    safe(rowMeta(s)) +
    "</em></span><span>" +
    spark(q?.spark, c) +
    "</span><span><b>" +
    fmt(q?.price) +
    '</b><em class="' +
    c +
    '">' +
    (q?.stale
      ? '<span class="stalePrice">Stale</span>'
      : q?.pct != null
        ? signed(q.pct) + "%"
        : "—") +
    "</em></span></button>"
  )
}
function patchVisibleQuotes() {
  const list = $("list")
  for (const btn of list.querySelectorAll("button.ticker")) {
    const sym = btn.dataset.symbol
    const q = displayQuote(sym),
      c = color(q?.pct)
    btn.classList.toggle("active", selected?.symbol === sym)
    const spans = btn.children
    if (spans.length < 3) continue
    spans[1].innerHTML = spark(q?.spark, c)
    spans[2].innerHTML =
      "<b>" +
      fmt(q?.price) +
      '</b><em class="' +
      c +
      '">' +
      (q?.stale
        ? '<span class="stalePrice">Stale</span>'
        : q?.pct != null
          ? signed(q.pct) + "%"
          : "—") +
      "</em>"
  }
}
function visibleRange() {
  const list = $("list")
  const total = filtered.length
  if (!total) return [0, 0, false]
  const horizontal = getComputedStyle(list).display === "flex"
  if (horizontal) return [0, Math.min(total, mobileLimit), true]
  const h = list.clientHeight || 600
  const visStart = Math.floor(list.scrollTop / ROW_H)
  const visCount = Math.ceil(h / ROW_H)
  return [
    Math.max(0, visStart - OVERSCAN),
    Math.min(total, visStart + visCount + OVERSCAN),
    false,
  ]
}
function makeSpacer(height) {
  const div = document.createElement("div")
  div.className = "vspacer"
  div.style.height = height + "px"
  return div
}
function renderWatch() {
  const list = $("list")
  const total = filtered.length
  if (!total) {
    renderedKey = ""
    renderedRange = [-1, -1]
    list.innerHTML = '<p class="emptyList">No matching instruments.</p>'
    return
  }
  const [start, end, horizontal] = visibleRange()
  const key = scope + "|" + query + "|" + total + "|" + (horizontal ? "h" : "v")
  if (
    key === renderedKey &&
    start === renderedRange[0] &&
    end === renderedRange[1]
  ) {
    patchVisibleQuotes()
    return
  }
  const focusedSym = document.activeElement?.closest?.("#list button.ticker")
    ?.dataset?.symbol
  renderedKey = key
  renderedRange = [start, end]
  const slice = filtered.slice(start, end)
  list.innerHTML = slice.map(renderRow).join("")
  if (!horizontal) {
    const top = start * ROW_H
    const bottom = (total - end) * ROW_H
    if (top) list.prepend(makeSpacer(top))
    if (bottom) list.append(makeSpacer(bottom))
  }
  if (focusedSym) {
    const match = list.querySelector(
      'button.ticker[data-symbol="' + CSS.escape(focusedSym) + '"]',
    )
    if (match && match !== document.activeElement)
      match.focus({ preventScroll: true })
  }
}
$("list").onclick = (e) => {
  const btn = e.target.closest("button.ticker")
  if (!btn) return
  const item = bySymbol.get(btn.dataset.symbol)
  if (item) choose(item)
}
$("list").onkeydown = (e) => {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return
  const btn = e.target.closest("button.ticker")
  if (!btn) return
  const idx = filtered.findIndex((x) => x.symbol === btn.dataset.symbol)
  if (idx < 0) return
  const nextIdx = e.key === "ArrowDown" ? idx + 1 : idx - 1
  if (nextIdx < 0 || nextIdx >= filtered.length) return
  e.preventDefault()
  const list = $("list")
  if (getComputedStyle(list).display !== "flex") {
    const top = nextIdx * ROW_H
    if (top < list.scrollTop) list.scrollTop = top
    else if (top + ROW_H > list.scrollTop + list.clientHeight)
      list.scrollTop = top + ROW_H - list.clientHeight
    renderWatch()
  }
  const nextSym = filtered[nextIdx].symbol
  list
    .querySelector('button.ticker[data-symbol="' + CSS.escape(nextSym) + '"]')
    ?.focus()
}
$("list").addEventListener(
  "scroll",
  () => {
    const list = $("list")
    if (
      getComputedStyle(list).display === "flex" &&
      mobileLimit < filtered.length &&
      list.scrollLeft + list.clientWidth >= list.scrollWidth - 220
    ) {
      mobileLimit += 60
    }
    if (!renderRaf)
      renderRaf = requestAnimationFrame(() => {
        renderRaf = 0
        renderWatch()
      })
    scheduleScrollQuotes(280)
  },
  { passive: true },
)
function update() {
  const q = displayQuote(selected.symbol)
  $("symbol").textContent = title(selected.symbol)
  $("contract").textContent = title(selected.symbol) + " · " + selected.venue
  $("venue").textContent = selected.venue
  $("spot").textContent = fmt(q?.price)
  $("spotStale").hidden = !q?.stale
  $("move").className = color(q?.change)
  $("move").textContent =
    q?.pct != null ? signed(q.change) + " (" + signed(q.pct) + "%)" : ""
  $("units").textContent =
    selected.lot > 1 ? "Lots × " + selected.lot : "Quantity"
  $("limit").step = selected.tick || 0.01
  if (!live() || !$("limit").value)
    $("limit").value =
      (live() ? prices[selected.symbol] : q)?.price?.toFixed(2) || ""
  $("stats").innerHTML = [
    ["Open", fmt(q?.open)],
    ["High", fmt(q?.high)],
    ["Low", fmt(q?.low)],
    ["Prev close", q && q.change != null ? fmt(q.price - q.change) : "—"],
    ["Volume", digits(q?.volume)],
    ["Tick", fmt(selected.tick)],
    ["Lot size", selected.lot || "—"],
  ]
    .map(([k, v]) => "<dt>" + k + "</dt><dd>" + v + "</dd>")
    .join("")
  $("stats").title = selected.name
  value()
}
function value() {
  const p = Number($("limit").value),
    n = Number($("quantity").value) * selected.lot
  $("value").textContent = p && n > 0 ? money(n * p) : "—"
  $("review").disabled =
    selected.kind === "INDEX" ||
    !p ||
    !displayQuote(selected.symbol)?.price ||
    !!displayQuote(selected.symbol)?.stale ||
    !$("quantity").checkValidity() ||
    !$("limit").checkValidity() ||
    !(received || (!live() && streamed(selected.symbol)))
}
$("quantity").oninput = $("limit").oninput = value
function side(buy) {
  $("buy").classList.toggle("selected", buy)
  $("sell").classList.toggle("selected", !buy)
  $("review").classList.toggle("selling", !buy)
}
$("buy").onclick = () => side(true)
$("sell").onclick = () => side(false)
function choose(s) {
  if (!s) return
  const item = s._sym ? s : indexItem(s)
  selected = item
  if (
    !scopeItems().some((x) => x.symbol === item.symbol) &&
    !extra.some((x) => x.symbol === item.symbol)
  ) {
    extra = [item, ...extra.slice(0, 19)]
    applyFilter()
  }
  $("limit").value = ""
  $("quantity").value = 1
  side(true)
  tab = "depth"
  $("expiry").value = ""
  bars = []
  received = quotedAt[item.symbol] || 0
  historyAt = 0
  $("levels").textContent = ""
  chart({ bars: [], daily: [] }, frame, true)
  controls()
  renderWatch()
  update()
  navigate("market")
}
async function find(q, segment) {
  if (!connected())
    return demo.instruments.filter(
      (s) =>
        s.symbol.startsWith(segment.slice(0, 3)) &&
        (s.symbol + " " + s.name).toUpperCase().includes(q.toUpperCase()) &&
        (segment === "NSE_FO" ? s.kind.length === 2 : s.kind.length !== 2),
    )
  return (await api("search?" + new URLSearchParams({ q, segment }))).results
}
function search() {
  modal(
    "Search instruments",
    '<div class="row"><select id="segment" aria-label="Exchange"><option value="NSE_CM">NSE</option><option value="BSE_CM">BSE</option><option value="NSE_FO">NSE F&O</option></select><input id="query" maxlength="60" placeholder="Name or symbol" autocomplete="off"></div><p>' +
      (connected()
        ? "Choose a symbol to add to your session watchlist."
        : "Demo samples only. Connect to search the full broker directory.") +
      '</p><div id="results"></div>',
  )
  const box = $("results")
  let delay
  function run() {
    const n = ++nonce
    clearTimeout(delay)
    box.textContent = "Searching…"
    const q = $("query").value,
      seg = $("segment").value
    delay = setTimeout(async () => {
      try {
        const list = await find(q, seg)
        if (n !== nonce || !box.isConnected) return
        box.innerHTML =
          list
            .map(
              (s, i) =>
                '<button data-result="' +
                i +
                '">' +
                safe(s.symbol) +
                "<span>" +
                safe(s.name) +
                "</span></button>",
            )
            .join("") || "<p>No matching instruments.</p>"
        box.onclick = (e) => {
          const b = e.target.closest("button")
          if (b) {
            close()
            choose(list[b.dataset.result])
          }
        }
      } catch (e) {
        box.textContent = e.message
      }
    }, 250)
  }
  $("query").oninput = $("segment").onchange = run
  $("query").focus()
  run()
}
$("search").onclick = search
$("filter").oninput = () => {
  query = $("filter").value
  applyFilter()
  $("list").scrollTop = 0
  renderWatch()
  scheduleScrollQuotes(240)
}
$("filter").onkeydown = (e) => {
  if (e.key === "Enter" && filtered.length) {
    e.preventDefault()
    choose(filtered[0])
  } else if (e.key === "ArrowDown" && filtered.length) {
    e.preventDefault()
    $("list").querySelector("button.ticker")?.focus()
  } else if (e.key === "Escape" && query) {
    e.preventDefault()
    $("filter").value = ""
    query = ""
    applyFilter()
    $("list").scrollTop = 0
    renderWatch()
    scheduleScrollQuotes(200)
  }
}
$("scopes").onclick = (e) => {
  const b = e.target.closest("button[data-scope]")
  if (b) switchScope(b.dataset.scope)
}
document.addEventListener("keydown", (e) => {
  if (
    view === "market" &&
    e.key === "/" &&
    e.target.tagName !== "INPUT" &&
    !$("dialog").open
  ) {
    e.preventDefault()
    $("filter").focus()
    $("filter").select()
  }
})
function table(head, rows) {
  return (
    "<table><thead><tr><th>" +
    head.join("</th><th>") +
    "</th></tr></thead><tbody>" +
    rows
      .map((row) => "<tr><td>" + row.join("</td><td>") + "</td></tr>")
      .join("") +
    "</tbody></table>"
  )
}
function showDepth(d) {
  const size = Math.max(d.bid.length, d.ask.length)
  $("levels").innerHTML = size
    ? table(
        ["Qty", "Bid", "Ask", "Qty"],
        Array.from({ length: size }, (_, i) => [
          digits(d.bid[i]?.[1]),
          '<span class="up">' + fmt(d.bid[i]?.[0]) + "</span>",
          '<span class="down">' + fmt(d.ask[i]?.[0]) + "</span>",
          digits(d.ask[i]?.[1]),
        ]),
      )
    : "<p>No market depth available.</p>"
  $("age").textContent = d.stamp
    ? ist(d.stamp * 1000) + " IST"
    : connected()
      ? ""
      : "Simulation"
}
function showChain(d) {
  const rows = new Map()
  for (const x of d.rows) {
    if (!rows.has(x.strike)) rows.set(x.strike, {})
    rows.get(x.strike)[x.side] = x
  }
  const select = $("expiry"),
    expiry = select.value
  if (!select.matches(":focus")) {
    select.replaceChildren(
      ...d.expiries.map(([id, name]) => new Option(name, id)),
    )
    if (d.expiries.some(([id]) => id === expiry)) select.value = expiry
  }
  const cell = (x) =>
    x
      ? '<button data-contract="' +
        safe(x.symbol) +
        '">' +
        fmt(x.price) +
        "</button>"
      : "—"
  const old = $("levels").scrollTop
  $("levels").innerHTML = table(
    ["Call OI", "Call", "Strike", "Put", "Put OI"],
    Array.from(rows.keys())
      .sort((a, b) => a - b)
      .map((k) => {
        const { CE, PE } = rows.get(k)
        return [digits(CE?.oi), cell(CE), k, cell(PE), digits(PE?.oi)]
      }),
  )
  $("levels").scrollTop = old
  $("age").textContent = ""
  $("levels").onclick = async (e) => {
    const sym = e.target.dataset.contract
    if (!sym) return
    try {
      const found = (await find(sym, "NSE_FO")).find((s) => s.symbol === sym)
      if (!found) throw Error("Contract unavailable.")
      choose(found)
    } catch (err) {
      notice(err.message)
    }
  }
}
// Socket marks drive charts and paper accounting. Manual order review retains
// its existing independent REST receipt and server-side quote checks.
const marks = new Map()
const lastMarks = new Map()
let markFrame = 0,
  chartDirty = false
function streamed(symbol) {
  const tick = marks.get(symbol)
  return tick && tick.until > Date.now() ? tick : null
}
function displayQuote(symbol) {
  const q = prices[symbol],
    tick = streamed(symbol)
  if (!tick) {
    if (!connected()) return q
    const t = quotedAt[symbol] || 0,
      last = lastMarks.get(symbol)
    if (last && last.seen >= t)
      return { ...q, ...last, change: null, pct: null, stale: true }
    return q && { ...q, stale: t <= staleBefore || Date.now() - t > 25000 }
  }
  const base = q?.change != null ? q.price - q.change : null
  const delta = base ? tick.price - base : null
  return {
    ...q,
    price: tick.price,
    change: delta,
    pct: base ? (delta / base) * 100 : null,
    spark: tick.spark,
    high: q?.high ? Math.max(tick.price, q.high) : null,
    low: q?.low ? Math.min(tick.price, q.low) : null,
  }
}
function markCandle(price, stamp) {
  const last = bars.at(-1)
  if (!price || !stamp) return
  const t = iso(stamp)
  const minute = Number(t.slice(11, 13)) * 60 + Number(t.slice(14))
  if (minute < 555 || minute >= 930) return
  const step = frame === "1h" ? 60 : parseInt(frame)
  const start = frame === "1D" ? 0 : minute - ((minute - 555) % step)
  const key =
    t.slice(0, 11) +
    String(Math.floor(start / 60)).padStart(2, "0") +
    ":" +
    String(start % 60).padStart(2, "0")
  if (!last || last[0] < key) {
    bars.push([key, price, price, price, price])
    if (bars.length > 600) bars.shift()
  } else if (
    last[0] === key ||
    (frame === "1D" && last[0].slice(0, 10) === t.slice(0, 10))
  ) {
    last[2] = Math.max(last[2], price)
    last[3] = Math.min(last[3], price)
    last[4] = price
  }
}
function drawMarks(redrawChart = false) {
  chartDirty ||= redrawChart
  if (markFrame || !selected || view === "research") return
  markFrame = requestAnimationFrame(() => {
    markFrame = 0
    if (view === "positions" && !account) ledger(cycle)
    if (view !== "market") return
    patchVisibleQuotes()
    update()
    const q = streamed(selected.symbol)
    if (q) {
      $("feed").textContent =
        provider() + " · WebSocket · Exchange " + ist(q.stamp * 1000) + " IST"
      if (chartDirty) chart({ bars, daily: bars }, frame)
      chartDirty = false
    } else if ($("feed").textContent.includes("WebSocket")) {
      $("feed").textContent =
        provider() + " · Waiting for a fresh tick · REST snapshots"
    }
  })
}
function marketUpdate({ type, data, asOf, message }) {
  if (data?.retry) cooldown(data.retry)
  if (
    type === "offline" ||
    type === "expired" ||
    (type === "heartbeat" && !data.marketOpen)
  ) {
    marks.clear()
    if (type === "expired") {
      clearTimeout(timer)
      clearTimeout(scrollTimer)
      cycle++
      notice(message)
    }
    drawMarks()
    return
  }
  if (type !== "ticks") return
  for (const [symbol, q] of Object.entries(data)) {
    const old = marks.get(symbol)
    const age = asOf - q.stamp
    if (age < 0 || age > 10 || q.stamp < old?.stamp || !(q.price > 0)) continue
    if (old?.stamp === q.stamp && old.price === q.price) continue
    const spark = [
      ...(old?.spark ?? prices[symbol]?.spark ?? []),
      q.price,
    ].slice(-50)
    marks.set(symbol, { ...q, spark, until: Date.now() + (11 - age) * 1000 })
    lastMarks.set(symbol, { ...q, spark, seen: Date.now() - age * 1000 })
    if (view === "market" && selected?.symbol === symbol)
      markCandle(q.price, q.stamp * 1000)
  }
  drawMarks(!!data[selected?.symbol])
}
function subscribeMarket() {
  if (!connected() || !selected) return
  const open = positions(local)
    .filter((p) => p.qty)
    .map((p) => p.id)
  // Fill unused slots with visible watchlist symbols, after open positions.
  const list = $("list")
  const horizontal = getComputedStyle(list).display === "flex"
  const start = horizontal
    ? Math.floor(
        list.scrollLeft / (list.querySelector(".ticker")?.offsetWidth || 160),
      )
    : Math.floor(list.scrollTop / ROW_H)
  const visible =
    view === "market"
      ? filtered.slice(start, start + 21).map((s) => s.symbol)
      : []
  watchMarket([selected.symbol, ...open, ...visible])
}

function visibleBatch(onlyStale = false) {
  const list = $("list")
  const total = filtered.length
  const horizontal = getComputedStyle(list).display === "flex"
  let visStart = 0
  let visEnd = Math.min(total, 49)
  if (!horizontal) {
    const h = list.clientHeight || 600
    visStart = Math.max(0, Math.floor(list.scrollTop / ROW_H) - 2)
    visEnd = Math.min(total, visStart + Math.ceil(h / ROW_H) + 8)
  }
  const nowMs = Date.now()
  const out = []
  const seen = new Set()
  const add = (sym) => {
    if (!sym || seen.has(sym) || out.length >= 50) return
    if (
      streamed(sym) &&
      (!live() || sym !== selected.symbol) &&
      nowMs - (quotedAt[sym] || 0) < 120000
    )
      return
    if (
      (quotedAt[sym] || 0) > staleBefore &&
      nowMs - (quotedAt[sym] || 0) < (sym === selected.symbol ? 12000 : 19000)
    )
      return
    seen.add(sym)
    out.push(sym)
  }
  if (!onlyStale && selected) add(selected.symbol)
  for (const s of filtered.slice(visStart, visEnd)) add(s.symbol)
  if (onlyStale && selected) add(selected.symbol)
  return out
}
function applyQuotesPayload(q, requested) {
  const stamp = Date.parse(q.received)
  if (!Number.isFinite(stamp)) return
  for (const [key, x] of Object.entries(q.quotes || {})) {
    if (!(x.price > 0) || stamp < (quotedAt[key] || 0)) continue
    quotedAt[key] = stamp
    const prev = prices[key]?.spark || []
    x.spark = x.price != null ? [...prev, x.price].slice(-50) : prev
    if (x.price > 0) mark[key] = x.price
    prices[key] = x
  }
  if (
    !requested.includes(selected.symbol) ||
    !q.quotes?.[selected.symbol]?.price
  )
    return
  received = quotedAt[selected.symbol]
  if (!streamed(selected.symbol))
    $("feed").textContent =
      provider() +
      " · Received " +
      ist(q.received) +
      " IST · REST quotes" +
      (prices[selected.symbol] ? "" : " · Selected quote unavailable")
}
function scheduleScrollQuotes(delay = 280) {
  clearTimeout(scrollTimer)
  if (!connected() || view !== "market") return
  scrollTimer = setTimeout(async () => {
    if (!connected() || view !== "market") return
    subscribeMarket()
    const nowMs = Date.now()
    if (waiting()) return
    const wait = Math.max(0, 1750 - (nowMs - lastQuoteAt))
    if (quoteBusy || wait > 0) {
      scheduleScrollQuotes(Math.max(wait, 300))
      return
    }
    const batch = visibleBatch(true)
    if (!batch.length) return
    quoteBusy = true
    lastQuoteAt = Date.now()
    const id = cycle
    try {
      const q = await api(
        "quote?" + new URLSearchParams({ symbols: batch.join(",") }),
        undefined,
        () => id === cycle,
      )
      if (id !== cycle) return
      applyQuotesPayload(q, batch)
      renderWatch()
      update()
    } catch (err) {
      if (id === cycle) notice(err.message)
    } finally {
      quoteBusy = false
    }
  }, delay)
}
async function switchScope(next) {
  if (scope === next) return
  scope = next
  document
    .querySelectorAll("#scopes button")
    .forEach((b) => b.classList.toggle("on", b.dataset.scope === scope))
  if (!catalog[scope]) {
    if (connected()) {
      if (scope === "nse" && catalog.all) {
        catalog.nse = catalog.all.filter((x) => x.venue === "NSE")
      } else {
        $("count").textContent = "…"
        try {
          const res = await api("instruments?" + new URLSearchParams({ scope }))
          catalog[scope] = normalizeItems(res.items)
        } catch (e) {
          notice(e.message)
          catalog[scope] = []
        }
      }
    } else {
      catalog[scope] = []
    }
  }
  applyFilter()
  $("list").scrollTop = 0
  renderWatch()
  if (connected()) scheduleScrollQuotes(120)
}
async function poll(id) {
  if (id !== cycle || view === "research") return
  let panel = "",
    retry = true
  const s = selected,
    remote = connected()
  try {
    if (remote) {
      // A live paper ledger can be marked locally without requesting the watchlist.
      if (
        !account &&
        (view === "orders" ||
          (view === "positions" &&
            positions(local).every((p) => !p.qty || streamed(p.id))))
      ) {
        await ledger(id)
        return
      }
      if (
        !quoteBusy &&
        (view === "market" || (view === "positions" && !account))
      ) {
        const batch =
          view === "market"
            ? visibleBatch(false)
            : positions(local)
                .filter(
                  (p) =>
                    p.qty &&
                    !streamed(p.id) &&
                    Date.now() - (quotedAt[p.id] || 0) > 15000,
                )
                .map((p) => p.id)
                .slice(0, 50)
        if (batch.length) {
          quoteBusy = true
          lastQuoteAt = Date.now()
          try {
            const q = await api(
              "quote?" + new URLSearchParams({ symbols: batch.join(",") }),
              undefined,
              () => id === cycle,
            )
            if (id !== cycle) return
            applyQuotesPayload(q, batch)
          } finally {
            quoteBusy = false
          }
        }
      }
    } else {
      received = Date.now()
      const demoVisible = [...extra, ...(catalog.all || [])]
      for (const x of demoVisible) prices[x.symbol] = demo.quote(x)
      $("feed").textContent = "Simulation · Illustrative prices and trades"
    }
    renderWatch()
    update()
    if (view !== "market") {
      await ledger(id)
      return
    }
    const code = encodeURIComponent(s.symbol)
    const first = !bars.length
    if (Date.now() - historyAt > 60000) {
      const fresh = remote
        ? (
            await api(
              "history?symbol=" +
                code +
                "&interval=" +
                ({ "1h": "60", "1D": "D" }[frame] || parseInt(frame)),
              undefined,
              () => id === cycle,
            ).catch((err) => {
              if (armed || err.status === 401 || err.status === 403) throw err
              return null
            })
          )?.bars.map((r) => [iso(r[0] * 1000), ...r.slice(1, 5)])
        : demo.candles(s, frame)
      if (id !== cycle) return
      if (fresh?.length) bars = fresh
      historyAt = Date.now()
    }
    const tick = streamed(s.symbol)
    if (tick) markCandle(tick.price, tick.stamp * 1000)
    else if (remote && bars.length && !displayQuote(s.symbol)?.stale)
      markCandle(prices[s.symbol]?.price, received)
    chart({ bars, daily: bars }, frame, first)
    const options = tab === "chain"
    if (remote && Date.now() - panelAt < 15000) return
    if (!options && s.kind === "INDEX") {
      $("levels").innerHTML =
        "<p>Indices have no order book. Open the option chain or select a stock or future.</p>"
      $("age").textContent = ""
    } else {
      panel = options ? "Option chain" : "Market depth"
      const data = remote
        ? await api(
            options
              ? "options?symbol=" +
                  encodeURIComponent(optionIndex()) +
                  "&expiry=" +
                  encodeURIComponent($("expiry").value)
              : "depth?symbol=" + code,
            undefined,
            () => id === cycle,
          )
        : options
          ? demo.chain()
          : demo.depth(s)
      if (id !== cycle) return
      panelAt = Date.now()
      $("panelStale").hidden = true
      if (options) showChain(data)
      else showDepth(data)
    }
    if (remote)
      notice(
        !bars.length
          ? "Chart history unavailable for " +
              s.symbol +
              ". Watchlist quotes are still updating."
          : "",
      )
  } catch (e) {
    if (id !== cycle) return
    retry = e.status !== 401 && e.status !== 403
    if (panel && !armed && received) {
      if (!panelAt) $("levels").textContent = panel + " unavailable"
      $("panelStale").hidden = !panelAt
      notice(
        panel +
          " unavailable. Watchlist quotes are still updating. " +
          e.message,
      )
      return
    }
    notice(e.message)
    received = 0
    value()
    $("levels").textContent = "Unavailable"
    if (armed && !busy) await lock()
    return
  } finally {
    if (id === cycle && remote && retry)
      timer = setTimeout(() => poll(id), view === "market" ? 5000 : 10000)
  }
}
function restart() {
  clearTimeout(timer)
  panelAt = 0
  poll(++cycle)
}
$("intervals").onclick = (e) => {
  if (e.target.tagName !== "BUTTON") return
  $("intervals").querySelector(".on").classList.remove("on")
  e.target.classList.add("on")
  frame = e.target.textContent
  bars = []
  historyAt = 0
  restart()
}
function lower(name) {
  $("panelStale").hidden = true
  tab = name
  $("chainTab").textContent =
    (optionIndex().includes("BANK") ? "Bank Nifty" : "Nifty") + " options"
  $("chainTab").classList.toggle("on", tab === "chain")
  $("depthTab").classList.toggle("on", tab === "depth")
  $("expiry").hidden = tab !== "chain"
  $("levels").textContent = ""
  $("age").textContent = ""
}
$("depthTab").onclick = () => {
  lower("depth")
  restart()
}
$("chainTab").onclick = () => {
  lower("chain")
  restart()
}
$("expiry").onchange = () => {
  $("levels").scrollTop = 0
  restart()
}
async function execute(fn) {
  if (busy) return
  busy = true
  $("close").disabled = true
  try {
    await fn()
    $("dialog").close()
  } catch (e) {
    issue(e)
  } finally {
    busy = false
    $("close").disabled = false
  }
}
$("review").onclick = async () => {
  if (
    (connected() &&
      (displayQuote(selected.symbol)?.stale ||
        ((live() || !streamed(selected.symbol)) &&
          Date.now() - received > 20000))) ||
    !$("quantity").reportValidity() ||
    !$("limit").reportValidity()
  ) {
    notice("Refresh this instrument before submitting.")
    return
  }
  const s = selected,
    lots = $("quantity").valueAsNumber,
    real = live()
  const order = {
    symbol: s.symbol,
    side: $("buy").classList.contains("selected") ? "BUY" : "SELL",
    qty: lots * s.lot,
    price: $("limit").value,
  }
  const id = cycle
  try {
    $("review").disabled = true
    const summary = real ? await api("preview", order) : order
    if (id !== cycle || real !== live() || $("dialog").open) return
    modal(
      real ? "Confirm real FYERS order" : "Review paper order",
      "<p>" +
        safe(summary.symbol) +
        "</p><h2>" +
        summary.side +
        " " +
        summary.qty +
        " @ " +
        money(+summary.price) +
        "</h2><p>Value " +
        money(summary.qty * Number(summary.price)) +
        "</p>" +
        (real
          ? "<p>FYERS •" +
            safe(user.suffix) +
            ' · Intraday DAY limit. This can use real funds. Expires in 30 seconds. Enter SEND to confirm.</p><input aria-label="Type SEND" id="phrase" autocomplete="off">'
          : "<p>Instant simulated fill at the displayed price. Fees, margin and slippage are excluded.</p>") +
        '<button class="wide ' +
        (real ? "live" : "blue") +
        '" id="submit">' +
        (real ? "Send real order" : "Fill paper order") +
        "</button>",
    )
    $("submit").onclick = () =>
      execute(async () => {
        if (real !== live()) throw Error("Mode changed. Review again.")
        if (real) {
          if ($("phrase").value !== "SEND")
            throw Error("Enter SEND to continue.")
          $("submit").disabled = true
          const r = await api("send", {
            review: summary.review,
            confirm: "SEND",
          })
          notice("Order " + r.id + " submitted. Check fill status.")
        } else {
          if (connected() && displayQuote(s.symbol)?.stale)
            throw Error(
              "Price is stale. Wait for a fresh quote and review again.",
            )
          local.push({
            id: s.symbol,
            buy: summary.side === "BUY",
            price: Number(summary.price),
            lot: s.lot,
            lots,
            time: ist(Date.now()),
          })
          recordFill(local.at(-1), user, displayQuote(s.symbol)?.price)
          subscribeMarket()
          mark[s.symbol] = Number(summary.price)
          notice("Paper fill saved in this tab.")
        }
        account = real
        navigate("orders")
      })
  } catch (e) {
    notice(e.message)
  } finally {
    value()
  }
}
function navigate(next) {
  if (next === "research" && !selected) {
    notice("Wait for the market directory to load before starting research.")
    return
  }
  view = next
  document
    .querySelectorAll("nav button")
    .forEach((b) => b.classList.toggle("on", b.dataset.view === view))
  $("market").hidden = view !== "market"
  subscribeMarket()
  $("research").hidden = view !== "research"
  $("ledger").hidden = view === "market" || view === "research"
  $("chart").classList.remove("full")
  $("records").textContent = ""
  if (view === "research") {
    $("feed").textContent = "Research · Read only · No orders sent"
    openLab({
      api,
      user,
      selected,
      title,
      iso,
      index: optionIndex(),
      expiry: $("expiry").value,
      items: [...extra, ...(catalog.all || [])],
      watch: filtered,
      streamPrice: (symbol) => streamed(symbol)?.price,
      displayQuote,
    })
  } else if (view === "market") lower(tab)
  else {
    $("ledgerTitle").textContent = view[0].toUpperCase() + view.slice(1)
    $("bookMode").hidden =
      !connected() || view === "holdings" || user.upstoxMode === "analytics"
    $("bookMode").textContent = account ? "Show paper" : "Show " + provider()
  }
  restart()
}
async function ledger(id) {
  const orders = view === "orders",
    remote = connected() && (account || view === "holdings")
  if (!remote && view === "holdings") {
    $("records").innerHTML =
      "<p>Connect a broker to view your own holdings.</p>"
    return
  }
  const result = remote ? await api(view, undefined, () => id === cycle) : null
  if (id !== cycle) return
  if (remote && result.disabled) {
    $("records").innerHTML = "<p>" + safe(result.disabled) + "</p>"
    return
  }
  let rows, head
  if (remote) {
    head = orders
      ? ["Instrument", "Order ID", "Side", "Quantity", "Limit", "Status", ""]
      : ["Instrument", "Quantity", "Average", "Last", "P&L"]
    rows = result.rows.map((row) => {
      const fields = row.map(safe)
      if (orders)
        fields.push(
          live() && result.mine.includes(row[1]) && row[5] === "Pending"
            ? '<button data-id="' + safe(row[1]) + '">Cancel</button>'
            : "",
        )
      return fields
    })
  } else if (orders) {
    head = ["Instrument", "Time IST", "Side", "Qty", "Price", "Status"]
    rows = [...local]
      .reverse()
      .map((o) => [
        safe(o.id),
        o.time,
        o.buy ? "Buy" : "Sell",
        o.lots * o.lot,
        fmt(o.price),
        "Paper fill",
      ])
  } else {
    head = ["Instrument", "Quantity", "Average", "Mark", "Realized", "P&L"]
    rows = positions(local).map((p) => {
      const q = displayQuote(p.id)
      const price = q?.price ?? mark[p.id]
      const stale = connected() && (!q || q.stale)
      return [
        safe(p.id),
        p.qty,
        fmt(p.avg),
        fmt(price) + (stale ? ' <span class="stalePrice">Stale</span>' : ""),
        fmt(p.realized),
        (price && !stale) || !p.qty
          ? fmt(p.realized + p.qty * (price - p.avg))
          : "—",
      ]
    })
  }
  $("records").innerHTML =
    "<p>" +
    (remote
      ? provider() +
        " account •" +
        safe(user.suffix) +
        '<span id="accountStale" class="stalePrice"' +
        (waiting("account") ? "" : " hidden") +
        "> · Stale</span>"
      : "Paper · current tab") +
    (rows.length ? "" : " · No records") +
    "</p>" +
    (rows.length ? table(head, rows) : "")
  $("records").onclick = (e) => {
    const key = e.target.dataset.id
    if (!key || !live()) return
    modal(
      "Cancel live order",
      "<p>Request cancellation of the unfilled quantity of FYERS order " +
        safe(key) +
        '?</p><button class="live wide" id="confirmCancel">Request cancellation</button>',
    )
    $("confirmCancel").onclick = () =>
      execute(async () => {
        $("confirmCancel").disabled = true
        await api("cancel", { id: key, confirm: "CANCEL" })
        notice("Cancellation requested. Check the broker status.")
        restart()
      })
  }
}
document
  .querySelectorAll("nav button")
  .forEach((b) => (b.onclick = () => navigate(b.dataset.view)))
$("bookMode").onclick = () => {
  account = !account
  navigate(view)
}
window.addEventListener("brokerwait", ({ detail }) => {
  if ((detail === "account" || detail === "upstox") && $("accountStale"))
    $("accountStale").hidden = false
  if (detail === "data" || detail === "upstox") {
    if (panelAt) $("panelStale").hidden = false
    if (armed && !busy) lock()
    drawMarks()
  }
})
setInterval(() => {
  $("clock").textContent = ist(Date.now()) + " IST"
  if (
    connected() &&
    view === "market" &&
    selected &&
    !streamed(selected.symbol)
  )
    drawMarks()
  for (const [symbol, tick] of marks) {
    if (tick.until <= Date.now()) {
      marks.delete(symbol)
      drawMarks()
    }
  }
  if (armed && !live() && !busy) {
    lock()
    notice("Live mode expired. Open orders are unaffected.")
  }
}, 1000)
async function boot() {
  try {
    user = await api("status")
    document.body.dataset.broker = provider()
    if (user.connected) {
      if (user.armedUntil) await api("disarm", {})
      account = true
      catalog.all = normalizeItems((await api("instruments?scope=all")).items)
      connectTerminal(user, marketUpdate)
    } else {
      const baseDemo = normalizeItems(demo.instruments.slice())
      demo.chain()
      catalog.all = baseDemo
      catalog.nse = baseDemo.filter(
        (x) => x.venue === "NSE" && x.kind !== "INDEX",
      )
      catalog.bse = baseDemo.filter((x) => x.venue === "BSE")
      catalog.etfs = []
      catalog.indices = baseDemo.filter((x) => x.kind === "INDEX")
    }
    applyFilter()
    if (filtered.length) choose(filtered[0])
    if (location.search.includes("connection=failed"))
      notice(
        "Broker authorization failed. Check your app settings and try again.",
      )
    history.replaceState(null, "", "/")
  } catch (e) {
    notice("Cannot start session. " + e.message)
  }
}
boot()

// A sleeping Render instance can return a gateway error before Django starts.
// Registration is optional and must never block startup or broker access.
if (location.hostname.endsWith(".onrender.com") && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/wake.js").catch(() => {})
}
