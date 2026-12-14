"use strict";

(() => {
  let storedDismissedTip = "", currentData = null, currentContext = null;
  const openMenus = new Set();
  try { storedDismissedTip = localStorage.getItem("flow-tip-dismissed") || ""; } catch (_) { /* private */ }

  const OUTCOMES = {dictated: "Dictated", asked: "Asked", set_aside: "Not pasted",
    not_pasted: "Not pasted", cancelled: "Cancelled", kept_as_said: "Kept as said"};
  const wordCount = (row) => row.words || String(row.text || "").trim().split(/\s+/).filter(Boolean).length;
  const project = (path) => String(path || "").split(/[\\/]/).filter(Boolean).pop() || "";
  const shortDate = (seconds) => seconds ? new Date(seconds * 1000).toLocaleDateString("en-GB", {day: "numeric", month: "short"}) : "Earlier";

  function sparkline(series) {
    if (!series || series.length < 2) return "";
    const values = series.map((item) => Math.max(0, Math.min(100, 100 - Number(item.errors_per_hundred || 0))));
    const low = Math.min(...values), high = Math.max(...values), range = high - low || 1;
    const points = values.map((value, index) => `${index ? "L" : "M"}${Math.round(index * 260 / (values.length - 1))} ${Math.round(36 - (value - low) / range * 28)}`).join(" ");
    return `<svg class="today-spark" viewBox="0 0 260 44" preserveAspectRatio="none" aria-label="Accuracy over time"><path d="${points}" fill="none" stroke="var(--hearing-mark)" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg><div class="today-spark-axis"><span>${shortDate(series[0].at)}</span><span>Today</span></div>`;
  }

  function outcome(row) {
    if (row.outcome === "refined") return `Refined as ${row.style || "a style"}`;
    if (row.outcome === "dictated" && row.language) return `Dictated in ${row.language}`;
    return OUTCOMES[row.outcome] || "Dictated";
  }

  function where(row) {
    if (row.outcome === "set_aside") return row.why || "Speech was unclear";
    if (row.landing) return row.landing;
    if (row.outcome === "not_pasted") return row.note || "Nothing was pasted";
    if (row.outcome === "asked") return row.workspace ? `About the ${row.workspace} project` : row.ws ? `About the ${project(row.ws)} project` : row.agent || row.cli || "Agent";
    if (row.outcome === "cancelled") return row.note || "Cancelled before anything was pasted";
    if (row.outcome === "kept_as_said") return row.note || "Your words stayed as said";
    return row.app ? `Pasted in ${row.app}` : "";
  }

  function rowActions(row, running, context) {
    const {esc, icon, C} = context;
    if (String(row.id).startsWith("memory-")) return `<div class="today-actions"><button type="button" class="icon-btn sm" aria-label="Copy" title="Copy" data-act="history-copy" data-id="${esc(row.id)}">${icon("copy", C.muted, 16)}</button></div>`;
    const stopped = !running;
    const recovery = row.recover && row.outcome !== "kept_as_said";
    const word = ["set_aside", "not_pasted"].includes(row.outcome) ? "Paste it" : "Recover";
    if (recovery) return `<div class="today-actions keep"><button type="button" class="btn sm" data-act="history-recover" data-id="${esc(row.id)}" ${stopped ? 'disabled title="Start Flow to paste"' : ""}>${word}</button></div>`;
    return `<div class="today-actions"><button type="button" class="icon-btn sm" aria-label="Copy" title="Copy" data-act="history-copy" data-id="${esc(row.id)}">${icon("copy", C.muted, 16)}</button><button type="button" class="icon-btn sm" aria-label="Paste again" title="Paste again" data-act="history-recover" data-id="${esc(row.id)}" ${stopped ? "disabled" : ""}>${icon("paste", C.muted, 16)}</button><details class="row-more" data-row-menu="${esc(row.id || row.text)}" ${openMenus.has(row.id || row.text) ? "open" : ""}><summary class="icon-btn sm" title="More: fix a word, what Flow heard, delete" aria-label="More actions">${icon("more", C.muted, 14)}</summary><div class="row-menu today-menu" role="menu"><button type="button" role="menuitem" data-act="history-fix" data-id="${esc(row.id)}">Fix a word</button><button type="button" role="menuitem" data-act="history-heard" data-id="${esc(row.id)}">What Flow heard</button><button type="button" role="menuitem" data-act="history-delete" data-id="${esc(row.id)}">Delete</button></div></details></div>`;
  }

  function todayRow(row, data, context) {
    const {esc, icon, C, state} = context;
    const key = row.id || row.text, expanded = state.expandedRows.has(key);
    const long = wordCount(row) > 40 || String(row.text || "").length > 260;
    const bad = ["set_aside", "not_pasted", "cancelled"].includes(row.outcome);
    const kind = row.outcome === "asked" ? "ask" : row.outcome === "refined" ? "refine" : row.outcome === "not_pasted" ? "error" : bad ? "warning" : "mic";
    const colour = row.outcome === "asked" ? C.ask : row.outcome === "refined" ? C.refine : C.muted;
    return `<article class="today-row ${bad ? `aside ${esc(row.outcome)}` : ""}" tabindex="0" data-act="row-focus" data-id="${esc(key)}" data-row="${esc(key)}"><span class="today-time">${esc(row.time || "")}</span><div class="today-row-body"><div class="today-text ${long && !expanded ? "clamped" : ""}" data-text="${esc(row.id || "")}">${esc(row.text)}</div>${row.answer ? `<div class="today-answer">${esc(row.answer)}</div>` : ""}${long ? `<button type="button" class="quiet-link today-show-all" data-act="row-expand" data-row-key="${esc(key)}">${expanded ? "Show less" : `Show all ${wordCount(row)} words`}${icon(expanded ? "chevron-up" : "chevron-down", C.muted, 13)}</button>` : ""}<div class="today-meta ${row.outcome === "dictated" && !row.recover ? "ordinary" : ""}"><span class="today-outcome ${bad ? `bad ${esc(row.outcome)}` : ""}">${icon(kind, colour, 13)}${esc(outcome(row))}</span><span class="today-where">${esc(where(row))}</span>${rowActions(row, data.running, context)}</div>${state.heardView && state.heardView.id === row.id ? context.renderHeard(state.heardView) : ""}</div></article>`;
  }

  function banners(data, context) {
    const {esc, icon, C, HERE} = context;
    const failure = (data.failures || []).find((item) => item.level >= 3);
    if (failure) {
      const stopped = failure.code === "core_crashed" || data.health === "stopped";
      const permission = failure.code === "permission_off";
      const title = stopped ? "Dictation has stopped." : permission ? "Input Monitoring is off." : "Flow needs you.";
      const quit = /quit at \d{1,2}:\d{2}/.exec(failure.sentence || "");
      const sentence = stopped ? quit ? `Flow’s background part ${quit[0]}.` : "Flow’s background part quit. Your recent words are still here." : permission ? "Your shortcut does nothing until it’s on." : failure.sentence;
      return `<section class="today-banner banner ${stopped ? "wrong" : "needs-you"}" data-failure="${esc(failure.code)}">${icon(stopped ? "stopped" : "warning", stopped ? C.red : C.amber, 18)}<div><strong>${esc(title)}</strong> ${esc(sentence)}</div><div class="today-banner-actions">${stopped ? '<button type="button" class="btn sm" data-act="failure-fix" data-action="report_crash">Report the crash…</button>' : ""}<button type="button" class="btn sm primary" data-act="failure-fix" data-action="${esc(failure.fix.action)}">${esc(failure.fix.label)}</button></div></section>`;
    }
    if (!data.agent_available) return `<section class="today-banner banner info">${icon("terminal", C.muted, 18)}<div><strong>Refine and Ask are off.</strong> No Claude Code or Codex on ${esc(HERE)}.</div><a class="btn sm" href="#/settings/agent">Choose an agent</a></section>`;
    return "";
  }

  function setupSteps(data) {
    // History can be chosen outside the guided first run, including on this page.
    const history = data.history;
    return (data.setup || []).map(step => {
      if (step.id !== "history" || !history?.choice) return step;
      const detail = history.choice === "off" ? "Off. Transcripts aren’t saved." :
        history.paused ? "Paused until you resume or restart Flow." :
        `Saved on this device for ${history.days || 30} days.`;
      return {...step, done: true, detail};
    });
  }

  function statusMarkup(data, context) {
    const {esc, icon, C} = context;
    const status = data.status || {}, steps = setupSteps(data);
    const done = steps.filter((step) => step.done).length;
    const micStep = steps.find((step) => step.id === "mic");
    const mic = status.mic?.name || (micStep?.done ? micStep.detail : "");
    const health = data.day_one ? `Setting up · ${done} of ${steps.length}` : !data.agent_available ? "Ready for dictation" : ({ready: "Ready", listening: "Listening", working: "Working", needs_you: "Needs you", stopped: "Stopped"}[data.health] || "Ready");
    const healthIcon = data.day_one ? "working" : data.health === "stopped" ? "stopped" : data.health === "needs_you" ? "warning" : "voice";
    const colour = data.health === "stopped" ? C.red : data.health === "needs_you" ? C.amber : C.green;
    const meter = `<span class="meter ${["ready", "listening"].includes(data.health) ? "live" : ""}" data-meter="9">${"<i></i>".repeat(9)}</span>`;
    const lines = [];
    if (data.day_one) lines.push(`<div class="row line">${icon("download", C.muted, 15)}<span>Speech model ${esc((steps.find((step) => step.id === "model")?.detail || "").replace(/^Downloading,?\s*/, ""))}</span></div>`);
    if (data.health === "needs_you") lines.push(`<div class="row line">${icon("keyboard", C.amber, 15)}<span>Input Monitoring is off</span></div>`);
    if (data.health === "stopped") lines.push(`<div class="row line">${icon("info", C.red, 15)}<span>${esc(data.failures?.[0]?.sentence || "Dictation has stopped")}</span></div>`);
    if (mic && data.health !== "stopped") lines.push(`<div class="row line">${icon("mic", C.muted, 15)}<span class="grow">${esc(mic)}</span>${meter}</div>`);
    if (!data.day_one && data.health !== "stopped") lines.push(`<div class="row line">${icon("terminal", C.muted, 15)}<span>${data.agent_available ? `${esc(status.agent?.label || status.agent?.name || data.cli || "Agent")}, ${esc(status.agent?.state || "ready")}` : "No agent: Refine and Ask are off"}</span></div>`);
    return `<div class="row health">${icon(healthIcon, colour, 15)}<strong class="grow">${esc(health)}</strong></div>${lines.join("")}`;
  }

  function setupCard(data, steps, done, nextStep, context) {
    const {esc, icon, C} = context;
    const destinations = {permissions: "start", mic: "settings/microphone", agent: "settings/agent", model: "settings/speech"};
    return `<section class="card setup-today"><div class="setup-progress"><h2 class="grow">Finish setting up</h2><div class="progress green"><div data-w="${Math.round(done / steps.length * 100)}"></div></div><span class="note setup-count">${done} of ${steps.length}</span></div><div class="setup-checklist">
      ${steps.map((item) => `<div class="check ${item.done ? "done" : ""} ${item.id === "model" && data.model.state === "loading" ? "setup-download" : ""}"><span class="tick">${item.done ? icon("check", "#FFFFFF", 14) : ""}</span><div class="text"><b>${esc(item.title)}</b><span class="note">${esc(item.detail)}</span></div>${item.done ? "" : item.id === "model" && data.model.state === "loading" ? `<div class="progress setup-download-bar"><div data-w="${Math.round((data.model.progress || 0) * 100)}"></div></div>` : item.id === "languages" ? `<a class="btn sm ${item === nextStep ? "primary" : ""}" data-act="today-languages" href="#/settings/languages">${esc(item.action)}</a>` : item.id === "workspace" ? `<button type="button" class="btn sm" data-act="today-workspace">${esc(item.action)}</button>` : item.id === "history" ? `<button type="button" class="btn sm" data-act="today-history-keep">Keep ${esc(data.history?.days || 30)} days</button>` : `<a class="btn sm" href="#/${esc(destinations[item.id] || item.page)}" aria-label="Open ${esc(item.title)}">${item.id === "permissions" ? "Open setup" : esc(item.action || "Open")}</a>`}</div>`).join("")}</div></section>`;
  }

  function shortcut(shortcut, esc) {
    const symbols = {opt: "⌥", ctrl: "⌃", control: "⌃", cmd: "⌘", command: "⌘", meta: "⌘", alt: "⌥", option: "⌥", shift: "⇧"};
    return `<span class="keys">${String(shortcut || "your dictation keys").split("+").map((key) => `<span class="kbd">${esc(symbols[key.trim().toLowerCase()] || key.trim())}</span>`).join("")}</span>`;
  }

  function header(data, {icon, C, esc, HERE}) {
    const theme = window.flowTheme?.current() || "system";
    const alerts = data.failures || [];
    const menu = (name, glyph, body, badge = false) => `
      <details class="home-tool" name="home-tool">
        <summary class="icon-btn" title="${name}" aria-label="${name}">${icon(glyph, C.text, 22)}${badge ? '<i></i>' : ""}</summary>
        <div class="home-pop"><h2>${name}</h2>${body}</div>
      </details>`;
    const appearance = ["System", "Light", "Dark"].map(label => {
      const value = label.toLowerCase();
      return `<button type="button" data-act="home-theme" data-value="${value}" aria-pressed="${theme === value}">${label}${theme === value ? icon("check", C.text, 15) : ""}</button>`;
    }).join("");
    const notices = alerts.map(item => `<p>${esc(item.sentence)}</p>${item.fix?.action ?
      `<button type="button" data-act="failure-fix" data-action="${esc(item.fix.action)}">${esc(item.fix.label)}</button>` : ""}`).join("");
    const profile = `<p>Saved on ${esc(HERE || "this device")}</p><a href="#/settings/everyday">Settings</a><a href="#/settings/data">Your data</a>`;
    return `<div class="page-head"><div class="grow"><h1>Home</h1><p class="sub today-date">${esc(data.date || "")}</p></div>
      <div class="home-tools">
        ${data.day_one ? "" : `<button type="button" class="btn sm" data-act="flow-window-open" data-tab="notes">${icon("note", C.text, 14)}Open notes</button>`}
        ${menu("Appearance", theme === "dark" ? "sun" : "moon", appearance)}
        ${menu("Notifications", "bell", notices || "<p>You’re all caught up.</p>", !!alerts.length)}
        ${menu("Profile", "account", profile)}
      </div></div>`;
  }

  function loadingMarkup() {
    const date = new Date().toLocaleDateString("en-GB", {weekday: "long", day: "numeric", month: "long"});
    return `<div class="today-loading" aria-label="Loading Home" aria-busy="true">
      ${header({date}, currentContext)}
      <i class="today-skel h22 w45"></i>
      <div class="today-list">${'<article class="today-row"><i class="today-skel h12 w36"></i><i class="today-skel h15 w80"></i></article>'.repeat(7)}</div>
    </div>`;
  }

  function guide(data, {state, esc, icon, C}) {
    const key = data.shortcuts?.dictate;
    const id = "dictation-guide";
    if (!data.running || (state.dismissedTip || storedDismissedTip) === id) return "";
    return `<section class="today-tip today-guide">
      <div><h2>Dictate in any app</h2>
        <p>${key ? `Click where you want to type. Hold ${shortcut(key, esc)} while you speak. Release to paste.` : "Choose a keyboard shortcut to type with your voice."}</p>
        <a class="btn sm" href="${key ? "#/dictate" : "#/settings/shortcuts"}">${key ? "Add a spelling correction" : "Choose shortcut"}${icon("chevron-right", C.muted, 13)}</a>
      </div>
      <button type="button" class="icon-btn sm" aria-label="Dismiss tip" title="Dismiss" data-act="tip-dismiss" data-id="${id}">${icon("close", C.muted, 16)}</button>
    </section>`;
  }

  function figures(stats, {icon, C}) {
    const apps = Number(stats.apps || 0);
    return `<div class="today-figures">
      <div>${icon("mic", C.muted, 16)}<strong class="today-words">${Number(stats.today_words || 0).toLocaleString()}</strong> words today</div>
      ${stats.saved_minutes == null ? "" : `<div title="Estimated from your dictation time and typing speed">${icon("history", C.muted, 16)}<strong>${Number(stats.saved_minutes).toLocaleString()}</strong> min saved</div>`}
      ${apps ? `<div>${icon("app", C.muted, 16)}<strong class="today-apps">${apps.toLocaleString()}</strong> ${apps === 1 ? "app" : "apps"}</div>` : ""}
    </div>`;
  }

  function recentRows(data, context) {
    const recent = data.recent || [];
    const rows = [];
    for (let i = 0; i < recent.length;) {
      const first = recent[i++];
      if (first.outcome !== "set_aside" || recent[i]?.outcome !== "set_aside") {
        rows.push(todayRow(first, data, context));
        continue;
      }
      const start = i - 1;
      while (recent[i]?.outcome === "set_aside") i++;
      const group = recent.slice(start, i);
      const key = "unclear-" + group[group.length - 1].id;
      rows.push(`<details class="today-unclear" data-row-menu="${context.esc(key)}" ${openMenus.has(key) ? "open" : ""}>
        <summary>Review ${group.length} unclear transcripts <span>Nothing was pasted</span></summary>
        ${group.map(row => todayRow(row, data, context)).join("")}
      </details>`);
    }
    return rows.join("");
  }

  function render(data, context) {
    currentData = data;
    currentContext = context;
    const {esc, icon, C, HERE, state} = context;
    const s = data.stats || {}, a = data.accuracy || {}, receipt = data.receipt || {};
    const steps = setupSteps(data);
    const done = steps.filter((item) => item.done).length;
    const nextStep = steps.find((item) => !item.done && item.action && item.id !== "model");
    const rows = recentRows(data, context);
    const history = data.history?.choice === "keep";
    const mixed = data.recent?.some(row => row.outcome === "asked");
    const label = !history ? "Recent activity" : mixed ? "Today’s dictations & questions" : "Today’s dictations";
    return `<div class="today-page">${header(data, context)}
      ${banners(data, context)}
      ${data.day_one ? "" : guide(data, context)}
      <div class="today-layout"><section class="today-main">
        ${data.day_one ? setupCard(data, steps, done, nextStep, context) : ""}
        <div class="section-head"><h2>${label}</h2>
          ${data.day_one ? "" : `<span class="note today-count">${Number(s.today_count ?? (data.recent || []).length).toLocaleString()} today</span>
            <a class="btn ghost sm" href="#/history">${history ? "All history" : "History settings"}${icon("chevron-right", C.muted, 13)}</a>
            ${history ? `<button type="button" class="icon-btn" data-act="search-history" aria-label="Search history" title="Search history">${icon("search", C.muted, 16)}</button>` : ""}`}
        </div>
        ${data.history?.paused ? '<p class="note">History is paused. New dictations aren’t saved.</p>' : ""}
        <div class="today-list ${data.running ? "" : "stopped"}">
        ${rows || (data.day_one ? `<div class="today-empty"><strong>Nothing said yet</strong><p>Click where you’d type in any app, hold ${shortcut(data.shortcuts?.dictate, esc)} and talk. Let go, and the words land there and show up here.</p></div>` : `<p class="note empty-list">${history ? "No saved dictations today." : "History is off. Your transcripts aren’t saved."}</p>`)}
        ${!data.day_one && Number(s.today_count || 0) > (data.recent || []).length ? `<div class="today-list-foot"><span>${Number(s.today_count) - (data.recent || []).length} more today</span><a class="btn ghost sm" href="#/history">Show all${icon("chevron-down", C.muted, 13)}</a></div>` : ""}
      </div>
      ${history ? (data.earlier || []).map(group => `
        <section class="home-day"><h2>${esc(group.day)} <span>${Number(group.count)}</span></h2>
        <div class="today-list">${recentRows({recent: group.entries, running: data.running}, context)}</div>
        </section>`).join("") : ""}
      </section><aside class="today-rail">
        ${data.day_one ? "" : `<section class="card home-stats"><h2>Today</h2>${figures(s, context)}</section>`}
        ${data.day_one ? `<section class="card summary-card day-one-tip"><h2>${icon("refine", C.muted, 15)}Save a note</h2><p>Type or dictate a note, then edit or copy it later.</p><button type="button" class="btn btn-secondary sm" data-act="flow-window-open" data-tab="notes">Open notes</button></section>` : `<section class="card summary-card">
        <h2>${icon("chart", C.muted, 15)}How well Flow hears you</h2>${a.percent == null ? '<p class="note">Read a short passage to check how accurately Flow hears you.</p>' : `<div class="today-accuracy"><span class="accuracy-number">${a.percent == null ? "—" : `${a.percent}%`}</span><span>of your words come out right the first time</span></div>`}
        ${sparkline(a.series)}
        ${a.previous_percent != null ? `<div class="today-trend">${icon("check", C.green, 13)} ${a.trend === "steady" ? "Unchanged" : a.trend === "down" ? "Down" : "Up"} from ${a.previous_percent}% on ${shortDate(a.previous_at)}</div>` : ""}
        <button type="button" class="btn sm" data-act="check-start" title="Read one paragraph aloud, under a minute">${icon("retry", C.text, 13)}${a.percent == null ? "Check accuracy" : "Measure again"}</button>
      </section><section class="card summary-card"><h2>Privacy</h2>
        <div class="today-privacy">${icon("shield", C.muted, 15)}<span>${esc(receipt.sentence || `Your audio never left ${HERE}.`)}</span></div>
        <button type="button" class="quiet-link" data-act="receipt-open">${receipt.texts ? `See the ${receipt.texts} texts` : "View sharing details"}${icon("chevron-right", C.muted, 13)}</button>
        ${state.receiptItems ? `<div class="receipt-detail">${state.receiptItems.map((item) => `<p><span class="note">${esc(item.agent)} · ${esc(item.kind)}</span>${esc(item.text)}</p>`).join("") || '<p class="note">Nothing left this machine today.</p>'}<button type="button" class="quiet-link" data-act="receipt-close">Hide the texts</button></div>` : ""}
      </section>`}</aside></div></div>`;
  }

  const actions = {
    "home-theme": (element, context) => context.run(async () => {
      const theme = element.dataset.value;
      await context.api("settings/theme", {theme});
      window.flowTheme.apply(theme);
      if (context.current() === "home") context.redraw();
    }, "Theme changed", false),
    "today-workspace": (_element, context) => context.run(async () => {
      await context.api("settings/workspace/add", {});
      return context.fetchPage("home");
    }),
    "today-history-keep": (_element, context) => context.run(async () => {
      await context.api("history/choice", {choice: "keep"});
      return context.fetchPage("home");
    }, "History is on, on this device only"),
    "check-start": (_element, context) => {
      if (context.current() === "home") {
        context.location.hash = "#/dictate";
        context.show(true).then(() => context.run(() => context.api("voice/check", {action: "start"})));
      } else context.run(() => context.api("voice/check", {action: "start"}).then(() => context.fetchPage(context.current())));
    },
    "row-expand": (element, context) => {
      const key = element.dataset.rowKey;
      if (context.state.expandedRows.has(key)) context.state.expandedRows.delete(key);
      else context.state.expandedRows.add(key);
      context.redraw();
    },
    "tip-dismiss": (element, context) => {
      context.state.dismissedTip = element.dataset.id;
      try { localStorage.setItem("flow-tip-dismissed", context.state.dismissedTip); } catch (_) { /* private */ }
      context.redraw();
    },
    "receipt-open": async (_element, context) => {
      try {
        context.state.receiptItems = (await context.api("home/receipt", {})).items;
        context.redraw();
      } catch (error) { context.toast(error.message, true); }
    },
    "receipt-close": (_element, context) => {
      context.state.receiptItems = null;
      context.redraw();
    },
  };

  if (typeof document !== "undefined") {
    document.addEventListener("click", (event) => {
      for (const tool of document.querySelectorAll(".home-tool[open]")) {
        if (!tool.contains(event.target) || event.target.closest("a,button")) tool.open = false;
      }
      const menu = event.target.closest?.(".row-more[data-row-menu] [role=menuitem]")?.closest("details");
      if (menu) {
        openMenus.delete(menu.dataset.rowMenu);
        menu.open = false;
      }
    }, true);
    document.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      const tool = document.querySelector(".home-tool[open]");
      if (tool) {
        tool.open = false;
        tool.querySelector("summary").focus();
      }
    });
    document.addEventListener("toggle", (event) => {
      const menu = event.target.closest?.("details[data-row-menu]");
      if (menu) {
        if (menu.open) openMenus.add(menu.dataset.rowMenu);
        else openMenus.delete(menu.dataset.rowMenu);
      }
    }, true);
    const sync = () => {
      const page = document.getElementById("page");
      if (page.querySelector(".history-skeleton[aria-label='Loading Today']")) {
        page.innerHTML = loadingMarkup();
        return;
      }
      if (!currentData || !currentContext || !document.querySelector("#page > .today-page, #page > .today-loading")) return;
      const status = document.getElementById("status");
      if (!status) return;
      const html = statusMarkup(currentData, currentContext);
      if (status.dataset.todayDesired !== html || status.innerHTML !== status.dataset.todayNormalized) {
        status.innerHTML = html;
        status.dataset.todayDesired = html;
        status.dataset.todayNormalized = status.innerHTML;
      }
      status.dataset.todayHealth = currentData.day_one ? "setting-up" : currentData.health;
    };
    const observer = new MutationObserver(sync);
    observer.observe(document.getElementById("page"), {childList: true});
    observer.observe(document.getElementById("status"), {childList: true});
  }

  window.FlowPages.register("home", {
    load: (context) => {
      currentContext = context;
      if (typeof window !== "undefined" && window.flowTodayFixture) currentData = window.flowTodayFixture;
      return context.api("home");
    },
    render,
    actions,
  });
})();
