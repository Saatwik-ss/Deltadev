import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { test } from "node:test"
import vm from "node:vm"
import worker from "./worker/index.mjs"
import wake from "./site/api/wake.mjs"

const endpoint = "https://deltadesk-wake-zwrd.example.workers.dev/wake"
const render = "https://deltadev-zwrd.onrender.com"
const success = () => Response.json({ ok: true })

function setup(t, answers) {
  const calls = []
  const previous = process.env.WAKE_WORKER_URL
  process.env.WAKE_WORKER_URL = endpoint
  t.after(() => {
    if (previous === undefined) delete process.env.WAKE_WORKER_URL
    else process.env.WAKE_WORKER_URL = previous
  })
  t.mock.method(globalThis, "fetch", async (url, options) => {
    calls.push([url, options])
    return answers.shift()()
  })
  return calls
}

async function api(method = "GET") {
  const output = {
    setHeader() {}, status(value) { this.code = value; return this },
    json(value) { this.data = value }, end() {},
  }
  await wake({ method }, output)
  return output
}

test("Worker uses only the two fixed probes and strips incoming headers", async t => {
  const calls = setup(t, [success, success])
  const response = await worker.fetch(new Request(endpoint, { headers: { Cookie: "test", Authorization: "test" } }))
  assert.deepEqual(await response.json(), { ready: true })
  assert.deepEqual(calls.map(([url]) => url), [render + "/readyz", render + "/healthz"])
  for (const [, options] of calls) {
    assert.deepEqual(Object.keys(options.headers).sort(), ["Accept", "Cache-Control"])
    assert.equal(options.redirect, "error")
  }
})

test("no probes for writes or user-provided Worker targets", async t => {
  const calls = setup(t, [])
  assert.equal((await api("POST")).code, 405)
  assert.equal((await worker.fetch(new Request(endpoint, { method: "POST" }))).status, 405)
  assert.equal((await worker.fetch(new Request(endpoint + "?target=other"))).status, 404)
  assert.equal(calls.length, 0)
})

test("Vercel uses Worker result and skips duplicate direct checks", async t => {
  const calls = setup(t, [() => Response.json({ ready: true })])
  assert.deepEqual((await api()).data, { ready: true, via: "worker" })
  assert.deepEqual(calls.map(([url]) => url), [endpoint])
})

test("worker failure falls back to a different network", async t => {
  setup(t, [() => { throw Error("timeout") }, success, success])
  assert.deepEqual((await api()).data, { ready: true, via: "direct" })
})

test("gateway pages, malformed replies and a sleeping database are never ready", async t => {
  const calls = setup(t, [
    () => new Response("502", { status: 502 }),
    () => new Response("<title>Loading</title>"),
    () => Response.json({ ok: "true" }),
    success, () => new Response(null, { status: 503 }),
  ])
  for (let i = 0; i < 4; i++) {
    const result = await worker.fetch(new Request(endpoint))
    assert.equal((await result.json()).ready, false)
  }
  assert.equal(calls.length, 5)
})

test("browser waits through transient failures and stops at its time limit", async () => {
  const js = readFileSync(new URL("./site/public/launch.js", import.meta.url), "utf8")
  for (const readyAfter of [3, Infinity]) {
    let elapsed = 0, attempts = 0, target
    const body = { dataset: {} }
    const element = { addEventListener() {} }
    await vm.runInNewContext(js, {
      AbortSignal, AbortController, Date: { now: () => elapsed },
      window: element, document: { body, querySelector: () => element },
      location: { replace: url => { target = url } },
      setTimeout(fn, ms) { elapsed += ms; fn() },
      fetch: async () => Response.json({ ready: ++attempts >= readyAfter }),
    })
    assert.equal(target, readyAfter === 3 ? render + "/" : undefined)
    assert.equal(body.dataset.state, readyAfter === 3 ? "ready" : "error")
    assert.ok(attempts <= 35)
  }
})
