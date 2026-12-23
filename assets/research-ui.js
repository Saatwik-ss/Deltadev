export const $ = (id) => document.getElementById(id)
export const esc = (value) =>
  String(value ?? "—")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll('"', "&quot;")
export const fmt = (n, digits = 2) =>
  n == null
    ? "—"
    : Number(n).toLocaleString("en-IN", {
        maximumFractionDigits: digits,
        minimumFractionDigits: digits,
      })
export const pct = (n) => (n == null ? "—" : fmt(n * 100) + "%")
export const metric = (...items) =>
  '<div class="metrics">' +
  items
    .map(
      ([label, value, n]) =>
        "<div><span>" +
        esc(label) +
        '</span><b class="' +
        (n > 0 ? "up" : n < 0 ? "down" : "") +
        '">' +
        esc(value) +
        "</b></div>",
    )
    .join("") +
  "</div>"
export const options = (pairs, selected) =>
  pairs
    .map((item) => {
      const [key, label] = Array.isArray(item) ? item : [item, item]
      return (
        '<option value="' +
        esc(key) +
        '"' +
        ([selected].flat().includes(key) ? " selected" : "") +
        ">" +
        esc(label) +
        "</option>"
      )
    })
    .join("")
export const select = (id, label, pairs, selected) =>
  "<label>" +
  esc(label) +
  '<select id="' +
  id +
  '">' +
  options(pairs, selected) +
  "</select></label>"
export const field = (id, label, v, min = 0, max = 500, step = "any") =>
  "<label>" +
  esc(label) +
  '<input id="' +
  id +
  '" type="number" value="' +
  esc(v) +
  '" min="' +
  min +
  '" max="' +
  max +
  '" step="' +
  step +
  '" required></label>'
export function grid(head, rows, html = false) {
  if (!rows.length) return "<p>No records for this sample.</p>"
  return (
    '<div class="grid"><table><thead><tr>' +
    head.map((h) => "<th>" + esc(h) + "</th>").join("") +
    "</tr></thead><tbody>" +
    rows
      .map(
        (row) =>
          "<tr>" +
          row.map((x) => "<td>" + (html ? x : esc(x)) + "</td>").join("") +
          "</tr>",
      )
      .join("") +
    "</tbody></table></div>"
  )
}
export function status(text = "", error = false) {
  $("labStatus").hidden = !text
  $("labStatus").classList.toggle("error", error)
  $("labStatus").textContent = text
}
export function download(name, body, type) {
  const link = document.createElement("a")
  link.href = URL.createObjectURL(new Blob([body], { type }))
  link.download = "deltadesk-" + name
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 2000)
}
export function csv(name, rows) {
  const keys = Array.from(new Set(rows.flatMap((r) => Object.keys(r))))
  function quote(v) {
    let s =
      typeof v === "object" && v !== null ? JSON.stringify(v) : String(v ?? "")
    if (typeof v !== "number" && /^[\s]*[=+@-]/.test(s)) s = "'" + s
    return '"' + s.replaceAll('"', '""') + '"'
  }
  download(
    name + ".csv",
    [keys, ...rows.map((r) => keys.map((k) => r[k]))]
      .map((r) => r.map(quote).join(","))
      .join("\r\n"),
    "text/csv;charset=utf-8",
  )
}
export function parseData(text) {
  if (text.trimStart().startsWith("{")) return JSON.parse(text)
  const [header, ...lines] = text
    .replace(/^\uFEFF/, "")
    .trim()
    .split(/\r?\n/)
  const keys = header
    .toLowerCase()
    .split(",")
    .map((x) => x.trim())
  const series = Object.create(null)
  for (const line of lines) {
    const cells = line.split(",").map((x) => x.trim())
    const row = Object.fromEntries(
      keys.map((k, i) => [
        k,
        ["date", "symbol"].includes(k)
          ? cells[i]
          : cells[i]
            ? Number(cells[i])
            : null,
      ]),
    )
    if (!row.symbol || !row.date || !(row.open > 0 && row.close > 0))
      throw Error("CSV needs symbol,date,open,close. Use one session per row.")
    ;(series[row.symbol] ??= []).push(row)
  }
  return { series }
}

