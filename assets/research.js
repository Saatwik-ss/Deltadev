import * as demo from "./demo.js"
import {
  $,
  esc,
  fmt,
  pct,
  metric,
  select,
  field,
  grid,
  options,
  download,
  csv,
  parseData,
  graph,
  status,
  resetPlots,
} from "./research-ui.js"
import { journal, logPrediction, reconcileDaily } from "./journal.js"
import {
  startMonitor,
  showSignals,
  syncMonitor,
  refreshJournal,
} from "./signals.js"
import { explorer } from "./explorer.js"
export { recordFill } from "./journal.js"

const NIFTY = "NSE:NIFTY50-INDEX"
const factors = [
  "Momentum",
  "Reversal",
  "Low volatility",
  "Volume",
  "Open interest",
  "Value",
]
const tools = {
  signals: "Refresh now",
  strategy: "Run backtest",
  factors: "Analyze factors",
  portfolio: "Optimize portfolio",
  options: "Price strategy",
  explorer: "Run command",
  journal: "Refresh journal",
}
const labels = {
  signals: "Live index signals",
  strategy: "Strategy backtest",
  factors: "Factor research",
  portfolio: "Portfolio allocation",
  options: "Options analytics",
  explorer: "OpenBB explorer",
  journal: "Trade journal",
}
const models = [
  ["ridge", "Walk-forward ridge"],
  ["momentum", "20-session momentum"],
  ["reversal", "5-session reversal"],
  ["crossover", "SMA 5 / 20"],
  ["blend", "Weighted factors"],
]
const value = (id) => $(id).value
const number = (id) => $(id).valueAsNumber
const pair = (html) => '<div class="pair">' + html + "</div>"
let ctx,
  tool = "strategy",
  imported = {},
  generation = 0,
  routeRunner,
  events = "",
  chain,
  assetMap,
  provenance
const simulated = () => !ctx.user.connected
const source = () =>
  value("labSource") === "import"
    ? "Imported"
    : simulated()
      ? "Simulation"
      : ctx.user.broker || "FYERS"
const defaultSettings = {
  strategy: "ridge",
  weights: Object.fromEntries(factors.map((f) => [f, 1])),
  broker: 1,
  tax: 1,
  slip: 2,
  threshold: 0,
  capital: 100000,
}
let settings = structuredClone(defaultSettings)

function saveSettings() {
  if (!$("model") || !$("controls").checkValidity()) return
  settings = {
    strategy: value("model"),
    weights: Object.fromEntries(
      factors.map((f, i) => [f, number("weight" + i)]),
    ),
    broker: number("broker"),
    tax: number("tax"),
    slip: number("slip"),
    threshold: number("threshold"),
    capital: number("capital"),
  }
  events = value("events")
}

function exportsFor(payload, rows) {
  const name = tool
  $("snapshot").disabled = false
  $("snapshot").onclick = () =>
    download(
      name + ".json",
      JSON.stringify(payload, null, 2),
      "application/json",
    )
  $("reportCsv").disabled = !rows.length
  $("reportCsv").onclick = () => csv(name, rows)
}
function clearOutput() {
  resetPlots()
  $("output").replaceChildren()
  $("reportCsv").disabled = $("snapshot").disabled = true
  status()
}
function info(title, text) {
  $("study").textContent = title
  $("provenance").textContent = text
}
function universe(symbol, benchmark = NIFTY) {
  const native = source() !== "Imported"
  const list = native ? [...assetMap.keys()] : Object.keys(imported)
  const opts = list.map((s) => [
    s,
    native ? ctx.title(s) + " · " + s.split(":")[0] : s,
  ])
  $("labAsset").innerHTML = options(opts, symbol)
  $("labBench").innerHTML = options(
    opts,
    list.includes(benchmark) ? benchmark : list.at(-1),
  )
  if ($("basket")) {
    const defaults = [
      value("labAsset"),
      "NSE:HDFCBANK-EQ",
      "NSE:INFY-EQ",
      "NSE:TCS-EQ",
    ]
    $("basket").innerHTML = options(opts, native ? defaults : list.slice(0, 4))
    basketFields()
  }
}

