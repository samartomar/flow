"use strict";

(() => {
  let lensComposer = false;

  const leaf = (path) => String(path || "").split(/[\\/]/).filter(Boolean).pop() || "";
  const turns = (conversation) => conversation.turns ?? conversation.asked ??
    (conversation.exchanges || []).filter((entry) => entry.kind === "asked").length;

  function shortcut(value, context) {
    if (value === "your Ask keys") return context.esc(value);
    const mac = context.HERE === "this Mac";
    const names = mac ? {ctrl: "⌃", opt: "⌥", cmd: "⌘", shift: "⇧"}
      : {ctrl: "Ctrl", opt: "Alt", cmd: "Win", shift: "Shift"};
    return String(value).split(/\s*\+\s*|\s+/).filter(Boolean).map((part) => {
      const key = part.toLocaleLowerCase();
      const label = names[key] || (/^[a-z]$/i.test(part) ? part.toUpperCase() : part);
      return `<span class="kbd">${context.esc(label)}</span>`;
    }).join("");
  }

  function conversationRow(conversation, context) {
    const {esc} = context;
    const count = turns(conversation);
    const timing = conversation.detail
      ? `${conversation.when || ""} · ${conversation.detail}`
      : `${conversation.when || ""}${conversation.when ? " · " : ""}${count} turn${count === 1 ? "" : "s"}`;
    const where = conversation.job
      ? `A job in ${conversation.ws_leaf || "no project"} · ${conversation.job}`
      : `${conversation.ws_leaf ? `About ${conversation.ws_leaf}` : "No project"}${conversation.lens ? ` · ${conversation.lens}` : ""}`;
    return `<button type="button" class="ask-conversation" data-act="flow-window-open" data-tab="conversations" data-conv="${esc(conversation.conv || "")}"><strong>${esc(conversation.title || "New conversation")}</strong><span class="ask-meta">${esc(timing)}</span><span class="ask-meta">${esc(where)}</span></button>`;
  }

  function render(data, context) {
    const {esc, icon} = context;
    const project = data.project || {}, conversations = data.conversations || {};
    const history = data.history || {choice: data.choice, keeping: data.keeping};
    const lenses = [...(data.lenses?.lenses || [])].sort((a, b) => {
      const order = {architecture: 0, business: 1, none: 2};
      return (order[a.key] ?? 3) - (order[b.key] ?? 3);
    });
    const count = conversations.count ?? 1 + (conversations.past || []).length;
    const retention = history.keeping ? `${count}, kept while History is on`
      : history.choice === "off" ? `${count}, this session only while History is off`
      : `${count}, this session only until you keep History`;
    const agent = data.cli === "claude" ? "Claude Code" : data.cli || "your agent";
    const hold = data.shortcuts?.ask || "your Ask keys";
    const capture = data.shortcuts?.ask_once;
    const press = capture ? ` or press <span class="keys">${shortcut(capture, context)}</span>` : "";
    const rows = [conversations.current, ...(conversations.past || [])].filter(Boolean).slice(0, 4);
    return `<div class="page-head ask-head"><div class="grow"><h1>Ask</h1><p class="sub">Hold <span class="keys">${shortcut(hold, context)}</span>${press} ${capture ? "to dictate a draft. Click Send to ask " + esc(agent) + "." : "and ask " + esc(agent) + ". Answers open in the Flow window."}</p></div></div>
      <div class="ask-home">
      <section class="ask-project" aria-label="Ask project"><span class="name">Ask is about</span><span class="value">${esc(leaf(project.current) || "No project")}</span><select class="ask-project-select" data-change="ws" aria-label="Project"><option value="">No project</option>${(project.recent || []).map((path) => `<option value="${esc(path)}" ${project.current === path ? "selected" : ""}>${esc(leaf(path))}</option>`).join("")}</select><button type="button" class="btn sm" data-act="project-change">Change</button></section>
      <section><div class="section-head"><h2>Conversations</h2><span class="note">${esc(retention)}</span></div><div class="ask-conversations">${rows.map((row) => conversationRow(row, context)).join("")}</div></section>
      <section><div class="section-head"><h2>Lenses</h2><button type="button" class="btn sm more" data-act="lens-new-focus">${icon("plus", "currentColor", 13)} New lens</button></div>
      ${lensComposer ? `<div class="ask-new-lens"><input id="lens-new-name" class="input" placeholder="Name" aria-label="Name of the new lens" maxlength="40"><textarea id="lens-new-text" class="input" rows="4" placeholder="Answer as…" aria-label="Instructions for the new lens"></textarea><div class="row"><button type="button" class="btn sm primary" data-act="lens-new">Add lens</button><button type="button" class="btn ghost sm" data-act="lens-new-focus">Cancel</button></div></div>` : ""}
      <div class="ask-lenses">${lenses.map((lens) => { const selected = data.lenses.selected === lens.key; return `<button type="button" class="ask-lens ${selected ? "on" : ""}" data-act="lens-select" data-key="${esc(lens.key)}" aria-pressed="${selected}"><span class="ask-lens-top">${icon("lens", "currentColor", 16)}<strong>${esc(lens.label)}</strong>${selected ? `<span class="tag">${icon("check", "currentColor", 13)} Default</span>` : ""}</span><span class="ask-lens-copy">${esc(lens.summary || lens.instructions || "Short and direct.")}</span></button>`; }).join("")}</div></section></div>`;
  }

  const actions = {
    theme: async (element, context) => {
      const previous = window.flowTheme.current();
      const choice = element.dataset.value;
      window.flowTheme.apply(choice);
      await context.run(async () => {
        try {
          await context.api("settings/theme", {theme: choice});
          return context.fetchPage(context.current());
        } catch (error) {
          window.flowTheme.apply(previous);
          throw error;
        }
      }, "Theme changed");
      const toggle = document.querySelector('[data-act="theme-menu"]');
      if (toggle?.getAttribute("aria-expanded") === "true") toggle.click();
    },
    "flow-window-open": (element, context) => context.openFlowWindow(
      element.dataset.tab, element.dataset.conv || element.dataset.item || ""),
    "project-change": () => {
      const select = document.querySelector('[data-change="ws"]');
      if (select) select.focus();
    },
    "lens-select": (element, context) => context.run(async () => {
      await context.api("settings/lens", {key: element.dataset.key, select: true});
      return context.fetchPage(context.current());
    }, "Selected"),
    "lens-new-focus": (_element, context) => { lensComposer = !lensComposer; context.redraw(); },
    "lens-new": (element, context) => context.run(async () => {
      const name = document.getElementById("lens-new-name")?.value || "";
      const instructions = document.getElementById("lens-new-text")?.value || "";
      await context.api("settings/lens/new", {name, instructions});
      lensComposer = false;
      return context.fetchPage(context.current());
    }, "Lens added"),
  };

  window.FlowPages.register("ask", {load: "ask", render, actions});
})();
