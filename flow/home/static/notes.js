"use strict";
(() => {
  let shown = {count: 0, notes: [], shortcut: "", cleanup_level: "medium", refine_kind: "prompt", styles: [], send: {word: "boom", enter_word: "go boom"}, agent: {}};
  let lastContext = null;
  let query = "";
  const excerptFor = text => {
    const needle = query.trim().toLocaleLowerCase();
    const index = needle ? text.toLocaleLowerCase().indexOf(needle) : -1;
    return index>28 ? "…"+text.slice(index-24) : text;
  };
  const matches = note => [note.title, note.excerpt, note.label].join(" ")
    .toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());
  window.document?.addEventListener("keydown", event => {
    const body = document.querySelector(".notes-body");
    if (!body || event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey ||
        document.querySelector('dialog[open], [aria-modal="true"], .correction-confirm, details[open]')) return;
    const search = body.querySelector("#notes-search");
    const editable = event.target.matches("input, textarea, select") || event.target.isContentEditable;
    const command = event.metaKey || event.ctrlKey;
    const key = event.key;
    if (editable && !(event.target === search && key === "ArrowDown")) return;
    let action;
    if (command ? key === "n" : key === "c") {
      action = document.querySelector('.notes-hero [data-act="note-new"]');
    } else if (command ? key === "f" : key === "/") {
      if (!search) return;
      event.preventDefault();
      search.focus();
      search.select();
      return;
    } else if (!command && ["j", "k", "ArrowDown", "ArrowUp"].includes(key)) {
      const cards = [...body.querySelectorAll(".note-item:not([hidden]) .notecard")];
      const index = cards.indexOf(document.activeElement);
      const step = key === "j" || key === "ArrowDown" ? 1 : -1;
      action = cards[index < 0 ? 0 : Math.max(0, Math.min(index + step, cards.length - 1))];
    }
    if (!action) return;
    event.preventDefault();
    if (event.repeat) return;
    if (action.matches(".notecard")) action.focus();
    else action.click();
  });
  window.document?.addEventListener("input", event => {
    if (event.target.id !== "notes-search") return;
    query = event.target.value;
    const body = event.target.closest(".notes-body");
    let found = false;
    body.querySelectorAll(".note-item").forEach((row, i) => {
      const note = shown.notes[shown.notes.length - 1 - i];
      row.hidden = !matches(note);
      if (!row.hidden) row.querySelector(".notecard p").textContent = excerptFor(note.excerpt || "");
      if (!row.hidden) found = true;
    });
    body.querySelector(".no-notes").hidden = found;
  });
  window.document?.addEventListener("change", event => {
    const select = event.target;
    if (select?.dataset?.notesChange !== "refine-kind" || !lastContext) return;
    const value = select.value;
    lastContext.run(async () => {
      await lastContext.api("settings/writing", {refine_kind: value});
      return lastContext.api("notes");
    }, "Default rewrite style saved");
  });

  const cleanupLabels = [["none", "None"], ["light", "Light"], ["medium", "Medium"], ["smart", "Smart"]];
  const agentLabels = {claude: "Claude Code", codex: "Codex", agy: "Antigravity", "kiro-cli": "Kiro CLI"};

  const settingsPanel = (context) => {
    const styles = Array.isArray(shown.styles) ? shown.styles : [];
    const send = shown.send || {word: "boom", enter_word: "go boom"};
    const agent = shown.agent || {};
    const agentName = agentLabels[agent.name] || agent.name || "Automatic";
    const agentSummary = agent.model ? `${agentName} · ${agent.model}` : agentName;
    const cleanup = shown.cleanup_level || "medium";
    const styleOptions = styles.map(s =>
      `<option value="${context.esc(s.key)}"${s.key === shown.refine_kind ? " selected" : ""}>${context.esc(s.label)}</option>`
    ).join("");
    return `<section class="notes-settings" aria-label="Notes settings">
      <div class="notes-setting-row">
        <span class="notes-setting-name">Cleanup</span>
        <div class="notes-cleanup-pills" role="group" aria-label="Dictation cleanup level">
          ${cleanupLabels.map(([key, label]) =>
            `<button type="button" class="btn sm${cleanup === key ? " primary" : " btn-secondary"}" data-act="notes-cleanup" data-level="${key}" aria-pressed="${cleanup === key}">${label}</button>`
          ).join("")}
        </div>
      </div>
      ${styles.length ? `<div class="notes-setting-row">
        <label class="notes-setting-name" for="notes-refine-kind">Default rewrite style</label>
        <span class="notes-setting-control">
          <select id="notes-refine-kind" class="input" data-notes-change="refine-kind">${styleOptions}</select>
          <a class="notes-setting-link" href="#/refine">Manage</a>
        </span>
      </div>` : ""}
      <div class="notes-setting-row">
        <span class="notes-setting-name">Finish by voice</span>
        <span class="notes-setting-meta">Say <strong>&ldquo;${context.esc(send.word)}&rdquo;</strong> or <strong>&ldquo;${context.esc(send.enter_word)}&rdquo;</strong> · <a class="notes-setting-link" href="#/settings/everyday">Change</a></span>
      </div>
      <div class="notes-setting-row">
        <span class="notes-setting-name">Rewrite agent</span>
        <span class="notes-setting-meta">${context.esc(agentSummary)} · <a class="notes-setting-link" href="#/settings/agent">Change</a></span>
      </div>
    </section>`;
  };

  const hero = context => `<section class="notes-hero">
    <div>
      <button type="button" class="btn btn-primary" data-act="note-new" aria-keyshortcuts="c" title="Press C to create a note">
        ${context.icon("plus", "currentColor", 18)} Start new note
      </button>
      <p>Type or dictate. Changes save automatically.</p>
    </div>
    <div class="notes-art" aria-hidden="true">
      <div class="notes-paper"><span></span><span></span><span></span><span></span></div>
      <div class="notes-wave"><svg width="61" height="25" viewBox="0 0 61 25" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round">
        <path d="M3 10v5 M8 7v11 M13 4v17 M18 8v9 M23 10v5 M28 5v15 M33 2v21 M38 7v11 M43 9v7 M48 5v15 M53 8v9 M58 11v3"/>
      </svg></div>
    </div>
  </section>`;

  const card = (note, context) => {
    const meta = [note.label === "Not sent" ? "Saved" : note.label, note.edited].filter(Boolean).join(" · ");
    return `<div class="note-item" ${matches(note) ? "" : "hidden"}><button type="button" class="notecard" data-act="flow-window-open" data-tab="notes" data-item="${context.esc(note.id)}" aria-label="Open ${context.esc(note.title)}">
      <strong>${context.esc(note.title)}</strong>
      <p>${context.esc(excerptFor(note.excerpt || ""))}</p>
      <span class="m">${context.icon("note", context.C.soft, 14)} ${context.esc(meta)}</span>
    </button>
    <button type="button" class="icon-btn note-delete" data-act="note-delete" data-item="${context.esc(note.id)}" aria-label="Delete ${context.esc(note.title)}" title="Delete note">${context.icon("trash", context.C.soft, 16)}</button></div>`;
  };

  window.FlowPages.register("notes", {
    load: "notes",
    render(data, context) {
      lastContext = context;
      if (Array.isArray(data?.notes)) shown = data;
      // The Notes service returns edits oldest first. Keep its cached response intact.
      const notes = shown.notes.slice().reverse();
      const shortcut = shown.shortcut
        ? `Open Notes <span class="keys">${window.FlowPages.keycaps(shown.shortcut, context)}</span>`
        : `${context.icon("keyboard","currentColor",16)} Set shortcut`;
      return `<div class="page-head notes-head"><h1>Notes</h1>
          <a class="notes-key" href="#/settings/shortcuts" title="Change the Open Notes shortcut">${shortcut}</a></div>
        <div class="notes-body">${hero(context)}${settingsPanel(context)}
          <div class="notes-recent"><h2>Recents</h2>
            ${notes.length ? `<label class="notes-search">${context.icon("search","currentColor",16)}
              <input class="input" type="search" id="notes-search" aria-label="Search notes" placeholder="Search notes" aria-keyshortcuts="/" value="${context.esc(query)}">
              <kbd>/</kbd></label>` : ""}
            <button type="button" class="icon-btn" data-act="note-refresh" title="Refresh notes" aria-label="Refresh notes">${context.icon("refresh","currentColor",17)}</button>
          </div>
          ${notes.length ? `
             <div class="notesgrid">${notes.map((note) => card(note, context)).join("")}</div>
             <p role="status" class="note no-notes" ${notes.some(matches) ? "hidden" : ""}>No matching notes. Try a different search.</p>`
           : '<p class="note notes-empty">No notes yet</p>'}</div>`;
    },
    actions: {
      "notes-cleanup": (element, context) => context.run(async () => {
        await context.api("dictate/cleanup", {level: element.dataset.level});
        return context.api("notes");
      }, "Cleanup updated"),
      "note-refresh": (_element, context) => context.run(() => context.api("notes"), "Notes refreshed"),
      "note-delete": (element, context) => context.askConfirm("Delete this note and all its versions?",
        () => context.run(() => context.api("notes/delete", {id: element.dataset.item, confirmed: true}), "Note deleted")),
      "note-new": (_element, context) => context.run(async () => {
        query = "";
        const created = await context.api("notes/new", {});
        await context.openFlowWindow(created.tab, created.item);
        return context.api("notes");
      }, null, false),
    },
  });
})();
