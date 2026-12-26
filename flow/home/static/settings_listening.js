"use strict";
(() => {
  const settings = window.FlowSettings;
  let currentData = {}, currentContext = null, sendWord = "boom", popover = "";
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
    const db = live ? (strength * 50 - 60).toFixed(1) : "-90";
    return `<span class="meter${live ? " live" : ""}"${live ? " data-meter" : ""} data-meter-db="${db}" aria-label="${live ? "Live microphone level" : "Microphone level"}">` +
      "<i></i>".repeat(9) + "</span>";
  };
  const paintMeters = (root = document) => {
    root?.querySelectorAll?.("[data-meter-db]")?.forEach?.((m) => {
      const db = Number(m.dataset.meterDb ?? -90);
      const norm = Math.max(0, Math.min(1, (db + 60) / 50));
      const n = m.children.length;
      [...m.children].forEach((bar, index) => {
        const shape = .45 + .55 * Math.sin(((index + 1) / (n + 1)) * Math.PI);
        bar.style.height = `${Math.max(3, Math.round(3 + 15 * norm * shape))}px`;
      });
    });
  };
  const microphoneValueRow = (data) => {
    const device = (data.mic?.devices || []).find((item) => item.name === data.mic?.current) || {name: data.mic?.current};
    return `<div class="settings-value-row"><span class="settings-name">Microphone</span>` +
      `<span class="settings-value">${esc(data.mic?.current || "System default")} ${meter(device, true)}` +
      `<span class="settings-detail">${esc(preferred(data))}</span></span>` +
      `<button type="button" class="btn btn-secondary sm" data-act="listening-mic-open" aria-label="Change Microphone">Change</button></div>`;
  };
  const micVolumeRow = (data, compact = false) => {
    const vol = data.mic?.input_volume;
    if (vol == null) {
      if (compact) return "";
      return `<div class="settings-value-row"><span class="settings-name">Input volume</span>` +
        `<span class="settings-value">Managed by device<span class="settings-detail">Adjust gain in system sound settings or on the microphone</span></span></div>`;
    }
    const hint = vol < 55 ? "Low gain — 75–85% gives clearer recordings" : "System microphone input level";
    const slider = `<div class="listening-vol-control">` +
      `<input type="range" min="0" max="100" step="5" value="${esc(String(vol))}"` +
      ` data-settings-change="listening-mic-volume" data-mic-volume-slider` +
      ` aria-label="Microphone input volume">` +
      `<span class="listening-vol-val" data-mic-volume-val>${esc(String(vol))}%</span></div>`;
    if (compact) {
      return `<div class="listening-popover-vol"><span class="listening-vol-label">Input volume</span>${slider}</div>`;
    }
    return `<div class="settings-value-row"><span class="settings-name">Input volume</span>` +
      `<span class="settings-value">${esc(hint)}</span>${slider}</div>`;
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
      `<div>${microphoneOptions(data, context)}</div>${micVolumeRow(data, true)}${device ? `<div class="listening-popover-foot"><button type="button" class="settings-switch"` +
      ` role="switch" aria-checked="${on}" data-act="listening-mic-prefer"><span class="settings-switch-track"></span>` +
      `<span>Prefer AirPods when connected</span></button></div>` : ""}</section></div>`;
  };
  const stopListening = () => {
    if (!currentContext) return;
    currentContext.run(() => currentContext.api("start/listen", {action: "stop"}), "", false);
  };
  const setChromeInert = (on) => {
    for (const id of ["app-header", "sidebar"]) {
      const el = document.getElementById?.(id);
      if (el) el.inert = on;
    }
  };
  const focusSoon = (selector) => Promise.resolve().then(() => document.querySelector(selector)?.focus({preventScroll: true}));
  const closePopover = (context = currentContext, restore = true) => {
    if (!popover) return;
    popover = "";
    setChromeInert(false);
    context?.redraw();
    stopListening();
    if (restore) focusSoon('[data-act="listening-mic-open"]');
  };
  const openPopover = (context) => {
    currentContext = context;
    popover = "microphone";
    setChromeInert(true);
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
  const setMicVolume = (element, context) => {
    const volume = Math.max(0, Math.min(100, Math.round(Number(element.value))));
    syncMicVolumeUi(volume);
    return context.run(async () => {
      const res = await context.api("settings/mic-volume", {volume});
      const actual = res?.volume ?? volume;
      if (currentData.mic) currentData.mic.input_volume = actual;
      syncMicVolumeUi(actual);
      context.toast(`Input volume set to ${actual}%`);
      return null;
    }, "", false);
  };
  const syncMicVolumeUi = (volume) => {
    document.querySelectorAll?.("[data-mic-volume-slider]")?.forEach?.((input) => {
      if (String(input.value) !== String(volume)) input.value = String(volume);
    });
    document.querySelectorAll?.("[data-mic-volume-val]")?.forEach?.((label) => {
      label.textContent = `${volume}%`;
    });
  };
  const everyday = (data, context) => {
    currentData = data;
    currentContext = context;
    Promise.resolve().then(() => paintMeters());
    return `<div class="settings-group"><h4>Listening</h4><div class="settings-rows">` +
      microphoneValueRow(data) +
      micVolumeRow(data) +
      settings.valueRow({name: "Languages", value: data.speech_model?.label || "Not loaded",
        action: "settings-section", actionValue: "languages"}) +
      `</div></div><div class="settings-group"><h4>Sending and sounds</h4><div class="settings-rows">` +
      settings.valueRow({name: "Send word", value: `Say “${data.send?.word || "boom"}” to send a held draft`,
        detail: `“${data.send?.enter_word || "go boom"}” also presses Enter`, action: "listening-send"}) +
      settings.switchRow({name: "Sounds", value: "A tick when Flow starts and stops listening",
        on: !!data.this_mac?.sounds, action: "listening-sounds"}) +
      settings.switchRow({name: "Pause media", value: "Music and video pause while you talk",
        on: !!data.this_mac?.pause_media, action: "listening-pause-media"}) +
      settings.switchRow({name: "Show the pill", value: "Keep it on screen when you’re not talking",
        on: data.pill?.shown !== false, action: "listening-pill"}) + "</div></div>" + microphonePopover(data, context);
  };
  settings.registerSection("everyday", {
    title: "Every day",
    leave: () => leaveSettings(),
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
      "listening-mic-volume": setMicVolume,
    },
  });
  settings.registerSection("microphone", {
    title: "Microphone",
    leave: leaveMicrophone,
    render: (data, context) => {
      currentData = data;
      currentContext = context;
      if (!microphonePage) {
        microphonePage = true;
        context.run(() => context.api("start/listen", {action: "start"}), "", false);
      }
      Promise.resolve().then(() => paintMeters());
      return `<button type="button" class="btn btn-secondary sm listening-back" data-act="settings-section" data-value="everyday">Every day</button>` +
        `<div class="listening-mic-page"><h4>Speak to test the selected microphone</h4>${microphoneOptions(data, context)}` +
        `<div class="settings-rows">${micVolumeRow(data)}</div></div>`;
    },
    actions: {"listening-mic-select": selectMicrophone},
    changes: {"listening-mic-volume": setMicVolume},
  });
  document.addEventListener?.("input", (event) => {
    if (event.target?.matches?.("[data-mic-volume-slider]")) {
      syncMicVolumeUi(event.target.value);
    }
  });
  window.addEventListener?.("keydown", (event) => {
    if (!popover) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation?.();
      event.stopImmediatePropagation?.();
      closePopover();
      return;
    }
    if (event.key !== "Tab") return;
    const dialog = document.querySelector("[data-listening-popover]");
    if (!dialog) return;
    const controls = [...dialog.querySelectorAll('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')].filter((el) => !el.hidden);
    if (!controls.length) return;
    const first = controls[0], last = controls[controls.length - 1];
    if (event.shiftKey && (document.activeElement === first || !dialog.contains(document.activeElement))) {
      event.preventDefault();
      event.stopPropagation?.();
      event.stopImmediatePropagation?.();
      last.focus();
    } else if (!event.shiftKey && (document.activeElement === last || !dialog.contains(document.activeElement))) {
      event.preventDefault();
      event.stopPropagation?.();
      event.stopImmediatePropagation?.();
      first.focus();
    }
  }, true);
  window.addEventListener?.("click", (event) => {
    if (!popover) return;
    if (event.target.matches?.("[data-listening-overlay]")) {
      event.preventDefault();
      event.stopImmediatePropagation();
      closePopover();
    } else if (event.target.closest?.('[data-act="settings-close"], [data-settings-nav]')) {
      popover = "";
      setChromeInert(false);
      stopListening();
    }
  }, true);
  const leaveSettings = () => {
    leaveMicrophone();
    if (popover) { popover = ""; setChromeInert(false); stopListening(); }
  };
  window.addEventListener?.("hashchange", () => {
    if (currentContext?.current() !== "settings") leaveSettings();
  });
  window.addEventListener?.("pagehide", leaveSettings);
})();
