const origin = "https://deltadev-zwrd.onrender.com"

export async function readFlag(url, key, signal) {
  const response = await fetch(url, {
    headers: { Accept: "application/json", "Cache-Control": "no-cache" },
    redirect: "error",
    signal,
  })
  if (response.status !== 200 ||
      !/^application\/json\b/i.test(response.headers.get("content-type") || "")) {
    await response.body?.cancel()
    return false
  }
  return (await response.json())?.[key] === true
}

export async function renderReady(timeout) {
  try {
    const signal = AbortSignal.timeout(timeout)
    return await readFlag(origin + "/readyz", "ok", signal) &&
      await readFlag(origin + "/healthz", "ok", signal)
  } catch {
    return false
  }
}
