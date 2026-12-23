// Average-cost accounting for local, immediate paper fills.
export function positions(orders) {
  const records = new Map()
  for (const fill of orders) {
    const p = records.get(fill.id) ?? { ...fill, qty: 0, avg: 0, realized: 0 }
    const delta = (fill.buy ? 1 : -1) * fill.lot * fill.lots
    if (delta * p.qty >= 0) {
      p.avg = (p.avg * p.qty + fill.price * delta) / (p.qty + delta)
    } else {
      const closed = Math.min(Math.abs(p.qty), Math.abs(delta))
      p.realized += closed * Math.sign(p.qty) * (fill.price - p.avg)
      if (Math.abs(delta) > Math.abs(p.qty)) p.avg = fill.price
      else if (delta === -p.qty) p.avg = 0
    }
    p.qty += delta
    records.set(fill.id, p)
  }
  return Array.from(records.values())
}

// Small bounded moves around the closing snapshot. No attempt to forecast IV or time decay.
export function simulate(base, moves) {
  const data = structuredClone(base)
  for (const [key, b] of Object.entries(data.books)) {
    const spot = b.spot,
      diff = moves[key]
    b.spot += diff
    for (const f of b.futures) f.price = Number((f.price + diff).toFixed(2))
    for (const chain of Object.values(b.options)) {
      for (const x of chain) {
        if (!x.price) continue
        const delta =
          1 / (1 + Math.exp((x.strike - spot) / (spot * 0.006))) -
          (x.side === "PE" ? 1 : 0)
        x.price = Math.max(1, Math.round((x.price + delta * diff) * 20)) / 20
      }
    }
  }
  return data
}
