"use strict";

(() => {
  const row = window.FlowSettings.valueRow;
  const toggle = window.FlowSettings.switchRow;
  const esc = window.FlowSettings.esc;
  const dialogDraft = {};
  const rememberDraft = (event) => {
    if (["data-name", "mac-ignored-apps", "data-history-choice", "mac-text-size-choice"].includes(event.target.id)) {
      dialogDraft[event.target.id] = event.target.value;
    }
  };
  document.addEventListener("input", rememberDraft);
  document.addEventListener("change", rememberDraft);
  const focusSoon = (selector) => Promise.resolve().then(() => document.querySelector(selector)?.focus());
  const appsLabel = (apps) => (apps || []).map((app) => {
    const name = app.replace(/\.exe$/i, "").replace(/\b\w/g, (letter) => letter.toUpperCase());
    return ({"1password": "1Password", "keychain access": "Keychain Access"})[app.replace(/\.exe$/i, "").toLowerCase()] || name;
  }).join(", ") || "None";
  const textSize = () => document.documentElement.dataset.flowTextSize === "200" ? 200 : 100;
  const applyTextSize = (size) => {
    if (![100, 200].includes(size)) throw new Error("Text size is 100 or 200");
    document.documentElement.dataset.flowTextSize = String(size);
    document.body.classList.toggle("flow-text-size-200", size === 200);
    try { localStorage.setItem("flow-text-size", String(size)); } catch (_) { /* storage can be unavailable */ }
    return size;
  };
  try {
    applyTextSize(Number(localStorage.getItem("flow-text-size")) === 200 ? 200 : 100);
  } catch (_) { applyTextSize(100); }

  let updateLine = "";

  function renderMac(data) {
    const mac = data.this_mac || {};
    const updates = data.updates || {};
    const theme = data.theme || "light";
    const themeControl = `<div class="settings-segment" role="group" aria-label="Look">${[
      ["light", "Light"], ["dark", "Dark"], ["system", "Match the system"],
    ].map(([value, label]) => `<button type="button" class="${theme === value ? "on" : ""}" data-act="mac-theme" data-value="${value}" aria-pressed="${theme === value}">${label}</button>`).join("")}</div>`;
    return `<div class="settings-group"><div class="settings-rows settings-mac-data">` +
      toggle({name: "Open at login", value: "Start Flow when you log in", on: !!mac.open_at_login, action: "mac-login"}) +
      row({name: "Apps Flow ignores", value: appsLabel(mac.ignored_apps), detail: "Flow never listens or pastes there", action: "mac-ignored-apps", actionValue: (mac.ignored_apps || []).join(", ")}) +
      `<div class="settings-value-row"><span class="settings-name">Look</span><span class="settings-value"></span>${themeControl}</div>` +
      row({name: "Text size", value: `${textSize()}%`, action: "mac-text-size-open"}) +
      toggle({name: "Pause media", value: "Music and video pause while you talk", on: !!mac.pause_media, action: "mac-pause-media"}) +
      toggle({name: "Sounds", value: "A tick when Flow starts and stops listening", on: !!mac.sounds, action: "mac-sounds"}) +
      `<div class="settings-value-row"><span class="settings-name">Updates</span><span class="settings-value">${updates.ready ? `Flow ${esc(updates.ready)} is available<span class="settings-detail">Download and install the update to use it.</span>` : `Flow ${esc(updates.version || data.version || "")}`}</span>` +
      `<button type="button" class="btn ${updates.ready ? "btn-primary" : "btn-secondary"} sm" data-act="${updates.ready ? "mac-download-update" : "mac-check-update"}">${updates.ready ? "Download" : "Check now"}</button></div>` +
      `</div>${updateLine ? `<p id="mac-update-line" class="note" role="status">${esc(updateLine)}</p>` : ""}</div>`;
  }

  const actionRow = ({name, value, action, label, actionValue = "", danger = false}) =>
    `<div class="settings-value-row"><span class="settings-name">${esc(name)}</span>` +
    `<span class="settings-value">${esc(value)}</span><button type="button" class="btn ${danger ? "btn-destructive" : "btn-secondary"} sm"` +
    ` data-act="${esc(action)}" data-value="${esc(actionValue)}">${esc(label)}</button></div>`;

  function renderData(data, context) {
    const history = data.history || {};
    const agent = data.agent?.label || "your agent";
    const profile = context.profile;
    const connected = profile.state.account;
    const signInLabel = profile.state.available ? "Sign in with Google" : "Set up Google Drive";
    const syncAction = `<button class="btn btn-secondary sm" data-act="data-sync">${connected ? "Manage sync" : signInLabel}</button>`;
    const group = title => `<div class="settings-group"><h4>${esc(title)}</h4><div class="settings-rows settings-mac-data">`;
    return `<div class="settings-rows settings-mac-data"><div class="settings-account">` +
      profile.identity() + (connected ? syncButton("disconnect", "Disconnect") : syncAction) + "</div>" +
      (connected ? `<div class="settings-drive"><strong>Google Drive</strong><span>${esc(profile.syncLabel())}</span>${syncAction}</div>` : "") +
      row({name: "Your name", value: data.display_name || "Not set", detail: "Shown in your Home greeting", action: "data-name", actionValue: data.display_name || ""}) +
      "</div>" + group("File transfer and recovery") +
      actionRow({name: "Export settings", value: "Choose preferences and dictionary entries to save in Downloads",
        action: "data-export", label: "Review"}) +
      actionRow({name: "Import settings", value: "Compare a Flow file with your current choices",
        action: "data-import", label: "Choose file"}) +
      actionRow({name: "Previous settings", value: "Review or remove the copy saved before your last change",
        action: "data-recover", label: "Review"}) +
      "</div></div>" + group("Privacy and storage") +
      actionRow({name: "History", value: history.keeping ? `Kept ${history.days} days` : "Not kept",
        action: "data-history", label: "Change", actionValue: `${history.choice || "off"}:${history.days || 30}`}) +
      toggle({name: "Playback", disabled: !history.keeping, on: !!history.keeping && data.playback !== false, action: "data-playback",
        value: history.keeping ? `Keep recordings on ${context.HERE} for 7 days for playback and auto-training. Turning this off clears recordings.` :
          history.paused ? "Resume History to use playback." : "Turn on History to use playback."}) +
      toggle({name: "Auto-training (7 days)", disabled: !history.keeping || data.playback === false,
        on: !!history.keeping && data.playback !== false && data.auto_train?.enabled !== false, action: "data-auto-train",
        value: data.auto_train?.last?.summary || "Tunes room/mic thresholds and learns repeated fixes locally every 7 days."}) +
      actionRow({name: `What leaves ${context.HERE}`, value: `Text for agent writing styles and Ask goes to ${agent}. Your voice stays here.`,
        action: "data-egress", label: "View details"}) +
      actionRow({name: "Setup report", value: "What Flow saw, to share when asking for help",
        action: "data-report-preview", label: "Preview report"}) +
      actionRow({name: "Start over", value: "Forget history, corrections, snippets, learned words and voice tuning",
        action: "data-start-over", label: "Start over…", danger: true}) +
      "</div></div>";
  }

  const saveMac = (context, body, message = "Saved") =>
    context.run(() => context.api("settings/this-mac", body), message);
  const switchingOn = (element) => element.getAttribute("aria-checked") !== "true";
  const macActions = {
    "mac-login": (element, context) => saveMac(context, {open_at_login: switchingOn(element)}),
    "mac-pause-media": (element, context) => saveMac(context, {pause_media: switchingOn(element)}),
    "mac-sounds": (element, context) => saveMac(context, {sounds: switchingOn(element)}),
    "mac-ignored-apps": (element, context) => {
      dialogDraft["mac-ignored-apps"] = element.dataset.value || "";
      window.FlowSettings.modal({
        title: "Apps Flow ignores",
        body: `<p>Flow never listens or pastes in these apps. Separate app names with commas.</p><input id="mac-ignored-apps" class="input" aria-label="Apps Flow ignores" value="${esc(element.dataset.value || "")}" placeholder="1Password, Keychain Access">`,
        confirmLabel: "Save",
        onConfirm: () => {
          const ignoredApps = (dialogDraft["mac-ignored-apps"] || "").split(",")
            .map((app) => app.trim()).filter(Boolean);
          return saveMac(context, {ignored_apps: ignoredApps});
        },
      });
      focusSoon("#mac-ignored-apps");
    },
    "mac-check-update": (_element, context) => context.run(async () => {
      updateLine = "Asking GitHub…";
      context.redraw();
      try {
        const result = await context.api("update", {});
        updateLine = result.line;
        return context.fetchPage(context.current());
      } catch (error) {
        updateLine = error.message;
        context.redraw();
        throw error;
      }
    }),
    "mac-download-update": (_element, context) => context.run(async () => {
      updateLine = "Opening the download page…";
      context.redraw();
      try {
        const result = await context.api("update", {download: true});
        updateLine = result.line;
        return context.fetchPage(context.current());
      } catch (error) {
        updateLine = error.message;
        context.redraw();
        throw error;
      }
    }),
    "mac-theme": (element, context) => {
      const previous = window.flowTheme.current();
      const choice = element.dataset.value;
      window.flowTheme.apply(choice);
      return context.run(async () => {
        try {
          await context.api("settings/theme", {theme: choice});
          return context.fetchPage(context.current());
        } catch (error) {
          window.flowTheme.apply(previous);
          throw error;
        }
      }, "Theme changed");
    },
    "mac-text-size-open": (_element, context) => {
      dialogDraft["mac-text-size-choice"] = String(textSize());
      window.FlowSettings.modal({
        title: "Text size",
        body: `<p>Choose how large Flow Home’s text and controls appear. This applies immediately.</p><select id="mac-text-size-choice" class="input" aria-label="Text size"><option value="100" ${textSize() === 100 ? "selected" : ""}>100%</option><option value="200" ${textSize() === 200 ? "selected" : ""}>200%</option></select>`,
        confirmLabel: "Apply",
        onConfirm: () => {
          applyTextSize(Number(dialogDraft["mac-text-size-choice"]));
          context.redraw();
        },
      });
      focusSoon("#mac-text-size-choice");
    },
    "mac-text-size": (element, context) => {
      applyTextSize(Number(element.dataset.value));
      context.redraw();
    },
  };

  window.FlowSettings.registerSection("mac", {render: renderMac, actions: macActions});
  window.FlowSettings.registerSection("updates", {render: renderMac, actions: macActions});
  const exclusions = "<p>Chords, Shortcuts, microphones, calibration, app overrides, custom instructions, " +
    "agent settings, accounts, history, Notes and recordings stay local.</p>";
  const choice = (key, label, checked = false) =>
    `<label class="transfer-choice"><input type="checkbox" name="choice" value="${esc(key)}"${checked ? " checked" : ""}>` +
    `<span>${esc(label)}</span></label>`;
  const labels = {theme: "Theme", cleanup_level: "Cleanup", languages: "Legacy language list (does not affect recognition)",
    refine_kind: "Writing style", answer_style: "Answer style"};
  const describe = (key, value) => Array.isArray(value) ? value.join(key === "languages" ? ", " : " → ") : value ?? "Absent";
  const sample = (entries) => entries.slice(0, 3).map(entry => describe("", entry)).join(", ");
  const transfer = (context, action, body = {}) => context.api("settings/transfer", {action, ...body});

  function reviewExport(context) {
    return context.run(async () => {
      const {preferences, terms, pairs} = await transfer(context, "review");
      const summary = Object.entries(preferences).map(([key, value]) =>
        labels[key] + " · " + describe(key, value)).join(" / ");
      window.FlowSettings.modal({
        title: "Export settings",
        body: "<p>The JSON file is readable by anyone who has it. Dictionary samples appear below.</p>" +
          choice("preferences", `Preferences (${Object.keys(preferences).length}) · ${summary}`, true) +
          (!preferences.refine_kind || !preferences.answer_style ? "<p>Custom style selections stay local.</p>" : "") +
          choice("terms", `Terms (${terms.length}) ${sample(terms)}`) +
          choice("pairs", `Corrections (${pairs.length}) ${sample(pairs)}`) + exclusions,
        confirmLabel: "Save in Downloads",
        onConfirm: categories => context.run(async () => {
          if (!categories.length) throw new Error("Choose at least one category.");
          const reviewed = {preferences, terms, pairs};
          const result = await transfer(context, "download", {categories, reviewed});
          window.FlowSettings.toast("Saved " + result.name + " in Downloads");
        }, null, false),
      });
    }, null, false);
  }

  function reviewImport(context, selected) {
    return context.run(async () => {
      if (selected.size > 48 * 1024) throw new Error("Choose a Flow settings file under 48 KB.");
      const file = new TextDecoder("utf-8", {fatal: true}).decode(await selected.arrayBuffer());
      const {changes, skipped} = await transfer(context, "preview", {file});
      const groups = [["Preferences", key => Object.hasOwn(labels, key)],
        ["Terms", key => key.startsWith("term:")], ["Corrections", key => key.startsWith("pair:")]];
      const rows = groups.map(([title, belongs]) => {
        const entries = changes.filter(row => belongs(row.key));
        return `<h3>${title} (${entries.length})</h3>` + entries.map(({key, local, incoming}) =>
          choice(key, (labels[key] ? labels[key] + " · " : "") +
            describe(key, local) + " → " + describe(key, incoming), local === null)).join("");
      }).join("");
      window.FlowSettings.modal({
        title: "Import settings",
        body: "<p>Current → file. Check changes to apply. Unchecked values stay as they are.</p>" + rows +
          skipped.map(reason => `<p>${esc(reason)}</p>`).join("") + exclusions,
        confirmLabel: changes.length ? "Apply selected" : "Done",
        onConfirm: choices => choices.length && context.run(async () => {
          await transfer(context, "apply", {file, choices, reviewed: changes});
          return context.fetchPage(context.current());
        }, "Settings imported"),
      });
    }, null, false);
  }

  const syncButton = (action, label) =>
    `<button class="btn btn-secondary sm" type="button" data-act="data-sync-${action}">${label}</button>`;
  const syncSummary = doc => {
    const rows = Object.entries(doc.preferences || {}).map(([key, value]) =>
      labels[key] + " · " + describe(key, value));
    if (doc.terms) rows.push(`Terms (${doc.terms.length}) · ${doc.terms.join(", ")}`);
    if (doc.pairs) rows.push(`Corrections (${doc.pairs.length}) · ${doc.pairs.map(p => describe("", p)).join(", ")}`);
    return rows.map(text => `<p>${esc(text)}</p>`).join("") || "<p>No selected settings yet.</p>";
  };

  const recoveryRows = changes => changes.map(({key, local, incoming}) =>
    `<p>${esc(labels[key] || key)} · ${esc(describe(key, local))} → ${esc(describe(key, incoming))}</p>`).join("") || "<p>Settings already match.</p>";

  const inSettings = (context) => !context?.current || context.current() === "settings";
  let syncView = 0;
  function manage(context, action = "status", data = {}) {
    if (!inSettings(context)) return;
    const view = ++syncView;
    const command = (action, body = {}) => context.api("settings/sync", {action, ...body});
    const show = options => {
      if (!inSettings(context)) return;
      window.FlowSettings.modal({title: "Google Drive", ...options});
    };
    return context.run(async () => {
      let state = await command(action, data);
      if (view !== syncView || !inSettings(context)) return;
      if (!state.available) {
        show({body: "<p>Google sign-in isn’t set up on this device. You can still transfer preferences and dictionary entries using a file.</p>", confirmLabel: "Done"});
        return;
      }
      let background = false;
      if (state.busy) {
        show({body: state.account ? "<p>Checking Drive…</p>" : "<p>Continue in your browser…</p>",
          confirmLabel: "Run in background", onConfirm: () => { background = true; },
          onCancel: () => { ++syncView; return context.run(() => command("cancel"), null, false); }});
        while (state.busy && view === syncView && inSettings(context)) {
          await new Promise(resolve => setTimeout(resolve, 500));
          if (view !== syncView || !inSettings(context)) return;
          state = await command("status");
        }
        if (view !== syncView || !inSettings(context)) return;
      }
      await context.profile.refresh();
      if (view !== syncView || !inSettings(context)) return;
      if (background) {
        if (document.querySelector("[data-settings-body] .settings-account") &&
            !document.querySelector("[data-settings-modal]")) context.redraw();
        return;
      }
      const error = state.error ? `<p role="alert">${esc(state.error)}</p>` : "";
      if (!state.account) {
        show({body: error + "<p>Flow uses private app data in Google Drive for your selected settings. Google stores this data. Review both copies before the first sync.</p>" +
          "<p>Disconnect removes the saved sign-in and stops sync. Your local settings and Drive copy remain.</p>" + exclusions,
          confirmLabel: "Sign in with Google", onConfirm: () => manage(context, "connect")});
        return;
      }

      const review = state.preview;
      const status = error + `<div class="settings-account sync-account">${context.profile.identity()}` +
        syncButton("disconnect", "Disconnect") + "</div>" +
        (review ? "" : `<p>${esc(context.profile.syncLabel())}</p>`) +
        (review?.skipped || state.skipped || []).map(reason => `<p>${esc(reason)}</p>`).join("");
      if (review) {
        if (review.recovery) {
          show({title: "Restore previous settings?", body: status + recoveryRows(review.changes) +
            "<p>Restoring these values turns off daily sync.</p>",
            confirmLabel: "Restore on this device", danger: true,
            onCancel: () => manage(context, "cancel"),
            onConfirm: () => manage(context, "restore", {preview: review.id})});
          return;
        }
        const conflictValue = (key, value) => value === null ? "Reset or removed" : describe(key, value);
        const rows = review.changes.map(({key, choice: token, local, incoming}) =>
          choice(token || key, (labels[key] || key) + " · " + conflictValue(key, local) +
            " → " + conflictValue(key, incoming))).join("");
        show({title: "Review sync", body: status + "<h3>This device</h3>" + syncSummary(review.local) +
          "<h3>Google Drive</h3>" + syncSummary(review.remote) +
          "<p>Sync combines distinct entries. For each conflict, check one alternative or leave unchecked to keep the first value shown. Your choice applies everywhere.</p>" + rows,
          confirmLabel: "Approve sync",
          onCancel: () => context.run(async () => {
            await command("cancel");
            await context.profile.refresh();
            context.redraw();
          }, null, false),
          onConfirm: choices => manage(context, "approve", {preview: review.id, choices})});
        return;
      }
      const {terms, pairs} = await transfer(context, "review");
      if (view !== syncView || !inSettings(context)) return;
      const enabled = name => state.categories.includes(name);
      show({body: status + (state.categories.length ? "" :
        "<p>Choose what to sync. Review both copies before uploading.</p>") +
        (state.pending ? "<p>Local changes pending</p>" : "") +
        '<div class="sync-choices">' + choice("preferences", "Preferences", !state.categories.length || enabled("preferences")) +
        choice("terms", `Terms (${terms.length}) ${sample(terms)}`, enabled("terms")) +
        choice("pairs", `Corrections (${pairs.length}) ${sample(pairs)}`, enabled("pairs")) + "</div>" +
        (state.categories.length ? "<p>Changing categories opens a preview. Unchecked categories already in Drive stay there.</p>" : "") +
        (state.categories.length ? syncButton(state.daily ? "disable" : "enable", state.daily ? "Turn off daily sync" : "Turn on daily sync") : "") +
        (state.categories.length ? "<h3>Reset synced values</h3>" +
          syncButton("local", "Reset on this device") + syncButton("everywhere", "Reset everywhere") : "") +
        (state.excluded?.length ? syncButton("resume", "Resume syncing values") : "") +
        (state.snapshot ? "<h3>Previous local copy</h3>" + syncButton("recover", "Review copy") +
          syncButton("forget", "Remove copy") : "") +
        exclusions,
        confirmLabel: "Sync Now", onConfirm: categories => manage(context, "sync", {categories})});
    }, null, false);
  }

  function resetValues(context, scope) {
    return context.run(async () => {
      const state = await context.api("settings/sync", {action:"status"});
      const {preferences, terms, pairs, keys} = await transfer(context, "review");
      const rows = [];
      const resume = scope === "resume";
      if (resume) {
        for (const key of state.excluded) rows.push(choice(key, labels[key] || key));
      } else {
        if (state.categories.includes("preferences")) {
          for (const [key, value] of Object.entries(preferences))
            rows.push(choice(key, labels[key] + " · " + describe(key, value)));
        }
        if (state.categories.includes("terms"))
          terms.forEach((term, i) => rows.push(choice(keys.terms[i], term)));
        if (state.categories.includes("pairs"))
          pairs.forEach((pair, i) => rows.push(choice(keys.pairs[i], describe("", pair))));
      }
      const explanation = resume ? "Use the shared values at the next sync." : scope === "local" ?
        "Restore defaults or remove entries here. Selected values stay local until you resume syncing them." :
        "Restore defaults or remove entries here and on other devices at the next sync.";
      window.FlowSettings.modal({title: resume ? "Resume syncing" : "Reset synced values",
        body: "<p>" + explanation + "</p>" + rows.join(""), danger: !resume,
        confirmLabel: resume ? "Resume" : scope === "local" ? "Reset here" : "Reset everywhere",
        onConfirm: keys => keys.length && manage(context, resume ? "resume" : "reset", {keys, scope})});
    }, null, false);
  }

  function recoverImport(context, remove = false) {
    return context.run(async () => {
      const reviewed = await transfer(context, "recover");
      if (!reviewed.available) return window.FlowSettings.toast("No previous copy for this account.");
      window.FlowSettings.modal({title: remove ? "Remove previous copy?" : "Restore previous settings?",
        body: remove ? "<p>This deletes the saved copy. Current settings stay in place.</p>" :
          recoveryRows(reviewed.changes) + (reviewed.connected ? "<p>Restoring turns off daily sync.</p>" : "") +
          '<button class="btn btn-secondary sm" data-act="data-forget-import">Remove copy</button>',
        danger: true, confirmLabel: remove ? "Remove copy" : "Restore previous values",
        onConfirm: () => context.run(async () => {
          await transfer(context, remove ? "forget" : "restore", {reviewed});
          return context.fetchPage(context.current());
        })});
    }, null, false);
  }

  const dataActions = {
    "data-recover": (_, context) => recoverImport(context),
    "data-forget-import": (_, context) => recoverImport(context, true),
    "data-sync-local": (_, context) => resetValues(context, "local"),
    "data-sync-everywhere": (_, context) => resetValues(context, "everywhere"),
    "data-sync-resume": (_, context) => resetValues(context, "resume"),
    "data-sync-recover": (_, context) => manage(context, "recover"),
    "data-sync-forget": (_, context) => window.FlowSettings.confirm({
      title: "Remove previous copy?", body: "<p>This deletes the local recovery copy for this account.</p>",
      confirmLabel: "Remove copy", onConfirm: () => manage(context, "forget")}),
    "data-sync": (_, context) => manage(context),
    "data-sync-enable": (_, context) => manage(context, "daily", {enabled: true}),
    "data-sync-disable": (_, context) => manage(context, "daily", {enabled: false}),
    "data-sync-disconnect": (_, context) => context.run(async () => {
      ++syncView;
      try {
        await context.profile.disconnect();
      } finally {
        // Disconnect discards the preview even if the vault is locked.
        if (document.querySelector("[data-settings-body] .settings-account")) {
          window.FlowSettings.select("data", context, false, false);
          context.redraw();
        }
      }
    }, null, false),
    "data-export": (_element, context) => reviewExport(context),
    "data-import": (_element, context) => {
      const picker = document.createElement("input");
      picker.type = "file";
      picker.accept = ".json";
      picker.onchange = () => {
        if (picker.files.length) reviewImport(context, picker.files[0]);
      };
      picker.click();
    },
    "data-google-name": element => {
      const field = document.querySelector("#data-name");
      field.value = dialogDraft["data-name"] = element.dataset.value;
      field.focus();
    },
    "data-name": (element, context) => {
      const name = context.profile.state.google_name;
      const suggestion = name && name.length <= 60 ?
        `<p><button type="button" class="btn btn-secondary sm" data-act="data-google-name" data-value="${esc(name)}">Use Google name · ${esc(name)}</button></p>` : "";
      dialogDraft["data-name"] = element.dataset.value || "";
      window.FlowSettings.modal({
        title: "Your name",
        body: `<p>What should Flow call you on Home?</p><input id="data-name" class="input" aria-label="Your name" maxlength="60" value="${esc(dialogDraft["data-name"])}" placeholder="First name (optional)">` + suggestion,
        confirmLabel: "Save",
        onConfirm: () => context.run(() => context.api("settings/name", {display_name: dialogDraft["data-name"]}), "Name saved"),
      });
      focusSoon("#data-name");
    },
    "data-playback": (element, context) => {
      const enabled = switchingOn(element);
      return context.run(async () => {
        await context.api("history/playback", {enabled});
        return context.fetchPage(context.current());
      }, enabled ? "Playback on for new dictations" : "Recordings cleared");
    },
    "data-auto-train": (element, context) => {
      const enabled = switchingOn(element);
      return context.run(async () => {
        await context.api("voice/auto-train", {action: "toggle", enabled});
        return context.fetchPage(context.current());
      }, enabled ? "7-day auto-training on" : "7-day auto-training off");
    },
    "data-history": (element, context) => {
      const [choice, days] = (element.dataset.value || "off:30").split(":");
      dialogDraft["data-history-choice"] = choice === "keep" ? days : "off";
      window.FlowSettings.modal({
        title: "History",
        body: `<p>Keep what you dictate and ask on ${context.HERE}, or keep nothing. Playback keeps audio on ${context.HERE} for 7 days for replay and local auto-training unless disabled. Turning History off deletes what was kept.</p><select id="data-history-choice" class="input" aria-label="History retention">${[
          ["off", "Don’t keep History"], ["7", "Keep 7 days"], ["30", "Keep 30 days"], ["90", "Keep 90 days"],
        ].map(([value, label]) => `<option value="${value}" ${(choice === "keep" ? days : "off") === value ? "selected" : ""}>${label}</option>`).join("")}</select>`,
        confirmLabel: "Save",
        onConfirm: () => {
          const selected = dialogDraft["data-history-choice"] || "off";
          if (selected === "off") {
            window.FlowSettings.confirm({
              title: "Delete kept History?",
              body: `This permanently deletes your kept History and accuracy records on ${context.HERE}.`,
              confirmLabel: "Delete History",
              onConfirm: () => context.run(async () => {
                await context.api("history/choice", {choice: "off"});
                return context.fetchPage(context.current());
              }, "History deleted"),
            });
            return;
          }
          return context.run(async () => {
            if (choice !== "keep") await context.api("history/choice", {choice: "keep"});
            await context.api("history/days", {days: Number(selected)});
            return context.fetchPage(context.current());
          }, "History preference saved");
        },
      });
      focusSoon("#data-history-choice");
    },
    "data-egress": (_element, context) => context.run(async () => {
      const receipt = await context.api("home/receipt", {});
      const items = (receipt.items || []).map((item) =>
        `<li><strong>${esc(item.agent)}</strong><span>${esc(item.text)}</span></li>`).join("");
      window.FlowSettings.modal({
        title: `What leaves ${context.HERE}`,
        body: "<p>Optional Google Drive sync sends selected settings separately from this agent report.</p>" + `<p>${esc(receipt.sentence)}</p>${items ? `<ul class="settings-egress-list">${items}</ul>` : `<p>No text or audio has left ${context.HERE} today.</p>`}`,
        confirmLabel: "Done",
        cancelLabel: "Close",
        onConfirm: () => {},
        onCancel: () => {},
      });
    }, null, false),
    "data-report-preview": (_element, context) => context.run(async () => {
      const report = await context.api("settings/report-preview", {});
      window.FlowSettings.modal({
        title: "Setup report",
        body: `<p>Review the complete report before copying it. It contains no dictated text or History.</p><pre class="settings-report-preview" tabindex="0">${esc(report.text)}</pre>`,
        confirmLabel: "Copy",
        onConfirm: async () => {
          try {
            await navigator.clipboard.writeText(report.text);
            window.FlowSettings.toast("Previewed report copied");
          } catch (_) {
            window.FlowSettings.toast("Could not copy — select the report and copy it yourself", true);
          }
        },
      });
      focusSoon(".settings-report-preview");
    }, null, false),
    "data-start-over": (_element, context) => {
      window.FlowSettings.confirm({
        title: "Start over?",
        body: "This permanently forgets History, corrections, snippets, learned words, and voice tuning. Your other settings stay as they are.",
        confirmLabel: "Start over",
        onConfirm: () => saveMac(context,
          {start_over: true, confirmation: "START OVER"}, "Your data and voice learning were forgotten"),
      });
    },
  };

  window.FlowSettings.registerSection("data", {title: "Account & data", render: renderData, actions: dataActions});
})();
