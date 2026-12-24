import { renderReady } from "../site/lib/check.mjs"

export default {
  async fetch(request) {
    const { pathname, search } = new URL(request.url)
    if (pathname !== "/wake" || search) return new Response(null, { status: 404 })
    if (request.method !== "GET") {
      return new Response(null, { status: 405, headers: { Allow: "GET" } })
    }
    // Never forward the visitor's headers, cookies, or parameters.
    const ready = await renderReady(5500)
    return Response.json({ ready }, {
      headers: { "Cache-Control": "no-store" },
    })
  },
}