export function openLab(context) {
  ctx = context
  startMonitor(context, async () => {
    const updated = await reconcileDaily(context)
    if (updated && tool === "journal" && !$("match")) run()
  })
  assetMap = new Map(
    [ctx.selected, ...ctx.items]
      .filter(Boolean)
      .map((item) => [item.symbol, item]),
  )
  $("nativeSource").textContent = simulated()
    ? "Terminal · simulation"
    : "Terminal · " + (ctx.user.broker || "FYERS")
  if (source() !== "Imported") universe(ctx.selected.symbol)
  $("exportWatch").onclick = () =>
    csv(
      "watchlist",
      [...new Map(ctx.watch.map((s) => [s.symbol, s])).values()].map((s) => ({
        symbol: s.symbol,
        name: s.name,
        venue: s.venue,
        kind: s.kind,
        price: ctx.displayQuote(s.symbol)?.price,
        stale: !!ctx.displayQuote(s.symbol)?.stale,
        source: simulated() ? "Simulation" : ctx.user.broker || "FYERS",
      })),
    )
  switchTool(tool)
}

async function history(symbol, active) {
  if (source() === "Imported") {
    if (!Array.isArray(imported[symbol]))
      throw Error("Import daily prices first.")
    return [...imported[symbol]].sort((a, b) =>
      String(a.date).localeCompare(String(b.date)),
    )
  }
  if (!symbol) throw Error("Select a symbol first.")
  if (simulated()) {
    const item = assetMap.get(symbol)
    return demo
      .candles(item, "1D")
      .map(([date, open, high, low, close], i) => ({
        date: date.slice(0, 10),
        open,
        high,
        low,
        close,
        volume: Math.round(1e6 * (1.2 + Math.sin(i * 3.1 + item.i))),
        oi: Math.round(1e5 * (1.3 + Math.cos(i * 0.71))),
        eps: item.price * (0.04 + Math.floor(i / 60) * 0.005),
      }))
  }
  const { bars } = await ctx.api(
    "history?" + new URLSearchParams({ symbol, interval: "D" }),
    undefined,
    active,
  )
  const now = ctx.iso(Date.now())
  return bars
    .map(([t, open, high, low, close, volume]) => ({
      date: ctx.iso(t * 1000).slice(0, 10),
      open,
      high,
      low,
      close,
      volume,
    }))
    .filter((b) => b.date < now.slice(0, 10) || now.slice(11) >= "15:30")
}

async function panel(symbols, active) {
  const result = Object.create(null)
  for (const s of new Set(symbols)) result[s] = await history(s, active)
  return result
}

function basketFields() {
  const names = [...$("basket").selectedOptions].map((x) => x.value)
  $("allocInputs").innerHTML = names
    .map(
      (s, i) =>
        '<div class="hintText">' +
        esc(s) +
        "</div>" +
        pair(
          field("holding" + i, "Current value¹", 1, 0, 1e12) +
            '<label>Exposure group<input id="group' +
            i +
            '" placeholder="Sector" maxlength="70"></label>',
        ),
    )
    .join("")
}

