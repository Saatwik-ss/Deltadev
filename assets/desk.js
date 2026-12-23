import "./icons.js"
import { chart } from "./chart.js"
import { positions } from "./paper.js"
import * as demo from "./demo.js"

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
  watch = [],
  selected,
  prices = {},
  bars = [],
  timer,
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
const connected = () => user.connected === true
const live = () =>
  connected() && armed && Date.parse(user.armedUntil) > Date.now()
const optionIndex = () =>
  selected.symbol === "NSE:NIFTYBANK-INDEX" ||
  selected.symbol.startsWith("NSE:BANKNIFTY")
    ? "NSE:NIFTYBANK-INDEX"
    : "NSE:NIFTY50-INDEX"
async function api(path, data) {
  const options = { cache: "no-store", credentials: "same-origin" }
  if (data)
    Object.assign(options, {
      method: "POST",
      headers: { "X-CSRFToken": csrf, "Content-Type": "application/json" },
      body: JSON.stringify(data),
    })
  const res = await fetch("/api/" + path, options)
  if (!res.headers.get("content-type")?.includes("application/json"))
    throw Error("Server unavailable. Check FYERS before repeating an order.")
  const json = await res.json()
  if (!res.ok) throw Error(json.error || "Request failed.")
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
    ? "FYERS · •" + user.suffix
    : "Connect FYERS"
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
        : "Simulated fill. No orders are sent to FYERS."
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
  modal(connected() ? "FYERS account" : "Connect FYERS", $("account").innerHTML)
  $("detailsText").textContent = connected()
    ? "Connected to FYERS •" +
      user.suffix +
      ". Orders and positions come from this account. Disconnect to remove this session."
    : user.configured
      ? "Authorize your account on FYERS. Your broker password and PIN remain with FYERS."
      : "This deployment is in demo mode. The site owner must configure an approved FYERS app before sign-in. All displayed demo prices are simulated."
  $("authBtn").disabled = !connected() && !user.configured
  $("authBtn").textContent = connected() ? "Disconnect" : "Continue to FYERS"
  $("authBtn").onclick = async () => {
    try {
      if (connected()) {
        await api("logout", {})
        location.replace("/")
        return
      }
      const r = await api("login", {})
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
function renderWatch() {
  $("count").textContent = watch.length
  $("list").innerHTML = watch
    .map((s, i) => {
      const q = prices[s.symbol],
        c = color(q?.pct)
      return (
        '<button data-index="' +
        i +
        '" class="ticker ' +
        (selected.symbol === s.symbol ? "active" : "") +
        '"><span><b>' +
        safe(title(s.symbol)) +
        "</b><em>" +
        safe(s.venue + " · " + s.kind) +
        "</em></span><span>" +
        spark(q?.spark, c) +
        "</span><span><b>" +
        fmt(q?.price) +
        '</b><em class="' +
        c +
        '">' +
        (q?.pct != null ? signed(q.pct) + "%" : "—") +
        "</em></span></button>"
      )
    })
    .join("")
}
$("list").onclick = (e) => {
  const btn = e.target.closest("button")
  if (btn) choose(watch[btn.dataset.index])
}
function update() {
  const q = prices[selected.symbol]
  $("symbol").textContent = title(selected.symbol)
  $("contract").textContent = title(selected.symbol) + " · " + selected.venue
  $("venue").textContent = selected.venue
  $("spot").textContent = fmt(q?.price)
  $("move").className = color(q?.change)
  $("move").textContent =
    q?.pct != null ? signed(q.change) + " (" + signed(q.pct) + "%)" : ""
  $("units").textContent =
    selected.lot > 1 ? "Lots × " + selected.lot : "Quantity"
  $("limit").step = selected.tick || 0.01
  if (!live() || !$("limit").value)
    $("limit").value = q?.price?.toFixed(2) || ""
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
    !prices[selected.symbol]?.price ||
    !$("quantity").checkValidity() ||
    !$("limit").checkValidity() ||
    !received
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
  selected = s
  if (!watch.find((x) => x.symbol === s.symbol))
    watch = [s, ...watch.slice(0, 19)]
  $("limit").value = ""
  $("quantity").value = 1
  side(true)
  tab = "depth"
  $("expiry").value = ""
  bars = []
  received = 0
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
        : "Demo samples only. Connect to search the full FYERS directory.") +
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
$("add").onclick = $("search").onclick = search
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && e.target.tagName !== "INPUT" && !$("dialog").open) {
    e.preventDefault()
    search()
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
  $("age").textContent = d.stamp ? ist(d.stamp * 1000) + " IST" : "Simulation"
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
async function poll(id) {
  if (id !== cycle) return
  let panel = ""
  const s = selected,
    remote = connected()
  try {
    if (remote) {
      const q = await api(
        "quote?" +
          new URLSearchParams({
            symbols: watch.map((x) => x.symbol).join(","),
          }),
      )
      if (id !== cycle) return
      for (const [key, x] of Object.entries(q.quotes)) {
        x.spark = [...(prices[key]?.spark || []), x.price].slice(-50)
        if (x.price > 0) mark[key] = x.price
      }
      prices = q.quotes
      received = Date.parse(q.received)
      $("feed").textContent =
        "FYERS · Received " +
        ist(q.received) +
        " IST · REST quotes" +
        (prices[s.symbol] ? "" : " · Selected quote unavailable")
    } else {
      received = Date.now()
      prices = Object.fromEntries(watch.map((x) => [x.symbol, demo.quote(x)]))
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
            )
            .catch((err) => {
              if (armed) throw err
              return { bars: [] }
            })
          ).bars.map((r) => [iso(r[0] * 1000), ...r.slice(1, 5)])
        : demo.candles(s, frame)
      if (id !== cycle) return
      bars = fresh
      historyAt = Date.now()
    }
    const last = bars.at(-1),
      p = prices[s.symbol]?.price
    if (last && p && remote) {
      const t = iso(received)
      const minute = Number(t.slice(11, 13)) * 60 + Number(t.slice(14))
      if (
        t.slice(0, 10) === last[0].slice(0, 10) &&
        minute >= 555 &&
        minute < 930
      ) {
        const step = frame === "1h" ? 60 : parseInt(frame)
        const start = minute - ((minute - 555) % step)
        const key =
          t.slice(0, 11) +
          String(Math.floor(start / 60)).padStart(2, "0") +
          ":" +
          String(start % 60).padStart(2, "0")
        if (frame !== "1D" && last[0] < key) bars.push([key, p, p, p, p])
        else {
          last[2] = Math.max(last[2], p)
          last[3] = Math.min(last[3], p)
          last[4] = p
        }
      }
    }
    chart({ bars, daily: bars }, frame, first)
    const options = tab === "chain"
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
          )
        : options
          ? demo.chain()
          : demo.depth(s)
      if (id !== cycle) return
      if (options) showChain(data)
      else showDepth(data)
    }
    if (remote) notice(!bars.length ? "Chart history unavailable for " + s.symbol + ". Watchlist quotes are still updating." : "")
  } catch (e) {
    if (id !== cycle) return
    if (panel && !armed && received) {
      $("levels").textContent = panel + " unavailable"
      $("age").textContent = ""
      notice(panel + " unavailable. Watchlist quotes are still updating. " + e.message)
      return
    }
    notice(
      e.message +
        " · Updates paused. Select the instrument or view again to retry.",
    )
    received = 0
    value()
    $("levels").textContent = "Unavailable"
    if (armed && !busy) await lock()
    return
  } finally {
    if (id === cycle && remote && received)
      timer = setTimeout(() => poll(id), view === "market" ? 3200 : 6500)
  }
}
function restart() {
  clearTimeout(timer)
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
    !received ||
    (Date.now() - received > 20000 && connected()) ||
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
          local.push({
            id: s.symbol,
            buy: summary.side === "BUY",
            price: Number(summary.price),
            lot: s.lot,
            lots,
            time: ist(Date.now()),
          })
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
  view = next
  document
    .querySelectorAll("nav button")
    .forEach((b) => b.classList.toggle("on", b.dataset.view === view))
  $("market").hidden = view !== "market"
  $("ledger").hidden = view === "market"
  $("chart").classList.remove("full")
  $("records").textContent = ""
  if (view === "market") lower(tab)
  else {
    $("ledgerTitle").textContent = view[0].toUpperCase() + view.slice(1)
    $("bookMode").hidden = !connected() || view === "holdings"
    $("bookMode").textContent = account ? "Show paper" : "Show FYERS"
  }
  restart()
}
async function ledger(id) {
  const orders = view === "orders",
    remote = connected() && (account || view === "holdings")
  if (!remote && view === "holdings") {
    $("records").innerHTML = "<p>Connect FYERS to view your own holdings.</p>"
    return
  }
  const result = remote ? await api(view) : null
  if (id !== cycle) return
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
      const price = prices[p.id]?.price || (!connected() ? mark[p.id] : null)
      return [
        safe(p.id),
        p.qty,
        fmt(p.avg),
        fmt(price),
        fmt(p.realized),
        price || !p.qty ? fmt(p.realized + p.qty * (price - p.avg)) : "—",
      ]
    })
  }
  $("records").innerHTML =
    "<p>" +
    (remote ? "FYERS account •" + safe(user.suffix) : "Paper · current tab") +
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
setInterval(() => {
  $("clock").textContent = ist(Date.now()) + " IST"
  if (armed && !live() && !busy) {
    lock()
    notice("Live mode expired. Open orders are unaffected.")
  }
}, 1000)
async function boot() {
  try {
    user = await api("status")
    if (user.connected) {
      if (user.armedUntil) await api("disarm", {})
      account = true
      watch = (await api("instruments")).items
    } else {
      demo.chain()
      watch = demo.instruments.slice(0, 10)
    }
    choose(watch[0])
    if (location.search.includes("connection=failed"))
      notice(
        "FYERS authorization failed. Check your app settings and try again.",
      )
    history.replaceState(null, "", "/")
  } catch (e) {
    notice("Cannot start session. " + e.message)
  }
}
boot()
