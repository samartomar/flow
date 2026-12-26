"use strict";

(() => {
  const LABELS = ["Welcome", "Permissions", "Keys", "Microphone", "Style", "Practice", "History"];
  const STEPS = ["welcome", "permissions", "keys", "mic", "style", "practice", "history"];
  const CAPTURE_STEPS = {"1-welcome": 0, "2-permissions-asking": 1, "3-permissions-not-in-list": 1,
    "4-permissions-done": 1, "5-keys-waiting": 2, "6-keys-lit": 2, "7-mic-heard": 3,
    "8-mic-busy": 3, "9-mic-silent": 3, "10b-style": 4,
    "11-practice-empty": 5, "12-practice-landed": 5, "13-practice-refined": 5,
    "14-history": 6, "15-done": 7};
  const MAC = /Mac/.test(navigator.platform || navigator.userAgent || "");
  const state = {step: null, style: "prompt", keysLit: false, presses: new Set(),
    access: null, accessHelp: false, mic: "", practice: "",
    history: null, data: null, context: null, busy: false, capture: null};

  const esc = (value) => state.context.esc(value == null ? "" : value);
  const icon = (name, cls = "") => `<span class="fr-icon ${cls}" aria-hidden="true">${state.context.icon(name, "currentColor", 16)}</span>`;
  const accessAll = (access) => Boolean(access) && ["mic", "listen", "ax"].every((key) => access[key] === "on");
  const targetName = (target) => /terminal|wt\.exe|windowsterminal/i.test(target || "") ? "Terminal" : (target || "your apps");
  const applyCaptureData = (name, data) => {
    data.mic.listen.state = ["heard", "busy"].includes(state.mic) ? "listening" : "idle";
    data.mic.listen.level_db = state.mic === "heard" ? -25 : -90;
    data.mic.listen.heard = state.mic === "heard";
    if (name === "10b-style") {
      data.writing.sample = "so the release is slipping to thursday because uh the decode bug isn’t fixed yet, can you let the team know";
      const results = {Prompt: "Tell the team the release moves to Thursday: the decode bug isn’t fixed yet.",
        Email: "Hi team, the release is moving to Thursday because the decode bug isn’t fixed yet.",
        "Chat message": "heads up: release slips to Thursday, decode bug isn’t fixed yet",
        "Tidy up": "The release is slipping to Thursday because the decode bug isn’t fixed yet."};
      data.writing.styles.forEach((item) => { if (results[item.label]) item.result = results[item.label]; });
    }
  };
  const keyPart = (part) => {
    const names = MAC ? {ctrl: "⌃ control", cmd: "⌘ command", opt: "⌥ option", alt: "⌥ option", shift: "⇧ shift", win: "⌘ command"}
      : {ctrl: "Ctrl", win: "Windows", alt: "Alt", shift: "Shift"};
    return names[part] || part;
  };
  const keycaps = (chord, lit = false, big = false) => (chord || "").split("+").filter(Boolean).map((part) =>
    `<span class="kbd ${lit || state.presses.has(part) ? "lit" : ""}">${esc(big ? keyPart(part) : keyPart(part).split(" ")[0])}</span>`).join("");
  const meter = (count, live, cls = "") => `<span class="meter ${live ? "live" : ""} ${cls}" ${state.mic ? "data-static-meter" : "data-meter"} aria-hidden="true">${"<i></i>".repeat(count)}</span>`;
  const lastFailure = (step) => {
    const last = state.data.first_run?.last;
    if (!last || last.step !== step || last.outcome !== "failed") return "";
    const messages = {permission_off: "A permission is still off. Open it above, then check again.",
      key_mismatch: "Those are not your talk keys. Hold the keys shown above.",
      mic_gone: "No microphone was found. Connect one, then try again.",
      mic_busy: "This microphone is busy in another app. Close that call or pick another mic.",
      mic_open_failed: "This microphone did not open. Pick another one or reconnect it.",
      mic_silent: "Nothing heard from this mic. Is it muted? Try speaking closer, or pick another one.",
      practice_not_landed: "The practice words did not land. Try the practice box again.",
      practice_refine_failed: "The practice prompt could not be refined. Try again."};
    return `<p class="fr-warning" role="status">${esc(messages[last.failure] || last.failure)}</p>`;
  };

  function heading(title, lede = "") {
    return `<div class="fr-heading"><h1>${esc(title)}</h1>${lede ? `<p class="lede">${esc(lede)}</p>` : ""}</div>`;
  }

  function welcome(data) {
    const modes = [["mic", "Dictate", "Talk, and your words land where you were typing."],
      ["note", "Notes", "Type or dictate. Notes save automatically."],
      ["ask", "Ask", "Type or dictate a draft. Click Send to ask."]];
    return `${heading("Talk, and Flow writes it")}<div class="modes">${modes.map(([glyph, name, copy]) =>
      `<div class="mode"><span class="g ${glyph}">${icon(glyph)}</span><b>${name}</b><p>${copy}</p></div>`).join("")}</div>
      <label class="fr-name">What should Flow call you?
        <input class="input" id="fr-name" maxlength="60" autocomplete="given-name" placeholder="First name (optional)" value="${esc(data.display_name || "")}">
      </label>
      <div class="hint">${icon("shield")}<span>Your voice is turned into text on ${state.context.HERE}. No account.</span></div>`;
  }

  function permissions() {
    if (!MAC && !state.access) return `${heading("Microphone access", "Allow desktop apps to access your microphone in Windows Settings. You’ll test it after the talk keys.")}
      <button type="button" class="btn" data-act="fr-access" data-value="windows-microphone">Open microphone settings</button>`;
    const access = state.access || state.data.mac_access || {};
    const rows = [["mic", "Microphone", "To hear you"], ["listen", "Input Monitoring", "To notice when you hold the keys"],
      ["ax", "Accessibility", "To paste where you were typing"]];
    return `${heading("Three switches on this Mac", "Each one ticks as you turn it on.")}<div class="perms">${rows.map(([key, name, why]) => {
      const on = access[key] === "on";
      const waiting = key === "ax" && state.accessHelp ? "Off" : "Waiting for you in System Settings…";
      const missing = key === "ax" && state.accessHelp;
      return `<div class="perm ${on ? "done" : missing ? "missing" : "wait"}" data-permission="${key}"><span class="tick">${on ? icon("check") : missing ? "" : icon("working")}</span><div><b>${name}</b><span class="s">${why}</span></div>${on ? `<span class="ok">${icon("check")}On</span>` : `<span class="t-caption">${waiting}</span>`}</div>`;
    }).join("")}</div>
      ${state.accessHelp ? `<div class="fr-help">${icon("info")}<div><b>Flow isn’t in the list?</b> Click + under the list and choose Flow in Applications. Then quit and reopen Flow. <button type="button" class="btn sm" data-act="fr-access" data-value="relaunch">Reopen Flow</button></div></div>` : ""}${lastFailure("permissions")}`;
  }

  function keys() {
    const chord = state.data.keys?.dictate || "";
    return `${heading("Your talk keys")}<div class="bigkeys">${chord ? keycaps(chord, state.keysLit, true) : "<b>the pill</b>"}</div>
      ${state.keysLit ? `<div class="ok fr-centre">${icon("check")} That’s your talk hold. It works in any app.</div>`
        : `<p class="lede fr-centre">${chord ? `Hold ${chord.split("+").length === 2 ? "both" : "these"} keys now.` : "Hold the pill now."}</p>`}
      ${lastFailure("keys")}<div class="answer">
        <span class="t-caption fr-tap">Tap ${chord ? "the same keys" : "the pill"} for hands-free. Say “${esc(state.data.send?.word)}” to paste.</span>
        <button type="button" class="btn sm" data-act="fr-other-keys">Use other keys</button></div>`;
  }

  function mic() {
    const m = state.data.mic, listen = m.listen;
    const heard = state.mic === "heard" || (!state.mic && listen.heard);
    const busy = state.mic === "busy" || (!state.mic && /busy|in use|another app/i.test(listen.error || ""));
    const silent = state.mic === "silent" || (!state.mic && state.data.first_run.last?.step === "mic" && state.data.first_run.last?.failure === "mic_silent");
    const none = (!m.devices.length && !m.current) || state.data.first_run.last?.failure === "mic_gone";
    let devices = m.devices.length ? m.devices.map((device) => ({name: device.name, value: device.name,
      detail: device.default ? "System default" : "Connected"})) : [{name: m.current || `${MAC ? "macOS" : "Windows"} default`, value: "", detail: "System default"}];
    if (state.mic) devices = [{name: "MacBook Pro Microphone", value: "", detail: "Built in"},
      {name: "AirPods Pro", value: "AirPods Pro", detail: busy ? "In use by Zoom" : "Not connected", busy}];
    const chosen = state.mic ? "" : (m.chosen || "");
    return `${heading("Say something", "Speak as you normally would. The bars show what Flow hears.")}<div class="mics" role="radiogroup" aria-label="Microphone">${devices.map((device) => {
      const on = device.value === chosen;
      return `<label class="opt ${on ? "on" : ""}"><input type="radio" name="fr-mic" value="${esc(device.value)}" data-fr-mic ${on ? "checked" : ""}><span class="fr-radio">${on ? icon("check") : ""}</span><span class="grow">${esc(device.name)}<span class="s">${esc(device.detail)}</span></span>${device.busy ? `<span class="tag needs-you">${icon("warning")} Busy</span>` : on ? meter(9, !silent && (listen.state === "listening" || heard), silent ? "silent" : "") : ""}</label>`;
    }).join("")}</div>
      ${heard ? `<div class="bigmeter">${meter(15, true)}</div><div class="ok fr-centre">${icon("check")} Flow can hear you.</div>` : ""}
      ${busy ? `<div class="bad">${icon("warning")}<div>${state.mic ? "<b>AirPods are busy.</b> Zoom has them. Close the call, or keep the built-in mic." : "<b>This microphone is busy.</b> Close the other app or choose another mic."}</div></div>` : ""}
      ${silent ? `<div class="bad">${icon("mic-off")}<div><b>Nothing heard from this mic.</b> Is it muted? Try speaking closer, or pick another one.</div></div>` : ""}
      ${none ? '<p class="fr-warning">No microphone found. Connect one and try again.</p>' : lastFailure("mic")}`;
  }

  const styleChoices = writing => [
    ...(writing.local_styles || []).map(item => ({...item, result: "On device"})),
    ...writing.styles,
  ];

  function style() {
    const writing = state.data.writing, target = targetName(state.data.target_app);
    return `${heading("Choose a writing style")}<div class="said-fr"><span class="t-caption">You said, once</span>${esc(writing.sample)}</div>
      <div class="t-caption fr-style-question">Which style should Flow use in ${esc(target)}?</div><div class="choice four">${styleChoices(writing).map((item) =>
        `<button type="button" class="c ${state.style === item.key ? "on" : ""}" data-act="fr-style" data-key="${esc(item.key)}" aria-pressed="${state.style === item.key}"><b>${esc(item.label)}</b><p>${esc(item.result)}</p></button>`).join("")}</div>
      <div class="hint">${icon("refine")}<span>${writing.local_styles?.length ? "Clean and Verbatim stay on this Mac. Other styles send dictation to your agent." : "Change your default or set a style for each app in Writing styles."}</span></div>`;
  }

  function practiceRefined() {
    return (state.data.writing?.local_styles?.some(item => item.key === state.style)
      && state.data.practice.state === "done") || state.practice === "refined" || state.data.first_run.last?.step === "practice" && state.data.first_run.last?.outcome === "passed";
  }

  function practice() {
    const landed = Boolean(state.practice) || state.data.practice.state === "done";
    const refined = practiceRefined();
    const text = state.practice === "landed" ? "can you add a test for the hold that breaks when a third key comes in"
      : state.practice === "refined" ? "Add a test for the hold that breaks when a third key is pressed."
        : state.data.practice.fixed || "";
    return `${heading("Practice a prompt")}<div class="practice" id="fr-practice" role="textbox" aria-label="Agent prompt practice" aria-readonly="true" tabindex="0" data-act="fr-practice-start"><span class="p">~/practice</span> $ claude<br><br>&gt; <span class="landed">${esc(text)}</span><span class="c"></span></div>
      ${refined ? `<div class="ok">${icon("check")} ${state.data.writing?.local_styles?.some(item => item.key === state.style) ? "It landed on this Mac." : "Rewritten in your selected style."}</div>`
        : landed ? `<div class="ok">${icon("check")} It landed.</div><div class="hint">${icon("refine")}<span>Click <b>Rewrite</b> to try your selected style.</span></div>${state.practice ? "" : '<button type="button" class="btn sm fr-refine" data-act="fr-refine">Rewrite</button>'}`
          : `<div class="hint">${icon("mic")}<span>Click the box, speak your prompt, then pause. This is a practice box.</span></div>`}
      ${state.data.practice.error ? `<p class="fr-warning">${esc(state.data.practice.error)}</p>` : lastFailure("practice")}`;
  }

  function history() {
    const choice = (value, title, copy) => `<button type="button" class="c ${state.history === value ? "on" : ""}" data-act="fr-history" data-value="${value}" aria-pressed="${state.history === value}"><b>${title}</b><p>${copy}</p></button>`;
    return `${heading("Keep what you say?")}<div class="choice">${choice("keep", `Keep ${state.data.history.days || 30} days`, `Find and paste text again. Playback keeps audio on ${state.context.HERE} for 7 days for replay and local auto-training. Change it in Settings.`)}${choice("off", "Don’t keep", "Dictations stay out of History. Paste last still works until you quit.")}</div>
      <div class="hint">${icon("shield")}<span>Either way, your voice never leaves ${state.context.HERE}.</span></div>`;
  }

  function human(bytes) {
    if (!Number.isFinite(bytes)) return "";
    const units = ["B", "KB", "MB", "GB"];
    let value = bytes, index = 0;
    while (value >= 1000 && index < units.length - 1) { value /= 1000; index += 1; }
    return `${value >= 10 || index === 0 ? Math.round(value) : value.toFixed(1)} ${units[index]}`;
  }

  function modelLine(tier, role) {
    const download = tier.download;
    if (tier.installed) return `<p class="ok">${icon("check")} ${esc(tier.name)} is on ${state.context.HERE}${role ? `, ${role}` : ""}.</p>`;
    if (!download) return `<button type="button" class="btn sm" data-act="fr-models" data-value="download">${icon("download")}Download ${esc(tier.name)}</button>`;
    const percent = download.total ? Math.min(100, Math.round(download.done / download.total * 100)) : 0;
    const labels = {keep_going: "Keep going", pause: "Pause", resume: "Resume"};
    const values = {keep_going: "keep", pause: "pause", resume: "resume"};
    return `<div class="fr-download"><div class="fr-download-line"><span class="grow">${esc(tier.name)}</span><span class="t-caption">${download.total ? `${human(download.done)} of ${human(download.total)}` : "starting"}</span></div>
      <div class="progress ${percent ? "" : "busy"}"><div data-w="${percent}"></div></div>
      ${download.slow ? `<p class="fr-warning">This download is slow${download.projected_seconds ? ` — about ${Math.ceil(download.projected_seconds / 60)} more minutes at this rate` : " — no bytes have arrived yet"}. You have a way on.</p>` : ""}
      ${download.state === "paused" ? '<p class="t-caption">Paused. Resume continues where it stopped.</p>' : ""}<div class="fr-download-actions">${(download.actions || []).map((action) =>
        `<button type="button" class="btn sm" data-act="fr-models" data-value="${values[action]}" data-name="${esc(tier.name)}">${labels[action]}</button>`).join("")}</div></div>`;
  }

  function modelProgress(model) {
    const failure = model.switch?.state === "failed" || ["failed", "cancelled"].includes(model.final.download?.state);
    return failure
      ? `<p class="fr-warning">${esc(model.switch?.reason || model.final.download?.error || "The model didn’t finish downloading.")} Check your connection and retry.</p>
         <button type="button" class="btn sm" data-act="fr-models" data-value="download">Retry</button>`
      : model.loading ? '<p role="status">Loading the speech model…</p>'
      : modelLine(model.final, "writes the words that get pasted and draws the live preview");
  }

  function done() {
    const model = state.data.model;
    const title = model.single && !model.ready ? "Set up your speech model" : "You’re set";
    return `${heading(title)}<div class="hint">${icon("terminal")}<span>Open your terminal or editor and click where you’d type.</span></div>
      <div class="hint">${icon("mic")}<span>Hold <span class="keys">${keycaps(state.data.keys?.dictate || "")}</span> and talk. Let go, and the words land.</span></div>
      <div class="hint">${icon("voice")}<span>The pill sits at the bottom of your screen. Point at it to choose Dictate, Notes or Ask.</span></div>
      <div class="hint">${icon("warning")}<span>If something stops working, the menu-bar icon changes and its first row says how to fix it.</span></div>
      ${model.ready ? "" : `<section class="fr-model-card"><h2>Your speech model</h2>${modelProgress(model)}</section>`}`;
  }

  function primary() {
    const d = state.data;
    if (state.step === 0) return {label: "Set it up · 2 minutes", action: "fr-next"};
    if (state.step === 1) {
      if (!MAC || accessAll(state.access || d.mac_access)) return {label: "Continue", action: "fr-next"};
      const access = state.access || d.mac_access || {};
      if (access.mic !== "on") return {label: "Allow Microphone", action: "fr-access", value: "mic"};
      const key = access.listen !== "on" ? "listen" : "ax";
      return {label: key === "listen" ? "Open Input Monitoring" : "Open Accessibility", action: "fr-access", value: key};
    }
    if (state.step === 2) return state.keysLit ? {label: "Continue", action: "fr-next"} : null;
    if (state.step === 3) {
      const failure = d.first_run.last?.step === "mic" ? d.first_run.last.failure : "";
      const busy = state.mic === "busy" || (!state.mic && /busy|in use|another app/i.test(d.mic.listen.error || ""));
      const retry = state.mic === "silent" || ["mic_silent", "mic_gone"].includes(failure)
        || (!d.mic.devices.length && !d.mic.current);
      if (state.mic === "busy") return {label: "Continue with the built-in mic", action: "fr-next"};
      if (busy) return d.mic.chosen ? {label: "Use the system default mic", action: "fr-next"} : {label: "Try again", action: "fr-listen"};
      if (retry) return {label: "Try again", action: "fr-listen"};
      return {label: d.mic.listen.heard || state.mic === "heard" ? "Continue" : "I spoke — check the mic", action: "fr-next"};
    }
    if (state.step === 4) {
      const selected = styleChoices(d.writing).find((item) => item.key === state.style);
      return {label: `Use ${selected?.label || "Prompt"} in ${targetName(d.target_app)}`, action: "fr-next"};
    }
    if (state.step === 5) return {label: practiceRefined() ? "Continue" : "Skip practice", action: practiceRefined() ? "fr-next" : "fr-skip-practice"};
    if (state.step === 6) return state.history ? {label: state.history === "keep" ? `Keep ${d.history.days || 30} days` : "Don’t keep", action: "fr-next"} : null;
    return {label: "Start using Flow", action: "fr-next"};
  }

  function render(data, context) {
    if (state.capture) applyCaptureData(state.capture, data);
    state.data = data;
    state.context = context;
    if (state.step === null) {
      const current = data.first_run?.current || "welcome";
      state.step = current === "done" ? 7 : Math.max(0, STEPS.indexOf(current));
      state.style = data.writing?.default || data.writing?.selected || "prompt";
    }
    const views = [welcome, permissions, keys, mic, style, practice, history, done];
    const progress = data.model?.single && !data.model.ready && state.step < STEPS.length
      ? `<section class="fr-model-card">${modelProgress(data.model)}</section>` : "";
    const body = views[state.step](data) + progress;
    const action = primary();
    return `<div class="fr"><header class="frtop">${MAC ? '<div class="lights" aria-hidden="true"><i></i><i></i><i></i></div>' : ""}<div class="brand"><span class="mark">${icon("voice")}</span>Flow</div><nav class="steps" aria-label="First-run progress">${LABELS.map((label, index) =>
      `<span class="${index < state.step ? "done" : index === state.step ? "on" : ""}" ${index === state.step ? 'aria-current="step"' : ""}>${index < state.step ? icon("check") : ""}${label}</span>`).join("")}</nav>
      ${state.step < 7 ? '<button type="button" class="btn sm skip" data-act="fr-skip">Skip setup</button>' : ""}</header>
      <main class="frmain"><section class="frcard fr-body">${body}<footer class="frfoot">${state.step > 0 && state.step < 7 ? '<button type="button" class="btn" data-act="fr-back">Back</button>' : "<span></span>"}
      ${action ? `<button type="button" class="btn btn-primary" data-act="${action.action}" ${action.value ? `data-value="${action.value}"` : ""}>${esc(action.label)}</button>` : ""}</footer></section></main><div></div></div>`;
  }

  async function request(path, body) {
    state.capture = null;
    const out = await state.context.api(path, body);
    state.data = out;
    await state.context.run(() => Promise.resolve(out));
    return out;
  }

  async function sendStep(body) {
    try {
      const out = await request("start/step", body);
      return out.first_run.last;
    } catch (error) { state.context.toast(error.message, true); return null; }
  }

  async function goStep(next) {
    state.capture = null;
    const target = Math.max(0, Math.min(7, next));
    // request() redraws immediately. Keep the old step visible while changing
    // the listener so the next step never offers a button that busy ignores.
    try {
      if (state.step === 3 && target !== 3) await state.context.api("start/listen", {action: "stop"});
      if (target === 3) await state.context.api("start/listen", {action: "start"});
    } catch (error) { state.context.toast(error.message, true); return; }
    state.step = target;
    state.keysLit = false;
    state.presses.clear();
    state.mic = "";
    state.practice = "";
    try {
      await state.context.show(true);
    } catch (error) { state.context.toast(error.message, true); }
  }

  async function advance() {
    if (state.busy) return;
    state.busy = true;
    try {
      if (state.step === 7) { await runFinish(false); return; }
      if (state.step === 0) {
        if ((await sendStep({step: "welcome", action: "continue", display_name: document.getElementById("fr-name")?.value || ""}))?.outcome === "passed") await goStep(1);
      } else if (state.step === 1) {
        const last = await sendStep({step: "permissions", action: "verify"});
        if (last?.outcome === "passed") await goStep(2);
        else if (last) { state.accessHelp = true; state.context.redraw(); }
      } else if (state.step === 2) {
        await goStep(3);
      } else if (state.step === 3) {
        const busy = /busy|in use|another app/i.test(state.data.mic.listen.error || "");
        if (busy && state.data.mic.chosen) {
          await request("start/mic", {name: null});
          await request("start/listen", {action: "start"});
          return;
        }
        if ((await sendStep({step: "mic", action: "verify"}))?.outcome === "passed") await goStep(4);
      } else if (state.step === 4) {
        const body = {step: "style", action: "choose", key: state.style};
        if (state.data.target_app) body.app = state.data.target_app;
        if ((await sendStep(body))?.outcome === "passed") await goStep(5);
      } else if (state.step === 5 && practiceRefined()) {
        await goStep(6);
      } else if (state.step === 6) {
        if (!state.history) return;
        if ((await sendStep({step: "history", action: "choose", choice: state.history}))?.outcome === "passed") await goStep(7);
      }
    } finally { state.busy = false; }
  }

  async function runFinish(skipped) {
    try {
      if (state.step === 3) await state.context.api("start/listen", {action: "stop"}).catch(() => {});
      await request("start/done", {skipped});
      state.step = null;
      state.context.location.hash = "#/home";
    } catch (error) { state.context.toast(error.message, true); }
  }
  async function finish(skipped) {
    if (state.busy) return;
    state.busy = true;
    try { await runFinish(skipped); }
    finally { state.busy = false; }
  }

  async function startPractice() {
    if (state.step !== 5 || state.data.practice.state === "done" || ["listening", "decoding", "refining"].includes(state.data.practice.state)) return;
    try {
      await state.context.api("dictate/chain", {action: "start", practice: true});
      await request("start");
    } catch (error) { state.context.toast(error.message, true); }
  }

  async function refinePractice() {
    if ((await sendStep({step: "practice", action: "land"}))?.outcome !== "landed") return;
    const last = await sendStep({step: "practice", action: "refine", key: state.style});
    if (last?.outcome === "passed") state.context.redraw();
  }

  const actions = {
    "fr-next": () => advance(),
    "fr-back": async () => {
      if (state.busy) return;
      state.busy = true;
      try { await goStep(state.step - 1); }
      finally { state.busy = false; }
    },
    "fr-skip": () => finish(true),
    "fr-skip-practice": async () => {
      if (state.busy) return;
      state.busy = true;
      try {
        if ((await sendStep({step: "practice", action: "skip"}))?.outcome === "skipped") await goStep(6);
      } finally { state.busy = false; }
    },
    "fr-other-keys": () => { state.context.location.hash = "#/settings"; },
    "fr-access-help": () => { state.accessHelp = true; state.context.redraw(); },
    "fr-access": async (element) => {
      try { await request("start/access", {which: element.dataset.value}); }
      catch (error) { state.context.toast(error.message, true); }
    },
    "fr-style": (element) => { state.style = element.dataset.key; state.context.redraw(); },
    "fr-history": (element) => { state.history = element.dataset.value; state.context.redraw(); },
    "fr-listen": async () => {
      state.mic = "";
      try { await request("start/listen", {action: "start"}); }
      catch (error) { state.context.toast(error.message, true); }
    },
    "fr-practice-start": () => startPractice(),
    "fr-refine": () => refinePractice(),
    "fr-models": async (element) => {
      try { await request("start/models", {action: element.dataset.value, name: element.dataset.name || state.data.model.final.name}); }
      catch (error) { state.context.toast(error.message, true); }
    },
  };

  document.addEventListener("change", (event) => {
    const element = event.target;
    if (element.matches?.("[data-fr-mic]")) {
      request("start/mic", {name: element.value || null}).catch((error) => state.context.toast(error.message, true));
    }
  });

  const codeKey = (event) => {
    if (event.code === "Space") return "space";
    const match = /^(?:Key([A-Z])|Digit([0-9]))$/.exec(event.code || "");
    return match ? (match[1] || match[2]).toLowerCase() : null;
  };
  const keyEvent = (event) => {
    const mods = [];
    if (event.ctrlKey) mods.push("ctrl");
    if (event.altKey) mods.push("alt");
    if (event.shiftKey) mods.push("shift");
    if (event.metaKey) mods.push(MAC ? "cmd" : "win");
    const modifier = ["Control", "Alt", "Shift", "Meta", "OS"].includes(event.key);
    const key = ({ " ": "space", Spacebar: "space", Enter: "enter", Escape: "esc", "\\": "backslash" })[event.key]
      || codeKey(event) || event.key.toLowerCase();
    if (!modifier) mods.push(key);
    return {mods, modifier};
  };
  document.addEventListener("keydown", (event) => {
    if (state.step !== 2 || state.keysLit || !document.body?.classList.contains("first") || !state.data?.keys?.dictate) return;
    const captured = keyEvent(event);
    state.presses = new Set(captured.mods);
    const shortcut = captured.mods.join("+");
    if (shortcut !== state.data.keys.dictate) { state.context.redraw(); return; }
    event.preventDefault();
    state.keysLit = true;
    state.context.redraw();
    sendStep({step: "keys", action: "pressed", shortcut}).then((last) => {
      if (last?.outcome !== "passed") { state.keysLit = false; state.context.redraw(); }
    });
  });
  document.addEventListener("keyup", (event) => {
    if (state.step !== 2 || state.keysLit) return;
    state.presses.clear();
    if (document.body?.classList.contains("first")) state.context.redraw();
  });

  window.flowFirstRunCapture = (name) => {
    if (!(name in CAPTURE_STEPS)) throw new Error(`Unknown first-run capture state: ${name}`);
    state.step = CAPTURE_STEPS[name];
    state.access = ["2-permissions-asking", "3-permissions-not-in-list"].includes(name)
      ? {mic: "on", listen: name === "2-permissions-asking" ? "off" : "on", ax: "off"}
      : name === "4-permissions-done" ? {mic: "on", listen: "on", ax: "on"} : null;
    state.accessHelp = name === "3-permissions-not-in-list";
    state.keysLit = name === "6-keys-lit";
    state.presses.clear();
    state.mic = {"7-mic-heard": "heard", "8-mic-busy": "busy", "9-mic-silent": "silent"}[name] || "";
    state.practice = {"12-practice-landed": "landed", "13-practice-refined": "refined"}[name] || "";
    state.history = null;
    state.style = "prompt";
    state.capture = name;
    if (state.data) applyCaptureData(name, state.data);
    state.context?.redraw();
  };

  function unmount() {
    if (state.step === 3) {
      state.context?.api?.("start/listen", {action: "stop"}).catch(() => {});
    }
    state.step = null;
    state.keysLit = false;
    state.presses.clear();
    state.mic = "";
    state.practice = "";
    state.capture = null;
  }
  window.addEventListener?.("hashchange", () => {
    if (state.context?.current && state.context.current() !== "start" && state.step !== null) unmount();
  });

  window.FlowPages.register("start", {load: "start", render, unmount, actions});
})();
