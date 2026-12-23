const shapes = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  case: '<rect x="2" y="7" width="20" height="14" rx="2"/><path d="M8 7V4q0-1 1-1h6q1 0 1 1v3M2 12q10 5 20 0M12 13v3"/>',
  list: '<rect x="5" y="4" width="14" height="17" rx="2"/><rect x="9" y="2" width="6" height="4" rx="1" fill="#10151e"/><path d="M9 11h6m-6 5h5"/>',
  layers: '<path d="m12 3 10 5-10 5L2 8Zm-10 9 10 5 10-5M2 16l10 5 10-5"/>',
  settings:
    '<path d="m10 2-.6 2.4-2.2 1.3-2.4-.6-2.1 3.8 1.8 1.8v2.6l-1.8 1.8 2.1 3.8 2.4-.6 2.2 1.3L10 22h4l.6-2.4 2.2-1.3 2.4.6 2.1-3.8-1.8-1.8v-2.6l1.8-1.8-2.1-3.8-2.4.6-2.2-1.3L14 2Z"/><circle cx="12" cy="12" r="3.4"/>',
  calendar:
    '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4m10-4v4M3 10h18"/>',
  target:
    '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><path d="M12 1v4m0 14v4M1 12h4m14 0h4"/>',
  expand: '<path d="M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5"/>',
  refresh:
    '<path d="M20 10a8 8 0 0 0-14-4L3 9m0-5v5h5m-4 5a8 8 0 0 0 14 4l3-3m0 5v-5h-5"/>',
  reset: '<path d="M4 10a8 8 0 1 1 1 7M4 4v6h6"/>',
  fx: '<path d="M4 21q4 1 5-5l2-10q1-5 5-3M6 9h9m-2 5 7 7m0-7-7 7"/>',
  candles:
    '<rect x="5" y="8" width="5" height="9" rx=".5"/><rect x="15" y="5" width="5" height="8" rx=".5"/><path d="M7.5 4v4m0 9v4m10-19v3m0 8v5"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  close: '<path d="M5 5l14 14M5 19 19 5"/>',
  database:
    '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14a8 3 0 0 0 16 0V5M4 12a8 3 0 0 0 16 0"/>',
}
document.querySelectorAll("[data-icon]").forEach((el) => {
  el.innerHTML =
    '<svg aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' +
    shapes[el.dataset.icon] +
    "</svg>"
})
