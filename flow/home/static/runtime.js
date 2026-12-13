"use strict";
(() => {
  const routes = new Set(("home today history notes dictate refine voice styles ask lenses models " +
    "settings settings_listening settings_shortcuts settings_speech_agent settings_mac_data start first_run").split(" "));
  const pages = {}, loads = {};
  const register = (name, page) => {
    if (!routes.has(name) || typeof page?.render !== "function") throw new Error("Invalid Flow page");
    pages[name] = page;
  };
  const ensure = (name) => {
    if (!routes.has(name)) return Promise.resolve();
    if (pages[name]) return Promise.resolve(pages[name]);
    if (loads[name]) return loads[name];
    const asset = name === "home" ? "today" : name;
    const script = document.createElement("script");
    script.src = `/${asset}.js`;
    script.dataset.page = name;
    loads[name] = new Promise((resolve, reject) => {
      script.onload = () => resolve(pages[name]);
      script.onerror = () => reject(new Error(`Could not load ${name}`));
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
  window.FlowPages = Object.freeze({register, ensure, load, render, action});
})();