function switchTool(next) {
  saveSettings()
  generation++
  clearOutput()
  tool = next
  $("inputToggle").setAttribute(
    "aria-expanded",
    String(
      ["explorer", "journal"].includes(next) ||
        (next !== "signals" &&
          source() === "Imported" &&
          !Object.keys(imported).length),
    ),
  )
  chain = null
  const strategy = next === "strategy" || next === "factors"
  $("labTabs")
    .querySelectorAll("button")
    .forEach((b) => b.classList.toggle("on", b.dataset.tool === next))
  $("compute").textContent = tools[next]
  $("compute").disabled = false
  $("dataset").hidden = ["journal", "options", "signals"].includes(next)
  $("assetBox").hidden = next === "portfolio"
  $("benchBox").hidden = !strategy
  $("inputs").innerHTML = ""
  $("labNotes").textContent = ""
  info(
    labels[next],
    next === "journal"
      ? "Current tab · separate from the broker ledger"
      : "Read-only research",
  )
  if (next === "signals") {
    showSignals(ctx, exportsFor)
    return
  }
  if (strategy) {
    $("inputs").innerHTML =
      select("model", "Strategy", models, settings.strategy) +
      "<details " +
      (next === "strategy" ? "open" : "") +
      "><summary>Execution &amp; costs</summary>" +
      pair(
        field("capital", "Capital", settings.capital, 1, 1e10) +
          field("threshold", "Ridge gate · bp", settings.threshold) +
          field("broker", "Brokerage · bp", settings.broker) +
          field("tax", "Taxes · bp", settings.tax) +
          field("slip", "Slippage · bp", settings.slip),
      ) +
      "</details>" +
      "<details " +
      (next === "factors" ? "open" : "") +
      "><summary>Factor weights</summary>" +
      pair(
        factors
          .map((f, i) => field("weight" + i, f, settings.weights[f], -10, 10))
          .join(""),
      ) +
      "</details>" +
      '<label>Events · YYYY-MM-DD, description<textarea id="events" placeholder="2026-01-08, Earnings">' +
      esc(events) +
      "</textarea></label>"
    $("labNotes").innerHTML =
      "<p>Long or cash. Signal at close, trade next open to close. Basis points apply on each side. Inputs are illustrative.</p>"
  } else if (next === "portfolio") {
    $("inputs").innerHTML =
      '<label>Assets · choose 2–12<select id="basket" multiple></select></label>' +
      select("objective", "Objective", [
        ["variance", "Minimum variance"],
        ["sharpe", "Maximum Sharpe"],
        ["equal", "Equal weights"],
      ]) +
      field("capital", "Portfolio value", 100000, 1, 1e10) +
      pair(
        field("rf", "Annual cash %", 0, -10, 100) +
          field("period", "Rebalance days", 21, 5, 252, 1),
      ) +
      '<details><summary>Holdings &amp; groups</summary><div id="allocInputs"></div></details>'
    $("basket").onchange = basketFields
    universe(value("labAsset"), value("labBench"))
    $("labNotes").innerHTML =
      "<p>¹ Enter current market values or relative weights in the same units. We normalize to 100%. Rebalancing is simulated before costs.</p>"
  } else if (next === "options") {
    $("inputs").innerHTML =
      select(
        "underlying",
        "Underlying",
        simulated()
          ? [[NIFTY, "NIFTY 50"]]
          : [
              [NIFTY, "NIFTY 50"],
              ["NSE:NIFTYBANK-INDEX", "BANK NIFTY"],
            ],
        ctx.index,
      ) +
      '<label>Expiry<select id="maturity"></select></label>' +
      field("rate", "Annual rate %", 5, -10, 100) +
      select("structure", "Strategy", [
        ["straddle", "Long ATM straddle"],
        ["call", "Long call"],
        ["put", "Long put"],
        ["spread", "Bull call spread"],
        ["custom", "Custom quantities"],
      ])
    $("underlying").onchange = () => {
      $("maturity").innerHTML = ""
      chain = null
      run()
    }
    $("maturity").onchange = () => {
      chain = null
      run()
    }
    $("labNotes").innerHTML =
      "<p>European model, zero dividend yield. Theta per calendar day, vega per volatility point. PCR and max pain cover loaded strikes only.</p>"
  } else if (next === "explorer") {
    const current = generation
    $("compute").disabled = true
    routeRunner = explorer({
      ctx,
      history,
      value,
      info,
      clearOutput,
      exportsFor,
      active: () => current === generation,
      usePrices: (series) => load({ series }),
      useEvents: (lines) => {
        events = lines
        switchTool("factors")
      },
    })
    return
  } else {
    $("labNotes").innerHTML =
      "<p>Saved in this tab across reloads. Connected monitoring checks daily broker forecasts every five minutes. You can also rerun a study or reconcile manually. Export before closing the tab.</p>"
  }
  if (strategy || next === "portfolio") inputHelp()
  run()
}

