// Resolves the stored theme before first paint. Loaded synchronously in
// <head> ahead of the stylesheets (no defer) so the correct token set is
// active on the very first frame; initThemePicker in app.js wires the
// picker and live system changes afterwards.
(function () {
  try {
    var t = localStorage.getItem('aio-theme') || 'system';
    var r = t === 'system'
      ? (window.matchMedia && matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark')
      : t;
    document.documentElement.dataset.theme = r;
    document.documentElement.dataset.themePref = t;
  } catch (e) { /* private mode etc: fall back to stylesheet defaults */ }
})();
