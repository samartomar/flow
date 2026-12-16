"use strict";

(() => {
  function preference(id, title, hint, example) {
    const group = id.replace("-", "_") + "s";
    const name = title.toLowerCase();
    let draft = null;
    const ready = () => draft?.name.trim() && draft.instructions.trim();
    if (typeof document !== "undefined") document.addEventListener?.("input", ({target}) => {
      if (!draft || ![`${id}-new-name`, `${id}-new-text`].includes(target.id)) return;
      draft[target.id === `${id}-new-name` ? "name" : "instructions"] = target.value;
      document.querySelector(`[data-act="${id}-new"]`).disabled = !ready();
    });

    function render(data, {esc, icon}) {
      const page = data[group], items = page?.[group] || [];
      return `<section><div class="section-head"><h2>${title}s</h2><span class="note">${hint}</span><a href="#/${id}s" class="btn sm more" aria-label="Manage ${name}s">Manage</a>
        <button type="button" class="btn sm" data-act="${id}-new-focus">${icon("plus", "currentColor", 13)} New ${name}</button></div>
        ${draft ? `<div class="ask-new-choice"><input id="${id}-new-name" class="input" value="${esc(draft.name)}" placeholder="${title} name" aria-label="${title} name" maxlength="40"><textarea id="${id}-new-text" class="input" rows="4" placeholder="${example}" aria-label="${title} instructions" maxlength="4000">${esc(draft.instructions)}</textarea><div class="row"><button type="button" class="btn sm primary" data-act="${id}-new" ${ready() ? "" : "disabled"}>Save ${name}</button><button type="button" class="btn ghost sm" data-act="${id}-new-cancel">Cancel</button></div></div>` : ""}
        <div class="ask-choices">${items.map((item) => { const selected = page.selected === item.key; return `<button type="button" class="ask-${id} ${selected ? "on" : ""}" data-act="${id}-select" data-key="${esc(item.key)}" aria-pressed="${selected}"><span class="ask-choice-top">${icon(({architecture: "models", business: "chart", none: "ask"})[item.key] || (id === "perspective" ? "perspective" : "ask"), "currentColor", 18)}<strong>${esc(item.label)}</strong>${selected ? `<span class="tag">${icon("check", "currentColor", 13)} Selected</span>` : ""}</span><span class="ask-choice-copy">${esc(item.summary || item.instructions || "")}</span></button>`; }).join("")}</div></section>`;
    }
    return {render, actions: {
      [id + "-select"]: (element, context) => context.run(async () => {
        await context.api(`settings/${id}`, {key: element.dataset.key, select: true});
        return context.fetchPage(context.current());
      }, title + " changed"),
      [id + "-new-focus"]: (_element, context) => {
        if (!draft) {
          draft = {name: "", instructions: ""};
          context.redraw();
        }
        document.querySelector(`#${id}-new-name`)?.focus();
      },
      [id + "-new-cancel"]: (_element, context) => {
        draft = null;
        context.redraw();
        document.querySelector(`[data-act="${id}-new-focus"]`)?.focus();
      },
      [id + "-new"]: (element, context) => context.run(async () => {
        const name = document.getElementById(`${id}-new-name`)?.value || "";
        const instructions = document.getElementById(`${id}-new-text`)?.value || "";
        await context.api(`settings/${id}/new`, {name, instructions});
        draft = null;
        return context.fetchPage(context.current());
      }, title + " added"),
    }};
  }

  const styles = preference("answer-style", "Answer style", "How Ask presents the answer", "Start with a one-line summary…");
  const perspectives = preference("perspective", "Perspective", "Which viewpoint Ask takes", "Answer as a reviewer…");

  const leaf = (path) => String(path || "").split(/[\\/]/).filter(Boolean).pop() || "";
  const turns = (conversation) => conversation.turns ?? conversation.asked ??
    (conversation.exchanges || []).filter((entry) => entry.kind === "asked").length;

  function conversationRow(conversation, context) {
    const {esc, icon, C} = context;
    const count = turns(conversation);
    const title = conversation.title || conversation.draft || "New conversation";
    const timing = conversation.draft ? "Unsent draft" : conversation.detail
      ? `${conversation.when || ""} · ${conversation.detail}`
      : `${conversation.when || ""}${conversation.when ? " · " : ""}${count} question${count === 1 ? "" : "s"}`;
    const where = conversation.draft ? "Available until you quit Flow" : conversation.job
      ? `A job in ${conversation.ws_leaf || "no project"} · ${conversation.job}`
      : `${conversation.ws_leaf ? `About ${conversation.ws_leaf}` : "No project"}${conversation.answer_style ? ` · ${conversation.answer_style}` : ""}${conversation.perspective ? ` · ${conversation.perspective}` : ""}`;
    return `<div class="ask-item"><button type="button" class="ask-conversation" data-act="flow-window-open" data-tab="conversations" data-conv="${esc(conversation.conv || "")}"><strong>${icon("ask", C.soft, 16)}${esc(title)}</strong><span class="ask-meta">${esc(timing)}</span><span class="ask-meta">${esc(where)}</span></button>
      ${conversation.conv && (count || conversation.draft) ? `<button type="button" class="icon-btn" data-act="ask-delete" data-conv="${esc(conversation.conv)}" aria-label="Delete ${esc(title)}" title="Delete conversation">${icon("trash", C.soft, 16)}</button>` : ""}</div>`;
  }

  function render(data, context) {
    const {esc, icon} = context;
    const project = data.project || {}, conversations = data.conversations || {};
    const history = data.history || {choice: data.choice, keeping: data.keeping};
    const count = conversations.count ?? 1 + (conversations.past || []).length;
    const retention = history.keeping ? `${conversations.saved ?? count} saved in History`
      : history.choice === "off" ? `${count} in this session · History is off`
      : `${count} in this session`;
    const agent = data.cli === "claude" ? "Claude Code" : data.cli || "your agent";
    const hold = data.shortcuts?.ask;
    const capture = data.shortcuts?.ask_once;
    const controls = [
      hold && `hold <span class="keys">${window.FlowPages.keycaps(hold, context)}</span>`,
      capture && `press <span class="keys">${window.FlowPages.keycaps(capture, context)}</span>`,
    ].filter(Boolean).join(" or ");
    const guidance = data.hands_free
      ? "Open a conversation and choose Hands-free. Say “" + esc(data.hands_free_enter || "go boom") + "” as a separate sentence to send."
      : `Open a conversation to type${controls ? " or " + controls + " to dictate" : " a question"}. Click Send to ask ${esc(agent)}.`;
    const rows = [conversations.current, ...(conversations.drafts || []), ...(conversations.past || [])].filter(Boolean);
    return `<div class="page-head ask-head"><div class="grow"><h1>Ask</h1><p class="sub">${guidance}</p></div><button type="button" class="btn btn-primary" data-act="flow-window-open" data-tab="conversations">${icon("ask", context.C.primary, 16)}Open conversation</button></div>
      <div class="ask-home">
      <section class="ask-project" aria-label="Ask project"><span class="name">${icon("folder", context.C.soft, 16)} Current project</span><span class="value">${esc(leaf(project.current) || "No project")}</span><select class="ask-project-select" data-change="ws" aria-label="Project"><option value="">No project</option>${(project.recent || []).map((path) => `<option value="${esc(path)}" ${project.current === path ? "selected" : ""}>${esc(leaf(path))}</option>`).join("")}</select><button type="button" class="btn sm" data-act="project-change">Change</button></section>
      <section><div class="section-head"><h2>Conversations</h2><span class="note">${esc(retention)}</span></div><div class="ask-conversations">${rows.map((row) => conversationRow(row, context)).join("")}</div></section>
      ${styles.render(data, context)}
      ${perspectives.render(data, context)}</div>`;
  }

  const actions = {
    "ask-delete": (element, context) => context.askConfirm("Delete this conversation, all its messages and any unsent draft?",
      () => context.run(() => context.api("ask/delete", {conv: element.dataset.conv, confirmed: true}), "Conversation deleted")),
    "flow-window-open": (element, context) => context.openFlowWindow(
      element.dataset.tab, element.dataset.conv || element.dataset.item || ""),
    "project-change": () => {
      const select = document.querySelector('[data-change="ws"]');
      if (select) {
        select.focus();
        try { select.showPicker?.(); } catch (_) { /* Keyboard selection remains available. */ }
      }
    },
    ...styles.actions,
    ...perspectives.actions,
  };

  window.FlowPages.register("ask", {load: "ask", render, actions});
})();