function inputHelp() {
  if (source() === "Imported")
    $("labNotes").innerHTML +=
      "<p>CSV columns<br>symbol,date,open,high,low,close,volume,oi,eps<br>Use ISO dates and only information known on that date.</p>"
}
function load(file) {
  const data = file.input || file
  if (
    !data.series ||
    !Object.keys(data.series).length ||
    !Object.values(data.series).every(Array.isArray)
  )
    throw Error("Choose a price CSV or a saved strategy or portfolio snapshot.")
  imported = data.series
  provenance = ["Simulation", "Upstox", "FYERS"].find(
    (s) => file.origin === s || file.origin === "Imported · " + s,
  )
  $("labSource").value = "import"
  $("importLabel").hidden = false
  universe(data.symbol, data.benchmark)
  if (data.strategy) {
    settings = {
      ...defaultSettings,
      ...Object.fromEntries(
        Object.keys(defaultSettings).map((k) => [
          k,
          data[k] ?? defaultSettings[k],
        ]),
      ),
    }
    events = (data.events || []).map((e) => e.date + ", " + e.event).join("\n")
    $("inputs").innerHTML = ""
  }
  switchTool(data.method ? "portfolio" : "strategy")
  if (data.method) {
    $("objective").value = data.method
    $("rf").value = data.rf
    $("capital").value = data.capital
    $("period").value = data.period
    Array.from($("basket").options).forEach((o) => (o.selected = true))
    basketFields()
    Object.keys(imported).forEach((s, i) => {
      $("holding" + i).value = data.current[s]
      $("group" + i).value = data.groups[s]
    })
    run()
  }
}

$("labTabs").onclick = (e) => {
  if (e.target.dataset.tool) switchTool(e.target.dataset.tool)
}
$("inputToggle").onclick = () => {
  const button = $("inputToggle")
  button.setAttribute(
    "aria-expanded",
    String(button.getAttribute("aria-expanded") !== "true"),
  )
}
$("labSource").onchange = () => {
  $("importLabel").hidden = source() !== "Imported"
  universe(ctx.selected.symbol)
  switchTool(tool)
}
$("labFile").onchange = async (e) => {
  const file = e.target.files[0]
  if (!file) return
  try {
    if (file.size > 12 * 1024 * 1024) throw Error("Choose a file under 12 MiB.")
    load(parseData(await file.text()))
  } catch (err) {
    status(err.message, true)
  }
  e.target.value = ""
}
$("controls").onsubmit = (e) => {
  e.preventDefault()
  run()
}

