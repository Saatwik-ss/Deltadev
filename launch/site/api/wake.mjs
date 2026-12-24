import { readFlag, renderReady } from "../lib/check.mjs"

export default async function wake(req, res) {
  res.setHeader("Cache-Control", "private, no-store")
  if (req.method !== "GET") {
    res.setHeader("Allow", "GET")
    return res.status(405).end()
  }
  const worker = process.env.WAKE_WORKER_URL
  let ready = false
  if (worker && /^https:\/\/deltadesk-wake-zwrd\.[a-z0-9-]+\.workers\.dev\/wake$/.test(worker)) {
    try {
      ready = await readFlag(worker, "ready", AbortSignal.timeout(6500))
    } catch {
      // A second route can wake Render even when one gateway times out.
    }
  }
  const via = ready ? "worker" : "direct"
  if (!ready) ready = await renderReady(6000)
  return res.status(200).json({ ready, via })
}
