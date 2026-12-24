import {
  $,
  esc,
  fmt,
  pct,
  grid,
  metric,
  status,
  graph,
  resetPlots,
} from "./research-ui.js"

const memory = new Map()
const key = (user) => "dd-journal-1-" + (user.journalScope || "demo")

function read(user) {
  if (memory.has(key(user))) return memory.get(key(user))
  try {
    return JSON.parse(sessionStorage.getItem(key(user)) || "[]")
  } catch {
    return []
  }
}
function save(user, rows) {
  memory.set(key(user), rows)
  try {
    sessionStorage.setItem(key(user), JSON.stringify(rows))
  } catch {
    status(
      "Tab storage unavailable or full. Export the journal before reloading.",
      true,
    )
  }
}

export function recordFill(fill, user, reference) {
  const rows = read(user)
  const sign = fill.buy ? 1 : -1
  const row = {
    kind: "Paper",
    source: user.connected ? user.broker || "FYERS" : "Simulation",
    symbol: fill.id,
    recorded: new Date().toISOString(),
    direction: sign > 0 ? "Up" : "Down",
    units: fill.lots * fill.lot,
    fill: fill.price,
    reference,
    slippage: reference ? sign * (fill.price / reference - 1) : null,
  }
  // Match opposing fills FIFO for per-trade journal returns, including partial closes.
  let left = row.units
  for (const open of rows) {
    if (
      !left ||
      open.kind !== "Paper" ||
      !open.remaining ||
      open.symbol !== fill.id ||
      open.direction === row.direction
    )
      continue
    const qty = Math.min(left, open.remaining)
    open.proceeds = (open.proceeds || 0) + qty * fill.price
    open.remaining -= qty
    left -= qty
    if (!open.remaining) {
      open.exit = open.proceeds / open.opened
      open.actual = -sign * (open.exit / open.fill - 1)
      open.closed = row.recorded
    }
  }
  row.remaining = row.opened = left
  rows.push(row)
  save(user, rows)
}

export function logPrediction(user, input, result, source) {
  const rows = read(user)
  const { symbol, strategy, series } = input
  const bars = series[symbol]
  for (const row of rows) {
    if (
      row.kind !== "Prediction" ||
      row.source !== source ||
      row.symbol !== symbol ||
      row.actual != null
    )
      continue
    const i = bars.findIndex((b) => b.date === row.asOf)
    const next = i >= 0 ? bars[i + 1] : null
    if (next && next.open > 0) settle(row, next.open, next.close, next.date)
  }
  const { asOf, signal, forecast } = result.latest
  const config = JSON.stringify([
    strategy,
    input.weights,
    input.threshold,
    input.benchmark,
    input.broker,
    input.tax,
    input.slip,
  ])
  if (
    !rows.some(
      (r) =>
        r.asOf === asOf &&
        r.symbol === symbol &&
        r.config === config &&
        r.source === source,
    )
  ) {
    rows.push({
      kind: "Prediction",
      symbol,
      source,
      asOf,
      strategy,
      config,
      direction: signal,
      forecast,
      recorded: new Date().toISOString(),
      backtestAccuracy: result.stats.accuracy,
      costs: { broker: input.broker, tax: input.tax, slip: input.slip },
    })
  }
  save(user, rows)
}