async function run() {
  if (tool === "signals") return syncMonitor()
  if (tool === "explorer") return routeRunner.run()
  const id = ++generation
  const active = () => id === generation && !$("research").hidden
  saveSettings()
  if (tool === "journal") {
    clearOutput()
    journal(ctx, (rows) => exportsFor({ rows }, rows))
    refreshJournal()
    return
  }
  const previous = chain
  const qty = Array.from(
    document.querySelectorAll(".chainQty"),
    (el) => el.valueAsNumber,
  )
  clearOutput()
  $("compute").disabled = true
  status("Loading research…")
  try {
    const origin =
      tool === "options"
        ? simulated()
          ? "Simulation"
          : ctx.user.broker || "FYERS"
        : source() === "Imported" && provenance
          ? "Imported · " + provenance
          : source()
    let input, action
    if (tool === "portfolio") {
      const symbols = Array.from($("basket").selectedOptions, (x) => x.value)
      if (symbols.length < 2 || symbols.length > 12)
        throw Error("Select 2–12 assets with Ctrl or Shift.")
      const current = Object.fromEntries(
        symbols.map((s, i) => [s, number("holding" + i)]),
      )
      const groups = Object.fromEntries(
        symbols.map((s, i) => [s, value("group" + i) || "Unclassified"]),
      )
      action = tool
      input = {
        method: value("objective"),
        rf: number("rf"),
        capital: number("capital"),
        period: number("period"),
        current,
        groups,
        series: await panel(symbols, active),
      }
    } else if (tool === "options") {
      action = tool
      const symbol = value("underlying")
      const expiry =
        value("maturity") || (symbol === ctx.index ? ctx.expiry : "")
      const data = simulated()
        ? demo.chain()
        : await ctx.api(
            "options?" + new URLSearchParams({ symbol, expiry }),
            undefined,
            active,
          )
      const spot = simulated()
        ? demo.instruments.find((s) => s.symbol === symbol).price
        : (ctx.streamPrice?.(symbol) ??
          (
            await ctx.api(
              "quote?" + new URLSearchParams({ symbols: symbol }),
              undefined,
              active,
            )
          ).quotes[symbol]?.price)
      if (id !== generation) return
      $("maturity").innerHTML = options(data.expiries, expiry)
      const days = simulated()
        ? 7
        : (Number(value("maturity")) * 1000 - Date.now()) / 86400000
      if (!(days > 0 && spot > 0))
        throw Error("Load an unexpired chain and a valid spot price.")
      const rows = data.rows.sort(
        (a, b) => a.strike - b.strike || a.side.localeCompare(b.side),
      )
      if (!rows.length) throw Error("No contracts available.")
      const atm = rows.reduce(
        (a, r) =>
          Math.abs(r.strike - spot) < Math.abs(a - spot) ? r.strike : a,
        rows[0].strike,
      )
      const upper = rows.find((r) => r.strike > atm && r.side === "CE")?.strike
      const structure = value("structure")
      if (structure === "spread" && !upper)
        throw Error("No higher call strike available.")
      const legs = {}
      rows.forEach((r, i) => {
        const buy =
          r.strike === atm &&
          (structure === "straddle" ||
            (r.side === "PE"
              ? structure === "put"
              : ["call", "spread"].includes(structure)))
        const sell =
          structure === "spread" && r.strike === upper && r.side === "CE"
        legs[i] =
          structure === "custom"
            ? previous?.rows.findIndex((p) => p.symbol === r.symbol) >= 0
              ? qty[previous.rows.findIndex((p) => p.symbol === r.symbol)] || 0
              : 0
            : buy
              ? 1
              : sell
                ? -1
                : 0
      })
      input = {
        rows,
        symbol,
        spot,
        days,
        expiry: value("maturity"),
        rate: number("rate"),
        legs,
      }
    } else {
      action = "backtest"
      const symbol = value("labAsset"),
        benchmark = value("labBench")
      const eventRows = events
        .split("\n")
        .filter((x) => x.trim())
        .map((line) => {
          const [date, ...rest] = line.split(",")
          if (!rest.join("").trim())
            throw Error("Use one date, description pair per line.")
          return { date: date.trim(), event: rest.join(",").trim() }
        })
      input = {
        ...settings,
        symbol,
        benchmark,
        events: eventRows,
        series: await panel([symbol, benchmark], active),
      }
    }
    if (id !== generation) return
    const result = await ctx.api("lab/" + action, input)
    if (id !== generation) return
    status()
    $("inputToggle").setAttribute("aria-expanded", "false")
    const payload = {
      created: new Date().toISOString(),
      origin,
      action,
      input,
      result,
    }
    if (action === "backtest") {
      logPrediction(ctx.user, input, result, origin)
      showTest(input, result, origin)
      exportsFor(payload, tool === "factors" ? result.drivers : result.log)
    } else if (action === "portfolio") {
      showPortfolio(input, result, origin)
      exportsFor(payload, result.allocation)
    } else {
      chain = input
      showOptions(input, result, origin)
      exportsFor(
        payload,
        result.rows.map((r, i) => ({ ...r, quantity: input.legs[i] })),
      )
    }
  } catch (e) {
    if (id === generation) {
      info(labels[tool], "No result")
      status(e.message, true)
      $("inputToggle").setAttribute("aria-expanded", "true")
    }
  } finally {
    if (id === generation) $("compute").disabled = false
  }
}

