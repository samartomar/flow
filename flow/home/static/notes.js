"use strict";
(() => {
  let shown = {count: 0, notes: [], shortcut: "opt+shift+s"};
  const shortcut = (value, mac) => {
    const names = mac ? {opt: "⌥", shift: "⇧", s: "S"} : {opt: "Alt", shift: "Shift", s: "S"};
    return String(value || "opt+shift+s").split("+").map((part) =>
      `<span class="kbd">${names[part] || part}</span>`).join("");
  };

  const newButton = (context, secondary = false) =>
    `<button type="button" class="btn ${secondary ? "btn-secondary sm" : "primary btn-primary"}" data-act="note-new" title="New note  ⌥⇧S">${context.icon("plus", "currentColor", 14)} New note</button>`;

  const empty = (context) => `<section class="empty notes-empty">
    <strong>No notes yet</strong>
    <p class="notes-empty-copy">Notes open in the Flow window beside your work. Start one with</p>
    <p class="notes-empty-copy notes-empty-shortcut"><span class="keys notes-empty-keys">${shortcut("opt+shift+s", context.HERE === "this Mac")}</span><span>, or keep an answer from Ask.</span></p>
    ${newButton(context, true)}
  </section>`;

  const card = (note, context) => {
    const meta = [note.label, note.edited].filter(Boolean).join(" · ");
    return `<button type="button" class="notecard" data-act="flow-window-open" data-tab="notes" data-item="${context.esc(note.id)}" aria-label="Open ${context.esc(note.title)}">
      <strong>${context.esc(note.title)}</strong>
      <p>${context.esc(note.excerpt)}</p>
      <span class="m">${context.esc(meta)}</span>
    </button>`;
  };

  window.FlowPages.register("notes", {
    load: "notes",
    render(data, context) {
      if (Array.isArray(data?.notes)) shown = data;
      const notes = shown.notes;
      return `<div class="page-head notes-head"><div class="grow"><h1>Notes</h1><p class="sub">Yours until you delete them</p></div>${newButton(context)}</div>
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
