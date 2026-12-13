"use strict";

(() => {
  const ROUTES = new Set([
    "home", "today", "history", "notes", "dictate", "refine", "voice", "styles",
    "ask", "lenses", "models", "settings", "settings_listening", "settings_shortcuts",
    "settings_speech_agent", "settings_mac_data", "start", "first_run",
  ]);
  const MODULES = {home: "today"};
  const pages = new Map();
  const loads = new Map();

  function register(name, page) {
    if (!ROUTES.has(name) || !page || typeof page.render !== "function") {
      throw new Error("Unknown or invalid Flow page");
    }
    pages.set(name, page);
  }

  function ensure(name) {
    if (!ROUTES.has(name)) return Promise.resolve(undefined);
    if (pages.has(name)) return Promise.resolve(pages.get(name));
    if (loads.has(name)) return loads.get(name);
    const moduleName = MODULES[name] || name;
    const load = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = `/${moduleName}.js`;
      script.dataset.page = name;
      script.onload = () => resolve(pages.get(name));
      script.onerror = () => {
        loads.delete(name);
        reject(new Error(`Could not load the ${name} page`));
      };
      document.head.appendChild(script);
      if (!document.querySelector(`link[data-page="${name}"]`)) {
        const style = document.createElement("link");
        style.rel = "stylesheet";
        style.href = `/${moduleName}.css`;
        style.dataset.page = name;
        document.head.appendChild(style);
      }
    });
    loads.set(name, load);
    return load;
  }

  function render(name, data, context) {
    const page = pages.get(name);
    return page ? page.render(data, context) : undefined;
  }

  function load(name, context) {
    const page = pages.get(name);
    if (!page || !page.load) return undefined;
    return typeof page.load === "function" ? page.load(context) : context.api(page.load);
  }

  function loading(name) {
    const page = pages.get(name);
    return page && page.loading ? page.loading() : "";
  }

  function row(name, entry, running, context) {
    const page = pages.get(name);
    return page && page.row ? page.row(entry, running, context) : "";
  }

  function action(name, nameOfAction, element, context) {
    const page = pages.get(name);
    const handler = page && page.actions && page.actions[nameOfAction];
    if (typeof handler !== "function") return false;
    handler(element, context);
    return true;
  }

  window.FlowPages = Object.freeze({register, ensure, load, render, loading, row, action});
})();
