/* Flow Home. One page, plain views, no build step and no dependencies.
 *
 * The server hands this window a token once, in the URL fragment (which never reaches a
 * server); it is kept in sessionStorage and sent on every call as X-Flow-Token. Views
 * are rendered from the API's JSON with every value escaped. The server's content
 * security policy allows no inline style, so the few dynamic sizes — a progress bar, a
 * level meter — are set through the DOM after each render (`sizes`).
 */
"use strict";

(() => {
  // ------------------------------------------------------------------ token, routes
  const PAGES = ["home", "history", "notes", "dictate", "refine", "voice", "styles", "ask", "lenses", "models", "settings", "start"];
  const start = new URLSearchParams(location.hash.slice(1));
  if (start.get("token")) {
    try { sessionStorage.setItem("flow-token", start.get("token")); } catch (_) { /* private */ }
    const initialPage = PAGES.includes(start.get("page")) ? start.get("page") : "home";
    const initialSection = ((initialPage === "settings" && /^[a-z]+$/.test(start.get("section") || ""))
      || (["notes", "ask"].includes(initialPage) && start.get("section") === "editor")) ?
      "/" + start.get("section") : "";
    history.replaceState(null, "", "#/" + initialPage + initialSection);
  }
  // The machine this page describes. Home is served on 127.0.0.1 only (server.py), so the
  // browser showing it runs on the machine Flow runs on, and its own platform is the
  // answer — no field in the API for it. Read for wording only: "this PC", "Windows",
  // Ctrl were written on Windows and read wrong on the first Mac to open Home.
  const MAC = /Mac/.test(navigator.platform || navigator.userAgent || "");
  const HERE = MAC ? "this Mac" : "this PC";
  const OS = MAC ? "macOS" : "Windows";
  const MOD = MAC ? "\u2318" : "Ctrl+";

  let TOKEN = "";
  try { TOKEN = sessionStorage.getItem("flow-token") || start.get("token") || ""; } catch (_) { TOKEN = start.get("token") || ""; }

  const current = () => {
    const m = location.hash.match(/^#\/([a-z]+)/);
    return m && PAGES.includes(m[1]) ? m[1] : "home";
  };
  const currentSettingsSection = () => location.hash.match(/^#\/settings\/([a-z]+)/)?.[1] || "";

  // ------------------------------------------------------------------ the API
  class Gone extends Error {}

  async function api(path, body) {
    let res;
    try {
      res = await fetch("/api/" + path, {
        method: body === undefined ? "GET" : "POST",
        headers: { "X-Flow-Token": TOKEN, "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
        cache: "no-store",
      });
    } catch (_) {
      throw new Gone("Flow is not running. Start it, then open Flow Home from the pill's menu.");
    }
    let payload = {};
    try { payload = await res.json(); } catch (_) { payload = {}; }
    if (res.status === 401) throw new Gone(payload.error || "This window belongs to a Flow that has quit.");
    if (!res.ok) throw new Error(payload.error || "That did not work.");
    return payload;
  }

  // ------------------------------------------------------------------ small html
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  // SVG presentation attributes inherit these roles even when Look changes
  // while the same DOM nodes remain mounted (for example in the recorder).
  const C = {
    text: "var(--ink)", primary: "var(--on-primary)", muted: "var(--ink-2)", dim: "var(--ink-3)",
    soft: "var(--ink-3)", code: "var(--ink-2)",
    green: "var(--hearing-text)", blue: "var(--waiting-text)",
    red: "var(--wrong-text)", amber: "var(--needs-you-text)",
    type: "var(--dictate-mark)", refine: "var(--refine-text)", ask: "var(--ask-text)",
  };
  const STROKE = "var(--stroke)";
  // GENERATED from design/redesign/system/icons.py; do not hand-edit these drawings.
  const GENERATED_PATHS = {
    mail: '<rect x="1.5" y="3" width="13" height="10" rx="2"/><path d="m2 4 6 5 6-5"/>',
    tidy: '<path d="m2 5 2 2 3-4M9 5h5M2 11l2 2 3-4m2 2h5"/>',
    spark: '<path d="m6.5 3 1.4 4.1L12 8.5l-4.1 1.4L6.5 14l-1.4-4.1L1 8.5l4.1-1.4Z M12 1v4m-2-2h4"/>',
    dictionary: '<rect x="2.5" y="1.5" width="11" height="13" rx="1.8"/><path d="M3 11h10M6 8l2-4 2 4M7 7h2"/>',
    mic: '<rect x="5.6" y="1.6" width="4.8" height="8.4" rx="2.4"/><path d="M3.2 7.6a4.8 4.8 0 0 0 9.6 0"/><path d="M8 12.4v2.2"/>',
    "mic-off": '<rect x="5.6" y="1.6" width="4.8" height="8.4" rx="2.4"/><path d="M3.2 7.6a4.8 4.8 0 0 0 9.6 0"/><path d="M8 12.4v2.2"/><path d="M2.4 2.2 13.6 14"/>',
    refine: '<path d="M10.6 2.6 13.4 5.4 6 12.8 2.6 13.4 3.2 10Z"/><path d="M9.2 4 12 6.8"/>',
    ask: '<path d="M2.6 4.4a1.8 1.8 0 0 1 1.8-1.8h7.2a1.8 1.8 0 0 1 1.8 1.8v4.8a1.8 1.8 0 0 1-1.8 1.8H7.2L4.4 13.4V11h0a1.8 1.8 0 0 1-1.8-1.8Z"/>',
    lens: '<circle cx="7" cy="7" r="4.4"/><path d="M10.2 10.2 13.4 13.4"/><path d="M5 6.2a2.2 2.2 0 0 1 2-1.6"/>',
    note: '<path d="M3.6 2.6h6.2l2.6 2.6v8.2H3.6Z"/><path d="M9.8 2.6v2.6h2.6"/><path d="M5.8 8.2h4.4M5.8 10.6h3"/>',
    home: '<path d="M2.6 7.2 8 2.8l5.4 4.4"/><path d="M4 6.2v7.2h8V6.2"/><path d="M6.6 13.4V10h2.8v3.4"/>',
    history: '<path d="M2.8 8a5.2 5.2 0 1 0 1.5-3.7"/><path d="M2.6 2.6v2.2h2.2"/><path d="M8 5.2V8l1.9 1.4"/>',
    voice: '<path d="M2.6 6.6v2.8M5.3 4.6v6.8M8 2.8v10.4M10.7 4.6v6.8M13.4 6.6v2.8"/>',
    corrections: '<path d="M2.8 5.4h8.6"/><path d="M9.4 3.2l2.2 2.2-2.2 2.2"/><path d="M13.2 10.6H4.6"/><path d="M6.6 8.4 4.4 10.6l2.2 2.2"/>',
    models: '<path d="M8 2.6 13.4 5.4 8 8.2 2.6 5.4Z"/><path d="M2.6 8.2 8 11l5.4-2.8"/><path d="M2.6 10.8 8 13.6l5.4-2.8"/>',
    settings: '<path d="M2.6 4.6h5.2M11 4.6h2.4M2.6 11.4h2.4M8.2 11.4h5.2"/><circle cx="9.4" cy="4.6" r="1.6"/><circle cx="6.6" cy="11.4" r="1.6"/>',
    plus: '<path d="M8 3.2v9.6M3.2 8h9.6"/>',
    close: '<path d="M4 4l8 8M12 4l-8 8"/>',
    check: '<path d="M3.2 8.4 6.6 11.8 12.8 4.6"/>',
    "chevron-down": '<path d="M4.4 6.4 8 10l3.6-3.6"/>',
    "chevron-right": '<path d="M6.4 4.4 10 8l-3.6 3.6"/>',
    "chevron-up": '<path d="M4.4 9.6 8 6l3.6 3.6"/>',
    search: '<circle cx="7.2" cy="7.2" r="4.4"/><path d="M10.4 10.4 13.4 13.4"/>',
    copy: '<rect x="5.6" y="5.6" width="7.8" height="7.8" rx="1.6"/><path d="M10.4 5.6V4.2a1.6 1.6 0 0 0-1.6-1.6H4.2a1.6 1.6 0 0 0-1.6 1.6v4.6a1.6 1.6 0 0 0 1.6 1.6h1.4"/>',
    paste: '<rect x="3.4" y="3.4" width="9.2" height="10" rx="1.6"/><path d="M6 3.4V2.6h4v.8"/><path d="M6 8h4M6 10.4h2.6"/>',
    undo: '<path d="M5.4 5.4H10a3.4 3.4 0 0 1 0 6.8H6.2"/><path d="M7.4 3.2 5.2 5.4l2.2 2.2"/>',
    edit: '<path d="M10.6 2.6 13.4 5.4 6 12.8 2.6 13.4 3.2 10Z"/>',
    trash: '<path d="M3 4.6h10"/><path d="M6.2 4.6V3h3.6v1.6"/><path d="M4.4 4.6l.6 8.8h6l.6-8.8"/>',
    send: '<path d="M2.8 8h9"/><path d="M8.8 4.6 12.2 8l-3.4 3.4"/>',
    stop: '<rect x="4.2" y="4.2" width="7.6" height="7.6" rx="1.4"/>',
    retry: '<path d="M13.2 8a5.2 5.2 0 1 1-1.5-3.7"/><path d="M13.4 2.6v2.2h-2.2"/>',
    diff: '<path d="M4.6 2.6v10.8M11.4 2.6v10.8"/><path d="M2.6 5.4h4M9.4 10.6h4M11.4 8.6v4"/>',
    more: '<circle cx="3.6" cy="8" r=".7"/><circle cx="8" cy="8" r=".7"/><circle cx="12.4" cy="8" r=".7"/>',
    keep: '<path d="M4.4 2.6h7.2v10.8L8 10.8l-3.6 2.6Z"/>',
    speaker: '<path d="M2.6 6.2h2.2L8 3.4v9.2L4.8 9.8H2.6Z"/><path d="M10.4 5.8a3 3 0 0 1 0 4.4M12.2 4.2a5.4 5.4 0 0 1 0 7.6"/>',
    play: '<path d="M5 3.4v9.2L12.4 8Z"/>',
    pause: '<path d="M5.6 3.6v8.8M10.4 3.6v8.8"/>',
    download: '<path d="M8 2.6v7.6"/><path d="M4.8 7.2 8 10.4l3.2-3.2"/><path d="M2.8 13.4h10.4"/>',
    open: '<path d="M9.2 2.6h4.2v4.2"/><path d="M13.4 2.6 7.6 8.4"/><path d="M11.4 9.6v3.8H2.6V4.6h3.8"/>',
    folder: '<path d="M1.8 4.2A1.4 1.4 0 0 1 3.2 2.8h3l1.4 1.7h4.2a1.4 1.4 0 0 1 1.4 1.4v6.3a1.4 1.4 0 0 1-1.4 1.4H3.2a1.4 1.4 0 0 1-1.4-1.4z"/>',
    terminal: '<rect x="1.6" y="2.6" width="12.8" height="10.8" rx="2"/><path d="M4 5.6 6.8 8 4 10.4M8.6 10.8h3.4"/>',
    app: '<rect x="2.6" y="2.6" width="10.8" height="10.8" rx="2.4"/><path d="M2.6 5.8h10.8"/>',
    keyboard: '<rect x="1.6" y="4" width="12.8" height="8" rx="1.6"/><path d="M4 6.6h.01M6.4 6.6h.01M8.8 6.6h.01M11.2 6.6h.01M5.2 9.4h5.6"/>',
    pin: '<path d="M6.2 2.6h3.6l-.6 4 2.4 2.4H4.4l2.4-2.4Z"/><path d="M8 9v4.4"/>',
    draft: '<path d="M3.6 2.6h8.8v10.8H3.6Z"/><path d="M5.8 6h4.4M5.8 8.6h2.6"/>',
    globe: '<circle cx="8" cy="8" r="5.6"/><path d="M2.4 8h11.2"/><path d="M8 2.4a8.6 8.6 0 0 1 0 11.2a8.6 8.6 0 0 1 0-11.2"/>',
    shield: '<path d="M8 2.2 12.8 4v4.2c0 2.8-2 4.8-4.8 5.6C5.2 13 3.2 11 3.2 8.2V4Z"/><path d="M5.8 8.2 7.4 9.8l2.8-3"/>',
    chart: '<path d="M2.6 13.4h10.8"/><path d="M4.6 11V7.6M8 11V4.4M11.4 11V8.8"/>',
    chain: '<path d="M6.8 9.2a2.6 2.6 0 0 0 3.7 0l2-2a2.6 2.6 0 0 0-3.7-3.7l-.6.6"/><path d="M9.2 6.8a2.6 2.6 0 0 0-3.7 0l-2 2a2.6 2.6 0 0 0 3.7 3.7l.6-.6"/>',
    eye: '<path d="M1.8 8S4 3.6 8 3.6 14.2 8 14.2 8 12 12.4 8 12.4 1.8 8 1.8 8Z"/><circle cx="8" cy="8" r="2"/>',
    sidebar: '<rect x="1.5" y="2" width="13" height="12" rx="2"/><path d="M6 2v12"/>',
    account: '<circle cx="8" cy="8" r="6.6"/><circle cx="8" cy="6.1" r="2.2"/><path d="M3.8 13a4.3 4.3 0 0 1 8.4 0"/>',
    bell: '<path d="M4 11.2V7.4a4 4 0 0 1 8 0v3.8l1.2 1.2H2.8Z"/><path d="M6.6 13.6a1.6 1.6 0 0 0 2.8 0"/>',
    sun: '<circle cx="8" cy="8" r="2.8"/><path d="M8 1.8v1.4M8 12.8v1.4M1.8 8h1.4M12.8 8h1.4M3.6 3.6l1 1M11.4 11.4l1 1M3.6 12.4l1-1M11.4 4.6l1-1"/>',
    moon: '<path d="M12.8 9.6A5.4 5.4 0 0 1 6.4 3.2a5.4 5.4 0 1 0 6.4 6.4Z"/>',
    info: '<circle cx="8" cy="8" r="5.8"/><path d="M8 7.4v3.6M8 5.2h.01"/>',
    warning: '<path d="M8 2.6 14 13H2Z"/><path d="M8 6.6v3M8 11.4h.01"/>',
    error: '<circle cx="8" cy="8" r="5.8"/><path d="M5.8 5.8l4.4 4.4M10.2 5.8l-4.4 4.4"/>',
    success: '<circle cx="8" cy="8" r="5.8"/><path d="M5.4 8.2 7.2 10l3.4-3.8"/>',
    working: '<path d="M8 2.4a5.6 5.6 0 1 1-5.6 5.6"/>',
    stopped: '<circle cx="8" cy="8" r="5.8"/><path d="M5.6 8h4.8"/>',
  };
  const ICON_ALIASES = {wave: "voice", chat: "ask", layers: "models", sliders: "settings", system: "app", chip: "app", lock: "shield", warn: "warning", circle: "info", circlecheck: "success", refresh: "retry", arrow: "send", pencil: "refine", bookmark: "keep", aside: "warning", x: "close"};
  const icon = (name, color = C.muted, size = 18, sw = STROKE) =>
    `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="none" stroke="${color}" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${GENERATED_PATHS[ICON_ALIASES[name] || name]}</svg>`;
  // The pill's own mic glyph (design/compact/gen.py), so Home and the pill draw one mark.
  const glyph = (color, k = 1) =>
    `<svg width="${14 * k}" height="${18 * k}" viewBox="0 0 14 18" fill="none" stroke="${color}" stroke-width="${STROKE}" stroke-linecap="round" aria-hidden="true"><rect x="4.3" y="1.2" width="5.4" height="9.6" rx="2.7"/><path d="M1.8 8.4a5.2 5.2 0 0 0 10.4 0"/><path d="M7 13.6V16.4"/></svg>`;
  const keys = (shortcut) => {
    if (!shortcut) return "";
    const parts = String(shortcut).split("+").map((k) => k.trim()).filter(Boolean)
      .map((k) => `<span class="kbd">${esc(k.length === 1 ? k.toUpperCase() : k[0].toUpperCase() + k.slice(1))}</span>`);
    return `<span class="keys">${parts.join('<span class="plus">+</span>')}</span>`;
  };
  const sw = (on, act, label, extra = "") =>
    `<button type="button" class="switch" role="switch" aria-checked="${on ? "true" : "false"}" aria-label="${esc(label)}" data-act="${act}" ${extra}><span></span></button>`;
  const seg = (options, value, act, label) =>
    `<div class="seg" role="group" aria-label="${esc(label)}">${options.map((o) => {
      const [v, text] = Array.isArray(o) ? o : [o, o];
      return `<button type="button" aria-pressed="${v === value ? "true" : "false"}" data-act="${act}" data-value="${esc(v)}">${esc(text)}</button>`;
    }).join("")}</div>`;
  const bars = (n = 12, cls = "") => `<span class="meter ${cls}" data-meter="${n}">${"<i></i>".repeat(n)}</span>`;
  const human = (bytes) => bytes >= 1024 ** 3 ? `${(bytes / 1024 ** 3).toFixed(1)} GB` : `${Math.round(bytes / 1024 ** 2)} MB`;
  const ENGINE_WORD = {parakeet: "Parakeet", native: "Apple speech", whisper: "Whisper"};
  const AGENT_WORD = {
    claude: "Claude Code", codex: "Codex", kimi: "Kimi Code",
    opencode: "OpenCode", copilot: "Copilot", "kiro-cli": "Kiro CLI",
  };
  // Only Whisper takes a word list as a bias; Parakeet and Apple speech accept and ignore
  // it (parakeet.py, native.py), so a plain word helps only while Whisper writes the words.
  const wordsSteer = () => !live || live.engine === "whisper";
  // ------------------------------------------------------------------ the rail
  const NAV = [
    { id: "home", label: "Home", icon: "home" },
    { id: "history", label: "History", icon: "history" },
    { id: "notes", label: "Notes", icon: "note", window: "notes" },
    { id: "dictate", label: "Dictionary", icon: "dictionary", tint: C.type },
    { id: "refine", label: "Writing styles", icon: "refine", tint: C.refine },
    { id: "ask", label: "Ask", icon: "ask", tint: C.ask },
    { id: "settings", label: "Settings", icon: "settings" },
  ];



  function renderNav() {
    const here = current();
    const drawLink = (n) => {
      const on = n.id === here;
      const tint = on ? (n.tint || C.text) : C.muted;
      const open = n.window ? `data-act="flow-window-open" data-tab="${esc(n.window)}"` : "";
      const badge = Number(live?.badges?.[n.id] || 0);
      const count = badge > 0 ? `<span class="count" aria-label="${badge}">${badge}</span>` : "";
      return `<a href="#/${n.id}" data-route="${n.id}" ${open} ${on ? 'aria-current="page"' : ""} title="${esc(n.label)}">${icon(n.icon, tint, 19, 1.55)}<span class="nav-text">${esc(n.label)}</span>${count}</a>${n.id === "notes" ? '<div class="nav-gap" aria-hidden="true"></div>' : ""}`;
    };
    document.getElementById("nav").innerHTML = NAV.filter((n) => n.id !== "settings").map(drawLink).join("");
    document.getElementById("settings-nav").innerHTML = drawLink(NAV.find((n) => n.id === "settings"));
    refreshToolbar();
  }

  const toolbar = document.getElementById("app-header");
  const sidebar = document.getElementById("sidebar");
  const toggle = document.getElementById("sidebar-toggle");
  const appearance = document.getElementById("appearance");
  const notices = document.getElementById("alerts-list");
  const bell = document.getElementById("alerts-button");
  toggle.innerHTML = icon("sidebar", C.text, 19);
  document.getElementById("profile-button").innerHTML = icon("account", C.text, 20);
  function setSidebar(hidden) {
    sidebar.hidden = hidden;
    toggle.setAttribute("aria-expanded", String(!hidden));
    toggle.title = hidden ? "Show sidebar" : "Hide sidebar";
  }
  try { setSidebar(localStorage.getItem("flow-sidebar") === "hidden"); } catch (_) { setSidebar(false); }
  toggle.onclick = () => {
    setSidebar(!sidebar.hidden);
    try { localStorage.setItem("flow-sidebar", sidebar.hidden ? "hidden" : "shown"); } catch (_) {}
  };
  function darkMode() {
    const theme = window.flowTheme.current();
    return theme === "dark" || (theme === "system" && systemTheme.matches);
  }
  function refreshToolbar() {
    const dark = darkMode();
    const label = dark ? "Switch to light mode" : "Switch to dark mode";
    if (appearance.title !== label) {
      appearance.title = label;
      appearance.setAttribute("aria-label", label);
      appearance.innerHTML = icon(dark ? "sun" : "moon", C.text, 19);
    }
    const alerts = live?.failures || [];
    const signature = JSON.stringify(alerts);
    if (notices.dataset.signature === signature) return;
    notices.dataset.signature = signature;
    bell.innerHTML = icon("bell", C.text, 20) + (alerts.length ? "<i></i>" : "");
    bell.setAttribute("aria-label", alerts.length ? `Notifications, ${alerts.length} active` : "Notifications");
    notices.innerHTML = alerts.map(item => `<p>${esc(item.sentence)}</p>${item.fix?.action ?
      `<button type="button" data-act="failure-fix" data-action="${esc(item.fix.action)}">${esc(item.fix.label)}</button>` : ""}`).join("") ||
      "<p>No issues need your attention.</p>";
  }
  function updateAppearance(theme) {
    window.flowTheme.apply(theme);
    refreshToolbar();
    if (current() === "settings" && data) {
      data.theme = theme;
      document.querySelectorAll('[data-act="mac-theme"]').forEach(button => {
        const on = button.dataset.value === theme;
        button.classList.toggle("on", on);
        button.setAttribute("aria-pressed", String(on));
      });
    }
  }
  appearance.onclick = async () => {
    if (appearance.disabled) return;
    const previous = window.flowTheme.current();
    const theme = darkMode() ? "light" : "dark";
    appearance.disabled = true;
    updateAppearance(theme);
    try { await api("settings/theme", {theme}); }
    catch (error) { updateAppearance(previous); toast(error.message, true); }
    finally { appearance.disabled = false; }
  };
  function closeTools(except) {
    for (const tool of toolbar.querySelectorAll("details[open]")) {
      if (tool !== except) tool.open = false;
    }
  }
  document.addEventListener("click", event => {
    closeTools(event.target.closest("button,a") ? null : event.target.closest(".home-tool"));
  }, true);
  window.addEventListener("hashchange", () => closeTools());
  window.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    const choice = document.querySelector(".playback-choice[open]");
    if (choice) {
      event.preventDefault();
      event.stopImmediatePropagation();
      choice.open = false;
      choice.querySelector("summary").focus();
      return;
    }
    const tool = toolbar.querySelector("details[open]");
    if (!tool) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    closeTools();
    tool.querySelector("summary").focus();
  }, true);

  let live = null;
  let recoveryMode = false;
  let failureSignature = "";
  const HEALTH_WORD = {
    ready: "Ready", listening: "Listening", working: "Working",
    needs_you: "Needs you", stopped: "Stopped",
  };

  function failureBanners() {
    if (!live || !live.failures) return "";
    const banners = live.failures.filter((f) => f.level >= 3).map((f) => `
      <section class="card tight banner failure-banner ${f.code === "core_crashed" ? "bad" : ""}" data-failure="${esc(f.code)}">
        <div class="row wrap">${icon(f.code === "core_crashed" ? "stop" : "warn", f.code === "core_crashed" ? C.red : C.amber, 18)}
          <strong>${esc(HEALTH_WORD[live.health] || "Needs you")}</strong><span class="note grow">${esc(f.sentence)}</span>
          ${f.code === "core_crashed" ? '<button type="button" class="btn ghost sm" data-act="failure-fix" data-action="report_crash">Report the crash…</button>' : ""}
          <button type="button" class="btn sm primary" data-act="failure-fix" data-action="${esc(f.fix.action)}">${esc(f.fix.label)}</button>
        </div>
      </section>`).join("");
    return banners ? `<div class="failure-banners">${banners}</div>` : "";
  }

  window.flowCoreStopped = function () {
    recoveryMode = true;
    live = {
      health: "stopped", mode: "dictate", capturing: false, level_db: -90,
      mic: {name: "", level: 0}, models: null, engine: "whisper", cli: "",
      activity: "", lent: "", failures: [{
        code: "core_crashed", level: 4,
        sentence: "Dictation has stopped. Restart it before your next hold.",
        fix: {label: "Restart dictation", action: "restart_dictation"},
      }],
    };
    document.getElementById("gone").hidden = true;
    refreshToolbar();
    renderStatus();
    const pageEl = document.getElementById("page");
    if (data) draw(current(), false, true);
    else pageEl.innerHTML = failureBanners();
  };

  function renderStatus() {
    const el = document.getElementById("status");
    if (!live) { el.innerHTML = '<span class="fine">connecting to Flow</span>'; return; }
    const heard = live.capturing ? C.green : C.muted;
    const healthColor = live.health === "stopped" ? C.red : live.health === "needs_you" ? C.amber : heard;
    const healthIcon = live.health === "stopped" ? "stopped" : live.health === "needs_you" ? "warning" : live.health === "working" ? "working" : "voice";
    const modelName = ENGINE_WORD[live.engine] || live.model?.build || live.models?.[1];
    const loading = live.model?.state === "loading" || live.loading;
    const model = loading ? "Loading speech model…" : modelName;
    const modelLink = model ? `<a href="#/settings/speech" class="status-model" title="Speech settings: ${esc(model)}">
      ${icon("models", C.muted, 14)}<span class="ellipsis">${esc(model)}</span></a>` : "";
    const agentName = live.agent?.label || AGENT_WORD[live.agent?.name] || live.agent?.name
      || AGENT_WORD[live.cli] || live.cli;
    const agentState = live.agent?.state ? `, ${live.agent.state.replaceAll("_", " ")}` : "";
    const agent = agentName ? `${agentName}${agentState}` : "no agent CLI";
    el.innerHTML = `
      <div class="row health health-${esc(live.health)}">${icon(healthIcon, healthColor, 15)}<strong class="grow">${esc(HEALTH_WORD[live.health] || "Ready")}</strong>${modelLink}</div>
      <div class="row line">${icon(live.mic.name ? "mic" : "mic-off", heard, 15)}<span class="grow ellipsis">${esc(live.mic.name || "no microphone")}</span>${bars(9, live.capturing || (live.health === "ready" && live.mic.name) ? "live" : "")}</div>
      <div class="row line">${icon("terminal", C.muted, 15)}<span class="grow ellipsis">${esc(agent)}</span></div>
      ${live.lent ? `<div class="row line">${icon("voice", C.amber, 15)}<span class="fine grow">${esc(live.lent)}; the pill waits</span></div>` : ""}`;
    if (live.capturing) level(el, live.level_db);
  }

  // Heights for a meter from a level in dB: the same -60..-10 window the pill reads.
  function level(root, db) {
    const norm = Math.max(0, Math.min(1, (db + 60) / 50));
    root.querySelectorAll("[data-meter]").forEach((m) => {
      const n = m.children.length;
      [...m.children].forEach((bar, i) => {
        const shape = 0.45 + 0.55 * Math.sin(((i + 1) / (n + 1)) * Math.PI);
        bar.style.height = `${Math.max(3, Math.round(3 + 15 * norm * shape))}px`;
      });
    });
  }

  function sizes(root) {
    if (data && data.mic && data.mic.listen) {
      level(root, data.mic.listen.state === "listening" ? data.mic.listen.level_db
        : data.tune && data.tune.state === "listening" ? data.tune.level_db : -90);
    }
    root.querySelectorAll("[data-w]").forEach((el) => { el.style.width = `${el.dataset.w}%`; });
    root.querySelectorAll("[data-x]").forEach((el) => { el.style.left = `${el.dataset.x}%`; });
    // A live level on the page belongs to whichever voice task is listening.
    if (data && data.tune && data.check && root.querySelector(".card [data-meter]")) {
      const t = data.tune, c = data.check;
      level(root, t.state === "listening" ? t.level_db : c.state === "recording" ? c.level_db : -90);
    }
  }

  // ------------------------------------------------------------------ toast, gone
  let toastTimer = 0;
  function toast(text, bad = false, {title = "", action, label} = {}) {
    const el = document.getElementById("toast");
    el.className = bad ? "toast error" : "toast success";
    el.innerHTML = `${icon(bad ? "error" : "success", bad ? C.red : C.green, 18)}
      <div>${title ? `<b>${esc(title)}</b>` : ""}<span class="msg">${esc(text)}</span>
      ${action ? `<div class="act"><button type="button" class="btn ${bad ? "btn-secondary" : "btn-quiet"} sm">${esc(label)}</button></div>` : ""}</div>
      <button type="button" class="icon-btn" aria-label="Dismiss notification">${icon("x", C.muted, 14)}</button>`;
    const dismiss = () => { clearTimeout(toastTimer); el.hidden = true; };
    el.querySelector(".icon-btn").onclick = dismiss;
    if (action) el.querySelector(".act button").onclick = () => {
      dismiss();
      action();
    };
    el.hidden = false;
    clearTimeout(toastTimer);
    if (!bad || !action) toastTimer = setTimeout(dismiss, 3000);
  }
  function gone(why) {
    document.getElementById("gone-why").textContent = why;
    document.getElementById("gone").hidden = false;
  }

  // ------------------------------------------------------------------ Home
  const homeState = {expandedRows: new Set(), heardView: null, receiptItems: null, dismissedTip: ""};
  let correctionConfirm = null;
  const rowKey = (r) => r.id || r.text;
  const wordCount = (r) => r.words || String(r.text || "").trim().split(/\s+/).filter(Boolean).length;
  const OUTCOME_WORD = {
    dictated: "Dictated", refined: "Refined", asked: "Asked", set_aside: "Not pasted",
    not_pasted: "Not pasted", cancelled: "Cancelled", kept_as_said: "Kept as said",
  };

  function outcomeLabel(r) {
    return r.outcome === "refined" ? `Refined as ${r.style || "a style"}` :
      OUTCOME_WORD[r.outcome] || "Dictated";
  }

  function renderHeard(detail) {
    if (!detail) return "";
    const remaining = [...detail.words];
    const words = String(detail.heard).split(/(\s+)/).map((part) => {
      if (/^\s+$/.test(part) || !part) return esc(part);
      const plain = part.replace(/^\W+|\W+$/g, "").toLocaleLowerCase();
      const index = remaining.findIndex((w) => w.word.toLocaleLowerCase() === plain);
      if (index < 0) return esc(part);
      const w = remaining.splice(index, 1)[0];
      if (!w.unsure) return `<span>${esc(part)}</span>`;
      const confidence = w.scale === "token" ? Math.exp(Number(w.score)) : Number(w.score);
      const percent = Math.round(confidence * 100);
      return `<button type="button" class="unsure-word" data-act="heard-correction" data-wrong="${esc(w.word)}" title="Not sure: ${percent}%" aria-label="${esc(part)}, unsure, ${percent}% confidence">${esc(part)}<span class="history-unsure-score">${percent}%</span></button>`;
    }).join("");
    const heardWords = String(detail.heard || "").split(/\s+/).filter(Boolean);
    const correctedWords = String(detail.corrected || "").split(/\s+/).filter(Boolean);
    const plain = (word) => word.replace(/^\W+|\W+$/g, "").toLocaleLowerCase();
    const changes = [];
    for (let index = 0; index < Math.max(heardWords.length, correctedWords.length); index += 1) {
      if (plain(heardWords[index] || "") !== plain(correctedWords[index] || "")) {
        changes.push([heardWords[index] || "", correctedWords[index] || ""]);
      }
    }
    const fixed = changes.length
      ? `${changes.length} word${changes.length === 1 ? "" : "s"} fixed: ` + changes.map(([wrong, right]) => `${esc(wrong)} → ${esc(right)}`).join(", ")
      : heardWords.join(" ") === correctedWords.join(" ") ? "No word changed." : "Capitals and full stops. No word changed.";
    return `<section class="heard-detail" aria-label="What Flow heard">
      <div class="row"><h3 class="grow">What Flow heard</h3><button type="button" class="icon-btn" data-act="heard-close" aria-label="Close What Flow heard">${icon("x", C.soft, 14)}</button></div>
      <div class="heard-layer"><span class="note">Heard</span><p>${words}</p></div>
      <div class="heard-layer"><span class="note">Flow’s fixes</span><p>${fixed}</p></div>
      <div class="heard-layer"><span class="note">${detail.outcome === "refined" || detail.kind === "refined" ? "Refine wrote" : "Landed"}</span><p>${esc(detail.landed)}</p></div>
      ${fixing && fixing.id === detail.id ? fixForm({id: detail.id}, detail.lexicon) : ""}
    </section>`;
  }

  function rowActions(r, stopped) {
    const recoverWord = ["set_aside", "not_pasted"].includes(r.outcome) ? "Paste it" :
      r.outcome === "kept_as_said" ? "Paste again" : "Recover";
    return `<span class="today-actions">
      ${r.recover && r.outcome !== "kept_as_said" ? `<button type="button" class="btn sm recover-action" data-act="history-recover" data-id="${esc(r.id)}" ${stopped ? "disabled" : ""}>${recoverWord}</button>` : ""}
      <button type="button" class="btn ghost sm" data-act="history-copy" data-id="${esc(r.id)}">Copy</button>
      <button type="button" class="btn ghost sm" data-act="history-recover" data-id="${esc(r.id)}" ${stopped ? "disabled" : ""}>Paste again</button>
      <details class="row-more"><summary class="btn ghost sm">More</summary><div class="row-menu">
        <button type="button" data-act="history-fix" data-id="${esc(r.id)}">Fix a word</button>
        <button type="button" data-act="history-heard" data-id="${esc(r.id)}">What Flow heard</button>
        <button type="button" data-act="history-delete" data-id="${esc(r.id)}">Delete</button>
      </div></details>
    </span>`;
  }

  function todayRow(r, running = true) {
    const key = rowKey(r), expanded = homeState.expandedRows.has(key), count = wordCount(r);
    const long = count > 40 || String(r.text || "").length > 260;
    const where = r.landing || (r.outcome === "set_aside" ? "Speech was unclear" :
      r.outcome === "not_pasted" ? "Nothing was pasted" : r.outcome === "asked" ? (r.cli || "Agent") :
      r.app ? `Pasted in ${r.app}` : "");
    return `<article class="today-row ${["set_aside", "not_pasted"].includes(r.outcome) ? "aside" : ""}" tabindex="0" data-row="${esc(key)}">
      <div class="today-meta"><span class="outcome ${["set_aside", "not_pasted", "cancelled"].includes(r.outcome) ? "bad" : ""}">${icon(r.outcome === "asked" ? "chat" : r.outcome === "refined" ? "pencil" : "mic", r.outcome === "asked" ? C.ask : r.outcome === "refined" ? C.refine : C.muted, 14)}${esc(outcomeLabel(r))}</span><span class="note grow">${esc(where)}</span><span class="note">${esc(r.time || "")}</span>${rowActions(r, !running)}</div>
      <p class="today-text ${long && !expanded ? "clamped" : ""}" data-text="${esc(r.id)}">${esc(r.text)}</p>
      ${long ? `<button type="button" class="quiet-link" data-act="row-expand" data-row-key="${esc(key)}">${expanded ? "Show less" : `Show all ${wordCount(r)} words`}</button>` : ""}
      ${homeState.heardView && homeState.heardView.id === r.id ? renderHeard(homeState.heardView) : ""}
    </article>`;
  }

  // ------------------------------------------------------------------ Models
  // What a switch is switching to, in the words the page uses for it.
  const PK_LABEL = { fp32: "Accurate", int8: "Light", gpu: "GPU" };
  const switchName = (s) => s.engine === "parakeet"
    ? `Parakeet ${PK_LABEL[s.variant] || "Accurate"}` : "Whisper";

  function modelActions(m, busy, sw, manageOnly = false) {
    if (!m.catalog) return "";
    // Under Parakeet the rows ARE the choice: a Parakeet row picks its own version, and
    // one that is not on this PC downloads first and then takes over.
    const picks = m.engine === "parakeet" && !manageOnly;
    const queued = sw && (sw.state === "waiting" || sw.state === "loading")
      && sw.engine === m.engine && sw.variant === m.variant;
    const dl = m.download;
    if (dl && dl.state === "running") {
      const total = dl.total || 0;
      const pct = total ? Math.min(100, Math.round((dl.done / total) * 100))
        : dl.files_total ? Math.round((dl.files_done / dl.files_total) * 100) : 0;
      const said = total ? `${human(dl.done)} of ${human(total)}` : "starting";
      return `<div class="col"><div class="progress ${pct ? "" : "busy"}"><div data-w="${pct}"></div></div>
        <div class="row"><span class="note">Downloading - ${esc(said)}</span><button type="button" class="btn ghost sm" data-act="cancel" data-name="${esc(m.name)}">Cancel</button></div></div>`;
    }
    const failed = dl && dl.state === "failed"
      ? `<span class="note warn ellipsis" title="${esc(dl.error)}">${esc(dl.error)}</span>` : "";
    if (m.installed) {
      const using = m.in_use.length > 0;
      const use = picks && !using
        ? `<button type="button" class="btn sm primary" data-act="pk-use" data-value="${esc(m.variant)}" ${queued ? "disabled" : ""}>${queued ? "Switching&hellip;" : "Use this"}</button>` : "";
      return `${failed}${use}<span class="note">on ${HERE}</span>
        <button type="button" class="icon-btn" aria-label="Delete ${esc(m.name)}" title="${using ? "In use - choose another model first" : "Delete"}" data-act="delete" data-name="${esc(m.name)}" ${using || busy ? "disabled" : ""}>${icon("trash", using ? C.dim : C.soft, 16)}</button>`;
    }
    // A model whose engine cannot run here is not offered for download: gigabytes for
    // something the page would then refuse to switch to.
    const blocked = m.blocked ? `disabled title="${esc(m.blocked)}"` : "";
    return `${failed}<button type="button" class="btn sm" data-act="download" ${blocked} data-name="${esc(m.name)}">${icon("download", C.text, 15)}${failed ? "Retry" : "Download"}</button>`;
  }

  // The strip that says what the speech engine is doing - from the server's own account
  // (`speech.switch`), so it is the same after a reload and in a second window.
  function switchStrip(sw) {
    if (!sw) return "";
    const name = esc(switchName(sw));
    const bar = (pct) => `<div class="progress ${pct ? "" : "busy"}"><div data-w="${pct}"></div></div>`;
    let tone = "", body = "";
    if (sw.state === "downloading") {
      body = `<span class="grow">Downloading ${name} &mdash; ${sw.pct}% (${human(sw.done_bytes)} of ${human(sw.total_bytes)}), then switching</span>${bar(sw.pct)}
        <button type="button" class="btn ghost sm" data-act="cancel" data-name="${esc(sw.name)}">Cancel</button>`;
    } else if (sw.state === "waiting") {
      body = `<span class="grow"><span class="dot blue"></span> Waiting for you to finish talking, then switching to ${name}</span>
        <button type="button" class="btn ghost sm" data-act="engine-cancel">Cancel</button>`;
    } else if (sw.state === "loading") {
      body = `<span class="grow"><span class="dot blue"></span> Loading ${name}&hellip;${sw.eta_sec ? ` (about ${sw.eta_sec} s)` : ""}</span>${bar(0)}`;
    } else if (sw.state === "done") {
      tone = "done";
      body = `<span class="grow">${icon("circlecheck", C.green, 15)} ${name} is listening now</span>`;
    } else {
      tone = "failed";
      body = `<span class="grow">Could not switch: ${esc(sw.reason || "unknown reason")}</span>`;
    }
    return `<div class="strip ${tone}" role="status" aria-live="polite">${body}</div>`;
  }

  function buildChoice(options, key, label, selected) {
    const values = [...new Set(options.map((build) => build[key]))];
    if (values.length < 2) return "";
    return `<label for="build-${key}">${label}<select id="build-${key}" name="${key}" data-change="build-${key}">
      ${values.map((value) => `<option value="${esc(value)}" ${selected === value ? "selected" : ""}>${esc(value)}</option>`).join("")}
    </select></label>`;
  }

  function selectedSpeechBuild(builds) {
    const language = value("build-language");
    const precision = value("build-precision");
    if (language || precision) {
      return builds.options.find((build) => (!language || build.language === language)
        && (!precision || build.precision === precision));
    }
    return builds.options.find((build) => build.key === (builds.requested || builds.default));
  }

  function buildSizeText(builds, selected) {
    if (!selected || selected.key === builds.active) return "";
    return selected.installed ? "Already downloaded" : `${selected.size_text} download`;
  }

  function speechBuildCard(builds) {
    const active = builds.active_build;
    const selected = builds.options.find((build) => build.key === (builds.requested || builds.active))
      || builds.options.find((build) => build.key === builds.default);
    const sw = builds.switch;
    const busy = sw && ["downloading", "waiting", "loading"].includes(sw.state);
    const progress = !sw || sw.state === "done" ? "" : sw.state === "downloading"
      ? `<p>Downloading ${esc(sw.downloaded)} of ${esc(sw.download_size)}</p>
        <progress aria-label="Parakeet download" max="${sw.total || 1}" value="${sw.done || 0}"></progress>`
      : `<p>${sw.state === "waiting" ? "Switching after this utterance" : sw.state === "loading"
        ? "Loading Parakeet" : esc(sw.reason)}</p>`;
    const picker = selected && builds.options.length > 1
      ? `<div class="choose">
          ${buildChoice(builds.options, "language", "Language", selected.language)}
          <div id="build-weight-choice">${buildChoice(
            builds.options.filter((build) => build.language === selected.language),
            "precision", "Weights", selected.precision)}</div>
        </div>
        <p class="note" id="build-choice-size" role="status">${esc(buildSizeText(builds, selected))}</p>` : "";
    return `<section class="card">
      <h2>Speech recognition</h2>
      ${active ? `<p><b>Parakeet TDT 0.6B · ${esc(active.language)} · ${esc(active.precision)}</b>
        <span class="note"> · ${esc(builds.backend.toUpperCase())} · ${esc(active.size_text)} download</span></p>`
        : `<p>${builds.engine === "parakeet" ? "Set up Parakeet for Dictate, Refine and Ask."
          : "Your current recognizer stays available while Parakeet is set up."}</p>`}
      <div role="status">${progress}</div>
      ${busy ? `<button type="button" class="btn sm" data-act="build-cancel">Cancel</button>`
        : `${picker}
          ${picker || !active || (sw && sw.state === "failed")
            ? `<button type="button" class="btn primary" data-act="build-use">${sw && sw.state === "failed" ? "Retry" : active ? "Use build" : "Set up Parakeet"}</button>` : ""}`}
      ${builds.cleanup ? `<div class="row wrap"><p class="note grow">Older Flow Parakeet files use ${esc(builds.cleanup)}.</p>
        <button type="button" class="btn sm" data-act="build-cleanup" data-value="keep">Keep files</button>
        <button type="button" class="btn sm" data-act="build-cleanup" data-value="remove">Remove files</button></div>` : ""}
    </section>`;
  }

  let browsingEngine = "";
  function renderModels(d) {
    const sp = d.speech;
    const ag = d.agent;
    const vo = d.voice;
    const gpu = sp.gpu;
    // Whisper reports "cuda"; the Parakeet GPU build reports the backend it runs on.
    const onGpu = sp.device === "cuda" || sp.device === "vulkan";
    // The tier dropdowns are Whisper's: Parakeet is an engine, chosen by the control above.
    const catalog = sp.models.filter((m) => m.catalog && m.engine === "whisper");
    const activeEngine = sp.engine || "whisper";
    const engine = browsingEngine || activeEngine;
    const engines = sp.engines || [];
    const parakeet = engines.find((e) => e.id === "parakeet") || {};
    const engineControl = sp.engine_switchable && engines.length > 1 ? `
        <div class="row wrap"><span class="note">Browse models</span>
          <div class="seg" role="group" aria-label="Speech engine">${engines.map((e) =>
            `<button type="button" aria-pressed="${e.id === engine ? "true" : "false"}" data-act="engine" data-value="${esc(e.id)}" ${e.available ? "" : "disabled"} ${e.why ? `title="${esc(e.why)}"` : ""}>${esc(e.label)} &middot; ${esc(e.maker)}</button>`).join("")}</div></div>
        ${engines.filter((e) => !e.available).map((e) => `<p class="note warn">${esc(e.why.charAt(0).toUpperCase() + e.why.slice(1))}</p>`).join("")}` : "";
    // A model the profile or a flag names that is not in the list (one Flow stopped listing)
    // is still the choice, so it is shown as chosen instead of the select claiming Automatic.
    const outside = (chosen) => chosen && !catalog.some((m) => m.name === chosen)
      ? [`<option value="${esc(chosen)}" selected>${esc(chosen)} - no longer listed</option>`] : [];
    const option = (tier, chosen, auto) => [`<option value="" ${chosen ? "" : "selected"}>Automatic (${esc(auto)})</option>`]
      .concat(catalog.map((m) => `<option value="${esc(m.name)}" ${m.name === chosen ? "selected" : ""}>${esc(m.name)}${m.installed ? "" : " - download required"}</option>`))
      .concat(outside(chosen))
      .join("");
    const sstate = sp.switch || null;
    // The engine control filters the table: Whisper shows Whisper's rows, Parakeet its two.
    const shown = sp.models.filter((m) => (m.engine || "whisper") === (engine === "parakeet" ? "parakeet" : "whisper"));
    const otherModels = sp.models.filter((m) => m.catalog && !shown.includes(m));
    const now = sp.models.filter((m) => m.in_use.length);
    const finalNow = (now.find((m) => m.in_use.includes("final")) || {}).name || sp.automatic.final;
    const partialNow = (now.find((m) => m.in_use.includes("partial")) || {}).name || sp.automatic.partial;
    // The figure worth pointing at is the lowest in the table on screen, so each tab marks
    // its own best rather than Whisper's never being marked beside Parakeet's.
    const measured = shown.filter((m) => m.errors != null).map((m) => m.errors);
    const bestErrors = measured.length ? Math.min(...measured) : null;
    const rows = shown.map((m) => {
      const tags = [];
      if (m.in_use.includes("final")) tags.push('<span class="badge green"><span class="dot green"></span>in use: pasted words</span>');
      if (m.in_use.includes("partial")) tags.push('<span class="badge green"><span class="dot green"></span>in use: live preview</span>');
      if (m.name === sp.automatic.final && !m.in_use.includes("final")) tags.push('<span class="badge">recommended here</span>');
      // Where the speed was measured when it is not the GTX 1070 the Whisper rows were: the
      // two ONNX builds on a CPU. The GPU build is on that same card, and says which backend.
      const basis = m.speed_basis ? `<span class="fine">on ${esc(m.speed_basis)}</span>`
        : m.backend ? `<span class="fine">via ${esc(m.backend)}</span>` : "";
      return `<div class="tr ${m.in_use.length ? "using" : ""}" role="row">
        <div class="col" role="cell"><div class="name"><span class="mono">${esc(m.name)}</span>${tags.join("")}</div>${m.maker ? `<span class="fine">${esc(m.family || "Whisper")}, by ${esc(m.maker)}</span>` : ""}${m.note ? `<span class="fine">${esc(m.note)}</span>` : ""}</div>
        <div role="cell" class="note">${esc(m.size_text)}</div>
        <div role="cell">${m.errors != null ? `<span class="${m.errors === bestErrors ? "good" : ""}">${m.errors.toFixed(1)}</span>` : '<span class="fine">&ndash;</span>'}</div>
        <div role="cell" class="note">${m.speed != null ? `<div class="col"><span>${m.speed}&times;</span>${basis}</div>` : "&ndash;"}</div>
        <div role="cell" class="acts">${modelActions(m, sp.loading, sstate)}</div></div>`;
    }).join("");
    const clis = ag.available.length
      ? [["auto", "Automatic"]].concat(ag.available.map((n) => [n, n])).map(([v, t]) => `
          <label class="row"><input type="radio" name="cli" value="${esc(v)}" data-change="cli" ${(ag.pinned || "auto") === v ? "checked" : ""}>${esc(t)}</label>`).join("")
      : "";
    // Better voices (decisions.md 2026-09-23): the two engines, added with a press, and
    // Piper's catalogue once Piper is here.
    const pk = vo.packs;
    const running = (j) => j && j.state === "running";
    const addEngine = (name, e, label) => {
      if (e.installed) return "";
      if (running(e.job)) return `<p class="note"><span class="dot blue"></span> Adding ${esc(label.replace("Add ", ""))} - ${esc(e.size_text)}, usually a minute.</p>`;
      if (!e.can) return `<p class="note warn">${esc(e.why)}</p>`;
      return `<div class="row wrap"><button type="button" class="btn ${name === "piper" ? "primary" : ""}" data-act="pack-add" data-engine="${name}">${icon("download", name === "piper" ? C.primary : C.text, 15)}${esc(label)}</button><span class="note">${esc(e.size_text)}</span></div>`
        + (e.job && e.job.state === "failed" ? `<p class="note warn">${esc(e.job.error)}</p>` : "");
    };
    // An engine that is here but older than the oldest copy that works (`outdated`,
    // voicepacks.py): it used to read "Added" while its voices said nothing. The update
    // is the same route as the add - the server installs the version this Flow pins.
    const updateEngine = (name, e, label) => {
      if (running(e.job)) return `<p class="note"><span class="dot blue"></span> Updating ${esc(label)} - usually under a minute.</p>`;
      const said = `<p class="note warn">${esc(e.old)}</p>`;
      if (!e.can) return `${said}<p class="note">This download of Flow cannot update them itself. A newer Flow carries the fix; until then, choose ${MAC ? "a built-in" : "a Windows"} or Piper voice.</p>`;
      return `${said}<div class="row wrap"><button type="button" class="btn primary" data-act="pack-update" data-engine="${name}">${icon("download", C.primary, 15)}Update ${esc(label)}</button><span class="note">a small download</span></div>`
        + (e.job && e.job.state === "failed" ? `<p class="note warn">${esc(e.job.error)}</p>` : "");
    };
    const piperRow = (v) => {
      const j = v.job;
      const act = v.installed
        ? (v.in_use ? '<span class="badge green">speaking</span>'
          : `<span class="note">on ${HERE}</span><button type="button" class="icon-btn" aria-label="Delete ${esc(v.label)}" data-act="piper-delete" data-name="${esc(v.key)}">${icon("trash", C.soft, 14)}</button>`)
        : running(j)
          ? `<span class="note">${j.total ? Math.round((100 * j.done) / j.total) : 0}%</span><button type="button" class="btn ghost sm" data-act="piper-cancel" data-name="${esc(v.key)}">Cancel</button>`
          : `<span class="note">${esc(v.size_text)}</span><button type="button" class="btn sm" data-act="piper-download" data-name="${esc(v.key)}">${icon("download", C.text, 14)}Download</button>`;
      return `<div class="pack-voice"><span class="grow">${esc(v.label)}</span>${act}</div>`
        + (j && j.state === "failed" ? `<p class="note warn">${esc(j.error)}</p>` : "");
    };
    const packs = vo.available && pk ? `
      <section class="card">
        <div class="row"><h2 class="grow">Better voices</h2></div>
        <p class="note">${MAC ? "" : "Windows' own voices are from 2013. "}These two sound like people, and each adds its voices to the list above.</p>
        <div class="packs">
          <div class="pack">
            <div class="row">${icon("shield", C.green, 16)}<b class="grow">Piper</b><span class="badge green">on ${HERE}</span></div>
            <p class="note">Natural voices that run here. Nothing leaves ${HERE}, and they work offline.</p>
            ${pk.piper.outdated ? updateEngine("piper", pk.piper, "Piper") : addEngine("piper", pk.piper, "Add Piper")}
            ${pk.piper.installed ? `<div class="pack-voices">${pk.piper.voices.map(piperRow).join("")}</div>
            <p class="fine">Hear them first on <a href="${esc(pk.piper.samples)}" target="_blank" rel="noopener noreferrer">Piper's samples page</a>.</p>` : ""}
          </div>
          <div class="pack">
            <div class="row">${icon("speaker", C.ask, 16)}<b class="grow">Microsoft natural voices</b><span class="badge amber">online</span></div>
            <p class="note">Ava, Andrew, Emma, Sonia and more - the voices Narrator uses. Choosing one sends each answer's text to Microsoft to be spoken. No account, no key.</p>
            ${pk.edge.outdated ? updateEngine("edge", pk.edge, "Microsoft voices") : pk.edge.installed ? `<p class="note good">${icon("circlecheck", C.green, 15)} Added - choose one in the list above, under Natural.</p>` : addEngine("edge", pk.edge, "Add Microsoft voices")}
          </div>
        </div>
      </section>` : "";
    const groups = {};
    (vo.voices || []).forEach((v) => { (groups[v.group] = groups[v.group] || []).push(v); });
    // The voice in use is one of an engine that cannot speak until it is updated: said
    // beside the voice, where the silence is noticed, and not only on the card below.
    const silentEngine = pk && ["piper", "edge"].find((n) => pk[n].outdated
      && (vo.voices || []).some((v) => v.name === vo.current && v.engine === n));
    const voiceOptions = [`<option value="" ${vo.current ? "" : "selected"}>${MAC ? "Your Mac's voice (System Settings)" : "The engine's default"}</option>`]
      .concat(Object.entries(groups).map(([g, vs]) => `<optgroup label="${esc(g)}">${vs.map((v) =>
        `<option value="${esc(v.name)}" ${v.name === vo.current ? "selected" : ""}>${esc(v.label)}</option>`).join("")}</optgroup>`)).join("");
    return `
      <div class="page-head"><div class="grow"><h1>Models</h1><p class="sub">What hears you, what answers you, and what talks back.</p></div></div>
      ${sp.builds ? speechBuildCard(sp.builds) : `      <section class="card tight"><div class="row wrap pc">
        ${icon("chip", onGpu ? C.green : C.muted, 22)}
        <div class="col grow">
          <div class="row wrap"><b>${esc(gpu ? gpu.name : (MAC ? "No GPU found" : "No NVIDIA GPU found"))}</b>${gpu && gpu.memory_mb ? `<span class="note">${Math.round(gpu.memory_mb / 1024)} GB video memory</span>` : ""}
            <span class="badge ${onGpu ? "green" : ""}">${onGpu ? '<span class="dot green"></span>speech runs on the GPU' : "speech runs on the CPU"}</span>
            ${engine !== "parakeet" && sp.compute_types.includes("int8") && onGpu && !sp.compute_types.includes("float16") ? '<span class="badge">int8</span>' : ""}</div>
          <p class="note">${activeEngine === "parakeet" ? (parakeet.variant === "gpu" ? `Parakeet is running on this GPU through parakeet.cpp${parakeet.backend ? ` (${esc(parakeet.backend)})` : ""}.` : `The Accurate and Light versions of Parakeet run on the CPU whatever graphics card ${HERE} has; the card matters only to Whisper and the GPU version.`) : onGpu ? (sp.compute_types.includes("float16") ? "This card has fast half-precision; Flow runs int8 on it." : "This card has no fast half-precision, so int8 is its fast path. Flow picks it for you.")
            : esc(sp.why_cpu || "The CPU runs the smaller models in time; the large ones need a GPU.")}</p>
        </div>
      </div></section>
      <section class="card">
        <div class="row wrap"><h2 class="grow">Speech recognition</h2>${sp.loading ? '<span class="badge"><span class="dot blue"></span>loading a model</span>' : ""}
          <span class="note">${esc(sp.cache.text)} on ${HERE}</span><button type="button" class="btn sm" data-act="open" data-what="${engine === "parakeet" ? "parakeet" : "models"}">${icon("folder", C.text, 14)}Open folder</button></div>
        <p class="note">Parakeet from NVIDIA is the engine Flow uses on a PC with a GPU: the most accurate model measured here, and the fastest. Whisper from OpenAI is the engine for Hindi, for a PC without a GPU, and for the rest of what Parakeet does not hear. Both are downloaded from Hugging Face (the Parakeet GPU helper, parakeet.cpp, from GitHub) and run on ${HERE}; nothing you say is sent to either.</p>
        ${engineControl}
        <p class="note">Active engine: <b>${esc(activeEngine)}</b></p>
        ${switchStrip(sstate)}
        ${engine !== activeEngine
          ? (engine === "whisper"
            ? `<p class="note">${sp.whisper_downloads_needed.length ? `Download ${esc(sp.whisper_downloads_needed.join(", "))}, then select Whisper · OpenAI to use it.` : "Select Whisper · OpenAI to use your models."}</p>`
            : '<p class="note">Download a build below, then choose Use this.</p>')
          : engine === "parakeet"
          ? `<p class="note">Now: <span class="mono">${esc(finalNow)}</span> does both the live preview and the words that get pasted &mdash; one model, so there is nothing to choose between. ${parakeet.variant === "gpu" ? `It runs on the GPU through parakeet.cpp${parakeet.backend ? ` (${esc(parakeet.backend)})` : ""}` : `It runs on the CPU, ${esc(parakeet.threads || "")} threads`}, and it cannot be steered toward command words, so a mis-heard command is not retried with a hint. ${parakeet.variant === "v2-int8" ? "This build recognizes English only." : `${parakeet.variant === "int8" ? "The light version is a little behind Whisper on Japanese-accented English; the accurate one is not." : parakeet.variant === "gpu" ? "The GPU version is as accurate as the accurate one, and several times faster." : "The accurate version is the most accurate model measured here, Japanese-accented English included."} Parakeet hears 25 European languages and not Hindi: for Hindi or Hinglish, choose Whisper, which writes them as English.`}</p>`
          : `<p class="note">Now: <span class="mono">${esc(finalNow)}</span> for the words that get pasted, <span class="mono">${esc(partialNow)}</span> for the live preview.</p>`}
        ${engine === "whisper" && activeEngine === engine && sp.swappable ? `<div class="choose">
          <label>Words that get pasted<select id="final-model">${option("final", sp.chosen.final, sp.automatic.final)}</select></label>
          <label>Live preview<select id="partial-model">${option("partial", sp.chosen.partial, sp.automatic.partial)}</select></label>
          <label>Run speech on<select id="decode-device">${[["", "Automatic"], ["cuda", "The GPU"], ["cpu", "The CPU"]].map(([v, t]) =>
            `<option value="${v}" ${(sp.device_asked === v || (!v && sp.device_asked === "auto")) ? "selected" : ""}>${t}</option>`).join("")}</select></label>
        </div>
        <div class="row"><button type="button" class="btn primary" data-act="use-models">Use these</button><p class="note">Choose Download below for any missing model.</p></div>`
        : engine !== activeEngine || engine === "parakeet" ? "" : '<p class="note">This speech engine has no models to choose between.</p>'}
        ${engine === "parakeet" && sp.cache.legacy_bytes ? `<div class="row wrap"><p class="note grow">An earlier Flow left Parakeet files here that this version does not use (${esc(sp.cache.legacy_text)}).</p><button type="button" class="btn sm" data-act="legacy-delete">Remove them</button></div>` : ""}
        <h3 class="table-head">${engine === "parakeet" ? "Parakeet versions" : "Whisper models"}</h3>
        <div class="table" role="table" aria-label="${engine === "parakeet" ? "Parakeet versions" : "Whisper models"}">
          <div class="tr head" role="row"><span class="label" role="columnheader">Model</span><span class="label" role="columnheader">Size</span><span class="label" role="columnheader">Errors / 100 words</span><span class="label" role="columnheader">Speed</span><span role="columnheader"></span></div>
          ${rows}
        </div>
        ${otherModels.length ? `<h3>${engine === "parakeet" ? "Whisper" : "Parakeet"} models</h3>
          ${otherModels.map((m) => `<div class="row"><span class="mono grow">${esc(m.name)}</span>
            <span class="note">${esc(m.size_text)}</span>${modelActions(m, sp.loading, sstate, true)}</div>`).join("")}` : ""}
        ${engine !== "parakeet" && sp.unlisted && sp.unlisted.names.length ? `<div class="row wrap"><p class="note grow">Flow no longer lists ${sp.unlisted.names.length === 1 ? "this Whisper model" : `these ${sp.unlisted.names.length} Whisper models`}, still on ${HERE}: <span class="mono">${sp.unlisted.names.map(esc).join(", ")}</span> (${esc(sp.unlisted.text)}). They keep working if a flag names them; removing them frees the space.</p><button type="button" class="btn sm" data-act="unlisted-delete" data-names="${esc(sp.unlisted.names.join(", "))}" data-text="${esc(sp.unlisted.text)}">Remove ${sp.unlisted.names.length} model${sp.unlisted.names.length === 1 ? "" : "s"} (${esc(sp.unlisted.text)})</button></div>` : ""}
        <p class="fine">${engine === "parakeet"
          ? "Errors per 100 words were measured on 300 clips of accented English (EdAcc), the same clips as the Whisper models; speed is how many times faster than you talk. The Accurate and Light versions were measured on a CPU with 8 threads, so they are not comparable to the Whisper speeds; the GPU version was measured on the same GTX 1070 as the Whisper speeds, through CUDA or Vulkan as marked. They compare the models - your own voice is its own measurement. Parakeet is NVIDIA's model (CC-BY-4.0), run through onnx-asr and parakeet.cpp (MIT)."
          : `Errors per 100 words and speed were measured on ${esc(sp.measured_on)}; speed is how many times faster than you talk. They compare the models - your own voice is its own measurement.`}</p>
      </section>
`}
      <div class="split">
        <section class="card">
          <div class="row"><h2 class="grow">Ask and Refine</h2><span class="note">${ag.available.length ? "found on " + HERE + "" : ""}</span></div>
          <p class="note">The agent CLI you already use does the answering. Flow never holds a key.</p>
          ${ag.available.length ? `<div class="row wrap">${clis}</div>
          ${(ag.down || []).map((c) => `<p class="note warn"><b>${esc(c.name)} did not answer</b>${(ag.down || []).length < ag.available.length ? ", so Flow is trying it last for now" : ""}: ${esc(c.why)}. ${(ag.down || []).length < ag.available.length ? "Fix it or pick another above - Flow tries it first again as soon as it answers." : "It is still asked each time."}</p>`).join("")}
          <div class="row"><label class="note" for="cli-model">Model</label><input id="cli-model" class="input grow" list="cli-models" value="${esc(ag.model)}" placeholder="the CLI's own default" maxlength="120"><datalist id="cli-models">${ag.models.map((m) => `<option value="${esc(m)}"></option>`).join("")}</datalist><button type="button" class="btn sm" data-act="cli-model">Save</button></div>
          <div class="row"><span class="note">Effort</span>${seg(ag.efforts, ag.effort, "effort", "How hard the CLI may think")}</div>
          <div class="row"><span class="note">Show your window</span>${seg([["click", "When I click the eye"], ["always", "Every question"], ["never", "Never"]], ag.screen, "screen", "When a question carries a picture of your window")}</div>
          <p class="fine">In Ask, say "what's on my screen" or "look at this", or click the eye in the Ask panel's top strip. The window it pictures gets a violet outline until the question goes, and the picture is deleted once the answer is back.</p>
          <div class="row"><label class="note" for="cli-timeout">Wait up to</label><input id="cli-timeout" class="input" type="number" min="1" max="600" step="1" value="${Math.round(ag.timeout)}"><span class="note grow">seconds${ag.ask_timeout > ag.timeout ? `; a question gets ${Math.round(ag.ask_timeout)}, because reading a project takes longer than a rewrite` : ""}</span><button type="button" class="btn sm" data-act="cli-timeout">Save</button></div>`
          : '<p class="note">None found. Install <span class="mono">claude</span> or <span class="mono">codex</span> and sign in to it - Flow finds it on your PATH.</p>'}
        </section>
        <section class="card">
          <div class="row"><h2 class="grow">Spoken replies</h2>${vo.available ? sw(!vo.muted, "mute", "Read answers aloud") : ""}</div>
          ${vo.available ? `<p class="note">Answers from Ask can be read aloud. Flow never listens while it talks.</p>
          <div class="row"><select id="voice" class="grow" data-change="voice" aria-label="Voice">${voiceOptions}</select><button type="button" class="btn" data-act="preview">${icon("play", C.text, 14)}Preview</button></div>
          ${silentEngine ? `<p class="note warn">This voice is silent until ${silentEngine === "edge" ? "the Microsoft voices are" : "Piper is"} updated - see Better voices, below.</p>` : ""}
          <div class="row top">${icon("shield", C.soft, 14)}<p class="fine">Natural voices send the answer's text to Microsoft to be spoken. ${MAC ? "Built-in" : "Windows"} and Piper voices stay on ${HERE}.</p></div>`
          : '<p class="note">No speech engine answered on ' + HERE + ', so answers are shown and not read.</p>'}
        </section>
      </div>${packs}`;
  }

  // ------------------------------------------------------------------ Settings
  // ------------------------------------------------------------------ Styles
  // decisions.md 2026-11-24: one selected style, a program's own where it has one, each
  // style's instructions in full and editable, and styles of your own.
  let styleOpen = null;
  const ago = (t) => {
    if (!t) return "not used yet";
    const m = Math.round((Date.now() / 1000 - t) / 60);
    if (m < 2) return "used just now";
    if (m < 60) return `used ${m} minutes ago`;
    const h = Math.round(m / 60);
    if (h < 36) return `used ${h} hours ago`;
    return `used ${Math.round(h / 24)} days ago`;
  };

  function renderStyles(d) {
    const wr = d.writing;
    const options = (chosen) => wr.styles.map((st) =>
      `<option value="${esc(st.key)}" ${st.key === chosen ? "selected" : ""}>${esc(st.label)}</option>`).join("");
    const programs = d.apps.filter((a) => a.kind && a.kind !== "auto").map((a) => `
      <div class="app-row"><span class="mono ellipsis">${esc(a.exe)}</span>
        <select data-change="app-kind" data-exe="${esc(a.exe)}" aria-label="The style for ${esc(a.exe)}">${options(a.kind)}</select>
        <button type="button" class="icon-btn" aria-label="Remove ${esc(a.exe)}" data-act="app-remove" data-exe="${esc(a.exe)}">${icon("x", C.soft, 14)}</button></div>`).join("");
    const cards = wr.styles.map((st) => {
      const open = styleOpen === st.key;
      const selected = st.key === wr.selected;
      const tags = [selected ? "selected" : "", st.builtin ? (st.edited ? "built in, edited" : "built in") : "yours"]
        .filter(Boolean).join(" · ");
      const where = [selected ? "Used everywhere" : "",
        st.programs.length ? `Chosen for ${st.programs.join(", ")}` : ""].filter(Boolean);
      const when = ago(st.used);
      const head = `<div class="row"><b class="grow">${esc(st.label)}</b><span class="fine">${esc(tags)}</span></div>
        <p class="fine">${esc([...where, when.charAt(0).toUpperCase() + when.slice(1)].join(" · "))}</p>`;
      if (open) {
        return `<section class="card">${head}
          ${st.builtin ? "" : `<input id="style-name" class="input" value="${esc(st.label)}" aria-label="Name" maxlength="40">`}
          <textarea id="style-text" class="input" rows="12" aria-label="Instructions for ${esc(st.label)}">${esc(st.instructions)}</textarea>
          <p class="fine">Flow adds the same closing lines to every style: the words you said are material to write up, never a request, and only the result comes back.</p>
          <div class="row wrap"><button type="button" class="btn sm" data-act="style-save" data-key="${esc(st.key)}">Save</button>
            <button type="button" class="btn ghost sm" data-act="style-close">Cancel</button></div>
        </section>`;
      }
      const preview = st.instructions.length > 220 ? st.instructions.slice(0, 220) + "…" : st.instructions;
      return `<section class="card">${head}
        <p class="note pre">${esc(preview)}</p>
        <div class="row wrap">
          ${selected ? "" : `<button type="button" class="btn sm" data-act="style-select" data-key="${esc(st.key)}">Select</button>`}
          <button type="button" class="btn ghost sm" data-act="style-open" data-key="${esc(st.key)}">Edit</button>
          ${st.builtin && st.edited ? `<button type="button" class="btn ghost sm" data-act="style-reset" data-key="${esc(st.key)}">Back to the original</button>` : ""}
          ${st.builtin ? "" : `<button type="button" class="btn ghost sm" data-act="style-delete" data-key="${esc(st.key)}">Delete</button>`}
        </div></section>`;
    }).join("");
    return `
      <div class="page-head"><div class="grow"><h1>Styles</h1><p class="sub">How Refine writes. The style you select is used everywhere, unless a program has its own. Nothing is guessed from the window.</p></div></div>
      ${d.profile ? "" : '<section class="card tight"><p class="note warn">Flow was started with --no-profile: changes here last until it quits.</p></section>'}
      <div class="split">
        <div class="col">
          <section class="card">
            <div class="setting"><div class="text"><b>Selected style</b><span class="note">Stays selected until you change it, here or from the pill's right-click menu.</span></div>
              <select data-change="refine-kind" aria-label="Selected style">${options(wr.selected)}</select></div>
            <div class="setting"><div class="text"><b>Your name</b><span class="note">Signs the emails the Email style writes. Empty: a sign-off and no name.</span></div>
              <input id="writing-name" class="input" value="${esc(wr.name)}" placeholder="not set" aria-label="Your name" maxlength="60"><button type="button" class="btn sm" data-act="name-save">Save</button></div>
          </section>
          ${cards}
        </div>
        <div class="col">
          <section class="card">
            <h2>Per program</h2>
            <p class="note">A program with its own style always gets that one.</p>
            <div class="col">${programs || '<p class="fine">None yet: every program gets the selected style.</p>'}</div>
            <div class="app-row"><input id="app-exe" class="input mono" placeholder="outlook.exe" aria-label="Program"><select id="app-kind" aria-label="Its style">${options(wr.selected)}</select><button type="button" class="btn sm" data-act="app-add">Add</button></div>
          </section>
          <section class="card">
            <h2>A style of your own</h2>
            <p class="note">A name you will recognise, and how to write. For example: “Standup update - three short bullets: done, next, blocked.”</p>
            <input id="style-new-name" class="input" placeholder="Standup update" aria-label="Name of the new style" maxlength="40">
            <textarea id="style-new-text" class="input" rows="6" placeholder="Rewrite the dictated text as..." aria-label="Instructions for the new style"></textarea>
            <div class="row"><button type="button" class="btn sm" data-act="style-new">Add style</button></div>
          </section>
        </div>
      </div>`;
  }

  // ------------------------------------------------------------------ Lenses
  // decisions.md 2026-11-24: the viewpoint Ask answers from, selected and kept, each one
  // readable and editable, and lenses of your own. Instructions only: a lens reads the
  // question and the conversation, nothing else.
  let lensOpen = null;

  function renderLenses(d) {
    const ln = d.lenses;
    const options = ln.lenses.map((l) =>
      `<option value="${esc(l.key)}" ${l.key === ln.selected ? "selected" : ""}>${esc(l.label)}</option>`).join("");
    const cards = ln.lenses.map((l) => {
      const selected = l.key === ln.selected;
      const tags = [selected ? "selected" : "", l.builtin ? (l.edited ? "built in, edited" : "built in") : "yours"]
        .filter(Boolean).join(" · ");
      const head = `<div class="row"><b class="grow">${esc(l.label)}</b><span class="fine">${esc(tags)}</span></div>
        ${l.plain ? "" : `<p class="fine">${esc(ago(l.used).charAt(0).toUpperCase() + ago(l.used).slice(1))}</p>`}`;
      if (lensOpen === l.key) {
        return `<section class="card">${head}
          ${l.builtin ? "" : `<input id="lens-name" class="input" value="${esc(l.label)}" aria-label="Name" maxlength="40">`}
          <textarea id="lens-text" class="input" rows="8" aria-label="Instructions for ${esc(l.label)}">${esc(l.instructions)}</textarea>
          <div class="row wrap"><button type="button" class="btn sm" data-act="lens-save" data-key="${esc(l.key)}">Save</button>
            <button type="button" class="btn ghost sm" data-act="lens-close">Cancel</button></div>
        </section>`;
      }
      const body = l.plain ? "The plain answer: nothing is added to your question."
        : (l.instructions.length > 220 ? l.instructions.slice(0, 220) + "…" : l.instructions);
      return `<section class="card">${head}
        <p class="note pre">${esc(body)}</p>
        <div class="row wrap">
          ${selected ? "" : `<button type="button" class="btn sm" data-act="lens-select" data-key="${esc(l.key)}">Select</button>`}
          ${l.plain ? "" : `<button type="button" class="btn ghost sm" data-act="lens-open" data-key="${esc(l.key)}">Edit</button>`}
          ${l.builtin && l.edited ? `<button type="button" class="btn ghost sm" data-act="lens-reset" data-key="${esc(l.key)}">Back to the original</button>` : ""}
          ${l.builtin ? "" : `<button type="button" class="btn ghost sm" data-act="lens-delete" data-key="${esc(l.key)}">Delete</button>`}
        </div></section>`;
    }).join("");
    return `
      <div class="page-head"><div class="grow"><h1>Lenses</h1><p class="sub">The viewpoint Ask answers from. The lens you select is used for every question until you change it. A lens works on your question and the conversation, and reads nothing else.</p></div></div>
      ${d.profile ? "" : '<section class="card tight"><p class="note warn">Flow was started with --no-profile: changes here last until it quits.</p></section>'}
      <div class="split">
        <div class="col">
          <section class="card">
            <div class="setting"><div class="text"><b>Selected lens</b><span class="note">Stays selected until you change it, here or from the pill's right-click menu.</span></div>
              <select data-change="lens-pick" aria-label="Selected lens">${options}</select></div>
            ${d.ask.speaks ? `<div class="setting"><div class="text"><b>Read answers aloud</b><span class="note">${d.ask.read_answers ? "On: each answer is read aloud as it lands, and stays on its card." : "Off: an answer stays on its card, and nothing speaks unasked."}</span></div>${sw(d.ask.read_answers, "read-answers", "Read answers aloud")}</div>` : `<p class="note">Answers stay on their card. Spoken answers are not available on ${HERE}.</p>`}
          </section>
          ${cards}
        </div>
        <div class="col">
          <section class="card">
            <h2>A lens of your own</h2>
            <p class="note">A name, and how to look at a question. For example: “Reviewer - point out what could break, what is missing a test, and what is unclear.”</p>
            <input id="lens-new-name" class="input" placeholder="Reviewer" aria-label="Name of the new lens" maxlength="40">
            <textarea id="lens-new-text" class="input" rows="6" placeholder="Answer as..." aria-label="Instructions for the new lens"></textarea>
            <div class="row"><button type="button" class="btn sm" data-act="lens-new">Add lens</button></div>
          </section>
        </div>
      </div>`;
  }

  function silentHoldMessage(blocks) {
    if (blocks == null) return "";
    return blocks === 0 ? "No audio arrived during the last silent hold." :
      "Audio arrived during the last silent hold, but Flow produced no words.";
  }

  function renderSettings(d) {
    window.flowTheme.apply(d.theme);
    const mic = d.mic;
    const sh = d.shortcuts;
    const devices = [`<option value="" ${mic.chosen ? "" : "selected"}>The system default${!mic.chosen && mic.current ? " (" + esc(mic.current) + ")" : ""}</option>`]
      .concat(mic.devices.map((dev) => `<option value="${esc(dev.name)}" ${dev.name === mic.chosen ? "selected" : ""}>${esc(dev.name)}</option>`)).join("");
    const hot = sh.available ? `
      <div class="hotkey"><span class="what">Talk</span>${keys(sh.chord.describe) || '<span class="note">off</span>'}<span class="grow"></span>${seg([["hold", "Hold"], ["toggle", "Toggle"]], sh.chord.gesture, "gesture", "How the talk keys work")}</div>
      <div class="hotkey"><label class="what" for="chord-keys">Talk keys</label><input id="chord-keys" class="input mono grow" value="${esc(sh.chord.keys)}" placeholder="${MAC ? "ctrl+cmd" : "ctrl+win"} - empty turns it off"><button type="button" class="btn sm" data-act="chord">Save</button></div>
      <div class="hotkey"><span class="what">Ask</span>${keys(sh.ask_chord.describe) || '<span class="note">off</span>'}<span class="grow"></span><span class="note">hold, ask, let go${MAC ? "; tap for the live voice" : ""}</span></div>
      <div class="hotkey"><label class="what" for="ask-chord-keys">Ask keys</label><input id="ask-chord-keys" class="input mono grow" value="${esc(sh.ask_chord.keys)}" placeholder="${MAC ? "ctrl+opt+cmd" : "ctrl+alt+win"} - empty turns it off"><button type="button" class="btn sm" data-act="ask-chord">Save</button></div>
      ${sh.hotkeys.map((h) => `
      <div class="hotkey"><span class="what">${esc(h.label)}</span>${h.shortcut ? keys(h.shortcut) : '<span class="note">not registered</span>'}<span class="grow"></span>
        <span class="rebind"><input class="input mono" data-hotkey="${esc(h.action)}" value="${esc(h.override)}" placeholder="${MAC ? "ctrl+opt+..." : "ctrl+alt+..."}" aria-label="New keys for ${esc(h.label)}">
        <button type="button" class="btn sm" data-act="hotkey" data-action="${esc(h.action)}">Save</button></span></div>${h.note ? `
      <p class="note">${esc(h.note)}</p>` : ""}`).join("")}
      <p class="fine">Hold and Toggle change now. New keys take effect the next time Flow starts.${MAC ? " On a Mac, opt is Alt and cmd is Win: a profile means the same keys on both." : ""}</p>`
      : `<p class="note">${sh.lite ? "No global shortcuts in Lite: hold the pill to talk. Nothing to grant but the microphone." : "Global shortcuts are off for this launch."}</p>`;
    const ws = d.workspaces;
    const wsRows = ws.recent.map((p) => `
      <div class="ws"><label><input type="radio" name="ws" value="${esc(p)}" data-change="ws" ${p === ws.current ? "checked" : ""}>${icon("folder", C.green, 16)}<span class="mono ellipsis">${esc(p)}</span></label>
        <button type="button" class="icon-btn" aria-label="Forget ${esc(p)}" data-act="ws-forget" data-path="${esc(p)}">${icon("x", C.soft, 14)}</button></div>`).join("");
    return `
      <div class="page-head"><div class="grow"><h1>Settings</h1><p class="sub">Everything Flow remembers about how you like it. The pill never grows one of these.</p></div></div>
      ${d.profile ? "" : '<section class="card tight"><p class="note warn">Flow was started with --no-profile: changes here last until it quits.</p></section>'}
      <div class="split">
        <div class="col">
          <section class="card">
            <h2>Check microphone</h2>
            <p id="silent-hold" class="note" ${mic.last_silent_blocks == null ? "hidden" : ""}>${silentHoldMessage(mic.last_silent_blocks)}</p>
            <label for="mic">Change microphone</label>
            <div class="row"><select id="mic" class="grow" data-change="mic" aria-label="Microphone">${devices}</select>${bars(12)}</div>
            <p class="note">${mic.flag ? "Chosen by --device for this launch. " : ""}${mic.chosen || mic.flag
              ? "If it goes away, Flow keeps trying this one and tells you - it never switches to another on its own."
              : `Follows the one ${OS} uses, and moves with it when you plug something in.`}</p>
            <button type="button" class="btn sm" data-act="mic-check">Test microphone</button>
            <span id="mic-check-status" class="note" role="status"></span>
          </section>
          <section class="card"><h2>Shortcuts</h2>${hot}</section>
          <section class="card">
            <h2>Saying send</h2>
            <div class="row"><select id="send" data-change="send" aria-label="Send word">${d.send.presets.concat(d.send.presets.includes(d.send.word) ? [] : [d.send.word]).map((w) =>
              `<option value="${esc(w)}" ${w === d.send.word ? "selected" : ""}>${esc(w)}</option>`).join("")}</select>
              <p class="note grow">Say &ldquo;${esc(d.send.word)}&rdquo; on its own to send${d.send.pastes ? `, or &ldquo;${esc(d.send.enter_word)}&rdquo; to send and press Enter` : ""}.</p></div>
            <p class="fine">Each word here was tested against hundreds of real recordings so it does not fire by accident.</p>
          </section>
          <section class="card">
            <h2>Start and update</h2>
            <div class="setting"><div class="text"><b>Load the speech model when Flow starts</b><span class="note">The first words come faster; starting takes a moment longer.</span></div>${sw(d.startup.warm, "warm", "Load the model at startup")}</div>
            <div class="setting"><div class="text"><b>Flow ${esc(d.version)}</b><span class="note" id="update-line">${d.startup.check ? "Flow asks GitHub about updates once at each start." : "Flow asks for updates only when you press Check now."}</span></div>${sw(d.startup.check, "check-update", "Check for updates automatically")}<button type="button" class="btn" data-act="update">${icon("refresh", C.text, 15)}Check now</button></div>
          </section>
        </div>
        <div class="col">
          <section class="card">
            <div class="row"><h2 class="grow">Workspaces</h2><button type="button" class="btn" data-act="ws-add">${icon("plus", C.text, 15)}Add a folder</button></div>
            <p class="note">The project folder Ask and Refine answer about. Kept notes are written there.</p>
            <div class="col">${wsRows}
              <div class="ws"><label><input type="radio" name="ws" value="" data-change="ws" ${ws.current ? "" : "checked"}>${icon("chat", C.soft, 16)}<span class="note">No workspace: just talk</span></label></div>
            </div>
            <div class="row"><input id="ws-path" class="input mono grow" placeholder="or paste a folder path" aria-label="Folder path"><button type="button" class="btn sm" data-act="ws-add-path">Add</button></div>
          </section>
          <section class="card">
            <h2>Ask</h2>
            <p class="note">Which lens Ask answers through, and whether answers are read aloud, are on <a href="#/lenses">Lenses</a>.</p>
          </section>
          <section class="card">
            <h2>Appearance</h2>
            <div class="setting"><div class="text"><b>Home theme</b><span class="note">Light, dark, or the same as ${OS}. The pill always stays dark.</span></div>${seg([["light", "Light"], ["dark", "Dark"], ["system", "System"]], d.theme, "theme", "Home theme")}</div>
          </section>
          ${MAC ? "" : `<section class="card">
            <h2>The pill</h2>
            <div class="setting"><div class="text"><b>Show a panel while I refine and ask</b><span class="note">The earlier flow: a panel rises above the pill and a rewrite waits there for Send. Off, a rewrite goes straight where you were typing and an answer shows on a card.</span></div>${sw(d.flows.panel, "panel-flows", "Show a panel while I refine and ask")}</div>
          </section>`}
          <section class="card">
            <h2>What Refine writes</h2>
            <p class="note">Refine writes in the style you select, everywhere, unless a program has its own. <a href="#/styles">Styles</a> shows each one in full and lets you change it or add your own.</p>
          </section>
          <section class="card">
            <h2>What leaves ${HERE}</h2>
            <div class="privacy">${icon("circlecheck", C.green, 18)}<div class="col"><b>Your voice never does</b><span class="note">Speech is recognised here. No account, no key.</span></div></div>
            <div class="privacy">${icon("terminal", C.blue, 18)}<div class="col"><b>Ask and Refine send text to your agent CLI</b><span class="note">The words, and the workspace path when one is set.</span></div></div>
            <div class="privacy">${icon("lock", C.soft, 18)}<div class="col"><b>The program in front picks its style only if you gave it one</b><span class="note">Its name is checked against your list when you refine. Window titles are not read for this, and nothing is kept or sent.</span></div></div>
            <div class="privacy">${icon("lock", C.soft, 18)}<div class="col"><b>The trace keeps timings and counts, never words</b><span class="note">Flow's own diagnostics, on ${HERE}.</span></div></div>
            <div class="privacy">${icon("history", d.history && d.history.keeping ? C.green : C.soft, 18)}<div class="col"><b>${d.history && d.history.keeping
              ? `History keeps your words for ${esc(d.history.days)} days`
              : d.history && d.history.choice === "off" ? "History is off: your words are not kept" : "History keeps nothing until you choose"}</b><span class="note">On ${HERE} only. <a href="#/history">History</a> changes it.</span></div></div>
            <div class="row wrap"><button type="button" class="btn sm" data-act="open" data-what="settings">${icon("folder", C.text, 14)}Settings folder</button><button type="button" class="btn sm" data-act="open" data-what="trace">${icon("folder", C.text, 14)}Trace folder</button></div>
          </section>
        </div>
      </div>`;
  }

  // ------------------------------------------------------------------ Voice
  // A sentence as Flow heard it: missed words struck, extra words marked.
  function diff(steps) {
    return steps.map((s) => s.op === "ok" ? esc(s.said)
      : s.op === "sub" ? `<del>${esc(s.said)}</del> <ins>${esc(s.heard)}</ins>`
        : s.op === "del" ? `<del>${esc(s.said)}</del>` : `<ins>${esc(s.heard)}</ins>`).join(" ");
  }

  // Where a level sits on the -90..-10 dB scale the tuning card draws.
  const onScale = (db) => Math.max(0, Math.min(100, ((db + 90) / 80) * 100)).toFixed(1);

  function tuneCard(t) {
    const last = t.last;
    if (t.state === "listening" || t.state === "measuring") {
      const pct = Math.min(100, Math.round((t.elapsed / t.seconds) * 100));
      return `
        <section class="card">
          <div class="row"><h2 class="grow">Read this aloud</h2><span class="note">${Math.round(t.elapsed)} s of ${Math.round(t.seconds)}</span></div>
          <p class="passage">${esc(t.passage)}</p>
          <div class="progress green"><div data-w="${pct}"></div></div>
          ${t.state === "measuring"
            ? '<div class="row"><span class="badge"><span class="dot blue"></span>measuring what you read</span></div>'
            : `<div class="row">${bars(14, "live")}<span class="note grow">${t.enough ? "That is enough to measure - finish now, or read to the end." : "Read at your normal pace, with your normal pauses."}</span>
                 <button type="button" class="btn primary" data-act="tune-finish" ${t.enough ? "" : "disabled"}>Done reading</button>
                 <button type="button" class="btn ghost" data-act="tune-cancel">Cancel</button></div>`}
        </section>`;
    }
    const gap = last ? last.gap_db : null;
    const verdict = gap == null ? "" : gap >= 20 ? "apart: easy to tell apart" : gap >= 12 ? "apart: fine" : "apart: close - speak up, or move the microphone nearer";
    return `
      <section class="card">
        <div class="row"><h2 class="grow">Your room and your voice</h2><span class="note">${last ? `tuned ${esc(last.at)}${last.device ? ", " + esc(last.device) : ""}` : "not tuned yet"}</span></div>
        ${last ? `
        <div class="stats">
          <div class="stat"><b>${last.floor_db} dB</b><span>room, between sentences</span></div>
          <div class="stat"><b>${last.speech_db} dB</b><span>your voice</span></div>
          <div class="stat"><b>${gap} dB</b><span>${esc(verdict)}</span></div>
        </div>
        <div class="scale" aria-hidden="true"><span class="band" data-x="${onScale(last.floor_db)}" data-w="${(onScale(last.speech_db) - onScale(last.floor_db)).toFixed(1)}"></span>
          <span class="mark room" data-x="${onScale(last.floor_db)}"></span><span class="mark you" data-x="${onScale(last.speech_db)}"></span></div>`
          : '<p class="note">Flow is using settings measured on someone else\'s microphone. One minute of reading measures yours: how quiet your room is, how loud you speak, and how clearly Flow hears you.</p>'}
        ${t.state === "done" ? '<p class="note good">Saved. Flow is listening with these now.</p>' : ""}
        ${t.state === "failed" ? `<p class="note warn">${esc(t.error)}</p>` : ""}
        <div class="row"><button type="button" class="btn ${last ? "" : "primary"}" data-act="tune-start" ${t.profile ? "" : "disabled"}>${icon("mic", last ? C.text : C.primary, 15)}${last ? "Tune again" : "Tune Flow to your voice"}</button>
          <p class="note">${t.profile ? "Read one paragraph aloud, about 45 seconds. Nothing leaves " + HERE + "." : "Started with --no-profile: a tuning has nowhere to be saved."}</p></div>
      </section>`;
  }

  function checkCard(c, dict) {
    const addWord = (w) => `<button type="button" class="badge red" data-act="offer-correction" data-term="${esc(w)}" title="Add a correction for ${esc(w)}">${icon("plus", C.red, 12)}${esc(w)}</button>`;
    if (c.state === "ready" || c.state === "recording" || c.state === "decoding") {
      const last = c.scores.length ? c.scores[c.scores.length - 1] : null;
      return `
        <section class="card">
          <div class="row"><h2 class="grow">How well Flow hears you</h2><span class="note">sentence ${c.index + 1} of ${c.total}</span></div>
          <p class="sentence">${esc(c.sentence)}</p>
          ${c.state === "recording"
            ? `<div class="row">${bars(14, "live")}<span class="note grow">Listening - it stops when you do.</span><button type="button" class="btn" data-act="check-stop">Stop</button></div>`
            : c.state === "decoding"
              ? '<div class="row"><span class="badge"><span class="dot blue"></span>checking what Flow heard</span></div>'
              : `<div class="row"><button type="button" class="btn primary" data-act="check-record">${icon("mic", C.primary, 15)}Read it</button><span class="note grow">${esc(c.note || "Press, read the sentence as you normally would, then pause.")}</span><button type="button" class="btn ghost" data-act="check-cancel">Cancel</button></div>`}
          ${last ? `<p class="heard"><span class="label">last one</span> ${diff(last.steps)}</p>` : ""}
        </section>`;
    }
    const done = c.state === "done" && c.per_hundred != null;
    return `
      <section class="card">
        <div class="row"><h2 class="grow">How well Flow hears you</h2>${done ? '<span class="note">checked just now</span>' : ""}</div>
        ${done ? `
          <div class="row top"><span class="big">${c.per_hundred}</span><div class="col"><b>errors in 100 words, your voice</b><span class="note">The Models page's numbers are other people's voices. This one is yours.</span></div></div>
          ${c.offers.length ? `<div class="row wrap"><span class="note">Missed</span>${c.offers.map(addWord).join("")}<span class="fine">Add a correction by example. After the second fix of the same name, Flow offers one too.</span></div>` : '<p class="note good">No names or terms missed.</p>'}
          <details><summary class="note">What it heard, sentence by sentence</summary>
            <div class="col">${c.scores.map((s) => `<p class="heard">${diff(s.steps)}</p>`).join("")}</div></details>`
          : '<p class="note">Read five short sentences. Flow shows exactly which words it got wrong, and offers the names it missed for the dictionary.</p>'}
        ${c.state === "failed" ? `<p class="note warn">${esc(c.error)}</p>` : ""}
        <div class="row"><button type="button" class="btn ${done ? "" : "primary"}" data-act="check-start">${icon("refresh", done ? C.text : C.primary, 15)}${done ? "Check again" : "Start the check"}</button>
          <p class="note">About a minute. The pill waits until it is done.</p></div>
      </section>`;
  }

  function dictionaryCard(d) {
    if (!d.enabled) {
      return `<section class="card"><h2>Dictionary</h2><p class="note">Off for this launch: Flow was started with --no-lexicon.</p></section>`;
    }
    const learned = d.learned.map((l) => `
      <div class="pair">
        <span class="mono wrong">${esc(l.wrong)}</span>${icon("arrow", C.soft, 14)}<span class="mono right">${esc(l.right)}</span>
        <span class="note grow">you fixed this ${l.times} times</span>
        ${l.status === "offer" ? `<button type="button" class="btn sm" data-act="learned" data-action="fix" data-wrong="${esc(l.wrong)}" data-right="${esc(l.right)}">${icon("check", C.text, 14)}Always fix</button>
          <button type="button" class="btn ghost sm" data-act="learned" data-action="never" data-wrong="${esc(l.wrong)}" data-right="${esc(l.right)}">Never</button>`
          : l.status === "fixed" ? '<span class="badge green">fixed every time</span>' : `<span class="badge">${wordsSteer() ? "listened for, not fixed" : "not fixed"}</span>`}
        <button type="button" class="icon-btn" aria-label="Forget ${esc(l.wrong)} to ${esc(l.right)}" title="Forget it: Flow stops fixing it${wordsSteer() ? " and listening for it" : ""}" data-act="learned" data-action="forget" data-wrong="${esc(l.wrong)}" data-right="${esc(l.right)}">${icon("x", C.soft, 14)}</button>
      </div>`).join("");
    const corrections = d.corrections.map((c) => `
      <div class="pair"><span class="mono wrong">${esc(c.wrong)}</span>${icon("arrow", C.soft, 14)}<span class="mono right">${esc(c.right)}</span><span class="grow"></span>
        <button type="button" class="icon-btn" aria-label="Remove the correction for ${esc(c.wrong)}" data-act="correction-remove" data-wrong="${esc(c.wrong)}">${icon("trash", C.soft, 14)}</button></div>`).join("");
    return `
      <section class="card">
        <div class="row"><h2 class="grow">Dictionary</h2><span class="note">${d.used} of ${d.cap} lines</span>
          <button type="button" class="btn ghost sm" data-act="open" data-what="lexicon">${icon("folder", C.muted, 14)}The file</button></div>
        <div class="col">
          <div class="row"><span class="dot amber"></span><span class="label amber">Learned from your fixes</span></div>
          ${learned || '<p class="fine">When you correct the same word twice, it shows up here, and Flow offers to fix it every time.</p>'}
        </div>
        <hr class="rule">
        <div class="col">
          <div class="row"><span class="label">Corrections</span><span class="note">when Flow hears the left, it writes the right</span></div>
          ${corrections || '<p class="fine">None yet.</p>'}
          <div class="row"><input id="fix-wrong" class="input mono" placeholder="what Flow writes" aria-label="What Flow writes" maxlength="40">${icon("arrow", C.soft, 14)}
            <input id="fix-right" class="input mono" placeholder="what it should" aria-label="What it should write" maxlength="40"><button type="button" class="btn sm" data-act="correction-add">Add</button></div>
        </div>
      </section>`;
  }

  function renderVoice(d) {
    const send = d.send;
    return `
      <div class="page-head"><div class="grow"><h1>Voice</h1><p class="sub">Teach Flow how you speak. Everything on this page stays on ${HERE}.</p></div></div>
      <div class="split stretch">${tuneCard(d.tune)}${checkCard(d.check, d.dictionary)}</div>
      <div class="split">
        ${dictionaryCard(d.dictionary)}
        <section class="card">
          <h2>Things you can say</h2>
          <div class="col says">${d.commands.map((c) => `<div class="say"><span class="mono">&ldquo;${esc(c.say)}&rdquo;</span><span class="note">${esc(c.does)}</span></div>`).join("")}
            <div class="say"><span class="mono">&ldquo;${esc(send.word)}&rdquo;</span><span class="note">send, on its own</span></div>
            ${send.pastes ? `<div class="say"><span class="mono">&ldquo;${esc(send.enter_word)}&rdquo;</span><span class="note">send, then press Enter</span></div>` : ""}
          </div>
          <p class="fine">A correction counts only when the words it names are in your draft. The send word is on <a href="#/settings">Settings</a>.</p>
        </section>
      </div>`;
  }

  // ------------------------------------------------------------------ History
  // What the page is filtered to, and the fix a person has open. Kept here rather than
  // read back off the page, because the page is re-drawn under them every few seconds.
  const historyView = { kind: "all", query: "" };
  let fixing = null; // { id, wrong, right }

  function keepChoice(d) {
    const days = d.days || 30;
    return `
      <section class="card choose-history">
        <h2>Keep a history?</h2>
        <p class="note">Nothing is chosen for you, and until you choose, Flow keeps nothing. You can change it here at any time.</p>
        <div class="choice-grid">
          <button type="button" class="choice" data-act="history-keep" ${d.profile ? "" : "disabled"}>${icon("history", C.green, 20)}
            <b>Keep what I dictate and ask for ${esc(days)} days</b>
            <span class="note">On ${HERE} only. Find it, copy it again, fix words Flow got wrong. Conversations are kept too, so you can carry them on.</span></button>
          <button type="button" class="choice" data-act="history-decline" ${d.profile ? "" : "disabled"}>${icon("lock", C.soft, 20)}
            <b>Don't keep it</b>
            <span class="note">Flow keeps times and word counts, never the words. What you said this session stays on Home until Flow quits.</span></button>
        </div>
        ${d.profile ? `<p class="fine">Kept in <span class="mono">${esc(d.path)}</span>, a plain file you can open. Choosing "Don't keep it" later deletes it.</p>`
          : '<p class="note warn">Flow was started with --no-profile, so there is nowhere to keep a history this launch.</p>'}
      </section>`;
  }

  function entryMeta(e) {
    if (e.kind === "set_aside") {
      return `<span class="where">${icon("aside", C.amber, 14)}Not pasted · Unclear speech</span>`;
    }
    const where = e.app ? `<span class="where">${icon("terminal", C.muted, 14)}${esc(e.app)}</span>` : "";
    const parts = [];
    if (e.kind === "refined") parts.push(`refined by ${esc(e.cli || "the CLI")}${e.secs != null ? ` in ${esc(e.secs)} s` : ""}`);
    else if (e.words) parts.push(`${esc(e.words)} word${e.words === 1 ? "" : "s"}`);
    const how = e.how === "not pasted" || e.how === "not copied"
      ? `<span class="bad" title="${esc(e.note || "")}">${esc(e.how)}</span>` : esc(e.how || "");
    if (how) parts.push(how);
    return `${where}<span class="fine">${parts.join(" &middot; ")}</span>${e.fixed ? '<span class="badge">fixed here</span>' : ""}`;
  }

  function fixForm(e, lexicon) {
    const f = fixing;
    return `
      <div class="fixer">
        <label class="note" for="fix-was">Flow wrote</label><input id="fix-was" class="input mono" value="${esc(f.wrong)}" maxlength="40" aria-label="What Flow wrote" data-fix="wrong">
        ${icon("arrow", C.soft, 14)}
        <label class="note" for="fix-said">you said</label><input id="fix-said" class="input mono" value="${esc(f.right)}" maxlength="40" aria-label="What you said" data-fix="right">
        <button type="button" class="btn sm" data-act="history-fix-here" data-id="${esc(e.id)}">Fix it here</button>
        ${lexicon ? `<button type="button" class="btn sm primary" data-act="history-fix-always" data-id="${esc(e.id)}">${icon("check", C.primary, 14)}Always write it as…</button>` : ""}
        <button type="button" class="btn ghost sm" data-act="history-fix-cancel">Cancel</button>
        <p class="fine grow-line">${lexicon ? "You will be asked before this becomes a correction." : "The dictionary is off this launch, so the fix stays in this entry."}</p>
      </div>`;
  }

  function confirmationCard() {
    if (pendingConfirm) {
      return `<section class="card correction-confirm" role="alert"><div class="row wrap"><strong class="grow">${esc(pendingConfirm.text)}</strong><button type="button" class="btn sm primary" data-act="confirm-yes">Confirm</button><button type="button" class="btn sm" data-act="confirm-no">Cancel</button></div></section>`;
    }
    if (!correctionConfirm) return "";
    return `<section class="card correction-confirm" role="alert"><div class="row wrap"><strong class="grow">Always write ${esc(correctionConfirm.wrong)} as ${esc(correctionConfirm.right)}?</strong>
      <button type="button" class="btn sm primary" data-act="correction-yes">Yes, always</button><button type="button" class="btn sm" data-act="correction-no">Not now</button></div></section>`;
  }

  function historyEntry(e, lexicon) {
    return todayRow(e, true);
  }

  function renderHistory(d) {
    const head = (actions) => `
      <div class="page-head"><div class="grow"><h1>History</h1><p class="sub">Find, copy or paste a past recording’s text.</p></div>${actions || ""}</div>`;
    if (d.choice === "") return head() + keepChoice(d);
    if (d.choice === "off") {
      return head() + `
        <section class="card">
          <div class="row">${icon("lock", C.soft, 18)}<h2 class="grow">History is off</h2><button type="button" class="btn" data-act="history-keep" ${d.profile ? "" : "disabled"}>Keep a history</button></div>
          <p class="note">Flow keeps times and word counts, never the words. Today: ${Number(d.today.words || 0).toLocaleString()} words.</p>
          <p class="fine">Home lists what you said this session, in memory only.</p>
        </section>`;
    }
    const actions = `
      <div class="row">
        <select data-change="history-days" aria-label="How long history is kept">${d.day_choices.map((n) =>
          `<option value="${n}" ${n === d.days ? "selected" : ""}>Keep ${n} days</option>`).join("")}</select>
        <button type="button" class="btn" data-act="${d.paused ? "history-resume" : "history-pause"}">${icon(d.paused ? "play" : "pause", C.text, 14)}${d.paused ? "Resume" : "Pause"}</button>
      </div>`;
    const filters = [["all", "All"], ["dictated", "Dictated"], ["refined", "Refined"], ["set_aside", "Unclear speech"]];
    let lastDay = "";
    const list = d.entries.map((e) => {
      const heading = e.day !== lastDay ? `<h3 class="day">${esc(e.day)}</h3>` : "";
      lastDay = e.day;
      return heading + historyEntry(e, d.lexicon);
    }).join("");
    const empty = d.query
      ? `<p class="note">No results for &ldquo;${esc(d.query)}&rdquo;. Try another word or phrase.</p>`
      : d.counts.all ? '<p class="note">Nothing of this kind is kept yet.</p>'
        : '<p class="note">Nothing kept yet. Dictate something, and it shows up here the moment it is pasted.</p>';
    return head(actions) + `
      ${d.paused ? `<section class="card tight banner"><div class="row">${icon("pause", C.amber, 16)}<p class="note grow">Paused: nothing you say is kept until you resume, or until Flow restarts.</p><button type="button" class="btn sm" data-act="history-resume">Resume</button></div></section>` : ""}
      ${d.error ? `<section class="card tight banner bad"><div class="row">${icon("warn", C.red, 16)}<p class="note grow">${esc(d.error)}</p></div></section>` : ""}
      <div class="toolbar">
        <label class="search">${icon("search", C.soft, 16)}<input id="history-q" type="search" value="${esc(historyView.query)}" placeholder="Search what you said" aria-label="Search history"></label>
        <div class="seg" role="group" aria-label="Show">${filters.map(([k, t]) =>
          `<button type="button" aria-pressed="${d.kind === k ? "true" : "false"}" data-act="history-kind" data-value="${k}">${t}<span class="count">${esc(d.counts[k] || 0)}</span></button>`).join("")}</div>
        <span class="note grow right">Today: ${Number(d.today.words || 0).toLocaleString()} words, ${esc(d.today.pastes)} ${d.today.pastes === 1 ? "paste" : "pastes"}</span>
      </div>
      <div class="entries">${list || empty}</div>
      ${d.more ? `<p class="note">${esc(d.more)} older ${d.more === 1 ? "entry is" : "entries are"} not shown - search to find ${d.more === 1 ? "it" : "them"}.</p>` : ""}
      <hr class="rule">
      <div class="row wrap">${icon("lock", C.soft, 14)}<p class="fine grow">Stored only on ${HERE}, and deleted after ${esc(d.days)} days.${d.paste_last ? ` Paste last (${esc(d.paste_last)}) pastes the newest one again.` : ""}</p>
        <button type="button" class="btn ghost sm" data-act="history-clear" ${d.counts.all ? "" : "disabled"}>Clear dictation history</button>
        <button type="button" class="btn ghost sm danger" data-act="history-off">Stop keeping</button></div>`;
  }

  // ------------------------------------------------------------------ Conversations
  // Which kept conversation is open instead of the live one ("" for the live one), and
  // the question being typed — held here so a re-draw never takes it from under a hand.
  const askView = { conv: "" };
  let askDraft = "";
  let wrapped = null;

  // An answer's text as a page: fenced code as code, `inline code` and **bold** in the
  // prose, everything escaped first so nothing in an answer can become markup.
  function rich(text) {
    const inline = (t) => esc(t).replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
    return String(text).split("```").map((part, i) => {
      if (i % 2 === 1) {
        const nl = part.indexOf("\n");
        const lang = nl > 0 ? part.slice(0, nl).trim() : "";
        const code = (nl >= 0 ? part.slice(nl + 1) : part).replace(/\n$/, "");
        return `<pre class="code">${lang && lang.length < 20 ? `<span class="lang">${esc(lang)}</span>` : ""}<code>${esc(code)}</code></pre>`;
      }
      const prose = part.replace(/^\n+|\n+$/g, "");
      return prose ? `<div class="prose">${inline(prose)}</div>` : "";
    }).join("");
  }

  function turn(e, live, cli) {
    if (e.kind === "asked") {
      return `<div class="turn you"><span class="who">${icon(e.via === "typed" ? "pencil" : "mic", C.soft, 13)}you ${e.via === "typed" ? "typed" : "said"} &middot; ${esc(e.time)}</span><p class="said">${esc(e.text)}</p></div>`;
    }
    if (e.failed) {
      return `<div class="turn cli"><div class="answer failed"><span class="who">${icon("warn", C.red, 13)}no answer</span><p class="note">${esc(e.failed)}</p></div></div>`;
    }
    const conv = live ? "" : askView.conv;
    return `
      <div class="turn cli"><div class="answer">
        <span class="who">${glyph(C.ask, 0.62)}${esc(e.cli || cli || "the CLI")}${e.secs != null ? ` &middot; ${esc(e.secs)} s` : ""}</span>
        ${rich(e.text)}
        <div class="row wrap acts">
          <button type="button" class="btn ghost sm" data-act="answer-copy" data-id="${esc(e.id)}">${icon("copy", C.muted, 14)}Copy</button>
          <button type="button" class="btn ghost sm" data-act="answer-note" data-id="${esc(e.id)}" data-conv="${esc(conv)}">${icon("bookmark", C.muted, 14)}Keep note</button>
          <button type="button" class="btn ghost sm" data-act="answer-say" data-id="${esc(e.id)}" data-conv="${esc(conv)}">${icon("speaker", C.muted, 14)}Read aloud</button>
        </div>
      </div></div>`;
  }

  function convoList(d) {
    const cur = d.current;
    const now = `
      <button type="button" class="item" data-act="flow-window-open" data-tab="conversations" data-conv="" aria-current="${askView.conv ? "false" : "true"}">
        <span class="t">${esc(cur.title || "New conversation")}</span>
        <span class="w">${cur.asking ? "asking now" : cur.exchanges.length ? "now" : "nothing asked yet"}</span></button>`;
    const groups = {};
    d.past.forEach((c) => { (groups[c.ws_leaf || ""] = groups[c.ws_leaf || ""] || []).push(c); });
    const past = Object.entries(groups).map(([leaf, items]) => `
      <div class="label group">${icon(leaf ? "folder" : "chat", C.soft, 13)}${esc(leaf || "No workspace")}</div>
      ${items.map((c) => `<button type="button" class="item" data-act="flow-window-open" data-tab="conversations" data-conv="${esc(c.conv)}" aria-current="${askView.conv === c.conv ? "true" : "false"}">
        <span class="t">${esc(c.title || "(no question)")}</span><span class="w">${esc(c.when)}</span></button>`).join("")}`).join("");
    const kept = d.keeping ? (past || '<p class="fine pad">Earlier conversations show up here.</p>')
      : `<p class="fine pad">${d.choice === "off" ? "History is off, so a conversation lasts until Flow quits." : "Conversations last until Flow quits."} <a href="#/history">${d.choice === "off" ? "Turn history on" : "Keep a history"}</a> to find them later.</p>`;
    return `<aside class="convo-list" aria-label="Conversations">${now}${kept}</aside>`;
  }

  function renderAsk(d) {
    const cur = d.current;
    const v = d.viewing;
    const shown = v || cur;
    const ws = v ? v.ws : cur.workspace;
    const context = `
      <div class="row wrap context">${icon("folder", ws ? C.green : C.soft, 15)}<span class="mono ellipsis">${esc(ws || "no workspace - answers are about anything")}</span>
        ${v ? "" : `<span class="fine">&middot; ${esc(cur.cli || "no agent CLI")}${cur.effort ? ` &middot; ${esc(cur.effort)} effort` : ""}</span>`}
        ${!v && cur.notes ? `<span class="badge violet">${icon("bookmark", C.ask, 12)}${cur.notes} note${cur.notes === 1 ? "" : "s"} kept</span>
          <button type="button" class="btn sm" data-act="ask-wrap" title="${cur.workspace ? "Writes them to flow-notes in the workspace" : "No workspace: the notes stay on screen"}">Wrap up</button>` : ""}</div>`;
    const turns = shown.exchanges.map((e) => turn(e, !v, cur.cli)).join("");
    const waiting = !v && cur.asking ? `
      <div class="turn cli"><div class="answer pending"><span class="who">${glyph(C.ask, 0.62)}${esc(cur.cli || "the CLI")}</span>
        <div class="thinking"><span class="dot blue"></span>thinking<span class="fine" id="ask-elapsed"></span></div></div></div>` : "";
    const empty = !shown.exchanges.length ? `
      <div class="empty-ask">${glyph(C.ask, 1.6)}<p class="note">Ask anything, like ChatGPT. ${cur.workspace ? `Answers know the code in <span class="mono">${esc(cur.workspace_leaf)}</span>.` : "Set a workspace on Settings and answers know your code."}</p></div>` : "";
    const composer = v ? `
      <section class="card tight banner violet"><div class="row wrap">${icon("history", C.ask, 16)}<p class="note grow">From ${esc(v.when)}. Carrying it on makes it the conversation the pill asks into too${cur.workspace !== v.ws ? `, grounded in ${esc(cur.workspace_leaf || "no workspace")}` : ""}.</p>
        <button type="button" class="btn violet sm" data-act="conv-continue" data-conv="${esc(v.conv)}">Carry on this conversation</button>
        <button type="button" class="btn ghost sm danger" data-act="conv-delete" data-conv="${esc(v.conv)}">Delete</button></div></section>`
      : `
      <div class="composer">
        <textarea id="ask-text" rows="${MAC ? 5 : 3}" placeholder="${shown.exchanges.length ? "Ask a follow-up" : "Ask anything"}" aria-label="Your question" ${cur.cli ? "" : "disabled"}>${esc(askDraft)}</textarea>
        <div class="row wrap"><span class="fine grow">${MAC ? "Return adds a new line. Click Send to ask." : "Enter asks, Shift+Enter starts a new line. Or hold the talk keys and dictate into the box."}</span>
          <button type="button" class="btn violet" data-act="ask" ${cur.cli && !cur.asking ? "" : "disabled"}>${icon("send", C.ask, 15)}${MAC ? "Send" : "Ask"}</button></div>
      </div>
      <div class="row">${icon("shield", C.soft, 14)}<p class="fine">${cur.cli ? `Your question${cur.workspace ? ` and the path <span class="mono">${esc(cur.workspace)}</span> go` : " goes"} to ${esc(cur.cli)}. Audio never leaves ${HERE}.` : "No agent CLI found. Install claude or codex and sign in to it to ask."}</p></div>`;
    const wrap = wrapped ? `
      <section class="card">
        <div class="row">${icon("bookmark", C.ask, 16)}<h2 class="grow">Wrapped up ${esc(wrapped.count)} note${wrapped.count === 1 ? "" : "s"}</h2>
          <button type="button" class="btn sm" data-act="wrapped-copy">${icon("copy", C.text, 14)}Copy</button><button type="button" class="icon-btn" aria-label="Close" data-act="wrapped-close">${icon("x", C.soft, 14)}</button></div>
        <p class="note">${wrapped.path ? `Written to <span class="mono">${esc(wrapped.path)}</span>.` : "No workspace is set, so they stay here: copy them."}</p>
        <pre class="code doc"><code>${esc(wrapped.doc)}</code></pre>
      </section>` : "";
    return `
      <div class="page-head"><div class="grow"><h1>Conversations</h1><p class="sub">Ask like ChatGPT, about your code or about anything. Type here, or talk to the pill.</p></div>
        <button type="button" class="btn" data-act="ask-new">${icon("plus", C.text, 15)}New conversation</button></div>
      <div class="convo">
        ${convoList(d)}
        <section class="thread">
          <div class="col"><h2 class="ellipsis">${esc(shown.title || "New conversation")}</h2>${context}</div>
          ${wrap}${empty}${turns}${waiting}${composer}
        </section>
      </div>`;
  }

  // ------------------------------------------------------------------ the first run
  const START_STEPS = ["welcome", "permissions", "keys", "mic", "languages", "style", "practice", "history"];
  const START_LABELS = ["Welcome", "Permissions", "Keys", "Microphone", "Languages", "Style", "Practice", "History"];
  let startStep = 0;
  let startStyle = "prompt";
  let startKeysLit = false;
  let startKeyPresses = new Set();
  let startAccess = null;
  let startAccessHelp = false;
  let startCapture = null;
  let startMicState = "";
  let startPracticeState = "";
  const accessAllOn = (a) => !!a && a.mic === "on" && a.listen === "on" && a.ax === "on";
  const ACCESS_ROWS = [
    ["mic", "Microphone", "To hear you"],
    ["listen", "Input Monitoring", "To notice when you hold the keys"],
    ["ax", "Accessibility", "To paste where you were typing"],
  ];
  const holdKeys = (k) => (k.dictate ? keys(k.dictate) : "<b>the pill</b>");

  function startFailure(d, step) {
    const last = d.first_run && d.first_run.last;
    if (!last || last.step !== step || last.outcome !== "failed") return "";
    const messages = {
      permission_off: "A permission is still off. Open it above, then check again.",
      key_mismatch: "Those are not your talk keys. Hold the keys shown above.",
      mic_gone: "No microphone was found. Connect one, then try again.",
      mic_busy: "This microphone is busy in another app. Close that call or pick another mic.",
      mic_open_failed: "This microphone did not open. Pick another one or reconnect it.",
      mic_silent: "Nothing heard from this mic. Is it muted? Speak closer, or pick another one.",
      practice_not_landed: "The practice words did not land. Check the target and try again.",
    };
    return `<p class="note warn" role="status">${esc(messages[last.failure] || last.failure)}</p>`;
  }

  function stepWelcome(_d) {
    return `<h1 class="fr-title">Talk, and Flow writes it</h1>
      <div class="fr-modes">
        ${[["type", "mic", "Dictate", "Talk, and your words land where you were typing."],
           ["refine", "refine", "Refine", "Say “polish that”, and Flow rewrites what just landed."],
           ["ask", "ask", "Ask", "Ask your coding agent about your project, by voice."]].map(([mode, glyph, name, copy]) =>
          `<div class="fr-mode">${icon(glyph, C[mode], 22)}<b>${name}</b><p class="note">${copy}</p></div>`).join("")}
      </div><p class="fine">${icon("shield", C.soft, 14)} Your voice is turned into text on ${HERE}. No account.</p>`;
  }

  function stepAccess(d) {
    if (!MAC && !startAccess) return `<h1 class="fr-title">Permissions</h1><p class="sub">This PC needs no Mac permission switches. Flow is ready to check your talk keys next.</p>`;
    const a = startAccess || d.mac_access || {};
    const rows = ACCESS_ROWS.map(([key, name, why]) => {
      const on = a[key] === "on";
      return `<div class="fr-permission ${on ? "done" : ""}"><span class="fr-tick">${on ? icon("check", C.primary, 14) : icon("working", C.soft, 14)}</span>
        <span class="grow"><b>${name}</b><span class="note">${why}</span></span>${on ? '<span class="good">On</span>'
          : `<button type="button" class="btn sm" data-act="fr-access" data-value="${key}">${a[key] === "ask" ? "Allow" : "Open settings"}</button>`}</div>`;
    }).join("");
    return `<h1 class="fr-title">Three switches on this Mac</h1><p class="sub">Each one ticks as you turn it on.</p>
      <div class="fr-list">${rows}</div>
      <button type="button" class="btn sm fr-help" data-act="fr-access-help">Flow isn’t in the list?</button>
      ${startAccessHelp ? `<div class="banner info">${icon("info", C.soft, 17)}<div><b>Flow isn’t in the list?</b><p>Click + under the list and choose Flow in Applications. Then quit and reopen Flow.</p>
        <button type="button" class="btn sm" data-act="fr-access" data-value="relaunch">Reopen Flow</button></div></div>` : ""}
      ${startFailure(d, "permissions")}`;
  }

  function stepKeys(d) {
    const expected = (d.keys && d.keys.dictate) || "";
    return `<h1 class="fr-title">Your talk keys</h1><div class="fr-bigkeys">${expected
      ? expected.split("+").map((part) => `<span class="${startKeysLit || startKeyPresses.has(part) ? "lit" : ""}">${keys(part)}</span>`).join("")
      : "<b>the pill</b>"}</div>
      ${startKeysLit ? `<p class="good fr-centre">${icon("circlecheck", C.green, 16)} That’s your talk hold. It works in any app.</p>`
        : `<p class="sub fr-centre">${expected ? "Hold the keys now. Each one lights as you press it." : "Hold the pill now."}</p>`}
      ${startFailure(d, "keys")}<div class="fr-centre"><button type="button" class="btn sm" data-act="fr-other-keys">Use other keys</button></div>`;
  }

  function stepMic(d) {
    const m = d.mic, l = m.listen;
    const options = [["", `${OS} default${!m.chosen && m.current ? ": " + m.current : ""}`]]
      .concat(m.devices.map((dev) => [dev.name, dev.name]));
    const chosen = m.chosen || "";
    const fixture = startMicState;
    const heard = fixture === "heard" || (!fixture && l.heard);
    const busy = fixture === "busy" || (!fixture && /busy|in use|another app/i.test(l.error || ""));
    const silent = fixture === "silent" || (!fixture && d.first_run.last?.step === "mic" && d.first_run.last?.failure === "mic_silent");
    const none = (!m.devices.length && !m.current) || (!fixture && d.first_run.last?.failure === "mic_gone");
    return `<h1 class="fr-title">Say something</h1><p class="sub">Speak as you normally would. The bars show what Flow hears.</p>
      <div class="fr-list" role="radiogroup" aria-label="Microphone">${options.map(([value, label]) => `
        <label class="fr-option ${value === chosen ? "on" : ""}"><input type="radio" name="fr-mic" value="${esc(value)}" data-change="fr-mic" ${value === chosen ? "checked" : ""}>
          <span class="grow ellipsis">${esc(label)}</span>${value === chosen ? bars(14, l.state === "listening" || fixture === "heard" ? "live" : "") : ""}</label>`).join("")}</div>
      ${heard ? `<div class="fr-bigmeter" aria-label="Live microphone level">${bars(22, "live")}</div><p class="good fr-centre">${icon("circlecheck", C.green, 16)} Flow can hear you.</p>` : ""}
      ${busy ? '<p class="note warn">This mic is busy in another app. Close the call, or keep the built-in mic.</p>' : ""}
      ${silent ? '<p class="note warn">Nothing heard from this mic. Is it muted? Try speaking closer, or pick another one.</p>' : ""}
      ${none ? '<p class="note warn">No microphone found. Connect one and try again.</p>' : startFailure(d, "mic")}
      ${l.state !== "listening" && !heard ? '<button type="button" class="btn sm" data-act="fr-listen">Listen again</button>' : ""}`;
  }

  function stepLanguages(d) {
    const selected = new Set(d.languages.selected);
    return `<h1 class="fr-title">Which languages do you speak?</h1><p class="sub">Flow writes the language you spoke. It doesn’t translate.</p>
      <div class="fr-languages">${d.languages.choices.map((l) => `<label class="fr-language"><input type="checkbox" data-change="fr-language" value="${l.code}" ${selected.has(l.code) ? "checked" : ""}>${esc(l.name)}</label>`).join("")}</div>
      <p class="note">${esc(d.languages.note)}</p><p class="note">${icon("info", C.soft, 14)} ${esc(d.languages.unsupported)}</p>`;
  }

  function stepStyle(d) {
    const w = d.writing;
    return `<h1 class="fr-title">How should Refine write?</h1><div class="said"><span class="label">You said, once</span>${esc(w.sample)}</div>
      <p class="note">Choose by seeing the same sentence written each way.</p>
      <div class="fr-style-grid">${w.styles.map((s) => `<button type="button" class="fr-style ${startStyle === s.key ? "on" : ""}" data-act="fr-style" data-key="${esc(s.key)}"><b>${esc(s.label)}</b><span>${esc(s.result)}</span></button>`).join("")}</div>
      <p class="fine">${icon("refine", C.soft, 14)} Other apps can get their own style in Writing styles.</p>`;
  }

  function practiceText(d) {
    if (startPracticeState === "landed") return "can you add a test for the hold that breaks when a third key comes in";
    if (startPracticeState === "refined") return "Add a test for the hold that breaks when a third key is pressed.";
    return d.practice.fixed || "";
  }

  function practiceIsRefined(d) {
    return startPracticeState === "refined" || d.first_run.last?.step === "practice" && d.first_run.last?.outcome === "passed";
  }

  function stepPractice(d) {
    const k = d.keys || {};
    const p = d.practice, text = practiceText(d);
    const landed = startPracticeState === "landed" || startPracticeState === "refined" || p.state === "done";
    const refined = practiceIsRefined(d);
    return `<h1 class="fr-title">Try it on an agent</h1><div class="fr-practice"><span class="prompt">~/practice</span> $ claude<br><br>&gt; <textarea id="fr-practice" aria-label="Agent prompt practice" placeholder="Your dictated prompt lands here">${esc(text)}</textarea><span class="caret"></span></div>
      ${refined ? `<p class="good">${icon("circlecheck", C.green, 16)} Rewritten as a prompt, where it landed.</p>`
        : landed ? `<p class="good">${icon("circlecheck", C.green, 16)} It landed.</p><p class="note">Now Refine it in your chosen style.</p>`
        : `<p class="note">${icon("mic", C.soft, 14)} Click the box, hold ${holdKeys(d.keys || {})}, say what you’d ask your agent, and let go.</p>`}
      ${d.lite && !k.dictate ? `<p class="note">Lite copies your practice words; press ${MOD}V in the box to land them.</p>` : ""}
      ${p.error ? `<p class="note warn">${esc(p.error)}</p>` : startFailure(d, "practice")}${handsFreeLine(k, d)}`;
  }

  function stepHistory(d) {
    const h = d.history;
    const choice = (value, title, note) => `<button type="button" class="choice ${h.choice === value ? "picked" : ""}" data-act="fr-history" data-value="${value}">
      <b>${title}</b><span class="note">${note}</span></button>`;
    return `<h1 class="fr-title">Keep what you say?</h1><div class="choice-grid">
      ${choice("keep", `Keep ${h.days || 30} days`, "Find and paste things again, and see how well Flow hears you.")}
      ${choice("off", "Don’t keep", "Nothing is written down. Paste last still works until you quit.")}</div>
      <p class="fine">${icon("shield", C.soft, 14)} Either way, your voice never leaves ${HERE}.</p>`;
  }

  function modelLine(t, role) {
    const dl = t.download;
    if (t.installed) return `<p class="good">${icon("circlecheck", C.green, 16)} ${esc(t.name)} is on ${HERE}${role ? `, ${role}` : ""}.</p>`;
    if (!dl) return `<button type="button" class="btn sm" data-act="fr-models" data-value="download">${icon("download", C.text, 15)}Download ${esc(t.name)}</button>`;
    const pct = dl.total ? Math.min(100, Math.round(dl.done / dl.total * 100)) : 0;
    const actions = (dl.actions || []).map((action) => {
      const labels = {keep_going: "Keep going", pause: "Pause", resume: "Resume", smaller: "Use a smaller validated build"};
      const values = {keep_going: "keep", pause: "pause", resume: "resume", smaller: "smaller"};
      return `<button type="button" class="btn sm" data-act="fr-models" data-value="${values[action]}" data-name="${esc(t.name)}">${labels[action]}</button>`;
    }).join("");
    return `<div class="fr-download"><div class="row"><span class="grow">${esc(t.name)}</span><span class="note">${dl.total ? `${human(dl.done)} of ${human(dl.total)}` : "starting"}</span></div>
      <div class="progress ${pct ? "" : "busy"}"><div data-w="${pct}"></div></div>
      ${dl.slow ? `<p class="note warn">This download is slow${dl.projected_seconds ? ` — about ${Math.ceil(dl.projected_seconds / 60)} more minutes at this rate` : " — no bytes have arrived yet"}. You have a way on.</p>` : ""}
      ${dl.state === "paused" ? '<p class="note">Paused. Resume continues where it stopped.</p>' : ""}<div class="row wrap">${actions}</div></div>`;
  }

  function stepDone(d) {
    const m = d.model;
    return `<h1 class="fr-title">You’re set</h1><div class="fr-sendoff">
      <p>${icon("terminal", C.soft, 17)} Open your terminal or editor and click where you’d type.</p>
      <p>${icon("mic", C.soft, 17)} Hold ${holdKeys(d.keys || {})} and talk. Let go, and the words land.</p>
      <p>${icon("voice", C.soft, 17)} Point at the pill to choose Dictate, ${MAC ? "Notes" : "Refine"} or Ask.</p>
      <p>${icon("warning", C.soft, 17)} If something stops working, the health light names the fix.</p></div>
      <section class="fr-model-card"><h2>Your speech model</h2>${m.single ? modelLine(m.final, "writes the words that get pasted and draws the live preview")
        : `${modelLine(m.partial, "draws the live preview")}${modelLine(m.final, "writes the words that get pasted")}`}
        ${m.alternative && !m.ready && !m.final.download ? `<button type="button" class="btn sm" data-act="fr-models" data-value="smaller">Use the smaller validated build</button>` : ""}</section>`;
  }

  function handsFreeLine(k, d) {
    const chord = holdKeys(k);
    if (!chord) return "";
    const verb = k.dictate ? `tap ${chord}` : "tap the pill";
    const word = (d.send && d.send.word) || "send";
    return `<p class="note"><b>Prefer not to hold anything?</b> ${verb} quickly instead, and Flow
      keeps listening after you let go - talk for as long as you like, then say
      <b>${esc(word)}</b> to paste. The same keys, held a beat longer, dictate as they
      always have.</p>`;
  }

  const START_VIEWS = [stepWelcome, stepAccess, stepKeys, stepMic, stepLanguages, stepStyle, stepPractice, stepHistory, stepDone];
  function renderStart(d) {
    const body = START_VIEWS[startStep](d);
    const progress = START_LABELS.map((label, i) => `<span class="fr-step ${i < startStep ? "done" : i === startStep ? "on" : ""}">${i < startStep ? icon("check", C.green, 12) : ""}${label}</span>`).join("");
    const primary = [
      "Set it up · 2 minutes", !MAC || accessAllOn(startAccess || d.mac_access) ? "Continue" : "Check permissions",
      "Continue", d.mic.listen.heard || startMicState === "heard" ? "Continue" : "I spoke — check the mic",
      `Use these ${d.languages.selected.length}`, `Use ${d.writing.styles.find((s) => s.key === startStyle)?.label || "Prompt"}`,
      practiceIsRefined(d) ? "Continue" : d.practice.state === "done" || startPracticeState === "landed" ? "Refine it" : d.practice.state === "refining" ? "Refining…" : "Start practice", "Continue", "Start using Flow",
    ][startStep];
    return `<div class="fr"><div class="fr-head"><span class="fr-brand"><span class="brand-mark" aria-hidden="true"></span>Flow</span>
      <div class="fr-steps" aria-label="First-run progress">${progress}</div>
      ${startStep < 8 ? '<button type="button" class="btn sm" data-act="fr-skip">Skip setup</button>' : ""}</div>
      <section class="fr-body">${body}</section>
      <div class="fr-foot">${startStep > 0 && startStep < 8 ? '<button type="button" class="btn" data-act="fr-back">Back</button>' : "<span></span>"}
        <div class="row">${startStep === 6 && !(d.practice.state === "done" || ["landed", "refined"].includes(startPracticeState)) ? '<button type="button" class="btn" data-act="fr-skip-practice">Skip practice</button>' : ""}
        ${startStep === 7 ? "" : `<button type="button" class="btn primary" data-act="fr-next" ${startStep === 2 && !startKeysLit ? "disabled" : ""}>${primary}</button>`}</div></div></div>`;
  }

  async function sendStart(body) {
    try {
      data = await api("start/step", body);
      redraw();
      return data.first_run.last;
    } catch (e) {
      if (e instanceof Gone) { gone(e.message); return null; }
      toast(e.message, true);
      return null;
    }
  }

  async function goStep(n) {
    const from = startStep;
    startStep = Math.max(0, Math.min(8, n));
    startCapture = null;
    if (startStep !== 2) startKeyPresses.clear();
    startMicState = "";
    startPracticeState = "";
    if (from === 3 && startStep !== 3) { try { await api("start/listen", {action: "stop"}); } catch (_) { /* gone */ } }
    if (startStep === 3) { try { data = await api("start/listen", {action: "start"}); } catch (e) { toast(e.message, true); } }
    show(true);
  }

  async function advanceStart() {
    if (startStep === 8) { await finishStart(false); return; }
    if (startStep === 0) {
      const last = await sendStart({step: "welcome", action: "continue"});
      if (last?.outcome === "passed") await goStep(1);
    } else if (startStep === 1) {
      const last = await sendStart({step: "permissions", action: "verify"});
      if (last?.outcome === "passed") await goStep(2);
    } else if (startStep === 3) {
      const last = await sendStart({step: "mic", action: "verify"});
      if (last?.outcome === "passed") await goStep(4);
    } else if (startStep === 4) {
      const last = await sendStart({step: "languages", action: "save", selected: data.languages.selected});
      if (last?.outcome === "passed") await goStep(5);
    } else if (startStep === 5) {
      const body = {step: "style", action: "choose", key: startStyle};
      if (data.target_app) body.app = data.target_app;
      const last = await sendStart(body);
      if (last?.outcome === "passed") await goStep(6);
    } else if (startStep === 6) {
      if (practiceIsRefined(data) && data.practice.state === "done") { await goStep(7); return; }
      if (data.practice.state === "refining") return;
      if (!(data.practice.state === "done" || startPracticeState === "landed")) {
        await run(() => here(api("dictate/chain", {action: "start", practice: true})));
        return;
      }
      const landed = await sendStart({step: "practice", action: "land"});
      if (landed?.outcome !== "landed") return;
      const refined = await sendStart({step: "practice", action: "refine", key: startStyle});
      if (refined?.outcome === "passed") await goStep(7);
    }
  }

  async function finishStart(skipped) {
    try { await api("start/done", {skipped}); }
    catch (e) {
      if (e instanceof Gone) { gone(e.message); return; }
      toast(e.message, true); return;
    }
    location.hash = "#/home";
  }

  window.flowFirstRunCapture = (state) => {
    startCapture = state;
    startAccess = ["2-permissions-asking", "3-permissions-not-in-list"].includes(state)
      ? {mic: "on", listen: state === "3-permissions-not-in-list" ? "on" : "off", ax: "off"} : null;
    startAccessHelp = state === "3-permissions-not-in-list";
    startKeysLit = state === "6-keys-lit";
    startMicState = {"7-mic-heard": "heard", "8-mic-busy": "busy", "9-mic-silent": "silent"}[state] || "";
    startPracticeState = {"12-practice-landed": "landed", "13-practice-refined": "refined"}[state] || "";
    data.mic.listen.state = startMicState === "heard" ? "listening" : "idle";
    data.mic.listen.level_db = startMicState === "heard" ? -25 : -90;
    if (state === "4-permissions-done") startAccess = {mic: "on", listen: "on", ax: "on"};
    const indexes = {"1-welcome": 0, "2-permissions-asking": 1, "3-permissions-not-in-list": 1,
      "4-permissions-done": 1, "5-keys-waiting": 2, "6-keys-lit": 2, "7-mic-heard": 3,
      "8-mic-busy": 3, "9-mic-silent": 3, "10-languages": 4, "10b-style": 5,
      "11-practice-empty": 6, "12-practice-landed": 6, "13-practice-refined": 6,
      "14-history": 7, "15-done": 8};
    startStep = indexes[state];
    redraw();
  };

  // ------------------------------------------------------- redesigned pages and Settings
  let dictateTab = "corrections";
  let settingsSection = "everyday";
  let recorderState = null;
  let reportPreview = null;
  let pendingConfirm = null;
  let styleComposer = false;
  let lensComposer = false;
  let appComposer = false;

  function askConfirm(text, yes) {
    pendingConfirm = { text, yes };
    redraw();
  }

  function renderDictatePage(d) {
    const c = d.corrections;
    const pairs = c.pairs.map((p) => `<div class="correction-pair"><span>${esc(p.wrong)}</span>${icon("arrow", C.soft, 15)}<strong>${esc(p.right)}</strong><span class="note">${esc(p.source)}</span><span class="note">${p.used ? `${p.used} times` : "Not yet"}</span><button type="button" class="icon-btn" aria-label="Remove ${esc(p.wrong)}" data-act="correction-remove" data-wrong="${esc(p.wrong)}">${icon("trash", C.soft, 14)}</button></div>`).join("");
    const learned = c.learned.filter((p) => p.status === "offer").map((p) => `<div class="correction-pair offer"><span>${esc(p.wrong)}</span>${icon("arrow", C.soft, 15)}<strong>${esc(p.right)}</strong><span class="note">Fixed ${p.times} times</span><button type="button" class="btn sm" data-act="learned" data-action="never" data-wrong="${esc(p.wrong)}" data-right="${esc(p.right)}">Not this one</button><button type="button" class="btn sm" data-act="learned" data-action="fix" data-wrong="${esc(p.wrong)}" data-right="${esc(p.right)}">Keep</button></div>`).join("");
    const corrections = `<div class="toolbar"><span class="note grow">${c.used} of ${c.cap} lines${c.legacy_lines ? `, including ${c.legacy_lines} kept for Whisper` : ""}</span><button type="button" class="btn primary sm" data-act="correction-focus">${icon("plus", C.primary, 14)}Add a correction</button></div>
      <section class="card correction-form"><div class="row wrap"><input id="fix-wrong" class="input grow" placeholder="When Flow writes this" aria-label="When Flow writes this" maxlength="40">${icon("arrow", C.soft, 15)}<input id="fix-right" class="input grow" placeholder="Write this instead" aria-label="Write this instead" maxlength="40"><button type="button" class="btn sm" data-act="correction-add">Add by example</button></div></section>
      <section class="card flush">${pairs || '<p class="note pad">No corrections yet. Add one by example.</p>'}${learned}</section>`;
    const say = `<section class="card"><h2>Things you can say</h2><div class="commands-grid">${d.commands.map((row) => `<div class="command"><strong>&ldquo;${esc(row.say)}&rdquo;</strong><span class="note">${esc(row.does)}</span></div>`).join("")}</div></section>`;
    const v = d.voice;
    const history = v.history.length ? `<div class="accuracy-history">${v.history.map((m) => `<span><strong>${Math.round(100 - m.errors_per_hundred)}%</strong><span class="note">${new Date(m.at * 1000).toLocaleDateString()}</span></span>`).join("")}</div>` : '<p class="note">No accuracy measurements yet.</p>';
    const chain = `<section class="card"><div class="row"><h2 class="grow">Test the whole chain</h2><button type="button" class="btn sm ${d.chain.state === "done" ? "" : "primary"}" data-act="chain-start" ${["listening", "decoding"].includes(d.chain.state) ? "disabled" : ""}>${icon("refresh", C.text, 14)}${d.chain.state === "done" ? "Test again" : "Test the whole chain"}</button></div><div class="chain-steps">${d.chain.steps.map((s) => `<div class="chain-step ${esc(s.state)}"><strong>${esc(s.name)}</strong><span class="note">${esc(s.detail || s.state)}</span></div>`).join("")}</div>${d.chain.error ? `<p class="note warn">${esc(d.chain.error)}</p>` : ""}</section>`;
    const voice = `${chain}<section class="card"><div class="row"><h2 class="grow">Your voice</h2><button type="button" class="btn sm" data-act="check-start">${icon("wave", C.text, 14)}Measure again</button></div>${v.accuracy.percent == null ? "" : `<p class="accuracy-number">${v.accuracy.percent}% <span class="note">of your words come out right the first time</span></p>`}${history}</section>${tuneCard(v.tune)}${checkCard(v.check, { terms: [], learned: [] })}`;
    const body = dictateTab === "say" ? say : dictateTab === "voice" ? voice : corrections;
    return `<div class="page-head"><div class="grow"><h1>Dictionary</h1><p class="sub">Teach Flow how to spell names and terms.</p></div></div>
      <div class="tabsline">${[["corrections", "Corrections"], ["say", "Things you can say"], ["voice", "Your voice"]].map(([id, label]) => `<button type="button" class="tab ${dictateTab === id ? "on" : ""}" data-act="dictate-tab" data-value="${id}">${label}</button>`).join("")}</div>${body}`;
  }

  function refineStyleEditor(s) {
    if (!s) return "";
    return `<section class="card"><div class="row"><h2 class="grow">Edit ${esc(s.label)}</h2><button type="button" class="icon-btn" data-act="style-close" aria-label="Close">${icon("x", C.soft, 14)}</button></div>${s.builtin ? "" : `<input id="style-name" class="input" value="${esc(s.label)}" aria-label="Style name">`}<textarea id="style-text" class="input" rows="7" aria-label="Style instructions">${esc(s.instructions)}</textarea><div class="row wrap"><button type="button" class="btn sm primary" data-act="style-save" data-key="${esc(s.key)}">Save</button>${s.builtin && s.edited ? `<button type="button" class="btn sm" data-act="style-reset" data-key="${esc(s.key)}">Back to the original</button>` : ""}${s.builtin ? "" : `<button type="button" class="btn ghost sm danger" data-act="style-delete" data-key="${esc(s.key)}">Delete</button>`}</div></section>`;
  }

  function renderRefinePage(d) {
    return `<div class="page-head"><div class="grow"><h1>Refine</h1><p class="sub">One thing you said, written each way. Choose by the result.</p></div><button type="button" class="btn" data-act="style-new-focus">${icon("plus", C.text, 14)}New style</button></div>
      ${styleComposer ? '<section class="card"><h2>A style of your own</h2><input id="style-new-name" class="input" placeholder="Name" aria-label="Name of the new style"><textarea id="style-new-text" class="input" rows="6" placeholder="Rewrite the dictated text as…" aria-label="Instructions for the new style"></textarea><button type="button" class="btn sm primary" data-act="style-new">Add style</button></section>' : ""}
      <div class="said"><span class="label">You said, once</span>${esc(d.sample)}</div>
      <div class="style-grid">${d.styles.map((s) => `<article class="style-card ${d.selected === s.key ? "on" : ""}"><div class="row"><h2 class="grow">${esc(s.label)}</h2>${d.selected === s.key ? '<span class="badge">Default</span>' : ""}<button type="button" class="btn ghost sm" data-act="style-select" data-key="${esc(s.key)}">Use</button></div><p class="style-result">${esc(s.result)}</p><div class="row"><span class="note grow">${s.shortcut ? keys(s.shortcut) : "No key"}</span><button type="button" class="btn ghost sm" data-act="style-key" data-key="${esc(s.key)}">${s.shortcut ? "Change key" : "Add a key"}</button><button type="button" class="btn ghost sm" data-act="style-open" data-key="${esc(s.key)}">Edit</button></div></article>`).join("")}</div>${refineStyleEditor(d.styles.find((s) => s.key === styleOpen))}
      <section><div class="section-head"><h2>Style for each app</h2><button type="button" class="btn sm" data-act="app-add-focus">${icon("plus", C.text, 13)}Add an app</button></div><div class="rows">${d.apps.map((a) => `<div class="row"><span class="name">${esc(a.exe)}</span><select data-change="app-kind" data-exe="${esc(a.exe)}" aria-label="Style for ${esc(a.exe)}">${d.kinds.map((k) => `<option value="${esc(k.key)}" ${a.kind === k.key ? "selected" : ""}>${esc(k.label)}</option>`).join("")}</select><button type="button" class="btn sm" data-act="app-remove" data-exe="${esc(a.exe)}">Remove</button></div>`).join("") || '<p class="note">Everywhere uses your default style.</p>'}<div class="row"><span class="name">Everywhere else</span><span class="value">${esc(d.kinds.find((k) => k.key === d.selected)?.label || "Prompt")}</span><button type="button" class="btn sm" data-act="style-default-change">Change</button></div></div>${appComposer ? `<div class="row"><input id="app-exe" class="input grow" placeholder="App.exe" aria-label="App file name"><select id="app-kind" aria-label="Style">${d.kinds.map((k) => `<option value="${esc(k.key)}">${esc(k.label)}</option>`).join("")}</select><button type="button" class="btn sm" data-act="app-add">Add</button></div>` : ""}</section>`;
  }

  function renderAskHome(d) {
    const current = d.conversations.current;
    const past = d.conversations.past;
    return `<div class="page-head"><div class="grow"><h1>Ask</h1><p class="sub">Conversations and lenses. Answers open in the Flow window.</p></div><button type="button" class="btn" data-act="ask-new">${icon("plus", C.text, 14)}New conversation</button></div>
      ${lensComposer ? '<section class="card"><h2>A lens of your own</h2><input id="lens-new-name" class="input" placeholder="Name" aria-label="Name of the new lens"><textarea id="lens-new-text" class="input" rows="5" placeholder="Answer as…" aria-label="Instructions for the new lens"></textarea><button type="button" class="btn sm primary" data-act="lens-new">Add lens</button></section>' : ""}
      <div class="rows"><div class="row"><span class="name">Ask is about</span><select data-change="ws" aria-label="Project"><option value="">No project</option>${d.project.recent.map((p) => `<option value="${esc(p)}" ${d.project.current === p ? "selected" : ""}>${esc(p.split(/[\\/]/).pop())}</option>`).join("")}</select><button type="button" class="btn sm" data-act="project-change">Change</button></div></div>
      <section><div class="section-head"><h2>Conversations</h2><span class="note">Kept while History is on</span></div><div class="card flush conversation-list">${[current, ...past].map((c) => `<button type="button" class="conversation-row" data-act="flow-window-open" data-tab="conversations" data-conv="${esc(c.conv || "")}"><strong>${esc(c.title || "New conversation")}</strong><span class="note">${c.exchanges ? `${c.exchanges.length} turns` : `${c.asked || 0} turns`} · ${esc(c.ws_leaf || "No project")}</span></button>`).join("")}</div></section>
      <section><div class="section-head"><h2>Lenses</h2><button type="button" class="btn sm" data-act="lens-new-focus">${icon("plus", C.text, 13)}New lens</button></div><div class="lens-grid">${d.lenses.lenses.map((l) => `<article class="style-card ${d.lenses.selected === l.key ? "on" : ""}"><div class="row"><h3 class="grow">${esc(l.label)}</h3><button type="button" class="btn ghost sm" data-act="lens-select" data-key="${esc(l.key)}">${d.lenses.selected === l.key ? "Default" : "Use"}</button></div><p class="note">${esc(l.instructions || "Short and direct.")}</p></article>`).join("")}</div></section>`;
  }

  const settingRow = (name, value, section) => `<div class="row setting-row"><span class="name">${esc(name)}</span><span class="value">${value || "None"}</span><button type="button" class="btn sm" data-act="settings-section" data-value="${section}">Change</button></div>`;

  function settingsBody(d) {
    if (settingsSection === "microphone") {
      return `<h3>Microphone</h3><p class="sub">Say something. The meter beside the microphone in use moves live.</p><div class="device-list">${d.mic.devices.map((dev, i) => `<div class="device-row"><label><input type="radio" name="settings-mic" value="${esc(dev.name)}" data-change="mic" ${d.mic.current === dev.name ? "checked" : ""}>${esc(dev.name)}</label>${bars(8, dev.listening ? "live" : "")}<span class="row"><button type="button" class="icon-btn" aria-label="Move ${esc(dev.name)} up" data-act="mic-order" data-index="${i}" data-direction="-1">↑</button><button type="button" class="icon-btn" aria-label="Move ${esc(dev.name)} down" data-act="mic-order" data-index="${i}" data-direction="1">↓</button></span></div>`).join("") || '<p class="note">No microphones found.</p>'}</div><div class="row"><button type="button" class="btn sm" data-act="mic-check">${settingsMicTest ? "Stop test" : "Test microphone"}</button><span id="mic-check-status" class="note"></span></div>`;
    }
    if (settingsSection === "languages") {
      return `<h3>Which languages do you speak?</h3><div class="language-grid">${d.languages.choices.map((l) => `<label class="language-row"><input type="checkbox" data-change="language" value="${l.code}" ${l.selected ? "checked" : ""}>${esc(l.name)}</label>`).join("")}</div><p class="note">${esc(d.languages.note)}</p><p class="note">${esc(d.languages.unsupported)}</p><button type="button" class="btn sm" data-act="languages-all">Choose all 25</button>`;
    }
    if (settingsSection === "shortcuts") {
      const recorder = recorderState ? `<section class="recorder-box ${recorderState.result && !recorderState.result.accepted ? "warn" : ""}"><h4>Recording ${esc(recorderState.action)}</h4><p class="note">Press the keys, mouse side or middle button, or headset call button now. Esc cancels.</p>${recorderState.result ? `<p class="note">${esc(recorderState.result.reason || recorderState.result.binding || "Recorded")}</p>` : ""}<button type="button" class="btn ghost sm" data-act="recorder-cancel">Cancel</button></section>` : "";
      const holds = [["dictate", "Dictate hold", d.shortcuts.chord.keys || d.shortcuts.chord.describe], ["ask", "Ask hold", d.shortcuts.ask_chord.keys || d.shortcuts.ask_chord.describe]].map(([action, name, shortcut]) => `<div class="row setting-row"><span class="name">${name}</span><span class="value">${esc(shortcut || "Unbound")}</span><button type="button" class="btn sm" data-act="recorder-start" data-action="${action}">Change</button></div>`).join("");
      const fixed = d.shortcuts.hotkeys.map((h) => `<div class="row setting-row"><span class="name">${esc(h.label)}</span><span class="value">${esc(h.shortcut || "Unbound")}</span><button type="button" class="btn sm" data-act="recorder-start" data-action="${h.action}">Change</button></div>`).join("");
      const styles = d.writing.styles.map((s) => `<div class="row setting-row"><span class="name">Refine as ${esc(s.label)}</span><span class="value">${esc(d.style_shortcuts?.[s.key] || "Unbound")}</span><button type="button" class="btn sm" data-act="recorder-start" data-action="style:${esc(s.key)}">Change</button></div>`).join("");
      return `<h3>Shortcuts</h3>${recorder}<div class="rows">${holds}${fixed}${styles}</div>${d.recorder.undo ? '<button type="button" class="btn sm" data-act="recorder-undo">Undo the last recording</button>' : ""}`;
    }
    if (settingsSection === "speech") {
      const m = d.speech_model;
      return `<h3>Speech</h3><section class="build-card"><div class="row"><h4 class="grow">${esc(m.active)}</h4><span class="badge">${esc(m.state)}</span></div><p class="note">${esc(m.size_text || "On this computer")}</p>${m.show_selector ? `<div class="row"><select id="settings-build" aria-label="Speech build">${m.choices.map((b) => `<option value="${b}" ${m.active === b ? "selected" : ""}>${b}</option>`).join("")}</select><button type="button" class="btn sm" data-act="settings-build">Change build</button></div>` : ""}</section><p class="note">Hindi and Hinglish speech isn’t supported. English with an Indian accent is.</p>`;
    }
    if (settingsSection === "agent") {
      return `<h3>Agent and projects</h3><div class="rows"><div class="row setting-row"><span class="name">Agent</span><select data-change="settings-agent" aria-label="Agent">${d.agent.choices.map((a) => `<option value="${a}" ${d.agent.current === a ? "selected" : ""}>${a === "auto" ? "Automatic" : a}</option>`).join("")}</select><button type="button" class="btn sm" data-act="agent-change">Change</button></div><div class="row setting-row"><span class="name">Project</span><select data-change="ws" aria-label="Project"><option value="">No project</option>${d.projects.recent.map((p) => `<option value="${esc(p)}" ${d.projects.current === p ? "selected" : ""}>${esc(p)}</option>`).join("")}</select><button type="button" class="btn sm" data-act="ws-add">Change</button></div></div>`;
    }
    if (settingsSection === "mac") {
      return `<h3>This Mac</h3><div class="rows"><div class="row setting-row"><span class="name">Apps Flow ignores</span><span class="value">${esc(d.this_mac.ignored_apps.join(", ") || "None")}</span><button type="button" class="btn sm" data-act="ignored-apps">Change</button></div><div class="row setting-row"><span class="name">Pause media</span><span class="value">${d.this_mac.pause_media ? "On" : "Off"}</span><button type="button" class="btn sm" data-act="pause-media" aria-checked="${d.this_mac.pause_media}">Change</button></div><div class="row setting-row"><span class="name">Sounds</span><span class="value">${d.this_mac.sounds ? "On" : "Off"}</span><button type="button" class="btn sm" data-act="sounds" aria-checked="${d.this_mac.sounds}">Change</button></div></div><input id="ignored-apps" class="input" value="${esc(d.this_mac.ignored_apps.join(", "))}" aria-label="Apps Flow ignores" placeholder="Music.exe, Browser.exe">`;
    }
    if (settingsSection === "data") {
      return `<h3>Your data</h3><p class="note">Your audio never leaves this computer. Dictated text and History are never in the setup report. Dictation is marked out of OS clipboard history.</p><button type="button" class="btn sm" data-act="report-preview">Preview the setup report</button>${reportPreview ? `<pre class="report-preview" tabindex="0">${esc(reportPreview)}</pre><button type="button" class="btn sm" data-act="report-copy">${icon("copy", C.text, 14)}Copy the previewed report</button>` : ""}`;
    }
    if (settingsSection === "theme") {
      return `<h3>Appearance</h3><div class="rows"><div class="row setting-row"><span class="name">Theme</span><span class="value">${esc(d.theme)}</span><button type="button" class="btn sm" data-act="settings-section" data-value="everyday">Change</button></div></div>${seg([["light", "Light"], ["dark", "Dark"], ["system", "Follow the system"]], d.theme, "theme", "Theme")}`;
    }
    if (settingsSection === "updates") {
      return `<h3>Updates</h3><div class="rows"><div class="row setting-row"><span class="name">Flow</span><span class="value">${esc(d.updates.version)}</span><button type="button" class="btn sm" data-act="update">Change</button></div>${d.updates.ready ? `<div class="row setting-row"><span class="name">Update ready</span><span class="value">${esc(d.updates.ready)}</span><button type="button" class="btn sm" data-act="update">Change</button></div>` : ""}</div><p id="update-line" class="note"></p>`;
    }
    return `<h3>Every day</h3><div class="rows">${settingRow("Theme", esc(d.theme), "theme")}${settingRow("Microphone", esc(d.mic.current || "System default"), "microphone")}${settingRow("Languages", `${d.languages.selected.length} of 25`, "languages")}${settingRow("Dictate hold", esc(d.shortcuts.chord.describe || d.shortcuts.chord.keys), "shortcuts")}${settingRow("Speech model", esc(d.speech_model.active), "speech")}${settingRow("Agent", esc(d.agent.label), "agent")}${settingRow("This Mac", d.this_mac.sounds ? "Sounds on" : "Sounds off", "mac")}${settingRow("Your data", "Preview a setup report", "data")}${settingRow("Updates", d.updates.ready ? `${esc(d.updates.ready)} ready` : esc(d.updates.version), "updates")}</div>`;
  }

  function settingsDialog(d) {
    const sections = [["everyday", "Every day"], ["shortcuts", "Shortcuts"], ["speech", "Speech"], ["agent", "Agent and projects"], ["mac", "This Mac"], ["data", "Your data"], ["updates", "Updates"]];
    return `<div class="settings-scrim"><section class="settings-dialog" role="dialog" aria-modal="true" aria-label="Settings"><nav class="settings-nav"><h2>Settings</h2>${sections.map(([id, label]) => `<button type="button" class="settings-nav-row ${settingsSection === id || (id === "everyday" && ["microphone", "languages"].includes(settingsSection)) ? "on" : ""}" data-act="settings-section" data-value="${id}">${label}</button>`).join("")}</nav><div class="settings-main"><div class="settings-head">${["microphone", "languages"].includes(settingsSection) ? '<button type="button" class="btn ghost sm" data-act="settings-section" data-value="everyday">Every day</button>' : ""}<button type="button" class="icon-btn" aria-label="Close Settings" data-act="settings-close">${icon("x", C.soft, 17)}</button></div><div class="settings-body">${settingsBody(d)}</div></div></section></div>`;
  }

  function renderSettingsDialog(d) {
    return `<div class="page-head"><div class="grow"><h1>Settings</h1></div></div>${settingsDialog(d)}`;
  }

  // ------------------------------------------------------------------ showing a page
  const LOAD = { home: "home", history: "history", notes: "ask", dictate: "dictate", refine: "refine", voice: "voice", styles: "settings", ask: "ask", lenses: "settings", models: "models", settings: "settings", start: "start" };
  const DRAW = { history: renderHistory, notes: renderAsk, dictate: renderDictatePage, refine: renderRefinePage, voice: renderVoice, styles: renderStyles, ask: renderAskHome, lenses: renderLenses, models: renderModels, settings: renderSettingsDialog, start: renderStart };
  let data = null;
  let shown = "";

  // A page's data as its view stands: History under its filter, Conversations on the
  // kept conversation that is open.
  function pageContext() {
    return {api, esc, icon, C, HERE, playbackControl, playButton, state: homeState, todayRow, renderHeard, redraw, run, show,
      current, location, toast, fetchPage, openFlowWindow};
  }

  async function fetchPage(name) {
    const modular = window.FlowPages.load(name, pageContext());
    if (modular !== undefined) return modular;
    if (name === "history") return api("history/list", { kind: historyView.kind, query: historyView.query });
    if (name === "ask" && askView.conv) return api("ask/view", { conv: askView.conv });
    return api(LOAD[name]);
  }

  let settingsMicTest = false;
  let finishedMicTest = false;
  window.addEventListener("pagehide", () => {
    if (settingsMicTest) fetch("/api/start/listen", {
      method: "POST", keepalive: true,
      headers: {"X-Flow-Token": TOKEN, "Content-Type": "application/json"},
      body: JSON.stringify({action: "stop"}),
    }).catch(() => {});
  });
  function historySkeleton() {
    return `<div class="page-head"><div class="grow"><h1>History</h1></div></div><div class="toolbar"><div class="search"></div></div><div class="history-skeleton" aria-label="Loading History">${'<div class="skeleton-row"></div>'.repeat(5)}</div>`;
  }

  function homeSkeleton() {
    return `<div class="page-head"><div class="grow"><h1>Home</h1></div></div><div class="today-layout"><div class="history-skeleton" aria-label="Loading Today">${'<div class="skeleton-row"></div>'.repeat(5)}</div><div class="skeleton-row"></div></div>`;
  }

  const editorOpen = () => /^#\/(notes|ask)\/editor$/.test(location.hash);
  let loadingTimer = 0;
  async function show(force = false) {
    const name = current();
    clearTimeout(loadingTimer);
    if (editorOpen()) {
      document.body.classList.remove("first");
      renderNav();
      shown = "";
      window.FlowEditor.mount(document.getElementById("page"), pageContext());
      return;
    }
    window.FlowEditor?.unmount();
    await window.FlowPages.ensure(name).catch(() => undefined);
    if (current() !== name) return;
    if (editorOpen()) return;
    if (name === "settings" && currentSettingsSection()) {
      settingsSection = currentSettingsSection();
      window.FlowSettings?.select?.(settingsSection, null, false, false);
    }
    clearTimeout(loadingTimer);
    if (name === "history" || name === "home") {
      loadingTimer = setTimeout(() => {
        if (current() === name) document.getElementById("page").innerHTML = failureBanners() + (name === "history" ? historySkeleton() : homeSkeleton());
      }, 300);
    }
    if (name !== "settings" && settingsMicTest) {
      settingsMicTest = false;
      await run(() => api("start/listen", {action: "stop"}), "", false);
    }
    document.body.classList.toggle("first", name === "start");
    renderNav();
    try {
      const fresh = await fetchPage(name);
      clearTimeout(loadingTimer);
      if (current() !== name) return;
      if (editorOpen()) return;
      data = fresh;
      draw(name, force || shown !== name);
      shown = name;
    } catch (e) {
      clearTimeout(loadingTimer);
      if (e instanceof Gone) gone(e.message); else toast(e.message, true);
    }
  }

  // How to find the focused control again after a re-draw replaced it: by id, or by the
  // data attributes that say what it does. Keyboard users keep their place.
  function focusKey(el) {
    if (!el || el === document.body) return "";
    if (el.id) return `#${CSS.escape(el.id)}`;
    const attrs = ["act", "change", "value", "name", "action", "what", "path", "exe", "hotkey",
      "term", "wrong", "right", "id", "conv"]
      .filter((k) => el.dataset && el.dataset[k] !== undefined)
      .map((k) => `[data-${k}="${CSS.escape(el.dataset[k])}"]`);
    return attrs.length ? attrs.join("") : "";
  }

  // The fields a re-draw may happen under: their words live in this script, not in the
  // page, so an answer arriving while somebody types the next question lands without
  // taking the question away.
  const HELD = new Set(["ask-text", "history-q", "fix-was", "fix-said", "fr-try",
    "style-text", "style-name", "style-new-name", "style-new-text",
    "lens-text", "lens-name", "lens-new-name", "lens-new-text"]);

  // A poll never re-draws under somebody typing; an action they took always re-draws.
  function draw(name, fresh, force = false) {
    if (editorOpen()) return;
    const pageEl = document.getElementById("page");
    const active = document.activeElement;
    const typing = active && pageEl.contains(active) && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName)
      && !HELD.has(active.id);
    // Nor under somebody selecting words: a poll that re-draws takes the selection with
    // it, and a selection is how a word to fix or to copy gets picked.
    const sel = window.getSelection ? window.getSelection() : null;
    const selecting = sel && !sel.isCollapsed && sel.anchorNode && pageEl.contains(sel.anchorNode);
    if ((typing || selecting) && !fresh && !force) return;
    const key = pageEl.contains(active) ? focusKey(active) : "";
    const caret = active && HELD.has(active.id) ? [active.selectionStart, active.selectionEnd] : null;
    const top = pageEl.scrollTop;
    const bottom = pageEl.scrollHeight - pageEl.clientHeight - top < 40;
    const modular = window.FlowPages.render(name, data, pageContext());
    pageEl.innerHTML = failureBanners() + (modular !== undefined ? modular : DRAW[name](data)) + confirmationCard();
    sizes(pageEl);
    // A conversation reads downward: a page that was at its end stays at its end when an
    // answer lands, so the answer is what is on screen.
    pageEl.scrollTop = fresh ? 0
      : name === "notes" && bottom ? pageEl.scrollHeight : top;
    if (fresh && name === "history" && location.hash === "#/history/search") {
      history.replaceState(null, "", "#/history");
      (pageEl.querySelector("#history-q") || pageEl).focus();
    } else if (fresh && name === "settings" && !active?.closest?.(".settings-dialog")) {
      pageEl.querySelector('[data-act="settings-close"]')?.focus({preventScroll: true});
    } else if (fresh && name !== "ask" && name !== "settings") {
      pageEl.focus({ preventScroll: true });
    } else if (key) {
      const again = pageEl.querySelector(key);
      if (again) {
        again.focus({ preventScroll: true });
        if (caret && typeof again.setSelectionRange === "function") {
          try { again.setSelectionRange(caret[0], caret[1]); } catch (_) { /* not a text field */ }
        }
      }
    }
    elapsed();
  }

  // The seconds an answer has been coming, beside "thinking".
  function elapsed() {
    const el = document.getElementById("ask-elapsed");
    if (!el || !data || !data.current) return;
    const asked = [...data.current.exchanges].reverse().find((e) => e.kind === "asked");
    if (asked && asked.at) el.textContent = ` ${Math.max(0, Math.round(Date.now() / 1000 - asked.at))} s`;
  }

  function redrawWith(payload) {
    data = payload;
    draw(current(), false, true);
  }

  // ------------------------------------------------------------------ actions
  const value = (id) => (document.getElementById(id) || {}).value;
  // `redraws` is false for an action whose answer is an acknowledgment, not a page:
  // opening a folder, previewing the voice. Drawn as if it were the page, `{ok: true}`
  // is a page with no microphone and no models - "Cannot read properties of undefined
  // (reading 'chosen')" on Settings, Models and Voice alike.
  async function run(fn, done, redraws = true, errorNotice) {
    // The page this was pressed on: its answer is that page's data. Drawn into whatever
    // page is showing when it lands, a voice change on Models followed by a click on
    // Settings drew Settings from Models' payload. A page left behind is re-read by its
    // own `show` anyway.
    const page = current();
    try {
      const out = await fn();
      if (redraws && out && typeof out === "object" && !Array.isArray(out) && LOAD[page]
          && current() === page) redrawWith(out);
      if (done) toast(done);
      return out;
    } catch (e) {
      if (e instanceof Gone) gone(e.message); else toast(e.message, true, errorNotice);
    }
  }
  const redraw = () => { if (data) draw(current(), false, true); };
  const refresh = () => run(() => fetchPage(current()));

  // The clipboard, from the page: a loopback origin is a secure context, and every call
  // here follows a click, which is the permission the browser asks for.
  async function copy(text, said = "Copied") {
    try {
      await navigator.clipboard.writeText(text);
      toast(said);
    } catch (_) {
      toast(`Could not copy - select the text and press ${MOD}C`, true);
    }
  }

  function findEntry(id) {
    if (!data) return null;
    const pool = data.entries || data.recent || [].concat((data.current && data.current.exchanges) || [],
      (data.viewing && data.viewing.exchanges) || []);
    return pool.find((e) => e.id === id) ||
      data.earlier?.flatMap(group => group.entries).find(e => e.id === id) || null;
  }

  // The words last selected inside an entry, so "Fix a word" can start from them. Kept
  // on every change rather than read at the click, because the click itself can collapse
  // the selection before the handler runs.
  let lastPick = { id: "", text: "" };
  document.addEventListener("selectionchange", () => {
    const sel = window.getSelection();
    const text = sel ? sel.toString().trim() : "";
    if (!text) return;
    const node = sel.anchorNode;
    const host = node && (node.nodeType === 1 ? node : node.parentElement);
    const el = host && host.closest ? host.closest("[data-text]") : null;
    lastPick = el && text.length <= 40 ? { id: el.dataset.text, text } : { id: "", text: "" };
  });

  function fixEntry(id, always) {
    const wrong = ((fixing && fixing.wrong) || "").trim();
    const right = ((fixing && fixing.right) || "").trim();
    if (!wrong || !right) { toast("Say what Flow wrote, and what you said", true); return; }
    run(async () => {
      await api("history/fix", { id, wrong, right, always, confirmed: true, ...historyView });
      fixing = null;
      homeState.heardView = null;
      return fetchPage(current());
    }, always ? `${wrong} becomes ${right} from now on` : "Fixed in this entry");
  }

  async function sendQuestion() {
    const text = askDraft.trim();
    if (!text) return;
    try {
      const out = await api("ask/question", { text });
      askDraft = "";
      askView.conv = "";
      data = out;
      draw("ask", false, true);
      const box = document.getElementById("ask-text");
      if (box) box.focus({ preventScroll: true });
    } catch (e) {
      if (e instanceof Gone) gone(e.message); else toast(e.message, true);
    }
  }

  function openFlowWindow(tab, item = "") {
    if (!MAC) return run(() => api("flow-window/open", {tab, item}), null, false)
    const route = location.hash;
    return run(() => api("flow-window/open", {tab, item, inline: true}), null, false)
      .then(out => {
        if (out?.editor && location.hash === route) location.hash = "#/" + out.editor + "/editor";
      });
  }

  // Keep the decoded clip only while it plays. Start the AudioContext inside
  // the click so macOS WebKit can unlock playback before the request resolves.
  let clip = null;
  function playbackControl(enabled, paused) {
    if (paused) return "";
    return `<details class="playback-choice">
      <summary title="Original audio playback">${icon("speaker", enabled ? C.green : C.muted, 16)} Playback${enabled ? " on" : ""}</summary>
      <div class="row-menu"><strong>Original recordings</strong>
        <p>${enabled ? "Recent dictations are in memory. Turning playback off clears them." :
          "Keep up to 10 minutes of new dictations in memory on this device until you quit. Older transcripts have no recording."}</p>
        <button type="button" class="btn sm" data-act="session-playback" data-enable="${!enabled}">${enabled ? "Turn off and clear audio" : "Enable until quit"}</button>
      </div></details>`;
  }
  function playButton(row) {
    if (!row.playable) return "";
    const active = clip?.id === row.id;
    const label = active ? "Stop playback" : "Play recording";
    return `<button type="button" class="icon-btn sm" data-act="play-clip" data-id="${esc(row.id)}"
      aria-label="${label}" title="${label}" aria-pressed="${active}">${icon(active ? "stop" : "play", C.text, 18)}</button>`;
  }
  function syncClipButtons() {
    document.querySelectorAll('[data-act="play-clip"]').forEach(button => {
      const active = clip?.id === button.dataset.id;
      button.title = active ? "Stop playback" : "Play recording";
      button.setAttribute("aria-label", button.title);
      button.setAttribute("aria-pressed", String(active));
      button.innerHTML = icon(active ? "stop" : "play", C.text, 18);
    });
  }
  function stopClip() {
    if (!clip) return;
    const {audio} = clip;
    clip = null;
    audio.close().catch(() => {});
    syncClipButtons();
  }
  async function playClip(button) {
    const id = button.dataset.id;
    const stop = clip?.id === id;
    stopClip();
    if (stop) return;
    if (live?.capturing) return toast("Finish dictating before playing a recording.");
    let request;
    try {
      const audio = new AudioContext();
      clip = request = {id, audio};
      syncClipButtons();
      const [, result] = await Promise.all([audio.resume(), api("history/audio", {id})]);
      if (clip !== request) return;
      const bytes = Uint8Array.from(atob(result.wav), c => c.charCodeAt(0));
      const buffer = await audio.decodeAudioData(bytes.buffer);
      if (clip !== request) return;
      const source = audio.createBufferSource();
      source.buffer = buffer;
      source.connect(audio.destination);
      source.onended = () => { if (clip === request) stopClip(); };
      source.start();
    } catch (error) {
      if (request && clip !== request) return;
      stopClip();
      toast(error.message || "Could not play this recording.", true);
    }
  }
  window.addEventListener("pagehide", stopClip);
  window.addEventListener("hashchange", stopClip);
  document.addEventListener("click", event => {
    const choice = document.querySelector(".playback-choice[open]");
    if (choice && !choice.contains(event.target)) choice.open = false;
    if (clip && event.target.closest('[data-act="history-delete"],[data-act="history-clear"],[data-act="history-pause"]')) stopClip();
  }, true);

  const ACT = {
    "play-clip": playClip,
    "session-playback": el => run(async () => {
      stopClip();
      const enabled = el.dataset.enable === "true";
      await api("history/playback", {enabled});
      return fetchPage(current());
    }, el.dataset.enable === "true" ? "Playback on for new dictations until quit" : "Recordings cleared"),
    "export-clip": el => run(async () => {
      const result = await api("history/export-audio", {id: el.dataset.id});
      toast("Saved " + result.name + " in Downloads");
    }, "", false),
    "copy-original": el => {
      const row = findEntry(el.dataset.id);
      if (row?.heard) copy(row.heard, "Original words copied");
    },
    "flow-window-open": (el) => openFlowWindow(el.dataset.tab, el.dataset.conv || el.dataset.item || ""),
    "failure-fix": (el) => {
      if (recoveryMode) {
        location.href = el.dataset.action === "report_crash"
          ? "flow-action://report" : "flow-action://restart";
        return;
      }
      run(() => api("failure/fix", {action: el.dataset.action}), null, false)
    },
    "confirm-yes": () => {
      const pending = pendingConfirm;
      pendingConfirm = null;
      redraw();
      if (pending && typeof pending.yes === "function") pending.yes();
    },
    "confirm-no": () => { pendingConfirm = null; redraw(); },
    "settings-section": (el) => { settingsSection = el.dataset.value; recorderState = null; redraw(); },
    "search-history": () => { location.hash = "#/history/search"; },
    "settings-close": () => { location.hash = "#/home"; },
    "dictate-tab": (el) => { dictateTab = el.dataset.value; redraw(); },
    "correction-focus": () => { const box = document.getElementById("fix-wrong"); if (box) box.focus(); },
    "chain-start": () => run(() => api("dictate/chain", {action: "start"})),
    "style-new-focus": () => { styleComposer = !styleComposer; redraw(); },
    "lens-new-focus": () => { lensComposer = !lensComposer; redraw(); },
    "app-add-focus": () => { appComposer = !appComposer; redraw(); },
    "style-key": (el) => {
      settingsSection = "shortcuts";
      recorderState = {action: `style:${el.dataset.key}`, result: null};
      location.hash = "#/settings";
    },
    "style-default-change": () => { settingsSection = "shortcuts"; location.hash = "#/settings"; },
    "project-change": () => { const select = document.querySelector('[data-change="ws"]'); if (select) select.focus(); },
    "agent-change": () => { const select = document.querySelector('[data-change="settings-agent"]'); if (select) select.focus(); },
    "settings-build": () => run(() => api("settings/build", {build: value("settings-build")}), "Build changed"),
    "ignored-apps": () => run(() => api("settings/this-mac", {ignored_apps: (value("ignored-apps") || "").split(",").map((s) => s.trim()).filter(Boolean)}), "Saved"),
    "pause-media": () => run(() => api("settings/this-mac", {pause_media: !data.this_mac.pause_media}), "Saved"),
    sounds: () => run(() => api("settings/this-mac", {sounds: !data.this_mac.sounds}), "Saved"),
    "report-preview": async () => {
      try { reportPreview = (await api("settings/report-preview", {})).text; redraw(); }
      catch (e) { toast(e.message, true); }
    },
    "report-copy": () => { if (reportPreview) copy(reportPreview, "Previewed report copied"); },
    "languages-all": () => run(() => api("settings/languages", {selected: data.languages.choices.map((l) => l.code)}), "All 25 saved"),
    "mic-order": (el) => {
      const names = data.mic.devices.map((d) => d.name);
      const from = Number(el.dataset.index), to = from + Number(el.dataset.direction);
      if (to < 0 || to >= names.length) return;
      [names[from], names[to]] = [names[to], names[from]];
      run(() => api("settings/mic-order", {names}), "Microphone order saved");
    },
    "recorder-start": (el) => { recorderState = {action: el.dataset.action, result: null}; redraw(); },
    "recorder-cancel": () => { recorderState = null; redraw(); },
    "recorder-undo": () => run(() => api("settings/recorder", {undo: data.recorder.undo}), "Recording undone"),
    download: (el) => run(() => api("models/download", { name: el.dataset.name }), `Downloading ${el.dataset.name}`),
    cancel: (el) => run(() => api("models/cancel", { name: el.dataset.name }), "Cancelled"),
    delete: (el) => askConfirm(`Delete ${el.dataset.name} from ${HERE}? You can download it again.`,
      () => run(() => api("models/delete", { name: el.dataset.name }), `Deleted ${el.dataset.name}`)),
    engine: (el) => {
      browsingEngine = el.dataset.value;
      const sp = data.speech;
      if (browsingEngine === "whisper" && sp.engine !== "whisper" && !sp.whisper_downloads_needed.length) {
        return run(() => api("models/engine", {engine: "whisper"}), "Choosing Whisper");
      }
      redraw();
    },
    "build-use": () => {
      const chosen = selectedSpeechBuild(data.speech.builds);
      if (!chosen) return toast("Choose weights available for that language", true);
      return run(() => api("models/build", { build: chosen.key }));
    },
    "build-cancel": () => run(() => api("models/build/cancel", {}), "Cancelled"),
    "build-cleanup": (el) => run(() => api("models/cleanup", { action: el.dataset.value })),
    "pk-use": (el) => run(() => api("models/engine", { engine: "parakeet", variant: el.dataset.value, installed_only: true }),
      "Choosing that Parakeet"),
    "engine-cancel": () => run(() => api("models/engine/cancel", {}), "Cancelled"),
    "unlisted-delete": (el) => askConfirm(`Remove ${el.dataset.names} (${el.dataset.text}) from ${HERE}? You can download any of them again.`,
      () => run(() => api("models/delete", { name: "unlisted-whisper" }), "Removed")),
    "legacy-delete": () => askConfirm("Remove the old Parakeet files? This version does not use them.",
      () => run(() => api("models/delete", { name: "sherpa-onnx-legacy" }), "Removed")),
    "use-models": () => run(() => api("models/use", {
      installed_only: true,
      final: value("final-model") || null, partial: value("partial-model") || null,
      device: value("decode-device") || "auto",
    }), "Switching models - the pill shows the load"),
    "cli-model": () => run(() => api("agent", { model: value("cli-model") || "" }), "Saved"),
    "cli-timeout": () => run(() => api("agent", { timeout: Number(value("cli-timeout")) }), "Saved"),
    effort: (el) => run(() => api("agent", { effort: el.dataset.value }), `Effort: ${el.dataset.value}`),
    screen: (el) => run(() => api("agent", { screen: el.dataset.value }), "Saved"),
    mute: (el) => run(() => api("replies", { muted: el.getAttribute("aria-checked") === "true" })),
    preview: () => run(() => api("replies/preview", {}), null, false),
    "pack-add": (el) => run(() => api("voices/engine", { engine: el.dataset.engine }), "Adding - this takes a minute"),
    "pack-update": (el) => run(() => api("voices/engine", { engine: el.dataset.engine }), "Updating - this takes a moment"),
    "piper-download": (el) => run(() => api("voices/piper", { name: el.dataset.name, action: "download" }), "Downloading"),
    "piper-cancel": (el) => run(() => api("voices/piper", { name: el.dataset.name, action: "cancel" }), "Cancelled"),
    "piper-delete": (el) => run(() => api("voices/piper", { name: el.dataset.name, action: "delete" }), "Deleted"),
    "tune-start": () => run(() => here(api("voice/tune", { action: "start" }))),
    "tune-finish": () => run(() => here(api("voice/tune", { action: "finish" }))),
    "tune-cancel": () => run(() => here(api("voice/tune", { action: "cancel" })), "Cancelled - nothing was saved"),
    "fr-next": () => advanceStart(),
    "fr-back": () => goStep(startStep - 1),
    "fr-skip": () => finishStart(true),
    "fr-skip-practice": async () => {
      const last = await sendStart({step: "practice", action: "skip"});
      if (last?.outcome === "skipped") await goStep(7);
    },
    "fr-other-keys": () => {
      recorderState = {action: "dictate", result: null};
      settingsSection = "shortcuts";
      location.hash = "#/settings";
    },
    "fr-access-help": () => { startAccessHelp = !startAccessHelp; redraw(); },
    "fr-style": (el) => { startStyle = el.dataset.key; redraw(); },
    "mic-check": (el) => run(async () => {
      const start = !settingsMicTest;
      el.disabled = true;
      try {
        await api("start/listen", {action: start ? "start" : "stop"});
        settingsMicTest = start;
        finishedMicTest = !start;
        if (start && current() !== "settings") {
          settingsMicTest = false;
          await api("start/listen", {action: "stop"});
        }
      } finally { el.disabled = false; }
    }, "", false),
    "fr-listen": () => run(() => api("start/listen", { action: "start" })),
    "fr-access": (el) => run(() => api("start/access", { which: el.dataset.value }),
      el.dataset.value === "relaunch" ? "Relaunching Flow" : "Follow macOS's window, then come back here"),
    "fr-models": (el) => run(() => api("start/models", {
      action: el.dataset.value, name: el.dataset.name || data.model.final.name,
    }), el.dataset.value === "download" ? "Downloading - you can keep going"
      : el.dataset.value === "smaller" ? "Switching to the smaller models"
        : el.dataset.value === "pause" ? "Paused" : el.dataset.value === "resume" ? "Resuming" : ""),
    "fr-history": async (el) => {
      const last = await sendStart({step: "history", action: "choose", choice: el.dataset.value});
      if (last?.outcome === "passed") await goStep(8);
    },
    "check-start": () => run(() => here(api("voice/check", { action: "start" }))),
    "check-record": () => run(() => here(api("voice/check", { action: "record" }))),
    "check-stop": () => run(() => here(api("voice/check", { action: "stop" }))),
    "check-cancel": () => run(() => here(api("voice/check", { action: "cancel" }))),
    "row-expand": (el) => {
      const key = el.dataset.rowKey;
      if (homeState.expandedRows.has(key)) homeState.expandedRows.delete(key);
      else homeState.expandedRows.add(key);
      redraw();
    },
    "history-heard": async (el) => {
      try {
        homeState.heardView = {...(findEntry(el.dataset.id) || {}),
          ...(await api("history/heard", {id: el.dataset.id}))};
        redraw();
      } catch (e) { toast(e.message, true); }
    },
    "heard-close": () => { homeState.heardView = null; fixing = null; redraw(); },
    "heard-correction": (el) => {
      if (!homeState.heardView) return;
      fixing = {id: homeState.heardView.id, wrong: el.dataset.wrong, right: ""};
      redraw();
      const field = document.getElementById("fix-said");
      if (field) field.focus();
    },
    "history-recover": (el) => run(async () => {
      await api("history/recover", {id: el.dataset.id, ...historyView});
      return fetchPage(current());
    }, "Pasted"),
    "correction-yes": () => {
      const pending = correctionConfirm;
      correctionConfirm = null;
      if (pending) fixEntry(pending.id, true);
    },
    "correction-no": () => { correctionConfirm = null; redraw(); },
    "history-keep": () => run(() => api("history/choice", { choice: "keep" }), "History is on, on " + HERE + " only"),
    "history-decline": () => run(() => api("history/choice", { choice: "off" }), "Nothing you say will be kept"),
    "history-off": () => askConfirm("Stop keeping history? This deletes everything kept so far - dictation and conversations.",
      () => run(() => api("history/choice", { choice: "off" }), "History is off, and what was kept is deleted")),
    "history-kind": (el) => { historyView.kind = el.dataset.value; fixing = null; refresh(); },
    "history-pause": () => run(() => api("history/pause", { paused: true, ...historyView }), "Paused - nothing is kept until you resume"),
    "history-resume": () => run(() => api("history/pause", { paused: false, ...historyView }), "Keeping again"),
    "history-copy": (el) => { const e = findEntry(el.dataset.id); if (e) copy(e.text); },
    "history-fix": async (el) => {
      const id = el.dataset.id;
      fixing = { id, wrong: lastPick.id === id ? lastPick.text : "", right: "" };
      lastPick = { id: "", text: "" };
      try {
        homeState.heardView = {...(findEntry(id) || {}), ...(await api("history/heard", {id}))};
      } catch (e) { toast(e.message, true); }
      redraw();
      const field = document.getElementById(fixing.wrong ? "fix-said" : "fix-was");
      if (field) field.focus();
    },
    "history-fix-cancel": () => { fixing = null; redraw(); },
    "history-fix-here": (el) => fixEntry(el.dataset.id, false),
    "history-fix-always": (el) => {
      correctionConfirm = {id: el.dataset.id, wrong: fixing.wrong, right: fixing.right};
      redraw();
    },
    "history-delete": (el) => run(async () => {
      await api("history/delete", {id: el.dataset.id, ...historyView});
      homeState.heardView = null;
      return fetchPage(current());
    }, "Deleted"),
    "history-clear": () => askConfirm("Delete every dictation entry kept so far? Conversations stay.",
      () => run(() => api("history/clear", historyView), "Cleared")),
    ask: () => sendQuestion(),
    "ask-new": () => { askView.conv = ""; wrapped = null; run(() => api("ask/new", {})); },
    "conv-open": (el) => { askView.conv = el.dataset.conv || ""; wrapped = null; show(true); },
    "conv-continue": (el) => run(async () => {
      const out = await api("ask/continue", { conv: el.dataset.conv });
      askView.conv = "";
      return out;
    }, "Carried on - ask the next question here or on the pill"),
    "conv-delete": (el) => askConfirm("Delete this conversation from History?", () => run(async () => {
      const out = await api("ask/delete", { conv: el.dataset.conv });
      askView.conv = "";
      return out;
    }, "Deleted")),
    "answer-copy": (el) => { const e = findEntry(el.dataset.id); if (e) copy(e.text); },
    "answer-note": (el) => run(() => api("ask/note", { id: el.dataset.id, conv: el.dataset.conv }), "Kept as a note - Wrap up puts them in one file"),
    "answer-say": (el) => run(() => api("ask/say", { id: el.dataset.id, conv: el.dataset.conv })),
    "ask-wrap": () => run(async () => {
      const out = await api("ask/wrap", { conv: askView.conv });
      wrapped = out.wrapped || null;
      return out;
    }),
    "wrapped-copy": () => { if (wrapped) copy(wrapped.doc); },
    "wrapped-close": () => { wrapped = null; redraw(); },
    "offer-correction": (el) => {
      dictateTab = "corrections";
      redraw();
      const wrong = document.getElementById("fix-wrong");
      if (wrong) { wrong.value = el.dataset.term; document.getElementById("fix-right").focus(); }
    },
    "correction-add": () => {
      const wrong = (value("fix-wrong") || "").trim(), right = (value("fix-right") || "").trim();
      if (wrong && right) run(async () => { await api(current() === "dictate" ? "dictate/correction" : "voice/correction", { wrong, right }); return fetchPage(current()); }, `${wrong} becomes ${right} from now on`);
    },
    "correction-remove": (el) => run(async () => { await api("voice/correction/remove", { wrong: el.dataset.wrong }); return fetchPage(current()); }, "Removed"),
    learned: (el) => run(async () => { await api("voice/learned", { wrong: el.dataset.wrong, right: el.dataset.right, action: el.dataset.action }); return fetchPage(current()); },
      el.dataset.action === "fix" ? "Fixed every time from now on" : el.dataset.action === "never" ? "Flow will not ask again" : "Forgotten"),
    gesture: (el) => run(() => api("settings/gesture", { gesture: el.dataset.value }), "Changed"),
    chord: () => run(() => api("settings/chord", { keys: value("chord-keys") || "" }), "Saved - applies when Flow next starts"),
    "ask-chord": () => run(() => api("settings/ask_chord", { keys: value("ask-chord-keys") || "" }), "Saved - applies when Flow next starts"),
    hotkey: (el) => {
      const input = document.querySelector(`[data-hotkey="${el.dataset.action}"]`);
      run(() => api("settings/hotkey", { action: el.dataset.action, shortcut: input ? input.value : "" }),
        "Saved - applies when Flow next starts");
    },
    "ws-add": () => run(() => api("settings/workspace/add", {})),
    "ws-add-path": () => {
      const path = (value("ws-path") || "").trim();
      if (path) run(() => api("settings/workspace/add", { path }), "Workspace added");
    },
    "ws-forget": (el) => run(() => api("settings/workspace/forget", { path: el.dataset.path })),
    "read-answers": (el) => run(() => api("settings/read_answers", { on: el.getAttribute("aria-checked") !== "true" })),
    warm: (el) => run(() => api("settings/warm", { on: el.getAttribute("aria-checked") !== "true" }), "Saved"),
    // Same shape as `warm`, and the same reason it is its own action: this one decides
    // whether Flow opens a connection on its own, which is why the note beside it reads
    // differently when it is on. The server has already saved by the time this returns,
    // so there is nothing optimistic to do here.
    "check-update": (el) => run(() => api("settings/check-update", { on: el.getAttribute("aria-checked") !== "true" }), "Saved"),
    "panel-flows": (el) => run(() => api("settings/flows", { panel: el.getAttribute("aria-checked") !== "true" }), "Saved"),
    "app-add": () => {
      // decisions.md 2026-11-24: a program gets a style, and nothing else - the
      // instructions belong to the style.
      const exe = (value("app-exe") || "").trim(), kind = value("app-kind");
      if (exe && kind) run(async () => { await api("settings/apps", { exe, kind }); appComposer = false; return fetchPage(current()); }, "Saved");
    },
    "lens-select": (el) => run(async () => { await api("settings/lens", { key: el.dataset.key, select: true }); return fetchPage(current()); }, "Selected"),
    "lens-open": (el) => { lensOpen = el.dataset.key; draw(current(), false, true); },
    "lens-close": () => { lensOpen = null; draw(current(), false, true); },
    "lens-save": (el) => {
      const body = { key: el.dataset.key, instructions: value("lens-text") || "" };
      const name = value("lens-name");
      if (name !== undefined) body.name = name;
      run(async () => { const out = await api("settings/lens", body); lensOpen = null; return out; }, "Saved");
    },
    "lens-reset": (el) => run(() => api("settings/lens", { key: el.dataset.key, reset: true }), "Back to the original"),
    "lens-delete": (el) => askConfirm("Delete this lens? If it is selected, Ask goes back to the plain answer.",
      () => run(async () => { await api("settings/lens", { key: el.dataset.key, delete: true }); return fetchPage(current()); }, "Deleted")),
    "lens-new": () => run(async () => {
      const out = await api("settings/lens/new", { name: value("lens-new-name") || "", instructions: value("lens-new-text") || "" });
      const box = document.getElementById("lens-new-name"), text = document.getElementById("lens-new-text");
      if (box) box.value = "";
      if (text) text.value = "";
      lensComposer = false;
      return fetchPage(current());
    }, "Added"),
    "style-select": (el) => run(async () => { await api("settings/writing", { default: el.dataset.key }); return fetchPage(current()); }, "Selected"),
    "style-open": (el) => { styleOpen = el.dataset.key; draw(current(), false, true); },
    "style-close": () => { styleOpen = null; draw(current(), false, true); },
    "style-save": (el) => {
      const body = { key: el.dataset.key, instructions: value("style-text") || "" };
      const name = value("style-name");
      if (name !== undefined) body.name = name;
      run(async () => { await api("settings/style", body); styleOpen = null; return fetchPage(current()); }, "Saved");
    },
    "style-reset": (el) => run(async () => { await api("settings/style", { key: el.dataset.key, reset: true }); return fetchPage(current()); }, "Back to the original"),
    "style-delete": (el) => askConfirm("Delete this style? Programs that use it go back to the selected style.",
      () => run(async () => { await api("settings/style", { key: el.dataset.key, delete: true }); styleOpen = null; return fetchPage(current()); }, "Deleted")),
    "style-new": () => run(async () => {
      const out = await api("settings/style/new", { name: value("style-new-name") || "", instructions: value("style-new-text") || "" });
      const box = document.getElementById("style-new-name"), text = document.getElementById("style-new-text");
      if (box) box.value = "";
      if (text) text.value = "";
      styleComposer = false;
      return fetchPage(current());
    }, "Added"),
    "app-remove": (el) => run(async () => { await api("settings/apps", { exe: el.dataset.exe, kind: "" }); return fetchPage(current()); }),
    "name-save": () => run(() => api("settings/writing", { name: (value("writing-name") || "").trim() }), "Saved"),
    open: (el) => run(() => api("open", { what: el.dataset.what }), null, false),
    update: async () => {
      const line = document.getElementById("update-line");
      if (line) line.textContent = "Asking GitHub...";
      try {
        const out = await api("update", {});
        if (line) line.textContent = out.line;
      } catch (e) {
        if (e instanceof Gone) gone(e.message); else if (line) line.textContent = e.message;
      }
    },
  };
  function updateBuildSize() {
    const builds = data.speech.builds;
    document.getElementById("build-choice-size").textContent =
      buildSizeText(builds, selectedSpeechBuild(builds));
  }

  const CHANGE = {
    "build-language": (select) => {
      const builds = data.speech.builds;
      const options = builds.options.filter((build) => build.language === select.value);
      document.getElementById("build-weight-choice").innerHTML =
        buildChoice(options, "precision", "Weights", value("build-precision"));
      updateBuildSize();
    },
    "build-precision": updateBuildSize,
    cli: (el) => run(() => api("agent", { cli: el.value }), el.value === "auto" ? "Automatic" : `Pinned to ${el.value}`),
    voice: (el) => run(() => api("replies", { voice: el.value || null }), "Voice changed"),
    mic: (el) => run(async () => {
      if (!settingsMicTest) return api("settings/mic", {name: el.value || null});
      await api("start/mic", {name: el.value || null});
      return api("settings");
    }, "Microphone changed"),
    send: (el) => run(() => api("settings/send", { word: el.value }), `Say "${el.value}" to send`),
    ws: (el) => run(async () => { await api("settings/workspace", { path: el.value || null }); return fetchPage(current()); }, "Workspace changed"),
    language: (el) => {
      const selected = data.languages.selected.filter((code) => code !== el.value);
      if (el.checked) selected.push(el.value);
      if (!selected.length) { el.checked = true; return toast("Choose at least one language", true); }
      run(() => api("settings/languages", {selected}), "Languages saved");
    },
    "settings-agent": (el) => run(async () => { await api("agent", {cli: el.value}); return api("settings"); }, "Agent changed"),
    "refine-kind": (el) => run(() => api("settings/writing", { default: el.value }), "Saved"),
    "lens-pick": (el) => run(() => api("settings/lens", { key: el.value, select: true }), "Saved"),
    "app-kind": (el) => run(async () => { await api("settings/apps", { exe: el.dataset.exe, kind: el.value }); return fetchPage(current()); }, "Saved"),
    "history-days": (el) => run(() => api("history/days", { days: Number(el.value), ...historyView }), `Kept for ${el.value} days`),
    "fr-language": (el) => {
      const selected = new Set(data.languages.selected);
      if (el.checked) selected.add(el.value); else selected.delete(el.value);
      data.languages.selected = data.languages.choices.filter((l) => selected.has(l.code)).map((l) => l.code);
      redraw();
    },
    "fr-mic": (el) => run(() => api("start/mic", { name: el.value || null }), "Microphone changed"),
  };

  async function recordShortcut(shortcut) {
    if (!recorderState) return;
    try {
      const action = recorderState.action;
      const result = await api("settings/recorder/validate", {action, shortcut, platform: MAC ? "darwin" : "win32"});
      if (!result.accepted) {
        recorderState.result = result;
        redraw();
        return;
      }
      const out = await api("settings/recorder", {action, shortcut});
      data = out;
      recorderState.result = {accepted: true, binding: out.recorder.binding || shortcut};
      redraw();
    } catch (e) { recorderState.result = {accepted: false, reason: e.message}; redraw(); }
  }

  function recorderKey(ev) {
    const mods = [];
    if (ev.ctrlKey) mods.push("ctrl");
    if (ev.altKey) mods.push("alt");
    if (ev.shiftKey) mods.push("shift");
    if (ev.metaKey) mods.push("win");
    const named = { " ": "space", Spacebar: "space", Enter: "enter", Escape: "esc", "\\": "backslash" };
    const key = named[ev.key] || ev.key.toLowerCase();
    return { mods, key, modifier: ["control", "alt", "shift", "meta", "os"].includes(key) };
  }

  // Words being typed into a field a re-draw can happen under are kept here as they
  // are typed, and the search asks again a moment after the typing stops.
  let searchTimer = 0;
  document.addEventListener("input", (ev) => {
    const el = ev.target;
    if (el.id === "fr-try") {
      const had = tryText.trim();
      tryText = el.value;
      if (!had !== !tryText.trim()) redraw();
    } else if (el.id === "ask-text") askDraft = el.value;
    else if (el.dataset && el.dataset.fix && fixing) fixing[el.dataset.fix] = el.value;
    else if (el.id === "history-q") {
      historyView.query = el.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(refresh, 250);
    }
  });

  document.addEventListener("click", (ev) => {
    const el = ev.target.closest("[data-act]");
    if (!el || el.disabled) return;
    if (window.FlowPages.action(current(), el.dataset.act, el, pageContext())) {
      ev.preventDefault();
      return;
    }
    const fn = ACT[el.dataset.act];
    if (fn) { ev.preventDefault(); fn(el); }
  });
  document.addEventListener("change", (ev) => {
    const el = ev.target.closest("[data-change]");
    if (!el) return;
    const fn = CHANGE[el.dataset.change];
    if (fn) fn(el);
  });
  document.addEventListener("keydown", (ev) => {
    if (current() === "start" && startStep === 2 && !startKeysLit && data?.keys?.dictate) {
      const captured = recorderKey(ev);
      const mods = captured.mods.map((name) => name === "win" && MAC ? "cmd" : name);
      if (!captured.modifier) mods.push(captured.key);
      startKeyPresses = new Set(mods);
      redraw();
      const shortcut = mods.join("+");
      if (shortcut === data.keys.dictate) {
        ev.preventDefault();
        startKeysLit = true;
        redraw();
        sendStart({step: "keys", action: "pressed", shortcut}).then((last) => {
          if (last?.outcome === "passed") setTimeout(() => goStep(3), 250);
          else startKeysLit = false;
        });
      }
      return;
    }
    if (ev.key === "Escape") {
      if (recorderState) { recorderState = null; redraw(); }
      else if (pendingConfirm) { pendingConfirm = null; redraw(); }
      else if (current() === "settings") location.hash = "#/home";
      return;
    }
    if (recorderState) {
      ev.preventDefault();
      const captured = recorderKey(ev);
      recorderState.mods = captured.mods;
      if (!captured.modifier) recordShortcut([...captured.mods, captured.key].join("+"));
      return;
    }
    if (ev.key === "," && (ev.ctrlKey || ev.metaKey)) {
      ev.preventDefault();
      settingsSection = "everyday";
      location.hash = "#/settings";
      return;
    }
    if (ev.key !== "Enter" && ev.keyCode !== 13) return;
    const el = ev.target;
    if (el.id === "ask-text") {
      // Enter asks; Shift+Enter is a new line, and an IME still composing owns the key.
      if (!MAC && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); sendQuestion(); }
      return;
    }
    if (el.id === "fix-was" || el.id === "fix-said") {
      ev.preventDefault();
      const b = document.querySelector('[data-act="history-fix-always"]') || document.querySelector('[data-act="history-fix-here"]');
      if (b) ACT[b.dataset.act](b);
      return;
    }
    if (el.id === "ws-path") ACT["ws-add-path"]();
    else if (el.id === "cli-model") ACT["cli-model"]();
    else if (el.id === "chord-keys") ACT.chord();
    else if (el.id === "ask-chord-keys") ACT["ask-chord"]();
    else if (el.id === "fix-right") ACT["correction-add"]();
  });
  document.addEventListener("keyup", (ev) => {
    if (!recorderState || !["dictate", "ask"].includes(recorderState.action)) return;
    const captured = recorderKey(ev);
    if (captured.modifier && (recorderState.mods || []).length >= 2) {
      ev.preventDefault();
      recordShortcut(recorderState.mods.join("+"));
    }
  });
  document.addEventListener("mousedown", (ev) => {
    const box = ev.target.closest(".recorder-box");
    if (!box || ev.target.closest("button")) return;
    if (![0, 1, 2, 3, 4].includes(ev.button)) return;
    ev.preventDefault();
    recordShortcut({0: "mouse1", 1: "mouse3", 2: "mouse2", 3: "mouse4", 4: "mouse5"}[ev.button]);
  });
  window.addEventListener("hashchange", () => show(true));

  // ------------------------------------------------------------------ the poll
  let polls = 0;
  async function poll() {
    if (recoveryMode) { setTimeout(poll, 1000); return; }
    try {
      const previousTheme = live?.theme;
      live = await api("state");
      if (live.capturing) stopClip();
      if (!appearance.disabled && live.theme && live.theme !== previousTheme &&
          live.theme !== window.flowTheme.current()) updateAppearance(live.theme);
      if (recorderState && live.button_event) recordShortcut(live.button_event);
      renderNav();
      renderStatus();
      const failuresNow = JSON.stringify(live.failures || []);
      if (!editorOpen() && failuresNow !== failureSignature) {
        failureSignature = failuresNow;
        const pageEl = document.getElementById("page");
        if (data) draw(current(), false);
        else pageEl.innerHTML = failureBanners();
      }
      if (live.navigate && location.hash !== "#/" + live.navigate) location.hash = "#/" + live.navigate;
      if (editorOpen()) { setTimeout(poll, 650); return; }
      const name = current();
      if (name === "settings") {
        const hold = document.getElementById("silent-hold");
        if (hold) {
          hold.hidden = live.last_silent_blocks == null;
          hold.textContent = silentHoldMessage(live.last_silent_blocks);
        }
        const test = live.mic_check;
        const listening = test.state === "listening";
        level(document.getElementById("page"), listening ? test.level_db : live.capturing ? live.level_db : -90);
        const button = document.querySelector('[data-act="mic-check"]');
        const status = document.getElementById("mic-check-status");
        if (button && status) {
          if (!listening && settingsMicTest) {
            settingsMicTest = false;
            finishedMicTest = true;
          }
          button.textContent = settingsMicTest ? "Stop test" : "Test microphone";
          const message = test.error || (listening
            ? (test.heard ? "Audio detected." : "Say a short phrase and watch the meter.")
            : finishedMicTest ? (test.heard ? "Audio detected." : "Test ended without detecting speech.") : "");
          if (status.textContent !== message) status.textContent = message;
        }
      }
      polls += 1;
      // Models refreshes while something is moving on it; Voice while it is listening;
      // Home every few seconds.
      const moving = name === "models" && data && data.speech
        && (data.speech.loading || data.speech.builds?.switch || data.speech.switch || data.speech.models.some((m) => m.download && m.download.state === "running")
          || packsBusy(data));
      const listening = voiceBusy(name);
      // Conversations re-reads when the live conversation moved under it: an answer on
      // its way, a question asked from the pill, a new conversation started there.
      const cur = (name === "ask" || name === "notes") && data && data.current;
      const talked = cur && (live.asking || cur.asking || live.conversation !== cur.conv
        || live.exchanges !== cur.exchanges.length);
      if (moving || listening || talked || ((name === "home" || name === "history") && polls % 5 === 0)) {
        const fresh = await fetchPage(name);
        // Keep the active menu and its keyboard focus intact across background polls.
        if (current() === name && !document.querySelector(".playback-choice[open], .row-more[open], .history-more[open]")) {
          data = fresh;
          draw(name, false);
        }
      }
      if (name === "ask") elapsed();
      // The first run re-reads while something on it is moving: the microphone test,
      // a download, a tuning. Otherwise every two seconds, for the model to finish
      // loading and the pill's mode to come back to Dictate.
      if (name === "start" && data && data.mic) {
        level(document.getElementById("page"), data.mic.listen.state === "listening" ? data.mic.listen.level_db : -90);
        const moving = data.mic.listen.state === "listening" || data.model.downloading
          || ["listening", "measuring"].includes(data.tune.state) || data.model.loading
          || ["listening", "decoding", "refining"].includes(data.practice.state);
        if (moving || polls % 2 === 0) {
          const fresh = await api("start");
          if (current() === "start") { data = fresh; draw("start", false); }
        }
      }
    } catch (e) {
      if (e instanceof Gone) { gone(e.message); return; }
    }
    setTimeout(poll, current() === "settings" || voiceBusy(current()) || startBusy()
      || live.health === "listening" || live.health === "working" ? 250 : 1000);
  }

  // An engine being added or a Piper voice downloading: Models re-reads until it lands.
  function packsBusy(d) {
    const p = d && d.voice && d.voice.packs;
    if (!p) return false;
    const on = (j) => j && j.state === "running";
    return on(p.piper.job) || on(p.edge.job) || p.piper.voices.some((v) => on(v.job));
  }

  function startBusy() {
    return current() === "start" && data && data.mic
      && (data.mic.listen.state === "listening" || data.tune.state === "listening"
        || ["listening", "decoding", "refining"].includes(data.practice.state));
  }

  // A page reached from the first run gets the first run back, not the page its route
  // was written for: the tuning and history routes answer with Voice and History.
  const here = (promise) => promise.then(() => (current() === "start" ? api("start") : fetchPage(current())));

  function voiceBusy(name) {
    if (!["voice", "dictate"].includes(name) || !data) return false;
    const v = name === "dictate" ? data.voice : data;
    if (!v || !v.tune || !v.check) return false;
    return ["listening", "measuring"].includes(v.tune.state)
      || ["recording", "decoding"].includes(v.check.state)
      || (name === "dictate" && data.chain && ["listening", "decoding"].includes(data.chain.state));
  }

  const systemTheme = matchMedia("(prefers-color-scheme: dark)");
  systemTheme.addEventListener("change", () => {
    if (window.flowTheme.current() === "system") {
      renderNav();
      draw(current(), false);
    }
  });

  renderNav();
  renderStatus();
  show(true);
  poll();
})();