function showTest(input, result, origin) {
  const { latest: l, stats: s, log, drivers, benchmarkStats: b, folds } = result
  info(
    ctx.title(input.symbol) +
      " · " +
      models.find((m) => m[0] === input.strategy)[1],
    origin +
      " · " +
      log[0].session +
      " – " +
      l.asOf +
      " · " +
      log.length +
      " test sessions · vs " +
      ctx.title(input.benchmark),
  )
  const forecast = metric(
    ["Next session", l.signal],
    ["Ridge estimate", pct(l.forecast), l.forecast],
    ["Regime", l.regime],
    ["Accuracy", pct(s.accuracy)],
    ["Scored calls", s.signals],
  )
  if (tool === "factors") {
    $("output").innerHTML =
      forecast +
      "<h2>Next open-to-close forecast</h2><p>Ridge intercept " +
      pct(l.intercept) +
      " plus the contributions below. IC measures correlation with the next session return. Missing factors use a zero input.</p>" +
      grid(
        [
          "Factor",
          "Weight",
          "Score",
          "Samples",
          "IC",
          "Ridge β",
          "Next · bp",
          "Test P&L¹",
        ],
        drivers.map((r) => [
          r.factor,
          r.weight,
          fmt(r.score, 3),
          r.observations,
          fmt(r.ic, 3),
          fmt(r.coefficient, 6),
          fmt(r.contribution * 10000, 3),
          fmt(r.attributed),
        ]),
      ) +
      "<p>¹ Model contributions on executed trades. Add intercept " +
      fmt(result.attribution.intercept) +
      ", unexplained P&amp;L " +
      fmt(result.attribution.residual) +
      " and costs " +
      fmt(result.attribution.costs) +
      " for net P&amp;L " +
      fmt(result.attribution.net) +
      ".</p>" +
      "<h2>Market regimes</h2>" +
      grid(
        ["Regime", "Sessions", "Mean next return", "Hit rate"],
        [...new Set(log.map((r) => r.regime))].map((name) => {
          const group = log.filter((r) => r.regime === name),
            calls = group.filter((r) => r.hit != null)
          return [
            name,
            group.length,
            pct(group.reduce((a, r) => a + r.actual, 0) / group.length),
            pct(
              calls.length
                ? calls.filter((r) => r.hit).length / calls.length
                : null,
            ),
          ]
        }),
      ) +
      "<h2>Event impact</h2><p>From the prior close to the event session and five sessions later. Excess is relative to the selected benchmark.</p>" +
      (result.events.length
        ? grid(
            [
              "Date",
              "Event",
              "Session",
              "Day 0",
              "Excess",
              "Day +1",
              "Excess",
              "Day +5",
              "Excess",
            ],
            result.events.map((r) => [
              r.date,
              r.event,
              r.session,
              pct(r.day0),
              pct(r.excess0),
              pct(r.day1),
              pct(r.excess1),
              pct(r.day5),
              pct(r.excess5),
            ]),
          )
        : "<p>Add dated earnings, dividends, splits or macro releases here, or use calendar rows from OpenBB.</p>")
    return
  }
  $("output").innerHTML =
    metric(
      ["Net return", pct(s.return), s.return],
      ["Benchmark", pct(b.return), b.return],
      ["Max drawdown", pct(s.maxDrawdown), s.maxDrawdown],
      ["Sharpe", fmt(s.sharpe)],
      ["Sortino", fmt(s.sortino)],
      ["Win rate", pct(s.winRate)],
      ["Profit factor", fmt(s.profitFactor)],
    ) +
    "<h2>Growth of " +
    esc(fmt(input.capital, 0)) +
    '</h2><figure id="equityCurve"></figure>' +
    forecast +
    "<p>Forecasts are experimental. Direction accuracy includes up and down calls. Only up calls enter a trade.</p>" +
    "<h2>Walk-forward evaluation</h2><p>" +
    s.trades +
    " trades · " +
    fmt(s.costs) +
    " total modeled costs · " +
    folds.length +
    " expanding training windows</p>" +
    grid(
      [
        "Trained through",
        "Training labels",
        "Test start",
        "Test end",
        "Net return",
      ],
      folds.map((f) => {
        const r = log.filter((x) => x.session >= f.start && x.session <= f.end)
        return [
          f.trainedThrough,
          f.samples,
          f.start,
          f.end,
          pct(r.at(-1).equity / (r[0].equity - r[0].pnl) - 1),
        ]
      }),
    ) +
    "<h2>Session ledger</h2>" +
    grid(
      [
        "Date",
        "Signal",
        "Move",
        "Units",
        "Entry",
        "Exit",
        "Costs",
        "P&L",
        "Equity",
        "Drawdown",
      ],
      [...log]
        .reverse()
        .map((r) => [
          r.session,
          r.signal,
          pct(r.actual),
          r.units,
          fmt(r.entry),
          fmt(r.exit),
          fmt(r.brokerage + r.tax + r.slippage),
          fmt(r.pnl),
          fmt(r.equity),
          pct(r.drawdown),
        ]),
    )
  graph(
    "equityCurve",
    [log[0].asOf, ...log.map((r) => r.session)],
    [
      ["Strategy", [input.capital, ...log.map((r) => r.equity)]],
      [
        ctx.title(input.benchmark),
        [input.capital, ...log.map((r) => r.benchmark)],
      ],
    ],
    (n) => fmt(n, 0),
    240,
  )
}

