/* Applied in <head> so the page never flashes the wrong theme or sidebar width. Dark is the default. */
(() => {
  let theme = "dark", side = null;
  try { theme = localStorage.getItem("ni-theme") || "dark"; side = localStorage.getItem("ni-side"); } catch (e) { /* storage blocked */ }
  const root = document.documentElement;
  root.dataset.theme = theme === "light" ? "light" : "dark";
  // the sidebar starts as an icon rail on narrow desktops unless the user chose otherwise
  if (side === "collapsed" || (!side && window.innerWidth < 1200)) root.dataset.side = "collapsed";
})();
