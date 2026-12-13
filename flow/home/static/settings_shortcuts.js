"use strict";
(() => {
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
  const mac = typeof navigator !== "undefined" && /Mac/i.test(navigator.platform || "");
  const names = mac ? {ctrl: "⌃", alt: "⌥", shift: "⇧", win: "⌘", enter: "↩"} :
    {ctrl: "Ctrl", alt: "Alt", shift: "Shift", win: "Win", enter: "Enter"};
  const buttons = {mouse3: "Mouse middle button", mouse4: "Mouse side button (back)",
    mouse5: "Mouse side button (forward)", headset_call: "Headset call button"};
  const keys = (shortcut) => {
    if (!shortcut) return '<span class="settings-shortcut-none">No key</span>';
    if (buttons[shortcut]) return `<span class="kbd settings-shortcut-button">${esc(buttons[shortcut])}</span>`;
    return `<span class="keys">${shortcut.toLowerCase().split("+").map((part) =>
      `<span class="kbd">${esc(names[part] || part.toUpperCase())}</span>`).join("")}</span>`;
  };
  const row = (action, name, shortcut, detail = "") =>
    `<div class="settings-value-row settings-shortcut-row" data-shortcut-row="${esc(action)}">` +
    `<span class="settings-name">${esc(name)}</span><span class="settings-value">${keys(shortcut)}` +
    `${detail ? `<span class="settings-detail">${esc(detail)}</span>` : ""}</span>` +
    `<button type="button" class="btn btn-secondary sm" data-act="shortcut-record" ` +
    `data-action="${esc(action)}">${shortcut ? "Change" : "Set key"}</button></div>`;
  const group = (title, rows) => `<section class="settings-group"><h4>${title}</h4>` +
    `<div class="settings-rows">${rows}</div></section>`;
  const render = (data) => {
    const shortcuts = data.shortcuts || {};
    const chord = shortcuts.chord || {}, ask = shortcuts.ask_chord || {};
    const holds = row("dictate", "Dictate", chord.keys || chord.describe || "",
      "Hold to talk, tap for hands-free") +
      row("ask", "Ask", ask.keys || ask.describe || "", "Hold to ask");
    const presses = (shortcuts.hotkeys || []).map((item) =>
      row(item.action, item.label, item.shortcut || item.override || "")).join("");
    const styleKeys = data.style_shortcuts || {};
    const styles = (data.writing?.styles || []).map((style) =>
      row(`style:${style.key}`, style.label || style.name, styleKeys[style.key] || "")).join("");
    return group("Talking", holds) + group("One press", presses) + group("Refine as a style", styles);
  };
  window.FlowSettings.registerSection("shortcuts", {title: "Shortcuts", render});
})();
