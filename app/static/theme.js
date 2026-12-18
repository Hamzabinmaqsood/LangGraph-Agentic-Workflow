// Apply the saved preference before first paint. Storage may be unavailable in private mode.
try {
  if (localStorage.getItem("citetrail-theme") === "dark") {
    document.documentElement.dataset.theme = "dark";
  }
} catch { /* The in-page theme switch still works. */ }
