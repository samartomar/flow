"use strict";
(() => {
  const routes = new Set(("home today history notes dictate refine transforms voice styles ask answer-styles perspectives models " +
    "settings settings_listening settings_shortcuts settings_speech_agent settings_mac_data start first_run").split(" "));
  const pages = {}, loads = {};
  const register = (name, page) => {
    if (!routes.has(name) || typeof page?.render !== "function") throw new Error("Invalid Flow page");
    pages[name] = page;
  };
  const ensure = (name) => {
    if (!routes.has(name) || ["perspectives", "answer-styles"].includes(name)) return Promise.resolve();
    if (pages[name]) return Promise.resolve(pages[name]);
    if (loads[name]) return loads[name];
    const asset = name === "home" ? "today" : name;
    const script = document.createElement("script");
    script.src = `/${asset}.js`;
    script.dataset.page = name;
    loads[name] = new Promise((resolve, reject) => {
      script.onload = () => resolve(pages[name]);
      script.onerror = () => {
        delete loads[name];
        script.remove?.();
        reject(new Error(`Could not load ${name}`));
      };
    });
    document.head.appendChild(script);
    if (!document.querySelector(`link[data-page="${name}"]`)) {
      const style = document.createElement("link");
      style.rel = "stylesheet";
      style.href = `/${asset}.css`;
      style.dataset.page = name;
      document.head.appendChild(style);
    }
    return loads[name];
  };
  const render = (name, data, context) => pages[name]?.render(data, context);
  const loading = (name, context) => pages[name]?.loading?.(context);
  const status = (name, data, context) => pages[name]?.status?.(data, context);
  const unmount = (name, context) => pages[name]?.unmount?.(context);
  const busy = (name) => !!pages[name]?.busy?.();
  const load = (name, context) => {
    const page = pages[name];
    if (page?.load) return typeof page.load === "function" ? page.load(context) : context.api(page.load);
  };
  const action = (name, actionName, element, context) => {
    const handler = pages[name]?.actions?.[actionName];
    if (typeof handler !== "function") return false;
    handler(element, context);
    return true;
  };
  // Today and History share native disclosure menus inside scrolling lists.
  const rowMenu = "details.row-more, details.history-more";
  window.document?.addEventListener("toggle", (event) => {
    const details = event.target;
    if (!details.open || !details.matches?.(rowMenu)) return;
    const popup = details.querySelector(".row-menu");
    if (!popup) return;
    popup.style.removeProperty("top");
    popup.style.removeProperty("bottom");
    const bounds = popup.getBoundingClientRect();
    if (bounds.bottom > window.innerHeight && details.getBoundingClientRect().top > bounds.height + 8) {
      popup.style.top = "auto";
      popup.style.bottom = "30px";
    }
  }, true);
  window.document?.addEventListener("click", (event) => {
    const target = event.target;
    for (const details of window.document.querySelectorAll?.("details.row-more[open], details.history-more[open]") || []) {
      if (!details.contains(target)) details.open = false;
    }
    const item = target?.closest?.("[role=menuitem]");
    const menu = item?.closest?.(rowMenu);
    if (menu) menu.open = false;
  }, true);
  window.document?.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    // WebKit may leave focus on the page after clicking a summary.
    const details = event.target.closest?.(rowMenu) ||
      window.document.querySelector("details.row-more[open], details.history-more[open]");
    if (!details?.open) return;
    event.stopPropagation();
    details.open = false;
    details.querySelector("summary").focus();
  }, true);
  function keycaps(shortcut, {HERE, esc}) {
    const names = HERE === "this Mac"
      ? {ctrl: "⌃", control: "⌃", alt: "⌥", opt: "⌥", option: "⌥", shift: "⇧", cmd: "⌘", command: "⌘", win: "⌘", meta: "⌘"}
      : {ctrl: "Ctrl", control: "Ctrl", alt: "Alt", opt: "Alt", option: "Alt", shift: "Shift", cmd: "Win", command: "Win", win: "Win", meta: "Win"};
    return String(shortcut).split(/\s*\+\s*|\s+/).filter(Boolean).map(part => {
      const name = names[part.toLowerCase()] || (/^[a-z]$/i.test(part) ? part.toUpperCase() : part);
      return `<span class="kbd">${esc(name)}</span>`;
    }).join("");
  }
  window.FlowPages = Object.freeze({register, ensure, load, render, loading, status, unmount, busy, action, keycaps});
})();