const plots = new Map()
const observer = new ResizeObserver((entries) => {
  for (const { target } of entries) plots.get(target)?.()
})
export function resetPlots() {
  observer.disconnect()
  plots.clear()
}

// Numeric series share one axis. Missing points split paths rather than implying interpolation.
export function graph(id, labels, series, format = fmt, height = 220) {
  const figure = $(id)
  const numbers = series.flatMap((s) => s[1]).filter(Number.isFinite)
  if (!numbers.length || !labels.length) {
    figure.textContent = "No numeric observations."
    return
  }
  const low = Math.min(...numbers),
    high = Math.max(...numbers)
  const range = high - low || Math.abs(high) * 0.02 || 1
  const numeric = labels.every(Number.isFinite)
  const label = (i) => (numeric ? fmt(labels[i]) : labels[i])
  const span = numeric ? labels.at(-1) - labels[0] : labels.length - 1
  function render() {
    const width = Math.floor(figure.clientWidth)
    if (width < 100) return
    const left = 3,
      right = width - Math.max(68, format(high).length * 7 + 6)
    const x = (i) =>
      left +
      ((right - left) * (numeric ? labels[i] - labels[0] : i)) / (span || 1)
    const y = (v) => 12 + ((high - v) / range) * (height - 43)
    let body = ""
    for (let i = 0; i <= 4; i++) {
      const v = high - (range * i) / 4,
        pos = y(v)
      body +=
        '<path stroke="#283445" d="M3 ' +
        pos +
        "H" +
        right +
        '"/><text x="' +
        (right + 7) +
        '" y="' +
        (pos + 4) +
        '">' +
        esc(format(v)) +
        "</text>"
    }
    for (const [i, anchor] of [
      [0, "start"],
      [labels.length - 1, "end"],
    ])
      body +=
        '<text x="' +
        x(i) +
        '" y="' +
        (height - 6) +
        '" text-anchor="' +
        anchor +
        '">' +
        esc(label(i)) +
        "</text>"
    series.forEach(([, values], j) => {
      const line = values
        .map((v, i) =>
          Number.isFinite(v)
            ? (Number.isFinite(values[i - 1]) ? "L" : "M") +
              x(i).toFixed(2) +
              " " +
              y(v).toFixed(2)
            : "",
        )
        .join(" ")
      body +=
        '<path fill="none" stroke="currentColor" stroke-width="1.9" class="series' +
        j +
        '" d="' +
        line +
        '"/>'
    })
    figure.innerHTML =
      '<figcaption></figcaption><svg role="img" aria-label="' +
      esc(series.map((s) => s[0]).join(" and ")) +
      '" viewBox="0 0 ' +
      width +
      " " +
      height +
      '" fill="#a2afc2" font-size="11">' +
      body +
      '<line y1="6" y2="' +
      (height - 28) +
      '" stroke="#8498b7" stroke-dasharray="3 4"/></svg>'
    const svg = figure.querySelector("svg"),
      cursor = svg.querySelector("line")
    function hover(i) {
      cursor.setAttribute("x1", x(i))
      cursor.setAttribute("x2", x(i))
      figure.firstChild.innerHTML =
        esc(label(i)) +
        series
          .map(
            ([name, values], j) =>
              '<span class="series' +
              j +
              '">' +
              esc(name) +
              " " +
              esc(format(values[i])) +
              "</span>",
          )
          .join("")
    }
    svg.onpointermove = (e) => {
      const position = e.clientX - svg.getBoundingClientRect().left
      let lo = 0,
        hi = labels.length - 1
      while (lo < hi) {
        const mid = (lo + hi) >> 1
        if (position < (x(mid) + x(mid + 1)) / 2) hi = mid
        else lo = mid + 1
      }
      hover(lo)
    }
    svg.onpointerleave = () => hover(labels.length - 1)
    hover(labels.length - 1)
  }
  plots.set(figure, render)
  observer.observe(figure)
  render()
}
