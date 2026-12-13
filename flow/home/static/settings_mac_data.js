"use strict";

(() => {
  const row = window.FlowSettings.valueRow;
  const toggle = window.FlowSettings.switchRow;
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (character) =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[character]);
  const appsLabel = (apps) => (apps || []).map((app) => app.replace(/\.exe$/i, "")
    .replace(/\b\w/g, (letter) => letter.toUpperCase())).join(", ") || "None";

  function renderMac(data) {
    const mac = data.this_mac || {};
    const updates = data.updates || {};
    const theme = data.theme || "light";
    const themeControl = `<div class="settings-segment" role="group" aria-label="Look">${[
      ["light", "Light"], ["dark", "Dark"], ["system", "Match the system"],
    ].map(([value, label]) => `<button type="button" class="${theme === value ? "on" : ""}" data-act="mac-theme" data-value="${value}" aria-pressed="${theme === value}">${label}</button>`).join("")}</div>`;
    const textControl = `<div class="settings-segment" role="group" aria-label="Text size">${[100, 200].map((size) =>
      `<button type="button" data-act="mac-text-size" data-value="${size}" aria-pressed="${size === 100}">${size}%</button>`).join("")}</div>`;
    return `<div class="settings-group"><h4>This Mac</h4><div class="settings-rows settings-mac-data">` +
      toggle({name: "Open at login", value: "Start Flow when you log in", on: !!mac.open_at_login, action: "mac-login"}) +
      row({name: "Apps Flow ignores", value: appsLabel(mac.ignored_apps), detail: "Flow never listens or pastes there", action: "mac-ignored-apps"}) +
      `<div class="settings-value-row"><span class="settings-name">Look</span><span class="settings-value"></span>${themeControl}</div>` +
      `<div class="settings-value-row"><span class="settings-name">Text size</span><span class="settings-value"></span>${textControl}</div>` +
      toggle({name: "Pause media", value: "Music and video pause while you talk", on: !!mac.pause_media, action: "pause-media"}) +
      toggle({name: "Sounds", value: "A tick when Flow starts and stops listening", on: !!mac.sounds, action: "sounds"}) +
      `<div class="settings-value-row"><span class="settings-name">Updates</span><span class="settings-value">Flow ${esc(updates.version || data.version || "")}</span>` +
      `<button type="button" class="btn btn-secondary sm" data-act="${updates.ready ? "mac-restart-update" : "mac-check-update"}">${updates.ready ? "Restart to update" : "Check now"}</button></div>` +
      "</div></div>";
  }

  function renderData(data) {
    return `<div class="settings-group"><h4>Your data</h4><div class="settings-rows settings-mac-data">` +
      row({name: "History", value: data.history?.keeping ? `Kept ${data.history.days} days` : "Not kept", action: "data-history"}) +
      row({name: "What leaves this Mac", value: "Text for Refine and Ask goes to your agent. Your voice never leaves.", action: "data-egress"}) +
      row({name: "Setup report", value: "What Flow saw, to share when asking for help", action: "data-report-preview"}) +
      row({name: "Start over", value: "Forget history, corrections or voice tuning", action: "data-start-over"}) +
      "</div></div>";
  }

  window.FlowSettings.registerSection("mac", {title: "This Mac", render: renderMac});
  window.FlowSettings.registerSection("updates", {title: "This Mac", render: renderMac});
  window.FlowSettings.registerSection("data", {title: "Your data", render: renderData});
})();
