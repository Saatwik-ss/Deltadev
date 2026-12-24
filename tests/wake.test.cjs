const assert = require("node:assert/strict")
const { readFileSync } = require("node:fs")
const { join } = require("node:path")
const { test } = require("node:test")
const vm = require("node:vm")

const worker = readFileSync(join(__dirname, "../public/wake.js"), "utf8")
const origin = "https://example.onrender.com"
const home = {
  mode: "navigate",
  destination: "document",
  method: "GET",
  url: origin + "/",
  signal: { aborted: false },
}

function simulate(request, ...statuses) {
  let listener, response, calls = 0
  const delays = []
  vm.runInNewContext(worker, {
    self: {
      location: { origin },
      addEventListener(type, fn) {
        assert.equal(type, "fetch")
        listener = fn
      },
    },
    async fetch(input) {
      assert.equal(input, request)
      return { status: statuses[calls++] ?? 502 }
    },
    setTimeout(fn, delay) {
      delays.push(delay)
      fn()
    },
  })
  listener({ request, respondWith: (result) => (response = result) })
  return { response, delays, calls: () => calls }
}

test("gateway errors recover, and other HTTP responses pass through", async () => {
  const run = simulate(home, 502, 504, 200)
  assert.equal((await run.response).status, 200)
  assert.equal(run.calls(), 3)
  for (const status of [200, 301, 403, 429, 500, 503]) {
    const pass = simulate(home, status)
    assert.equal((await pass.response).status, status)
    assert.equal(pass.calls(), 1)
  }
})

test("a persistent failure or cancelled navigation cannot poll forever", async () => {
  const run = simulate(home)
  assert.equal((await run.response).status, 502)
  assert.equal(run.calls(), 8)
  assert.equal(run.delays.reduce((a, b) => a + b), 60000)
  const aborted = simulate({ ...home, signal: { aborted: true } }, 502, 200)
  assert.equal((await aborted.response).status, 502)
  assert.equal(aborted.calls(), 1)
})

test("the worker ignores everything except a plain homepage navigation", () => {
  for (const change of [
    { method: "POST" },
    { mode: "cors" },
    { destination: "iframe" },
    { url: origin + "/?connection=failed" },
    { url: origin + "/oauth/callback?code=test" },
    { url: origin + "/api/send", method: "POST" },
    { url: origin + "/api/status" },
    { url: "https://elsewhere.example/" },
  ]) {
    const run = simulate({ ...home, ...change })
    assert.equal(run.response, undefined)
    assert.equal(run.calls(), 0)
  }
})
