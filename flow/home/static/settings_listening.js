"use strict";
(() => {
  const settings = window.FlowSettings;
  let currentData = {}, currentContext = null, sendWord = "boom", popover = "";
  let languageDraft = null, languageQuery = "", languageExpanded = false, languageDirty = false;
  const names = {en: "English", es: "Español"};
  const samples = {en: "Hello", es: "Hola", de: "Hallo", fr: "Bonjour", it: "Ciao", pt: "Olá",
    pl: "Cześć", ru: "Привет", uk: "Привіт", nl: "Hallo", sv: "Hej", cs: "Ahoj"};
  const languageOrder = ["en", "es", "de", "fr", "it", "pt", "pl", "ru", "uk", "nl", "sv", "cs"];
  const esc = window.FlowSettings.esc;
  const preferredDevice = (data) => (data.mic?.devices || []).find((device) => /airpods/i.test(device.name))?.name ||
    (data.mic?.order || []).find((name) => /airpods/i.test(name)) || "";
  const preferred = (data) => {
    const name = preferredDevice(data);
    return name && data.mic?.order?.[0] === name ? `Prefers ${name} when connected` : "Follows the system microphone";
  };
  const meter = (device, active = false) => {
    const live = !!device.listening || active;
    const level = Math.max(0, Math.min(1, ((device.level_db ?? -90) + 60) / 50));
    const strength = active && level <= 0 ? .55 : level;
    return `<span class="meter${live ? " live" : ""}"${live ? " data-meter" : ""} aria-label="${live ? "Live microphone level" : "Microphone level"}">` +
      Array.from({length: 9}, (_, index) => {
        const shape = .45 + .55 * Math.sin(((index + 1) / 10) * Math.PI);
        const height = live ? Math.max(3, Math.round(3 + 15 * strength * shape)) : 3;
        return `<i style="height:${height}px"></i>`;
      }).join("") + "</span>";
  };
  const microphoneValueRow = (data) => {
    const device = (data.mic?.devices || []).find((item) => item.name === data.mic?.current) || {name: data.mic?.current};
    return `<div class="settings-value-row"><span class="settings-name">Microphone</span>` +
      `<span class="settings-value">${esc(data.mic?.current || "System default")} ${meter(device, true)}` +
      `<span class="settings-detail">${esc(preferred(data))}</span></span>` +
      `<button type="button" class="btn btn-secondary sm" data-act="listening-mic-open" aria-label="Change Microphone">Change</button></div>`;
  };
  let microphonePage = false;
  const leaveMicrophone = () => {
    if (!microphonePage) return;
    microphonePage = false;
    stopListening();
  };
  const microphoneOptions = (data, context) => [...(data.mic?.devices || [])].sort((a, b) =>
    Number(b.name === data.mic?.current) - Number(a.name === data.mic?.current)).map((device) => {
    const selected = device.name === data.mic?.current;
    const preferredOn = preferredDevice(data) === device.name && data.mic?.order?.[0] === device.name;
    const detail = device.busy ? "In use by another app" : selected ? "Selected" : device.default ? "System default" :
      `${device.connected === false ? "Not connected" : "Connected"}${preferredOn ? " · preferred when on" : ""}`;
    return `<button type="button" class="listening-mic-option${selected ? " on" : ""}${device.busy ? " busy" : ""}"` +
      ` data-act="listening-mic-select" data-name="${esc(device.name)}"${device.busy ? " disabled" : ""}>` +
      `<span class="listening-mic-check">${selected ? context.icon("check", context.C.green, 16) : ""}</span>` +
      `<span>${esc(device.name)}<span class="settings-detail">${esc(detail)}</span></span>` +
      (device.busy ? `<span class="tag needs-you">${context.icon("warning", context.C.amber, 14)} Busy</span>` : meter(device, selected && (!!popover || microphonePage))) +
      `</button>`;
  }).join("") || '<p class="note">No microphones found.</p>';
  const microphonePopover = (data, context) => {
    if (popover !== "microphone") return "";
    const device = preferredDevice(data), on = !!device && data.mic?.order?.[0] === device;
    return `<div class="listening-popover-layer" data-listening-overlay><section class="listening-popover" data-listening-popover` +
      ` role="dialog" aria-modal="true" aria-labelledby="listening-mic-title"><div class="listening-mic-head"><h4 id="listening-mic-title">Speak to test your microphone</h4>` +
      `<button type="button" class="icon-btn" aria-label="Close microphone picker" data-act="listening-mic-close">${context.icon("x", context.C.soft, 16)}</button></div>` +
      `<div>${microphoneOptions(data, context)}</div>${device ? `<div class="listening-popover-foot"><button type="button" class="settings-switch"` +
      ` role="switch" aria-checked="${on}" data-act="listening-mic-prefer"><span class="settings-switch-track"></span>` +
      `<span>Prefer AirPods when connected</span></button></div>` : ""}</section></div>`;
  };
  const stopListening = () => {
    if (!currentContext) return;
    currentContext.run(() => currentContext.api("start/listen", {action: "stop"}), "", false);
  };
  const focusSoon = (selector) => Promise.resolve().then(() => document.querySelector(selector)?.focus({preventScroll: true}));
  const closePopover = (context = currentContext, restore = true) => {
    if (!popover) return;
    popover = "";
    context?.redraw();
    stopListening();
    if (restore) focusSoon('[data-act="listening-mic-open"]');
  };
  const openPopover = (context) => {
    currentContext = context;
    popover = "microphone";
    context.redraw();
    context.run(() => context.api("start/listen", {action: "start"}), "", false);
    const available = currentData.mic?.devices?.some(device => !device.busy);
    focusSoon(available ? '[data-act="listening-mic-select"]:not([disabled])' : '[data-act="listening-mic-close"]');
  };
  const selectMicrophone = (element, context) => context.run(async () => {
    const out = await context.api("settings/mic", {name: element.dataset.name});
    await context.api("start/listen", {action: "stop"});
    if (popover || microphonePage) await context.api("start/listen", {action: "start"});
    return out;
  }, "Microphone selected");
  const everyday = (data, context) => {
    currentData = data;
    currentContext = context;
    languageDraft = null;
    languageQuery = "";
    languageExpanded = false;
    languageDirty = false;
    const available = data.languages?.choices || [];
    const selected = (data.languages?.selected || []).map((code) =>
      available.find(choice => choice.code === code)?.name || names[code] || code);
    const languages = selected.length > 3 ? `${selected.length} languages selected` : selected.join(", ");
    return `<div class="settings-group"><h4>Listening</h4><div class="settings-rows">` +
      microphoneValueRow(data) +
      settings.valueRow({name: "Languages", value: languages || "None",
        detail: data.languages?.unsupported || "", action: "settings-section", actionValue: "languages"}) +
      `</div></div><div class="settings-group"><h4>Sending and sounds</h4><div class="settings-rows">` +
      settings.valueRow({name: "Send word", value: `Say “${data.send?.word || "boom"}” to send a held draft`,
        detail: `“${data.send?.enter_word || "enter boom"}” also presses Enter`, action: "listening-send"}) +
      settings.switchRow({name: "Sounds", value: "A tick when Flow starts and stops listening",
        on: !!data.this_mac?.sounds, action: "listening-sounds"}) +
      settings.switchRow({name: "Pause media", value: "Music and video pause while you talk",
        on: !!data.this_mac?.pause_media, action: "listening-pause-media"}) +
      settings.switchRow({name: "Show the pill", value: "Keep it on screen when you’re not talking",
        on: data.pill?.shown !== false, action: "listening-pill"}) + "</div></div>" + microphonePopover(data, context);
  };
  const languages = (data, context) => {
    if (popover) { popover = ""; stopListening(); }
    currentData = data;
    currentContext = context;
    if (!languageDraft || !languageDirty) languageDraft = [...(data.languages?.selected || [])];
    const fold = (value) => value.toLocaleLowerCase().normalize("NFD").replace(/\p{M}/gu, "");
    const query = fold(languageQuery.trim());
    const choices = [...(data.languages?.choices || [])].sort((a, b) => {
      const ai = languageOrder.indexOf(a.code), bi = languageOrder.indexOf(b.code);
      return (ai < 0 ? languageOrder.length : ai) - (bi < 0 ? languageOrder.length : bi);
    });
    const matches = choices.filter((choice) => !query || fold(choice.name).includes(query));
    const shown = languageExpanded || query ? matches : matches.slice(0, 12);
    return `<button type="button" class="btn btn-secondary sm listening-back" data-act="settings-section" data-value="everyday">Every day</button>` +
      `<label class="listening-search">${context.icon("search", context.C.soft, 16)}<input type="search" data-listening-search` +
      ` aria-label="Search 25 languages" placeholder="Search 25 languages" value="${esc(languageQuery)}"></label>` +
      `<div class="settings-group"><h4>Which languages do you speak?</h4><div class="listening-languages">` +
      (shown.map((choice) => `<label class="listening-language${languageDraft.includes(choice.code) ? " on" : ""}">` +
        `<input type="checkbox" data-settings-change="listening-language" value="${esc(choice.code)}"${languageDraft.includes(choice.code) ? " checked" : ""}>` +
        `<span class="listening-check">${languageDraft.includes(choice.code) ? context.icon("check", "currentColor", 14) : ""}</span>` +
        `<span>${esc(choice.name)}</span><span class="listening-sample">${esc(samples[choice.code] || "")}</span></label>`).join("") ||
        '<p class="note">No languages match this search.</p>') + `</div>` +
      (!languageExpanded && !query && matches.length > 12 ? `<button type="button" class="btn btn-secondary sm listening-more" data-act="listening-languages-more">Show ${matches.length - 12} more ${context.icon("chevron-down", context.C.soft, 14)}</button>` : "") +
      `</div><div class="listening-note">${context.icon("info", context.C.soft, 16)}<span>${esc(data.languages?.unsupported || "")}<br>${esc(data.languages?.note || "")}</span></div>` +
      `<div class="listening-language-actions"><button type="button" class="btn btn-secondary" data-act="listening-languages-all">Choose all ${choices.length}</button>` +
      `<button type="button" class="btn btn-primary" data-act="listening-languages-use"${languageDraft.length ? "" : " disabled"}>Use these ${languageDraft.length}</button></div>`;
  };
  settings.registerSection("everyday", {
    title: "Every day",
    render: everyday,
    actions: {
      "listening-mic-open": (_el, context) => openPopover(context),
      "listening-mic-close": (_el, context) => closePopover(context),
      "listening-mic-select": selectMicrophone,
      "listening-mic-prefer": (_el, context) => {
        const device = preferredDevice(currentData);
        const others = (currentData.mic?.devices || []).map((item) => item.name).filter((name) => name !== device);
        const on = currentData.mic?.order?.[0] === device;
        const ordered = on ? [...others, device] : [device, ...others];
        return context.run(() => context.api("settings/mic-order", {names: ordered}), "Microphone preference saved");
      },
      "listening-send": (_el, context) => {
        sendWord = currentData.send?.word || "boom";
        const presets = currentData.send?.presets || [sendWord];
        settings.modal({title: "Send word", confirmLabel: "Save",
          body: `<label class="listening-field">Word to say<select data-settings-change="listening-send-word" aria-label="Send word">` +
            [...new Set([...presets, sendWord])].map((word) => `<option value="${esc(word)}"${word === sendWord ? " selected" : ""}>${esc(word)}</option>`).join("") +
            `</select></label><p class="note">Each word was tested so it does not fire by accident.</p>`,
          onConfirm: () => context.run(() => context.api("settings/send", {word: sendWord}), "Send word saved")});
      },
      "listening-sounds": (_el, context) => context.run(() => context.api("settings/this-mac",
        {sounds: !currentData.this_mac?.sounds}), "Saved"),
      "listening-pause-media": (_el, context) => context.run(() => context.api("settings/this-mac",
        {pause_media: !currentData.this_mac?.pause_media}), "Saved"),
      "listening-pill": (_el, context) => context.run(() => context.api("settings/this-mac",
        {pill_shown: currentData.pill?.shown === false}), "Saved"),
    },
    changes: {
      "listening-send-word": (element) => { sendWord = element.value; },
    },
  });
  settings.registerSection("microphone", {
    title: "Microphone",
    leave: leaveMicrophone,
    render: (data, context) => {
      currentContext = context;
      if (!microphonePage) {
        microphonePage = true;
        context.run(() => context.api("start/listen", {action: "start"}), "", false);
      }
      return `<button type="button" class="btn btn-secondary sm listening-back" data-act="settings-section" data-value="everyday">Every day</button>` +
        `<div class="listening-mic-page"><h4>Speak to test the selected microphone</h4>${microphoneOptions(data, context)}</div>`;
    },
    actions: {"listening-mic-select": selectMicrophone},
  });
  settings.registerSection("languages", {
    title: "Languages",
    render: languages,
    actions: {
      "listening-languages-more": (_el, context) => { languageExpanded = true; context.redraw(); },
      "listening-languages-all": (_el, context) => {
        const selected = (currentData.languages?.choices || []).map((choice) => choice.code);
        languageDraft = [...selected];
        languageDirty = false;
        return context.run(() => context.api("settings/languages", {selected}), "All 25 saved");
      },
      "listening-languages-use": (_el, context) => {
        if (!languageDraft?.length) return;
        const selected = [...languageDraft];
        languageDirty = false;
        return context.run(() => context.api("settings/languages", {selected}), "Languages saved");
      },
    },
    changes: {
      "listening-language": (element, context) => {
        const selected = new Set(languageDraft || []);
        if (element.checked) selected.add(element.value); else selected.delete(element.value);
        languageDraft = (currentData.languages?.choices || []).map((choice) => choice.code).filter((code) => selected.has(code));
        languageDirty = true;
        context.redraw();
      },
    },
  });
  document.addEventListener("input", (event) => {
    if (!event.target.matches?.("[data-listening-search]")) return;
    languageQuery = event.target.value;
    currentContext?.redraw();
    focusSoon("[data-listening-search]");
  });
  window.addEventListener?.("keydown", (event) => {
    if (!popover) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopImmediatePropagation();
      closePopover();
      return;
    }
    if (event.key !== "Tab") return;
    const dialog = document.querySelector("[data-listening-popover]");
    if (!dialog) return;
    const controls = [...dialog.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])')];
    if (!controls.length) return;
    const first = controls[0], last = controls[controls.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  }, true);
  window.addEventListener?.("click", (event) => {
    if (!popover) return;
    if (event.target.matches?.("[data-listening-overlay]")) {
      event.preventDefault();
      event.stopImmediatePropagation();
      closePopover();
    } else if (event.target.closest?.('[data-act="settings-close"], [data-settings-nav]')) {
      popover = "";
      stopListening();
    }
  }, true);
  const leaveSettings = () => {
    leaveMicrophone();
    if (popover) { popover = ""; stopListening(); }
  };
  window.addEventListener?.("hashchange", () => {
    if (currentContext?.current() !== "settings") leaveSettings();
  });
  window.addEventListener?.("pagehide", leaveSettings);
})();
