/* Apply the last saved Home theme before the stylesheet's first draw. */
"use strict";

(() => {
  const choices = ["light", "dark", "system"];
  let saved = "light";
  try {
    if (localStorage.getItem("flow-text-size") === "200") {
      document.documentElement.dataset.flowTextSize = "200";
    }
    const stored = localStorage.getItem("flow-theme");
    if (choices.includes(stored)) saved = stored;
  } catch (_) { /* storage can be unavailable in a private window */ }

  function apply(choice) {
    const theme = choices.includes(choice) ? choice : "light";
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("flow-theme", theme); } catch (_) { /* private */ }
    return theme;
  }

  window.flowTheme = { apply, current: () => document.documentElement.dataset.theme || "light" };
  apply(saved);
})();
