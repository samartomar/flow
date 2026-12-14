"use strict";
(() => {
  let shown = {count: 0, notes: [], shortcut: "opt+shift+s"};
  const shortcut = (value, mac) => {
    const names = mac ? {opt: "⌥", shift: "⇧", s: "S"} : {opt: "Alt", shift: "Shift", s: "S"};
    return String(value || "opt+shift+s").split("+").map((part) =>
      `<span class="kbd">${names[part] || part}</span>`).join("");
  };

  const newButton = (context, secondary = false) =>
    `<button type="button" class="btn ${secondary ? "btn-secondary sm" : "primary btn-primary"}" data-act="note-new" title="New note  ${context.HERE === "this Mac" ? "⌥⇧S" : "Alt+Shift+S"}">${context.icon("plus", "currentColor", 14)} New note</button>`;

  const empty = (context) => `<section class="empty notes-empty">
    <strong>No notes yet</strong>
    <p class="notes-empty-copy">Start a note with</p>
    <p class="notes-empty-copy notes-empty-shortcut"><span class="keys notes-empty-keys">${shortcut("opt+shift+s", context.HERE === "this Mac")}</span><span>, or click New note.</span></p>
    ${newButton(context, true)}
  </section>`;

  const card = (note, context) => {
    const meta = [note.label === "Not sent" ? "Saved" : note.label, note.edited].filter(Boolean).join(" · ");
    return `<button type="button" class="notecard" data-act="flow-window-open" data-tab="notes" data-item="${context.esc(note.id)}" aria-label="Open ${context.esc(note.title)}">
      <strong>${context.esc(note.title)}</strong>
      <p>${context.esc(note.excerpt)}</p>
      <span class="m">${context.icon("note", context.C.soft, 14)} ${context.esc(meta)}</span>
    </button>`;
  };

  window.FlowPages.register("notes", {
    load: "notes",
    render(data, context) {
      if (Array.isArray(data?.notes)) shown = data;
      // The Notes service returns edits oldest first. Keep its cached response intact.
      const notes = shown.notes.slice().reverse();
      return `<div class="page-head notes-head"><div class="grow"><h1>Notes</h1><p class="sub">Type or dictate. Changes save automatically.</p></div>${newButton(context)}</div>
        <div class="notes-body">${notes.length
          ? `<div class="notesgrid">${notes.map((note) => card(note, context)).join("")}</div>`
          : empty(context)}</div>`;
    },
    actions: {
      "note-new": (_element, context) => context.run(async () => {
        const created = await context.api("notes/new", {});
        await context.openFlowWindow(created.tab, created.item);
        return context.api("notes");
      }, null, false),
    },
  });
})();
