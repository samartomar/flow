"use strict";
(() => {
  const settings = window.FlowSettings;
  const names = {en: "English", es: "Español"};
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
  const preferred = (data) => {
    const name = (data.mic?.order || []).find((item) => /airpods/i.test(item));
    return name ? `Prefers ${name} when connected` : "Follows the system microphone";
  };
  settings.registerSection("everyday", {
    title: "Every day",
    render(data) {
      const selected = (data.languages?.selected || []).map((code) => names[code] || code);
      return `<div class="settings-group"><h4>Listening</h4><div class="settings-rows">` +
        settings.valueRow({name: "Microphone", value: data.mic?.current || "System default",
          detail: preferred(data), action: "settings-section", actionValue: "microphone"}) +
        settings.valueRow({name: "Languages", value: selected.join(", ") || "None",
          detail: data.languages?.unsupported || "", action: "settings-section", actionValue: "languages"}) +
        `</div></div><div class="settings-group"><h4>Sending and sounds</h4><div class="settings-rows">` +
        settings.valueRow({name: "Send word", value: `Say “${data.send?.word || "boom"}” to send a held draft`,
          detail: `“${data.send?.enter_word || "enter boom"}” also presses Enter`, action: "listening-send"}) +
        settings.switchRow({name: "Sounds", value: "A tick when Flow starts and stops listening",
          on: !!data.this_mac?.sounds, action: "listening-sounds"}) +
        settings.switchRow({name: "Pause media", value: "Music and video pause while you talk",
          on: !!data.this_mac?.pause_media, action: "listening-pause-media"}) +
        settings.switchRow({name: "Show the pill", value: "Keep it on screen when you’re not talking",
          on: data.pill?.shown !== false, action: "listening-pill"}) + "</div></div>";
    },
    actions: {
      "listening-send": () => {},
      "listening-sounds": () => {},
      "listening-pause-media": () => {},
      "listening-pill": () => {},
    },
  });
})();
