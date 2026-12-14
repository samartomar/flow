"use strict";

(() => {
  let lensComposer = null;
  const ready = () => lensComposer?.name.trim() && lensComposer.instructions.trim();
  if (typeof document !== "undefined") document.addEventListener?.("input", ({target}) => {
    if (!lensComposer || !["lens-new-name", "lens-new-text"].includes(target.id)) return;
    lensComposer[target.id === "lens-new-name" ? "name" : "instructions"] = target.value;
    document.querySelector('[data-act="lens-new"]').disabled = !ready();
  });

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
    const {esc, icon, C} = context;
    const count = turns(conversation);
    const timing = conversation.detail
      ? `${conversation.when || ""} · ${conversation.detail}`
      : `${conversation.when || ""}${conversation.when ? " · " : ""}${count} question${count === 1 ? "" : "s"}`;
    const where = conversation.job
      ? `A job in ${conversation.ws_leaf || "no project"} · ${conversation.job}`
      : `${conversation.ws_leaf ? `About ${conversation.ws_leaf}` : "No project"}${conversation.lens ? ` · ${conversation.lens}` : ""}`;
    return `<button type="button" class="ask-conversation" data-act="flow-window-open" data-tab="conversations" data-conv="${esc(conversation.conv || "")}"><strong>${icon("ask", C.soft, 16)}${esc(conversation.title || "New conversation")}</strong><span class="ask-meta">${esc(timing)}</span><span class="ask-meta">${esc(where)}</span></button>`;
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
    const retention = history.keeping ? `${count} saved in History`
      : history.choice === "off" ? `${count} in this session · History is off`
      : `${count} in this session`;
    const agent = data.cli === "claude" ? "Claude Code" : data.cli || "your agent";
    const hold = data.shortcuts?.ask;
    const capture = data.shortcuts?.ask_once;
    const controls = [
      hold && `hold <span class="keys">${shortcut(hold, context)}</span>`,
      capture && `press <span class="keys">${shortcut(capture, context)}</span>`,
    ].filter(Boolean).join(" or ");
    const guidance = context.HERE === "this Mac"
      ? `Open chat to type${controls ? " or " + controls + " to dictate" : " a question"}. Click Send to ask ${esc(agent)}.`
      : controls ? `Hold <span class="keys">${shortcut(hold, context)}</span> and ask ${esc(agent)}. Answers open in the Flow window.`
      : "Open chat to type your question.";
    const rows = [conversations.current, ...(conversations.past || [])].filter(Boolean).slice(0, 4);
    return `<div class="page-head ask-head"><div class="grow"><h1>Ask</h1><p class="sub">${guidance}</p></div><button type="button" class="btn btn-primary" data-act="flow-window-open" data-tab="conversations">${icon("ask", context.C.primary, 16)}Open chat</button></div>
      <div class="ask-home">
      <section class="ask-project" aria-label="Ask project"><span class="name">${icon("folder", context.C.soft, 16)} Current project</span><span class="value">${esc(leaf(project.current) || "No project")}</span><select class="ask-project-select" data-change="ws" aria-label="Project"><option value="">No project</option>${(project.recent || []).map((path) => `<option value="${esc(path)}" ${project.current === path ? "selected" : ""}>${esc(leaf(path))}</option>`).join("")}</select><button type="button" class="btn sm" data-act="project-change">Change</button></section>
      <section><div class="section-head"><h2>Conversations</h2><span class="note">${esc(retention)}</span></div><div class="ask-conversations">${rows.map((row) => conversationRow(row, context)).join("")}</div></section>
      <section><div class="section-head"><h2>Answer style</h2><span class="note">Select a default</span><button type="button" class="btn sm more" data-act="lens-new-focus">${icon("plus", "currentColor", 13)} New answer style</button></div>
      ${lensComposer ? `<div class="ask-new-lens"><input id="lens-new-name" class="input" value="${esc(lensComposer.name)}" placeholder="Style name" aria-label="Answer style name" maxlength="40"><textarea id="lens-new-text" class="input" rows="4" placeholder="Answer as…" aria-label="Answer style instructions" maxlength="4000">${esc(lensComposer.instructions)}</textarea><div class="row"><button type="button" class="btn sm primary" data-act="lens-new" ${ready() ? "" : "disabled"}>Save answer style</button><button type="button" class="btn ghost sm" data-act="lens-new-cancel">Cancel</button></div></div>` : ""}
      <div class="ask-lenses">${lenses.map((lens) => { const selected = data.lenses.selected === lens.key; return `<button type="button" class="ask-lens ${selected ? "on" : ""}" data-act="lens-select" data-key="${esc(lens.key)}" aria-pressed="${selected}"><span class="ask-lens-top">${icon(({architecture: "models", business: "chart", none: "ask"})[lens.key] || "lens", "currentColor", 18)}<strong>${esc(lens.label)}</strong>${selected ? `<span class="tag">${icon("check", "currentColor", 13)} Default</span>` : ""}</span><span class="ask-lens-copy">${esc(lens.summary || lens.instructions || "Short and direct.")}</span></button>`; }).join("")}</div></section></div>`;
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
      if (select) {
        select.focus();
        try { select.showPicker?.(); } catch (_) { /* Keyboard selection remains available. */ }
      }
    },
    "lens-select": (element, context) => context.run(async () => {
      await context.api("settings/lens", {key: element.dataset.key, select: true});
      return context.fetchPage(context.current());
    }, "Default answer style changed"),
    "lens-new-focus": (_element, context) => {
      if (!lensComposer) {
        lensComposer = {name: "", instructions: ""};
        context.redraw();
      }
      document.querySelector("#lens-new-name")?.focus();
    },
    "lens-new-cancel": (_element, context) => {
      lensComposer = null;
      context.redraw();
      document.querySelector('[data-act="lens-new-focus"]')?.focus();
    },
    "lens-new": (element, context) => context.run(async () => {
      const name = document.getElementById("lens-new-name")?.value || "";
      const instructions = document.getElementById("lens-new-text")?.value || "";
      await context.api("settings/lens/new", {name, instructions});
      lensComposer = null;
      return context.fetchPage(context.current());
    }, "Answer style added"),
  };

  window.FlowPages.register("ask", {load: "ask", render, actions});
})();
