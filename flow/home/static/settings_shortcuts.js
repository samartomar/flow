"use strict";
(() => {
  const esc = window.FlowSettings.esc;
  const mac = typeof navigator !== "undefined" && /Mac/i.test(navigator.platform || "");
  const names = mac ? {ctrl: "⌃", alt: "⌥", opt: "⌥", cmd: "⌘", shift: "⇧", win: "⌘", enter: "↩", space: "Space"} :
    {ctrl: "Ctrl", alt: "Alt", shift: "Shift", win: "Win", enter: "Enter", space: "Space"};
  const heldNames = mac ? {ctrl: "⌃ control", alt: "⌥ option", shift: "⇧ shift", win: "⌘ command"} : names;
  const buttons = {mouse3: "Mouse middle button", mouse4: "Mouse side button (back)",
    mouse5: "Mouse side button (forward)", headset_call: "Headset call button"};
  const fixed = [
    ["refine_once", "Start or stop dictation in Notes"], ["ask_once", "Start or stop dictation in Ask"],
    ["paste_last", "Paste last"], ...(mac ? [] : [["rewrite", "Rewrite what landed"]]),
    ["open_notes", "Open notes"], ["send", "Send a held draft"],
  ];
  let recorder = null, shared = null, timer = null, polling = false, sequence = 0, currentData = {};
  const inSettings = () => !shared?.current || shared.current() === "settings";
  const codeKey = (event) => {
    if (event.code === "Space") return "space";
    const match = /^(?:Key([A-Z])|Digit([0-9]))$/.exec(event.code || "");
    return match ? (match[1] || match[2]).toLowerCase() : null;
  };
  const deviceName = () => currentData.recorder?.device_name || recorder?.device_name || "";
  const buttonName = (shortcut) => shortcut === "headset_call" && deviceName() ?
    `${deviceName()} · call button` : buttons[shortcut];
  const shortcutName = (shortcut) => shortcut === "headset_call" && deviceName() ?
    `the call button on ${deviceName()}` : buttons[shortcut] || String(shortcut || "").split("+")
    .map((part) => names[part] || part.toUpperCase()).join(" ");
  const keys = (shortcut) => {
    if (!shortcut) return '<span class="settings-shortcut-none">No key</span>';
    if (buttons[shortcut]) return `<span class="kbd settings-shortcut-button">${esc(buttonName(shortcut))}</span>`;
    return `<span class="keys">${shortcut.toLowerCase().split("+").map((part) =>
      `<span class="kbd">${esc(names[part] || part.toUpperCase())}</span>`).join("")}</span>`;
  };
  const row = (action, name, shortcut, detail = "") =>
    `<div class="settings-value-row settings-shortcut-row ${recorder?.action === action ? "is-recording" : ""}"` +
    ` data-shortcut-row="${esc(action)}"><span class="settings-name">${esc(name)}</span>` +
    `<span class="settings-value">${keys(shortcut)}${detail ? `<span class="settings-detail">${esc(detail)}</span>` : ""}</span>` +
    `<button type="button" class="btn btn-secondary sm" data-act="shortcut-record" ` +
    `aria-label="${shortcut ? "Change" : "Set key for"} ${esc(name)}" data-action="${esc(action)}">${shortcut ? "Change" : "Set key"}</button></div>`;
  const group = (title, rows) => `<section class="settings-group"><h4>${title}</h4>` +
    `<div class="settings-rows">${rows}</div></section>`;
  const shortcutOwner = (shortcut) => {
    const normalize = (value) => String(value || "").toLowerCase().split("+").sort().join("+");
    const target = normalize(shortcut);
    if (!target) return "";
    const matches = (value) => normalize(value) === target;
    const {chord, ask_chord, hotkeys = []} = currentData.shortcuts || {};
    if (matches(chord?.keys || chord?.describe)) return "Dictate";
    if (matches(ask_chord?.keys || ask_chord?.describe)) return "Ask";
    const owner = hotkeys.find(item => matches(item.shortcut || item.override));
    if (owner) return fixed.find(([action]) => owner.action === action)?.[1] || owner.label;
    const style = currentData.writing?.styles?.find(item => matches(currentData.style_shortcuts?.[item.key]));
    return style?.label || style?.name || Object.entries(currentData.transform_names || {})
      .find(([key]) => matches(currentData.style_shortcuts?.[key]))?.[1];
  };
  const warning = (result) => {
    if (result.code === "flow_key") {
      const owner = shortcutOwner(result.shortcut);
      if (owner) return `<strong>${esc(owner)} already uses ${esc(shortcutName(result.shortcut))}.</strong>`;
    }
    if (result.code === "voiceover") return "<strong>VoiceOver uses ⌃ ⌥.</strong> Flow gives these up while VoiceOver runs.";
    if (result.code === "mouse_right") return "<strong>The right button opens menus.</strong> Use a side button, the middle button or a headset button.";
    if (result.code === "mouse_left") return "<strong>The left button clicks and selects.</strong> Use a side button, the middle button or a headset button.";
    if (result.code === "no_modifier") return "<strong>Needs a modifier key.</strong> A letter alone would type.";
    return `<strong>${esc(result.reason || "Flow cannot use that shortcut.")}</strong>`;
  };
  const recorderHtml = () => {
    if (!recorder) return "";
    const label = recorder.action === "dictate" ? "Dictate" : recorder.action === "ask" ? "Ask" :
      fixed.find(([action]) => action === recorder.action)?.[1] ||
      currentData.transform_names?.[recorder.action.slice(6)] || "this style";
    if (recorder.phase === "success") {
      const hold = ["dictate", "ask"].includes(recorder.action);
      return `<div class="recorder ok" role="status" aria-live="polite"><span class="settings-recorder-icon">${shared?.icon("check", shared?.C.soft, 16) || "✓"}</span>` +
        `<span class="say">${esc(label)} is now <strong>${esc(shortcutName(recorder.result.binding))}</strong>. ` +
        `${hold ? `Hold it to ${recorder.action === "ask" ? "ask" : "talk"}.` : "Press it when you need it."}</span>` +
        `<button type="button" class="btn btn-secondary sm" data-act="shortcut-undo">Undo</button></div>`;
    }
    if (recorder.phase === "refused") {
      return `<div class="recorder warn" role="alert"><span class="settings-recorder-icon">${shared?.icon("warning", shared?.C.soft, 16) || "!"}</span>` +
        `<span class="say">${warning(recorder.result)}</span>` +
        `<button type="button" class="btn btn-primary sm" data-act="shortcut-retry">Try again</button></div>`;
    }
    const partial = recorder.mods?.length ? `<span class="say">Holding <span class="keys">${recorder.mods.map((part) =>
      `<span class="kbd lit">${esc(heldNames[part])}</span>`).join("")}</span></span>` : recorder.buttonPrompt ?
      `<span class="say">Hold keys, or press a mouse or headset button <span class="caret"></span></span>` :
      `<span class="say">Hold the keys you want for ${esc(label)} <span class="caret"></span></span>`;
    return `<div class="recorder listening" role="status" aria-live="polite"><span class="settings-recorder-icon">${shared?.icon("keyboard", shared?.C.soft, 16) || "⌨"}</span>` +
      partial + `<button type="button" class="btn btn-secondary sm" data-act="shortcut-cancel">Cancel</button></div>`;
  };
  const render = (data, context) => {
    shared = context;
    currentData = data;
    const shortcuts = data.shortcuts || {};
    const chord = shortcuts.chord || {}, ask = shortcuts.ask_chord || {};
    const holds = row("dictate", "Dictate", chord.keys || chord.describe || "",
      "Hold to talk, tap for hands-free") +
      row("ask", "Ask", ask.keys || ask.describe || "", "Hold to ask");
    const available = new Map((shortcuts.hotkeys || []).map((item) => [item.action, item]));
    const presses = fixed.map(([action, label]) => {
      const item = available.get(action) || {};
      return row(action, label, item.shortcut || item.override || "", item.note);
    }).join("");
    const styleKeys = data.style_shortcuts || {};
    const styles = (data.writing?.styles || []).map((style) =>
      row(`style:${style.key}`, style.label || style.name, styleKeys[style.key] || "")).join("");
    return recorderHtml() + group("Talking", holds) + group("One press", presses) +
      group("Rewrite as a style", styles) + (data.transform_names ? group("Transforms",
        Object.entries(data.transform_names).map(([key,name]) =>
          row(`style:${key}`,name,styleKeys[key] || "")).join("")) : "");
  };
  const redraw = () => shared?.redraw();
  const stop = () => {
    if (timer !== null) clearInterval(timer);
    timer = null;
  };
  const leave = () => {
    sequence++;
    stop();
    recorder = null;
  };
  const cancel = () => {
    leave();
    redraw();
  };
  const listen = () => {
    if (!recorder) return;
    recorder.buttonPrompt = ["mouse_left", "mouse_right"].includes(recorder.result?.code);
    recorder.phase = "listening";
    recorder.result = null;
    recorder.mods = [];
    if (timer === null && typeof setInterval === "function") timer = setInterval(poll, 250);
    redraw();
  };
  const persist = async (shortcut) => {
    if (!recorder) return;
    const current = recorder, serial = ++sequence;
    try {
      const out = await shared.api("settings/recorder", {
        action: current.action, shortcut,
      });
      if (!recorder || recorder !== current || serial !== sequence) return;
      if (out.recorder?.accepted === false) {
        recorder.phase = "refused";
        recorder.result = out.recorder;
        redraw();
        return;
      }
      recorder.phase = "success";
      recorder.result = {accepted: true, binding: out.recorder?.binding || shortcut,
        undo: out.recorder?.undo};
      stop();
      await shared.run(async () => out);
      redraw();
    } catch (error) {
      if (!recorder || recorder !== current || serial !== sequence) return;
      recorder.phase = "refused";
      recorder.result = {accepted: false, code: "invalid", reason: error.message};
      redraw();
    }
  };
  const record = async (shortcut) => {
    if (!recorder || recorder.phase !== "listening") return;
    const current = recorder, serial = ++sequence;
    recorder.phase = "validating";
    try {
      const result = await shared.api("settings/recorder/validate", {
        action: current.action, shortcut, platform: mac ? "darwin" : "win32",
      });
      if (!recorder || recorder !== current || serial !== sequence) return;
      if (!result.accepted) {
        stop();
        recorder.phase = "refused";
        recorder.result = {...result, shortcut};
        redraw();
        return;
      }
      recorder.phase = "listening";
      await persist(result.binding || shortcut);
    } catch (error) {
      if (!recorder || recorder !== current || serial !== sequence) return;
      stop();
      recorder.phase = "refused";
      recorder.result = {accepted: false, code: "invalid", reason: error.message, shortcut};
      redraw();
    }
  };
  const poll = async () => {
    if (polling || !recorder || recorder.phase !== "listening") return;
    if (!inSettings()) { leave(); return; }
    const current = recorder;
    polling = true;
    try {
      const live = await shared.api("settings");
      if (recorder === current && inSettings() && live.recorder?.event) {
        recorder.device_name = live.recorder.device_name || "";
        await record(live.recorder.event);
      }
    } catch (_) {
    } finally {
      polling = false;
    }
  };
  const start = async (element, context) => {
    shared = context;
    stop();
    recorder = {action: element.dataset.action, phase: "listening", result: null, mods: []};
    const current = recorder;
    try { await shared.api("settings"); } catch (_) {}
    if (recorder !== current || recorder.phase !== "listening" || !inSettings()) return;
    listen();
    Promise.resolve().then(() => document.querySelector?.('[data-act="shortcut-cancel"]')?.focus());
  };
  const undo = async (_element, context) => {
    const token = recorder?.result?.undo;
    if (!token) return;
    shared = context;
    await shared.run(async () => {
      const page = await shared.api("settings/recorder", {undo: token});
      if (recorder?.result?.undo === token) cancel();
      return page;
    });
  };
  const modifier = (event) => event.key === "Control" ? "ctrl" :
    ["Alt", "AltGraph"].includes(event.key) ? "alt" : event.key === "Shift" ? "shift" :
      ["Meta", "OS"].includes(event.key) ? "win" : "";
  const capture = (event) => {
    if (!recorder) return;
    if (!inSettings()) { leave(); return; }
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopImmediatePropagation();
      cancel();
      return;
    }
    if (recorder.phase !== "listening") return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (event.repeat) return;
    const mods = ["ctrl", "alt", "shift", "win"].filter((name) =>
      ({ctrl: event.ctrlKey, alt: event.altKey || event.getModifierState?.("AltGraph"),
        shift: event.shiftKey, win: event.metaKey}[name]));
    recorder.mods = mods;
    if (modifier(event)) { redraw(); return; }
    const key = event.key === " " ? "space" : (codeKey(event) || event.key.toLowerCase());
    record([...mods, key].join("+"));
  };
  const release = (event) => {
    if (!recorder || recorder.phase !== "listening") return;
    if (!inSettings()) { leave(); return; }
    event.preventDefault();
    event.stopImmediatePropagation();
    if (modifier(event) && ["dictate", "ask"].includes(recorder.action) && recorder.mods.length >= 2) {
      record(recorder.mods.join("+"));
    } else if (modifier(event)) {
      recorder.mods = [];
      redraw();
    }
  };
  window.addEventListener?.("keydown", capture, true);
  window.addEventListener?.("keyup", release, true);
  window.FlowSettings.registerSection("shortcuts", {
    title: "Shortcuts", render, leave, recording: () => recorder?.phase === "listening",
    actions: {
      "shortcut-record": start,
      "shortcut-cancel": cancel,
      "shortcut-retry": listen,
      "shortcut-undo": undo,
    },
  });
})();
