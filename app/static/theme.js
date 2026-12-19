// Apply the saved preference before first paint. Storage may be unavailable in private mode.
try {
  if (localStorage.getItem("citetrail-theme") === "light") {
    document.documentElement.dataset.theme = "light";
  }
} catch { /* The in-page theme switch still works. */ }
