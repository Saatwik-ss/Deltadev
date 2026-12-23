// Offline simulator. No prices or metrics in this file are exchange observations.
export const instruments = [
  ["NSE:RELIANCE-EQ", "Reliance Industries", 1458.35, 1.24],
  ["NSE:NIFTY50-INDEX", "Nifty 50", 25224.8, 0.47],
  ["NSE:NIFTYBANK-INDEX", "Bank Nifty", 55917.15, -0.31],
  ["NSE:HDFCBANK-EQ", "HDFC Bank", 934.2, 0.72],
  ["NSE:INFY-EQ", "Infosys", 1612.7, -1.52],
  ["NSE:TCS-EQ", "Tata Consultancy Services", 3235.4, 0.64],
  ["NSE:ICICIBANK-EQ", "ICICI Bank", 1402.55, 1.75],
  ["NSE:SBIN-EQ", "State Bank of India", 863.8, -0.58],
  ["NSE:BHARTIARTL-EQ", "Bharti Airtel", 1943.5, 0.86],
  ["NSE:ITC-EQ", "ITC", 422.6, -0.26],
  ["BSE:RELIANCE-A", "Reliance Industries", 1458.15, 1.22],
  ["BSE:TCS-A", "Tata Consultancy Services", 3235.75, 0.61],
].map(([symbol, name, price, pct], i) => ({
  symbol,
  name,
  price,
  pct,
  venue: symbol.slice(0, 3),
  lot: 1,
  kind: symbol.endsWith("INDEX") ? "INDEX" : "CASH",
  tick: 0.05,
  i,
}))
const seed = (s) => () =>
  (s = (Math.imul(1664525, s) + 1013904223) >>> 0) / 4294967296
export function candles(s, frame) {
  const random = seed(29 + s.i * 3)
  const step = frame === "1D" ? 1440 : frame === "1h" ? 60 : parseInt(frame)
  const n = frame === "1D" ? 120 : Math.ceil(375 / step)
  const end = Date.UTC(2026, 0, 15, 9, 15)
  const moves = Array.from({ length: n }, () => random() - 0.48)
  let p = s.price * (1 - 0.003 * moves.reduce((a, b) => a + b, 0))
  return moves.map((m, i) => {
    const open = p
    p += s.price * m * 0.003
    const time = new Date(end + (frame === "1D" ? i - n : i) * step * 60000)
      .toISOString()
      .slice(0, 16)
      .replace("T", " ")
    return [
      time,
      open,
      Math.max(open, p) + random() * s.price * 0.0009,
      Math.min(open, p) - random() * s.price * 0.0009,
      p,
    ]
  })
}
export function quote(s) {
  const bars = candles(s, "5m")
  return {
    price: s.price,
    change: (s.price * s.pct) / (100 + s.pct),
    pct: s.pct,
    open: bars[0][1],
    high: Math.max(...bars.map((r) => r[2])),
    low: Math.min(...bars.map((r) => r[3])),
    volume: 1562392 * (s.i + 1),
    spark: bars.map((x) => x[4]),
  }
}
export function depth(s) {
  const levels = (sign) =>
    [1, 2, 3, 4, 5].map((i) => [
      s.price + i * sign * 0.05,
      Math.floor(3000 + Math.cos(i * 13 + sign * i * 2) * 2498),
    ])
  return { bid: levels(-1), ask: levels(1) }
}
export function chain() {
  const rows = []
  for (let i = -7; i <= 7; i++) {
    for (const side of ["CE", "PE"]) {
      const strike = 25200 + 50 * i
      const price = 150 * Math.exp(((side === "CE" ? -1 : 1) * i) / 6)
      const symbol = "NSE:DEMO" + strike + side
      rows.push({
        strike,
        side,
        price,
        symbol,
        oi: Math.round(145000 * (1 + Math.cos(i + (side === "CE" ? 1 : -1)))),
      })
      if (!instruments.some((s) => s.symbol === symbol))
        instruments.push({
          symbol,
          name: "Simulated Nifty " + side,
          i: i + 14,
          lot: 65,
          tick: 0.05,
          price,
          pct: i * 2,
          venue: "NSE",
          kind: side,
        })
    }
  }
  return { expiries: [["", "Demo expiry"]], rows }
}
