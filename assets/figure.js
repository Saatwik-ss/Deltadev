window.addEventListener("message", async (event) => {
  if (
    event.origin !== location.origin ||
    event.source !== parent ||
    !Array.isArray(event.data?.data)
  )
    return
  const { data, layout } = event.data
  try {
    await window.Plotly.newPlot(
      "figure",
      data,
      {
        ...layout,
        width: undefined,
        height: undefined,
        autosize: true,
        margin: { l: 65, b: 50, r: 30, t: 45 },
        paper_bgcolor: "#111720",
        plot_bgcolor: "#111720",
        font: { color: "#d2ddee", size: 12 },
      },
      { responsive: true, displaylogo: false, showLink: false },
    )
  } catch {
    document.getElementById("figure").textContent =
      "Plot unavailable. Use the rows below."
  }
})
