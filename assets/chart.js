const $ = (id) => document.getElementById(id)
const canvas = document.querySelector("canvas")
const c = canvas.getContext("2d")
const green = "#29c89e",
  red = "#f45f75",
  gray = "#96a4bb"
let bars = [],
  frame = "5m",
  line = false,
  hover,
  drag,
  count,
  offset = 0,
  spacing = 8
const money = (n) =>
  n.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })

export function aggregate(book, label) {
  if (label === "1D") return book.daily
  const minutes = label === "1h" ? 60 : parseInt(label)
  const out = []
  for (const row of book.bars) {
    const [stamp, o, h, l, x] = row
    const t = Number(stamp.slice(11, 13)) * 60 + Number(stamp.slice(14))
    const start = t - ((t - 555) % minutes)
    const time =
      stamp.slice(0, 11) +
      String(Math.floor(start / 60)).padStart(2, "0") +
      ":" +
      String(start % 60).padStart(2, "0")
    const prev = out.at(-1)
    if (prev?.[0] === time) {
      prev[2] = Math.max(prev[2], h)
      prev[3] = Math.min(prev[3], l)
      prev[4] = x
    } else out.push([time, o, h, l, x])
  }
  return out
}

export function chart(book, label, reset = false) {
  frame = label
  bars = aggregate(book, label)
  if (reset) {
    count = undefined
    offset = 0
    hover = null
  }
  draw()
}
function indicators() {
  let a = bars[0][4],
    b = a,
    gain = 0,
    loss = 0
  return bars.map((r, i) => {
    const x = r[4],
      d = x - (bars[i - 1]?.[4] ?? x)
    a += (2 / 21) * (x - a)
    b += (2 / 51) * (x - b)
    gain =
      (gain * Math.min(i - 1, 13) + Math.max(d, 0)) /
      Math.max(1, Math.min(i, 14))
    loss =
      (loss * Math.min(i - 1, 13) + Math.max(-d, 0)) /
      Math.max(1, Math.min(i, 14))
    return [
      a,
      b,
      i < 14 ? null : gain + loss ? (100 * gain) / (gain + loss) : 50,
    ]
  })
}
function path(points, color, width = 1, dash = []) {
  c.beginPath()
  c.strokeStyle = color
  c.setLineDash(dash)
  c.lineWidth = width
  points.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y)))
  c.stroke()
  c.setLineDash([])
}
function text(msg, x, y, color = gray, align = "left", size = 11) {
  c.font = size + 'px "Segoe UI", Arial, sans-serif'
  c.fillStyle = color
  c.textAlign = align
  c.textBaseline = "middle"
  c.fillText(msg, x, y)
}
function rect(x, y, w, h, color) {
  c.fillStyle = color
  c.fillRect(x, y, w, h)
}
function draw() {
  const W = canvas.clientWidth,
    H = canvas.clientHeight,
    dpr = devicePixelRatio
  if (!W || !H) return
  canvas.width = W * dpr
  canvas.height = H * dpr
  c.scale(dpr, dpr)
  if (!bars.length) {
    text("No chart history available", W / 2, H / 2, gray, "center", 14)
    return
  }
  const w = W - (W < 470 ? 64 : 76),
    bottom = H - 26
  const panel = $("rsi").checked
    ? Math.min(110, Math.max(67, bottom * 0.24))
    : 0
  const h = bottom - panel
  const n = Math.min(bars.length, count ?? Math.min(75, Math.floor(w / 5.5)))
  offset = Math.max(0, Math.min(bars.length - n, offset))
  const start = bars.length - offset - n,
    view = bars.slice(start, start + n),
    ind = indicators().slice(start, start + n)
  const issues = [$("ema").checked, $("ema2").checked]
  const extra = ind.flatMap((r) => r.slice(0, 2).filter((_, i) => issues[i]))
  const hi = Math.max(...view.map((r) => r[2]), ...extra),
    lo = Math.min(...view.map((r) => r[3]), ...extra)
  const range = hi - lo || 1,
    top = 48
  spacing = (w - 23) / n
  const X = (i) => Math.round(6 + (i + 0.5) * spacing) + 0.5,
    Y = (p) => top + ((hi - p) / range) * (h - top - 14)
  const step = range / Math.max(3, Math.floor((h - top) / 42))
  const unit = 10 ** Math.floor(Math.log10(step))
  const tick =
    [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((t) => t >= step / unit) * unit
  for (let p = Math.ceil(lo / tick) * tick; p <= hi + tick * 0.25; p += tick) {
    const y = Math.round(Y(p)) + 0.5
    path(
      [
        [0, y],
        [w, y],
      ],
      "#212936",
    )
    text(money(p), W - 8, y, gray, "right")
  }
  const every = Math.ceil(83 / spacing)
  for (let i = Math.floor(every / 2); i < n; i += every) {
    const x = X(i),
      t = view[i][0]
    path(
      [
        [x, 40],
        [x, bottom],
      ],
      "#1e2632",
    )
    text(
      frame === "1D" ? t.slice(5, 10) : t.slice(11),
      x,
      H - 13,
      gray,
      "center",
    )
  }
  path(
    [
      [w, 0],
      [w, bottom],
      [0, bottom],
    ],
    "#293141",
  )
  if (line) {
    path(
      view.map((r, i) => [X(i), Y(r[4])]),
      "#579aff",
      1.7,
    )
  } else
    view.forEach(([, o, high, low, close], i) => {
      const x = X(i),
        color = close >= o ? green : red
      const body = Math.max(1, Math.floor(spacing * 0.36) * 2 + 1)
      path(
        [
          [x, Y(high)],
          [x, Y(low)],
        ],
        color,
      )
      rect(
        x - body / 2,
        Math.min(Y(o), Y(close)),
        body,
        Math.max(1.2, Math.abs(Y(o) - Y(close))),
        color,
      )
    })
  const j = hover
    ? Math.max(0, Math.min(n - 1, Math.floor((hover.x - 6) / spacing)))
    : n - 1
  const active = view[j],
    row = ind[j]
  const small = W < 530
  let dx = 12
  ;["O", "H", "L", "C"].forEach((l, i) => {
    text(l, dx, 15)
    const val = small ? active[i + 1].toFixed(1) : money(active[i + 1])
    text(
      val,
      dx + 13,
      15,
      active[4] >= active[1] ? green : red,
      "left",
      small ? 11 : 12,
    )
    dx += small ? 61 : 80
  })
  if (W > 450) text(active[0].slice(0, 10), W - 10, 15, gray, "right")
  dx = 12
  issues.forEach((on, i) => {
    if (!on) return
    const color = i ? "#70a5ff" : "#efb359"
    path(
      ind.map((r, k) => [X(k), Y(r[i])]),
      color,
      1.45,
    )
    text("EMA " + (i ? 50 : 20) + "   " + money(row[i]), dx, 33, color)
    dx += 112
  })
  function priceTag(y, val, color) {
    path(
      [
        [0, y],
        [w, y],
      ],
      color,
      1,
      [3, 4],
    )
    rect(w, y - 10, W - w, 20, color)
    text(money(val), (W + w) / 2, y, "#0a121b", "center")
  }
  const last = view.at(-1)
  priceTag(Y(last[4]), last[4], last[4] >= last[1] ? green : red)
  if (panel) {
    path(
      [
        [0, h],
        [W, h],
      ],
      "#303846",
    )
    const ry = (value) => h + panel * (1 - value / 100)
    rect(0, ry(70), w, panel * 0.4, "#9b74ff0e")
    for (const value of [70, 30]) {
      path(
        [
          [0, ry(value)],
          [w, ry(value)],
        ],
        "#454057",
        1,
        [4, 4],
      )
      text(String(value), W - 12, ry(value), gray, "right")
    }
    path(
      ind
        .map((r, i) => [X(i), r[2] === null ? null : ry(r[2])])
        .filter((p) => p[1] !== null),
      "#b397ff",
      1.5,
    )
    text("RSI 14   " + (row[2]?.toFixed(2) ?? "—"), 12, h + 13, "#c0a6ff")
  }
  if (hover && hover.x < w) {
    const x = X(j),
      y = hover.y
    path(
      [
        [x, 40],
        [x, bottom],
      ],
      "#8593ac",
      1,
      [4, 4],
    )
    if (y >= top && y < h)
      priceTag(y, hi - ((y - top) * range) / (h - top - 14), "#b3c1d6")
    const labelX = Math.min(w - 58, Math.max(58, x))
    rect(labelX - 58, bottom, 116, 25, "#334158")
    text(active[0], labelX, H - 13, "white", "center")
  }
}
canvas.onpointerdown = (e) => {
  drag = [e.offsetX, offset]
  canvas.setPointerCapture(e.pointerId)
}
canvas.onpointermove = (e) => {
  hover = { x: e.offsetX, y: e.offsetY }
  if (drag) offset = drag[1] + Math.round((e.offsetX - drag[0]) / spacing)
  draw()
}
canvas.onlostpointercapture = () => (drag = null)
canvas.onpointerleave = () => {
  hover = null
  draw()
}
canvas.onwheel = (e) => {
  if (e.ctrlKey) return
  e.preventDefault()
  count = Math.min(
    bars.length,
    220,
    Math.max(
      15,
      (count ?? Math.min(75, Math.floor((canvas.clientWidth - 75) / 5.5))) +
        Math.sign(e.deltaY) * 8,
    ),
  )
  draw()
}
$("reset").onclick = () => {
  count = undefined
  offset = 0
  draw()
}
$("style").onclick = () => {
  line = !line
  $("style").setAttribute("aria-pressed", line)
  draw()
}
$("indicator").onclick = () => {
  const r = $("indicator").getBoundingClientRect()
  $("menu").style.left = Math.min(r.left, innerWidth - 145) + "px"
  $("menu").style.top = r.bottom + "px"
  $("menu").togglePopover()
}
$("menu").onchange = draw
$("expand").onclick = () => $("chart").classList.toggle("full")
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") $("chart").classList.remove("full")
})
new ResizeObserver(draw).observe(canvas)
