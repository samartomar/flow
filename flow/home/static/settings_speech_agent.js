"use strict";
(() => {
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (character) =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[character]);

  const speech = {
    title: "Speech",
    render(data) {
      const model = data.speech_model || {};
      return `<div class="settings-rows settings-speech-rows">` +
        `<div class="settings-value-row"><span class="settings-name">Recognition</span>` +
        `<span class="settings-value">On this Mac. Your voice never leaves it.</span></div>` +
        `<div class="settings-value-row settings-speech-build"><span class="settings-name">Model</span>` +
        `<span class="settings-value">${esc(model.active || "Speech model")}</span></div>` +
        `<div class="settings-value-row"><span class="settings-name">How well it hears you</span>` +
        `<span class="settings-value">On the Dictate page</span>` +
        `<button type="button" class="btn btn-secondary sm" data-act="speech-open-dictate">Open Dictate</button></div></div>`;
    },
    actions: {
      "speech-open-dictate": (_element, context) => {
        window.FlowSettings.close(context);
        context.location.hash = "#/dictate";
      },
    },
  };

  window.FlowSettings.registerSection("speech", speech);
})();
