"use strict";

(() => {
  const ROUTES = new Set([
    "home", "today", "history", "notes", "dictate", "refine", "voice", "styles",
    "ask", "lenses", "models", "settings", "settings_listening", "settings_shortcuts",
    "settings_speech_agent", "settings_mac_data", "start", "first_run",
  ]);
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
    const load = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = `/${name}.js`;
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
        style.href = `/${name}.css`;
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

  function action(name, nameOfAction, element, context) {
    const page = pages.get(name);
    const handler = page && page.actions && page.actions[nameOfAction];
    if (typeof handler !== "function") return false;
    handler(element, context);
    return true;
  }

  window.FlowPages = Object.freeze({register, ensure, render, action});
})();