function showPortfolio(input, r, origin) {
  const s = r.stats,
    names = r.allocation.map((x) => ctx.title(x.symbol))
  info(
    "Portfolio · " + $("objective").selectedOptions[0].textContent,
    origin +
      " · " +
      r.days[0] +
      " – " +
      r.days.at(-1) +
      " · " +
      r.rebalances.length +
      " historical allocations",
  )
  $("output").innerHTML =
    metric(
      ["Return", pct(s.return), s.return],
      ["Volatility", pct(s.volatility)],
      ["Sharpe", fmt(s.sharpe)],
      ["Max drawdown", pct(s.maxDrawdown), s.maxDrawdown],
      ["1D VaR 95%", pct(s.var95)],
      ["1D CVaR 95%", pct(s.cvar95)],
    ) +
    "<h2>Target allocation</h2>" +
    grid(
      [
        "Instrument",
        "Group",
        "Current",
        "Target",
        "Change",
        "Trade value",
        "Risk share",
      ],
      r.allocation.map((a) => [
        a.symbol,
        a.group,
        pct(a.current),
        pct(a.weight),
        pct(a.change),
        fmt(a.rebalance),
        pct(a.riskShare),
      ]),
    ) +
    "<p>" +
    Object.entries(r.exposure)
      .map(([g, w]) => esc(g) + " " + pct(w))
      .join(" · ") +
    "</p>" +
    '<h2>Historical rebalancing</h2><figure id="portCurve"></figure><figure id="portDD"></figure>' +
    '<h2>Daily return correlation</h2><div class="matrix">' +
    grid(
      ["Asset", ...names],
      r.correlation.map((row, i) => [names[i], ...row.map((v) => fmt(v))]),
    ) +
    "</div>"
  $("output")
    .querySelectorAll(".matrix tbody tr")
    .forEach((tr, i) =>
      r.correlation[i].forEach((v, j) => {
        if (Math.abs(v) > 0.15)
          tr.cells[j + 1].className = v > 0 ? "pos" : "neg"
      }),
    )
  graph("portCurve", r.days, [["Value", r.equity]], (n) => fmt(n, 0), 175)
  graph("portDD", r.days, [["Drawdown", r.drawdown]], pct, 115)
}
function showOptions(input, r, origin) {
  const strikes = [...new Set(r.rows.map((x) => x.strike))]
  info(
    ctx.title(input.symbol) + " · expiry analysis",
    origin +
      " · " +
      fmt(input.days, 1) +
      " days remaining · payoffs per underlying unit",
  )
  $("output").innerHTML =
    metric(
      ["Spot", fmt(input.spot)],
      ["Put / call OI", fmt(r.pcr)],
      ["Max pain", fmt(r.pain)],
      ["Net premium", fmt(r.premium)],
    ) +
    '<h2>Implied volatility by strike</h2><figure id="smile"></figure><h2>Net payoff at expiry</h2><figure id="payoff"></figure>' +
    "<h2>Option chain</h2><p>Edit quantities and price again. Positive buys, negative sells. Dashes indicate an unavailable model solution.</p>" +
    grid(
      [
        "Quantity",
        "Strike",
        "Side",
        "Price",
        "Open interest",
        "IV",
        "Delta",
        "Gamma",
        "Theta",
        "Vega",
      ],
      r.rows.map((x, i) => [
        '<input class="chainQty" aria-label="' +
          x.strike +
          " " +
          x.side +
          ' quantity" type="number" min="-1000" max="1000" value="' +
          input.legs[i] +
          '">',
        x.strike,
        esc(x.side),
        fmt(x.price),
        fmt(x.oi, 0),
        pct(x.iv),
        fmt(x.delta, 4),
        fmt(x.gamma, 6),
        fmt(x.theta),
        fmt(x.vega),
      ]),
      true,
    )
  document
    .querySelectorAll(".chainQty")
    .forEach((el) => (el.oninput = () => ($("structure").value = "custom")))
  graph(
    "smile",
    strikes,
    ["CE", "PE"].map((side) => [
      side,
      strikes.map(
        (k) => r.rows.find((x) => x.side === side && x.strike === k)?.iv,
      ),
    ]),
    pct,
    160,
  )
  graph(
    "payoff",
    r.payoff.map((p) => p[0]),
    [
      ["Profit / loss", r.payoff.map((p) => p[1])],
      ["Zero", r.payoff.map(() => 0)],
    ],
    fmt,
    160,
  )
}
