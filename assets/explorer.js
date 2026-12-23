import { $, esc, options, select, grid, status, fmt } from "./research-ui.js"

let catalog
const defaultRoute = "/technical/sma"
const display = (v) =>
  typeof v === "object" && v !== null
    ? JSON.stringify(v)
    : typeof v === "number" && !Number.isInteger(v)
      ? Number(v.toPrecision(8))
      : v
const pathLabel = (path) =>
  path.split("/").slice(2).join(" / ").replaceAll("_", " ")
const rowsOf = (results) =>
  [results ?? []]
    .flat()
    .map((x) =>
      x && typeof x === "object" && !Array.isArray(x) ? x : { value: x },
    )

function fieldHtml(p, i) {
  const id = "arg" + i,
    label = p.name.replaceAll("_", " ") + (p.optional ? "" : " *")
  const title = esc(p.description || p.type)
  const required = p.optional ? "" : " required"
  const val = p.default ?? ""
  let control
  if (
    p.name === "data" ||
    p.type?.startsWith("list") ||
    p.type?.startsWith("dict")
  ) {
    const auto = p.name === "data" ? "@history" : ""
    control =
      '<textarea id="' +
      id +
      '" placeholder="JSON"' +
      required +
      ">" +
      auto +
      "</textarea>"
  } else if (p.type?.startsWith("bool")) {
    control =
      '<select id="' +
      id +
      '">' +
      options(["false", "true"], String(p.default ?? false)) +
      "</select>"
  } else if (
    Array.isArray(p.choices) &&
    p.choices.length &&
    p.choices.every((x) => typeof x === "string")
  ) {
    control =
      '<select id="' +
      id +
      '"' +
      required +
      ">" +
      options(["", ...p.choices], val) +
      "</select>"
  } else {
    const type = /^(int|float)( \| None)?$/.test(p.type)
      ? "number"
      : p.type?.startsWith("date ") || p.type === "date"
        ? "date"
        : "text"
    control =
      '<input id="' +
      id +
      '" type="' +
      type +
      '" step="any" value="' +
      esc(val) +
      '"' +
      required +
      ">"
  }
  return (
    '<label for="' +
    id +
    '" title="' +
    title +
    '">' +
    esc(label) +
    "</label>" +
    control
  )
}
export function explorer({
  ctx,
  history,
  value,
  info,
  clearOutput,
  exportsFor,
  active,
  usePrices,
  useEvents,
}) {
  let route,
    schema,
    fields = [],
    request = 0,
    last = []
  const api = (action, body) => ctx.api("lab/" + action, body)
  function error(e) {
    if (active()) status(e.message, true)
  }
  function renderFields() {
    const provider = $("provider")?.value
    fields = [
      ...new Map(
        [
          ...(schema.fields.standard || []),
          ...(schema.fields[provider] || []),
        ].map((p) => [p.name, p]),
      ).values(),
    ]
    $("paramFields").innerHTML = fields.map(fieldHtml).join("")
    $("compute").disabled = false
  }
  async function describe() {
    const id = ++request
    clearOutput()
    route = value("routeList")
    $("commandArgs").replaceChildren()
    $("compute").disabled = true
    if (!route) {
      status("No matching commands. Clear the filter to search all providers.")
      return
    }
    info(route.slice(1).replaceAll("/", "."), "Loading parameters…")
    const description = await api("describe", { route })
    if (id !== request || !active()) return
    schema = description
    const providers = Object.keys(schema.fields).filter((x) => x !== "standard")
    info(route.slice(1).replaceAll("/", "."), schema.description)
    $("commandArgs").innerHTML =
      (providers.length ? select("provider", "Provider", providers) : "") +
      '<div id="paramFields"></div>'
    if ($("provider")) $("provider").onchange = renderFields
    renderFields()
    $("output").innerHTML =
      "<h2>Command parameters</h2>" +
      grid(
        ["Name", "Type", "Default"],
        fields.map((p) => [p.name, p.type, display(p.default)]),
      ) +
      "<p>Use @history for the selected instrument’s daily bars, @last for the previous result, or paste a JSON array. Fields marked * are required.</p>" +
      '<div id="descriptions"></div>'
    $("descriptions").innerHTML = fields
      .filter((p) => p.description)
      .map(
        (p) => "<p><b>" + esc(p.name) + "</b> · " + esc(p.description) + "</p>",
      )
      .join("")
  }
  function filter() {
    const category = value("category"),
      query = value("commandFilter").toLowerCase().trim().split(/\s+/)
    const matches = catalog.filter(
      (x) =>
        (!category || x.path.split("/")[1] === category) &&
        query.every((w) =>
          (x.path + " " + x.summary + " " + x.providers.join(" "))
            .toLowerCase()
            .includes(w),
        ),
    )
    $("routeCount").textContent = matches.length + " commands"
    $("routeList").innerHTML = options(
      matches.map((x) => [
        x.path,
        category ? pathLabel(x.path) : x.path.slice(1).replaceAll("/", "."),
      ]),
      route || defaultRoute,
    )
    if ($("routeList").selectedIndex < 0 && matches.length)
      $("routeList").selectedIndex = 0
    describe().catch(error)
  }
  async function init() {
    status("Reading installed OpenBB extensions…")
    catalog ??= (await api("catalog", {})).routes
    if (!active()) return
    const categories = [...new Set(catalog.map((x) => x.path.split("/")[1]))]
    $("inputs").innerHTML =
      select(
        "category",
        "Namespace",
        [["", "All providers"], ...categories],
        "technical",
      ) +
      '<label>Search commands<input type="search" id="commandFilter" placeholder="e.g. income, GDP or MACD"></label>' +
      '<label><span id="routeCount"></span><select id="routeList" size="9"></select></label><div id="commandArgs"></div>'
    $("category").onchange = filter
    let timer
    $("commandFilter").oninput = () => {
      $("category").value = ""
      clearTimeout(timer)
      timer = setTimeout(() => {
        if (active()) filter()
      }, 230)
    }
    $("routeList").onchange = () => describe().catch(error)
    $("labNotes").innerHTML =
      "<p>Local SDK · provider credentials stay on the server. First execution may take a minute. Extra feeds appear under extra.</p>"
    filter()
  }
  function render(result, args, provider) {
    const rows = rowsOf(result.results)
    last = rows
    const keys = [...new Set(rows.slice(0, 500).flatMap((x) => Object.keys(x)))]
    const prices =
      keys.includes("date") && keys.includes("close") && keys.includes("open")
    const calendar = keys.find((k) =>
      [
        "date",
        "ex_date",
        "ex_dividend_date",
        "report_date",
        "release_date",
        "earnings_date",
      ].includes(k),
    )
    const series = keys.filter((k) =>
      rows.slice(0, 100).some((r) => typeof r[k] === "number"),
    )
    const chart = result.chart?.data ? result.chart : null
    const warnings = (result.warnings || [])
      .map((x) => esc(x.message || display(x)))
      .join(" · ")
    const axis =
      calendar ||
      keys.find((k) =>
        ["tenor", "strike", "maturity", "symbol", "expiration"].includes(k),
      ) ||
      keys[0]
    const details = rows
      .slice(0, 500)
      .map((row, i) => [
        '<button data-detail="' + i + '">View</button>',
        ...keys.map((k) => esc(display(row[k]))),
      ])
    $("output").innerHTML =
      "<p>" +
      esc(result.provider || provider || "Local") +
      " · " +
      rows.length +
      " rows" +
      (rows.length > 500 ? " · previewing 500" : "") +
      "</p>" +
      (warnings ? "<p>" + warnings + "</p>" : "") +
      '<div class="actions">' +
      (prices ? '<button id="sendBars">Use price history</button>' : "") +
      (calendar
        ? '<button id="sendEvents">Study dates as events</button>'
        : "") +
      (!chart && series.length && rows.length > 1
        ? select(
            "column",
            "Plot",
            series,
            series.includes("close") ? "close" : series[0],
          )
        : "") +
      "</div>" +
      '<div class="plot" id="plotResult" hidden></div>' +
      grid(["Record", ...keys], details, true) +
      '<pre id="record"></pre>'
    $("output")
      .querySelectorAll("[data-detail]")
      .forEach(
        (b) =>
          (b.onclick = () => {
            $("record").textContent = JSON.stringify(
              rows[b.dataset.detail],
              null,
              2,
            )
            $("record").scrollIntoView({ block: "nearest" })
          }),
      )
    function plot() {
      const key = $("column")?.value
      const content = chart || {
        data: [
          {
            x: rows.map((r, i) => (axis !== key ? r[axis] : i)),
            y: rows.map((r) => r[key]),
            type: "scatter",
            mode: "lines+markers",
            name: key,
            line: { color: "#2c9bd0" },
          },
        ],
      }
      const frame = document.createElement("iframe")
      frame.title = "Interactive Plotly chart"
      frame.onload = () =>
        frame.contentWindow.postMessage(content, location.origin)
      frame.src = "/charts/frame"
      $("plotResult").hidden = false
      $("plotResult").replaceChildren(frame)
    }
    if (chart || $("column")) plot()
    if ($("column")) $("column").onchange = plot
    if (prices)
      $("sendBars").onclick = () => {
        const series = Object.create(null)
        for (const row of rows) {
          const s = row.symbol || args.symbol || "Imported"
          ;(series[s] ??= []).push({
            ...row,
            date: String(row.date).slice(0, 10),
          })
        }
        usePrices(series)
      }
    if (calendar)
      $("sendEvents").onclick = () =>
        useEvents(
          rows
            .slice(0, 500)
            .filter((r) => r[calendar])
            .map(
              (r) =>
                String(r[calendar]).slice(0, 10) +
                ", " +
                (r.symbol || "") +
                " " +
                (r.event || r.name || pathLabel(route)),
            )
            .join("\n"),
        )
    exportsFor(
      { created: new Date().toISOString(), route, provider, args, result },
      rows,
    )
  }
  async function run() {
    const id = ++request
    try {
      clearOutput()
      $("compute").disabled = true
      status("Running " + route + " · the first SDK call may take a minute…")
      const args = {}
      const provider = $("provider")?.value
      for (const [i, p] of fields.entries()) {
        const el = $("arg" + i),
          v = el.value.trim()
        if (!v) continue
        if (el.tagName === "TEXTAREA") {
          if (v === "@history") args[p.name] = await history(value("labAsset"))
          else if (v === "@last" && last.length) args[p.name] = last
          else args[p.name] = JSON.parse(v)
        } else if (el.type === "number") args[p.name] = Number(v)
        else if (p.type?.startsWith("bool")) args[p.name] = v === "true"
        else args[p.name] = v
        if (!active() || id !== request) return
      }
      const result = await api("query", { route, args, provider })
      if (!active() || id !== request) return
      status()
      render(result, args, provider)
      $("inputToggle").setAttribute("aria-expanded", "false")
      $("study").scrollIntoView({ block: "nearest" })
    } catch (e) {
      if (id === request) error(e)
    } finally {
      if (active() && id === request) $("compute").disabled = false
    }
  }
  init().catch(error)
  return { run }
}