// Score the outstanding daily FYERS forecasts as soon as the next final close is available.
// Keep simulated and imported series separate even when their symbols coincide.
export async function reconcileDaily(ctx) {
  const { user, api, iso } = ctx
  if (!user.connected) return 0
  const now = iso(Date.now()),
    today = now.slice(0, 10)
  const due = (r) =>
    r.kind === "Prediction" &&
    r.source === (user.broker || "FYERS") &&
    r.actual == null &&
    r.asOf < today
  const symbols = [
    ...new Set(
      read(user)
        .filter(due)
        .map((r) => r.symbol),
    ),
  ]
  let changes = 0
  let failures = 0
  const start = symbols.length
    ? (Math.floor(Date.now() / 300000) * 20) % symbols.length
    : 0
  for (const symbol of [
    ...symbols.slice(start),
    ...symbols.slice(0, start),
  ].slice(0, 20)) {
    let bars
    try {
      ;({ bars } = await api(
        "history?" + new URLSearchParams({ symbol, interval: "D" }),
      ))
    } catch {
      failures++
      continue
    }
    const closed = bars
      .map(([time, open, , , close]) => ({
        date: iso(time * 1000).slice(0, 10),
        open,
        close,
      }))
      .filter(
        (b) => b.date < today || (b.date === today && now.slice(11) >= "15:31"),
      )
      .sort((a, b) => a.date.localeCompare(b.date))
    const rows = read(user)
    for (const r of rows.filter((r) => due(r) && r.symbol === symbol)) {
      const i = closed.findIndex((b) => b.date === r.asOf)
      const next = i >= 0 && closed[i + 1]
      if (!next || !(next.open > 0 && next.close > 0)) continue
      settle(r, next.open, next.close, next.date)
      changes++
    }
    save(user, rows)
  }
  if (failures) throw Error("Some daily histories were unavailable.")
  return changes
}

function settle(row, open, close, session) {
  row.session = session
  row.reference = open
  row.exit = close
  row.actual = close / open - 1
  row.correct =
    row.direction === "Flat"
      ? null
      : Math.sign(row.actual) === (row.direction === "Up" ? 1 : -1)
}

