"use strict";

(() => {
  function render(data, context) {
    const {esc, icon, C, keys} = context;
    const cards = data.styles.map((style) => {
      const selected = data.selected === style.key;
      return `<article class="stylecard ${selected ? "on" : ""}" data-style="${esc(style.key)}"><div class="top">${icon("refine", C.soft, 16)}<b>${esc(style.label)}</b>${selected ? `<span class="tag">${icon("check", C.soft, 14)} Default</span>` : ""}</div><div class="out">${esc(style.result)}</div><div class="where">${style.shortcut ? esc(keys(style.shortcut)) : "no key"}</div></article>`;
    }).join("");
    const apps = data.apps.map((app) => `<div class="row"><span class="name">${esc(app.exe)}</span><span class="value">${esc(data.kinds.find((kind) => kind.key === app.kind)?.label || "Prompt")}</span><button type="button" class="btn btn-secondary sm">Change</button></div>`).join("");
    return `<div class="page-head"><div><h1>Refine</h1><div class="sub">One thing you said, four ways it can land. Click the one you want.</div></div><div class="right"><button type="button" class="btn btn-secondary" data-act="style-new-focus">${icon("plus", C.text, 16)} New style</button></div></div><div class="page-body refine-page"><div class="said"><div class="k">${icon("mic", C.soft, 16)}You said, once</div>${esc(data.sample)}</div><div class="stylegrid">${cards}</div><section><div class="section-head"><h2>Style for each app</h2><button type="button" class="btn btn-secondary sm more">${icon("plus", C.text, 14)} Add an app</button></div><div class="rows">${apps}<div class="row"><span class="name">Everywhere else</span><span class="value">${esc(data.kinds.find((kind) => kind.key === data.selected)?.label || "Prompt")}</span><button type="button" class="btn btn-secondary sm">Change</button></div></div></section></div>`;
  }

  window.FlowPages.register("refine", {load: "refine/page", render, actions: {}});
})();
