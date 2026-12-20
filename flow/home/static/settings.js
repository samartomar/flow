"use strict";
(() => {
  const assets = Object.freeze({
    everyday: "settings_listening", microphone: "settings_listening", languages: "settings_speech_agent",
    shortcuts: "settings_shortcuts", speech: "settings_speech_agent", agent: "settings_speech_agent",
    mac: "settings_mac_data", data: "settings_mac_data", updates: "settings_mac_data",
  });
  const roots = (context) => [
    ["everyday", "Every day", "settings"], ["shortcuts", "Shortcuts", "keyboard"],
    ["speech", "Speech", "models"], ["agent", "Agents & Models", "terminal"],
    ["mac", context.HERE === "this PC" ? "This PC" : "This Mac", "app"], ["data", "Account & data", "account"],
  ];
  const titles = {microphone: "Microphone", languages: "Languages", updates: "Updates"};
  const sections = {}, loads = {};
  let selected = "everyday", shared = null, opener = null, open = false, layer = null;
  let pendingFocus = "", renderedSection = "";
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
  const root = (name) => ["microphone", "languages"].includes(name) ? "everyday" :
    name === "updates" ? "mac" : name;
  const remember = (context) => {
    if (!open && !opener && typeof document !== "undefined") opener = document.activeElement;
    shared = context;
  };
  const valueRow = ({name, value, detail = "", action = "", actionValue = "", disabled = false}) =>
    `<div class="settings-value-row"><span class="settings-name">${esc(name)}</span>` +
    `<span class="settings-value">${esc(value || "None")}${detail ? `<span class="settings-detail">${esc(detail)}</span>` : ""}</span>` +
    (action ? `<button type="button" class="btn btn-secondary sm" aria-label="Change ${esc(name)}" data-act="${esc(action)}"` +
      `${actionValue ? ` data-value="${esc(actionValue)}"` : ""}${disabled ? " disabled" : ""}>Change</button>` : "") + "</div>";
  const switchRow = ({name, value, on, action, disabled = false}) =>
    `<div class="settings-value-row"><span class="settings-name">${esc(name)}</span>` +
    `<span class="settings-value">${esc(value)}</span><button type="button" class="settings-switch" role="switch"${disabled ? " disabled" : ""}` +
    ` aria-checked="${on ? "true" : "false"}" data-act="${esc(action)}" aria-label="${esc(name)}"><span class="settings-switch-track"></span>` +
    `<span>${on ? "On" : "Off"}</span></button></div>`;
  const fallback = (name, data) => {
    if (name === "everyday") return `<div class="settings-group"><h4>Listening</h4><div class="settings-rows">` +
      valueRow({name: "Microphone", value: data.mic?.current || "System default", action: "settings-section", actionValue: "microphone"}) +
      valueRow({name: "Languages", value: data.speech_model?.label || "Not loaded",
        action: "settings-section", actionValue: "languages"}) + "</div></div>" +
      `<div class="settings-group"><h4>Sending and sounds</h4><div class="settings-rows">` +
      valueRow({name: "Send word", value: data.send?.word ? `Say “${data.send.word}” to send a held draft` : "System default"}) +
      switchRow({name: "Sounds", value: "A tick when Flow starts and stops listening", on: !!data.this_mac?.sounds, action: "sounds"}) +
      switchRow({name: "Pause media", value: "Music and video pause while you talk", on: !!data.this_mac?.pause_media, action: "pause-media"}) + "</div></div>";
    if (name === "microphone") return `<div class="settings-rows">${(data.mic?.devices || []).map((device) =>
      valueRow({name: device.name, value: device.default ? "System default" : "Available"})).join("") ||
      '<p class="note">No microphones found.</p>'}</div>`;
    if (name === "languages") return `<p class="note">${esc(data.speech_model?.label || "Not loaded")}</p>`;
    const rows = {
      shortcuts: [["Dictate hold", data.shortcuts?.chord?.describe || data.shortcuts?.chord?.keys || "Unbound"],
        ["Ask hold", data.shortcuts?.ask_chord?.describe || data.shortcuts?.ask_chord?.keys || "Unbound"]],
      speech: [["Speech model", data.speech_model?.active || "Not loaded"]],
      agent: [["Agent", data.agent?.label || "None"], ["Project", data.projects?.current || "No project"]],
      mac: [["Apps Flow ignores", (data.this_mac?.ignored_apps || []).join(", ") || "None"]],
      data: [["History", data.history?.choice || "Not chosen"], ["Setup report", "Preview before copying"]],
      updates: [["Flow", data.updates?.version || data.version || ""]],
    };
    return `<div class="settings-rows">${(rows[name] || []).map(([label, value]) =>
      valueRow({name: label, value})).join("")}</div>`;
  };
  const ensure = (name) => {
    const asset = assets[name];
    if (!asset) return Promise.resolve(false);
    if (loads[asset]) return loads[asset];
    const script = document.createElement("script");
    script.src = `/${asset}.js`;
    script.dataset.settingsSection = name;
    const style = document.createElement("link");
    style.rel = "stylesheet";
    style.href = `/${asset}.css`;
    style.dataset.settingsSection = name;
    loads[asset] = new Promise((resolve) => {
      script.onload = () => resolve(true);
      script.onerror = () => { delete loads[asset]; resolve(false); };
    });
    document.head.appendChild(script);
    if (!document.querySelector(`link[data-settings-section="${name}"]`)) document.head.appendChild(style);
    return loads[asset];
  };
  const registerSection = (name, definition) => {
    if (!assets[name] || typeof definition?.render !== "function") throw new Error("Invalid Settings section");
    sections[name] = definition;
    Object.entries(definition.actions || {}).forEach(([actionName, handler]) => {
      page.actions[actionName] = handler;
    });
  };
  const renderSection = (name, data, context) =>
    sections[name] ? sections[name].render(data, context) : fallback(name, data || {});
  const layerHtml = (context) => {
    if (!layer) return "";
    return `<div class="settings-modal-scrim" data-settings-modal-overlay><section class="dialog settings-modal" role="alertdialog"` +
      ` aria-modal="true" aria-labelledby="settings-modal-title" data-settings-modal>` +
      `<header><h2 id="settings-modal-title">${esc(layer.title)}</h2>` +
      `<button type="button" class="icon-btn" aria-label="Close confirmation" data-act="settings-modal-close">${context.icon("x", context.C.soft, 16)}</button></header>` +
      `<div class="body settings-modal-body">${layer.body || ""}</div><footer class="settings-modal-actions">` +
      `<button type="button" class="btn btn-secondary" data-act="settings-modal-cancel">${esc(layer.cancelLabel)}</button>` +
      `<button type="button" class="btn ${layer.danger ? "btn-danger btn-destructive solid" : "btn-primary"}" data-act="settings-modal-confirm">${esc(layer.confirmLabel)}</button>` +
      "</footer></section></div>";
  };
  const setChromeInert = (dialogOpen, modalOpen) => {
    const sidebar = document.getElementById?.("sidebar");
    if (sidebar) sidebar.inert = dialogOpen;
    const header = document.getElementById?.("app-header");
    if (header) header.inert = modalOpen;
  };
  const draw = (data, context) => {
    remember(context);
    const first = !open;
    const scrollTop = first || renderedSection !== selected ? 0 : document.querySelector("[data-settings-body]")?.scrollTop || 0;
    renderedSection = selected;
    open = true;
    setChromeInert(true, !!layer);
    const definition = sections[selected];
    const navigation = roots(context);
    const title = definition?.title || titles[selected] || navigation.find(([id]) => id === selected)?.[1] || "Settings";
    const body = renderSection(selected, data, context);
    const html = `<div class="settings-scrim" data-settings-overlay><section class="settings-dialog"` +
      (layer ? ' inert aria-hidden="true"' : ' role="dialog" aria-modal="true"') +
      ` aria-labelledby="settings-title"><nav class="settings-nav" aria-label="Settings sections"><h2>Settings</h2>` +
      navigation.map(([id, label, iconName]) => `<button type="button" class="settings-nav-row ${root(selected) === id ? "on" : ""}"` +
        ` data-act="settings-section" data-value="${id}" data-settings-nav="${id}" ${root(selected) === id ? 'aria-current="page"' : ""}>` +
        `${context.icon(iconName, context.C.soft, 16)}<span>${label}</span></button>`).join("") + "</nav>" +
      `<div class="settings-main"><div class="settings-head"><h3 id="settings-title">${esc(title)}</h3>` +
      `<button type="button" class="icon-btn" aria-label="Close Settings" title="Close  Esc" data-act="settings-close">${context.icon("x", context.C.soft, 16)}</button></div>` +
      `<div class="settings-body" tabindex="0" data-settings-body aria-label="${esc(title)} content">${body}</div></div></section>${layerHtml(context)}</div>`;
    if (!first) Promise.resolve().then(() => {
      const currentBody = document.querySelector("[data-settings-body]");
      if (currentBody) currentBody.scrollTop = scrollTop;
    });
    if (pendingFocus) {
      const target = pendingFocus;
      pendingFocus = "";
      Promise.resolve().then(() => document.querySelector(target)?.focus({preventScroll: true}));
    }
    return html;
  };
  const restore = () => {
    if (open) return;
    const active = document.activeElement;
    if (active?.isConnected && active !== document.body && active.id !== "page" &&
        !active.closest?.(".settings-dialog")) return;
    const target = opener?.isConnected && opener !== document.body && opener.id !== "page" ? opener :
      document.querySelector('[data-route="settings"]');
    target?.focus({preventScroll: true});
    opener = null;
  };
  const scheduleRestore = () => {
    const pageElement = document.getElementById?.("page");
    if (!pageElement || typeof MutationObserver === "undefined") {
      setTimeout(restore, 0);
      return;
    }
    const observer = new MutationObserver(() => {
      if (!pageElement.querySelector(".today-page")) return;
      observer.disconnect();
      setTimeout(restore, 0);
    });
    const navObserver = new MutationObserver(() => setTimeout(restore, 0));
    const nav = document.getElementById("settings-nav");
    if (nav) navObserver.observe(nav, {childList: true, subtree: true});
    observer.observe(pageElement, {childList: true, subtree: true});
    setTimeout(restore, 500);
    setTimeout(() => { observer.disconnect(); navObserver.disconnect(); }, 5000);
  };
  const teardown = () => {
    if (!open && !layer) return;
    sections[selected]?.leave?.();
    open = false;
    layer = null;
    renderedSection = "";
    pendingFocus = "";
    setChromeInert(false, false);
  };
  const close = (context = shared) => {
    if (context === null) { teardown(); return; }
    if (layer) { page.actions["settings-modal-cancel"](null, context); return; }
    sections[selected]?.leave?.();
    open = false;
    setChromeInert(false, false);
    if (context) context.location.hash = "#/home";
    scheduleRestore();
  };
  const select = (name, context = shared, focus = false, refresh = true) => {
    if (!assets[name]) return false;
    if (selected !== name) sections[selected]?.leave?.();
    selected = name;
    layer = null;
    if (focus) pendingFocus = `[data-settings-nav="${root(name)}"]`;
    if (refresh) {
      // show() reads the section from the URL, including on entry from a deep link.
      window.history?.replaceState(null, "", "#/settings/" + name);
      context?.show();
    }
    return true;
  };
  const modal = ({title, body = "", confirmLabel = "Save", cancelLabel = "Cancel", onConfirm, onCancel, danger = false}) => {
    const openerAction = document.activeElement?.dataset?.act;
    layer = {title, body, confirmLabel, cancelLabel, onConfirm, onCancel, danger, openerAction};
    pendingFocus = '[data-act="settings-modal-cancel"]';
    shared?.redraw();
  };
  const confirm = (options) => modal({confirmLabel: "Confirm", danger: true, ...options});
  const toast = (message, error = false) => shared?.toast(message, error);
  const action = (name, actionName, element, context) => {
    const handler = sections[name]?.actions?.[actionName];
    if (typeof handler !== "function") return false;
    handler(element, context);
    return true;
  };
  const page = {
    load: async (context) => {
      remember(context);
      await ensure(selected);
      if (selected === "data") await context.profile?.refresh();
      return context.api("settings");
    },
    render: draw,
    unmount: teardown,
    actions: {
      "settings-close": (_el, context) => close(context),
      "settings-section": (el, context) => select(el.dataset.value, context),
      "settings-modal-close": (_el, context) => close(context),
      "settings-modal-cancel": (_el, context) => {
        if (layer?.openerAction) pendingFocus = `[data-act="${layer.openerAction}"]`;
        const cancel = layer?.onCancel;
        layer = null;
        context.redraw();
        cancel?.();
      },
      "settings-modal-confirm": (_el, context) => {
        const accept = layer?.onConfirm;
        const dialog = document.querySelector("[data-settings-modal]");
        const choices = Array.from(dialog?.querySelectorAll("input[name=choice]:checked") || [],
          input => input.value);
        layer = null;
        context.redraw();
        accept?.(choices);
      },
    },
  };
  const focusables = (container) => [...container.querySelectorAll(
    'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])')]
    .filter((el) => !el.hidden);
  document.addEventListener("keydown", (event) => {
    if (!open && event.key === "," && (event.ctrlKey || event.metaKey)) opener = document.activeElement;
    if (!open || shared?.current?.() !== "settings") return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopImmediatePropagation();
      close();
      return;
    }
    const nav = event.target.closest?.("[data-settings-nav]");
    if (nav && ["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      const navigation = roots(shared);
      const index = navigation.findIndex(([id]) => id === nav.dataset.settingsNav);
      const next = event.key === "Home" ? 0 : event.key === "End" ? navigation.length - 1 :
        (index + (event.key === "ArrowDown" ? 1 : -1) + navigation.length) % navigation.length;
      select(navigation[next][0], shared, true);
      return;
    }
    if (event.key !== "Tab") return;
    const dialog = document.querySelector(layer ? "[data-settings-modal]" : ".settings-dialog");
    if (!dialog) return;
    const controls = focusables(dialog);
    if (!controls.length) return;
    const first = controls[0], last = controls[controls.length - 1];
    if (event.shiftKey && (document.activeElement === first || !dialog.contains(document.activeElement))) {
      event.preventDefault();
      event.stopPropagation?.();
      last.focus();
    } else if (!event.shiftKey && (document.activeElement === last || !dialog.contains(document.activeElement))) {
      event.preventDefault();
      event.stopPropagation?.();
      first.focus();
    }
  }, true);
  document.addEventListener("click", (event) => {
    if (!open && event.target.closest?.('[data-route="settings"]')) opener = event.target.closest('[data-route="settings"]');
    if (!open) return;
    if (event.target.matches?.("[data-settings-modal-overlay]")) {
      event.preventDefault();
      event.stopImmediatePropagation();
      page.actions["settings-modal-cancel"](null, shared);
    } else if (event.target.matches?.("[data-settings-overlay]")) {
      event.preventDefault();
      event.stopImmediatePropagation();
      close();
    }
  }, true);
  document.addEventListener("change", (event) => {
    const element = event.target.closest?.("[data-settings-change]");
    const handler = element && sections[selected]?.changes?.[element.dataset.settingsChange];
    if (typeof handler === "function") {
      event.preventDefault();
      handler(element, shared);
    }
  });
  if (typeof window !== "undefined") {
    window.addEventListener?.("hashchange", () => {
      if (shared?.current && shared.current() !== "settings") teardown();
    });
    window.addEventListener?.("pagehide", teardown);
  }
  const isRecording = () => !!sections.shortcuts?.recording?.();
  window.FlowSettings = Object.freeze({registerSection, ensure, render: renderSection, action, select, esc,
    valueRow, switchRow, modal, confirm, toast, close, isRecording});
  window.FlowPages.register("settings", page);
})();
