// Only retry a returning visitor's plain homepage navigation. Never cache
// session HTML, intercept API calls, or replay OAuth redirects or submissions.
self.addEventListener("fetch", (event) => {
  const { request } = event
  if (
    request.mode === "navigate" &&
    request.destination === "document" &&
    request.method === "GET" &&
    request.url === self.location.origin + "/"
  ) {
    event.respondWith(loadHome(request))
  }
})

async function loadHome(request) {
  let response = await fetch(request)
  // Leave Render's own loading page and all application responses intact.
  for (const delay of [1000, 2000, 4000, 8000, 15000, 15000, 15000]) {
    if (response.status !== 502 && response.status !== 504) break
    await new Promise((resolve) => setTimeout(resolve, delay))
    if (request.signal.aborted) break
    response = await fetch(request)
  }
  return response
}