export function journal(ctx, exportRows) {
  resetPlots()
  const rows = read(ctx.user)
  $("inputs").innerHTML =
    '<label>Merge journal JSON<input id="restoreJournal" type="file" accept=".json"></label>'
  $("restoreJournal").onchange = async (e) => {
    try {
      const file = e.target.files[0]
      if (!file) return
      if (file.size > 8 * 1024 * 1024) throw Error()
      const incoming = JSON.parse(await file.text()).rows
      if (
        !Array.isArray(incoming) ||
        incoming.length > 20000 ||
        !incoming.every(
          (r) =>
            ["Paper", "Prediction"].includes(r.kind) &&
            typeof r.symbol === "string" &&
            Number.isFinite(Date.parse(r.recorded)) &&
            ["Up", "Down", "Flat"].includes(r.direction) &&
            (r.kind === "Paper"
              ? r.fill > 0
              : r.costs &&
                [r.costs.broker, r.costs.slip, r.costs.tax].every(
                  Number.isFinite,
                )),
        )
      )
        throw Error()
      const id = (r) =>
        JSON.stringify([r.recorded, r.symbol, r.direction, r.config])
      const seen = new Set(rows.map(id))
      const extra = incoming.filter((r) => !seen.has(id(r)))
      save(
        ctx.user,
        [...rows, ...extra].sort(
          (a, b) => Date.parse(a.recorded) - Date.parse(b.recorded),
        ),
      )
      status("Merged " + extra.length + " journal records.")
      journal(ctx, exportRows)
    } catch {
      status("Choose a valid DeltaDesk journal JSON file up to 8 MiB.", true)
    }
  }
  const tracked = rows.filter(
    (r) => r.kind === "Prediction" && r.correct != null,
  )
  const fills = rows.filter((r) => r.slippage != null)
  const avg = (arr) =>
    arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : null
  const accuracy = avg(tracked.map((r) => Number(r.correct)))
  const live = tracked.filter((r) => r.liveReturn != null)
  const meanLive = avg(live.map((r) => r.liveReturn))
  const meanTest = avg(live.map((r) => r.testDaily))
  const line = rows
    .map((r, i) => [
      esc(r.kind),
      esc(r.source),
      esc(r.symbol),
      esc(r.asOf || ctx.iso(Date.parse(r.recorded))),
      esc(r.strategy || r.units),
      esc(r.direction),
      pct(r.forecast),
      fmt(r.fill ?? r.reference),
      fmt(r.exit),
      pct(r.actual),
      r.correct == null ? "—" : r.correct ? "Hit" : "Miss",
      r.slippage == null ? "—" : fmt(r.slippage * 10000),
      pct(r.liveReturn),
      pct(r.testDaily),
      r.kind === "Prediction"
        ? '<button data-settle="' + i + '">Reconcile</button>'
        : r.remaining
          ? "Open"
          : r.opened
            ? "Closed"
            : "Offset",
    ])
    .reverse()
  $("output").innerHTML =
    '<div id="indexJournal"></div>' +
    metric(
      ["Paper fills", rows.filter((r) => r.kind === "Paper").length],
      ["Scored calls", tracked.length],
      ["Accuracy", pct(accuracy)],
      [
        "Test accuracy¹",
        pct(
          avg(tracked.map((r) => r.backtestAccuracy).filter(Number.isFinite)),
        ),
      ],
      ["Slippage · bp", fmt(avg(fills.map((r) => r.slippage * 10000)))],
      ["Live mean", pct(meanLive)],
      ["Matched test", pct(meanTest)],
    ) +
    "<p>¹ Mean historical accuracy of the scored runs. Live and matched test means use reconciled trades only. Paper returns use FIFO exits.</p>" +
    (tracked.length > 1
      ? '<h2>Cumulative direction accuracy</h2><figure id="hits"></figure>'
      : "") +
    "<h2>Fills and forecasts</h2>" +
    grid(
      [
        "Type",
        "Source",
        "Instrument",
        "As of · IST",
        "Model / qty",
        "Direction",
        "Ridge",
        "Entry",
        "Exit",
        "Return",
        "Result",
        "Slip · bp",
        "Live",
        "Test",
        "Status",
      ],
      line,
      true,
    ) +
    '<div id="reconcile"></div>'
  if (tracked.length > 1) {
    let correct = 0
    graph(
      "hits",
      tracked.map((r) => r.asOf),
      [
        [
          "Hit rate",
          tracked.map((r, i) => (correct += Number(r.correct)) / (i + 1)),
        ],
      ],
      pct,
      165,
    )
  }
  exportRows(rows)
  $("output")
    .querySelectorAll("[data-settle]")
    .forEach(
      (button) =>
        (button.onclick = () => {
          const row = rows[Number(button.dataset.settle)]
          $("reconcile").innerHTML =
            "<h2>" +
            esc(row.symbol) +
            " · next session after " +
            esc(row.asOf) +
            "</h2>" +
            "<p>Use the observed session open and close. Optional live execution prices compare a long trade with the modeled net return for that day. No broker action.</p>" +
            '<form id="match"><div class="pair"><label>Session date<input id="matchDay" type="date" required></label>' +
            ["Open", "Close", "Live entry", "Live exit", "Live costs per unit"]
              .map(
                (label, i) =>
                  "<label>" +
                  label +
                  '<input id="m' +
                  i +
                  '" type="number" step="any" min="' +
                  (i === 4 ? 0 : 0.000001) +
                  '" ' +
                  (i < 2 ? "required" : "") +
                  "></label>",
              )
              .join("") +
            '</div><button class="blue">Save outcome</button></form>'
          $("matchDay").value = row.session || ""
          ;[
            row.reference,
            row.exit,
            row.fill,
            row.liveExit,
            row.liveCosts,
          ].forEach((v, i) => ($("m" + i).value = v ?? ""))
          $("match").onsubmit = (e) => {
            e.preventDefault()
            const [o, c, entry, exit, cost] = [0, 1, 2, 3, 4].map(
              (i) => $("m" + i).valueAsNumber,
            )
            const day = $("matchDay").value
            if (
              day <= row.asOf ||
              day > ctx.iso(Date.now()).slice(0, 10) ||
              !!entry !== !!exit ||
              (entry && row.direction !== "Up")
            )
              return status(
                "Use a later observed session. Enter both live prices for an Up signal, or leave both blank.",
                true,
              )
            settle(row, o, c, day)
            row.fill = entry || null
            row.liveExit = exit || null
            row.liveCosts = cost || 0
            row.slippage = entry ? entry / o - 1 : null
            row.liveReturn = entry
              ? (exit - entry - row.liveCosts) / entry
              : null
            if (entry) {
              const { broker, tax, slip } = row.costs
              row.testDaily =
                (c * (1 - slip / 10000) * (1 - (broker + tax) / 10000)) /
                  (o * (1 + slip / 10000) * (1 + (broker + tax) / 10000)) -
                1
            } else row.testDaily = null
            save(ctx.user, rows)
            status("Outcome recorded.")
            journal(ctx, exportRows)
          }
          $("matchDay").focus()
        }),
    )
}
