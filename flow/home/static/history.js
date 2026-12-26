"use strict";

(() => {
  const view = {kind: "all", query: ""};
  const expanded = new Set();
  let currentData = null;
  let latestContext = null;
  let heardView = null;
  let correction = null;
  let pendingCorrection = null;
  let loadSeq = 0;
  let searchTimer = 0;
  let searchPending = false;

  const FILTERS = [["all", "All"], ["dictated", "Dictated"], ["refined", "Rewritten"],
    ["asked", "Asked"], ["set_aside", "Unclear speech"]];
  const OUTCOMES = {dictated: "Dictated", refined: "Rewritten", asked: "Asked",
    set_aside: "Not pasted", not_pasted: "Not pasted", cancelled: "Cancelled",
    kept_as_said: "Kept as said"};

  function load(context) {
    latestContext = context;
    if (context.location?.hash === "#/history/search") Object.assign(view, {kind: "all", query: ""});
    const seq = ++loadSeq;
    return context.api("history/list", {...view}).then((data) => {
      if (seq !== loadSeq) return null;
      currentData = data;
      return data;
    });
  }

  function highlight(text, query, esc) {
    text = String(text || "");
    query = String(query || "").trim();
    if (!query) return esc(text);
    const folded = text.toLocaleLowerCase();
    const wanted = query.toLocaleLowerCase();
    let at = 0, found = folded.indexOf(wanted, at), html = "";
    while (found >= 0) {
      html += esc(text.slice(at, found)) + `<mark>${esc(text.slice(found, found + query.length))}</mark>`;
      at = found + query.length;
      found = folded.indexOf(wanted, at);
    }
    return html + esc(text.slice(at));
  }

  function outcome(row) {
    return row.outcome === "refined" ? `Rewritten as ${row.style || "a style"}` :
      OUTCOMES[row.outcome] || "Dictated";
  }

  function where(row) {
    if (row.outcome === "set_aside") return row.why || "Speech was unclear";
    if (row.landing) return row.landing;
    if (row.outcome === "not_pasted") return row.note || "Nothing was pasted";
    if (row.outcome === "cancelled") return row.note || "Cancelled before it landed";
    if (row.outcome === "asked") return row.workspace ? `About the ${row.workspace} project` : row.ws ? `About ${row.ws}` : (row.cli || "Ask");
    return row.app ? `Pasted in ${row.app}` : "";
  }

  function actionButtons(row, context) {
    const {esc, icon, C} = context;
    const recoverWord = ["set_aside", "not_pasted"].includes(row.outcome) ? "Paste it" :
      row.outcome === "kept_as_said" ? "Paste again" : "Recover";
    return `<div class="history-actions">
      ${context.playButton?.(row) || ""}
      <button type="button" class="btn btn-quiet sm" data-act="history-copy" data-id="${esc(row.id)}">${icon("copy", C.muted, 14)} Copy</button>
      ${row.recover && row.outcome !== "kept_as_said" ? "" : `<button type="button" class="btn btn-quiet sm" data-act="history-recover" data-id="${esc(row.id)}">${icon("paste", C.muted, 14)} Paste again</button>`}
      <details class="history-more"><summary class="icon-btn sm" title="More: fix a word, what Flow heard, delete" aria-label="More actions">${icon("more", C.muted, 16)}</summary><div class="row-menu history-menu" role="menu">
        <button type="button" role="menuitem" data-act="history-fix" data-id="${esc(row.id)}">Fix a word</button>
        <button type="button" role="menuitem" data-act="history-heard" data-id="${esc(row.id)}">What Flow heard</button>
        <button type="button" role="menuitem" data-act="history-transform" data-id="${esc(row.id)}">Transform a copy</button>
        ${row.playable ? `<button type="button" role="menuitem" data-act="export-clip" data-id="${esc(row.id)}">Save audio to Downloads</button>` : ""}
        <button type="button" role="menuitem" data-act="history-delete" data-id="${esc(row.id)}">Delete</button>
      </div></details>
      ${row.recover && row.outcome !== "kept_as_said" ? `<button type="button" class="btn sm history-recover" data-act="history-recover" data-id="${esc(row.id)}">${recoverWord}</button>` : ""}
    </div>`;
  }

  function heardWords(detail, context) {
    const esc = context.esc;
    const remaining = [...(detail.words || [])];
    return String(detail.heard || "").split(/(\s+)/).map((part) => {
      if (!part || /^\s+$/.test(part)) return esc(part);
      const plain = part.replace(/^\W+|\W+$/g, "").toLocaleLowerCase();
      const index = remaining.findIndex((word) => word.word.toLocaleLowerCase() === plain);
      if (index < 0) return esc(part);
      const word = remaining.splice(index, 1)[0];
      if (!word.unsure) return `<span>${esc(part)}</span>`;
      const raw = Number(word.score);
      const confidence = word.scale === "token" ? Math.exp(raw) : raw;
      const percent = Math.round(confidence * 100);
      return `<button type="button" class="history-unsure" data-act="heard-correction" data-wrong="${esc(word.word)}" title="Not sure: ${percent}%" aria-label="${esc(part)}, unsure, ${percent}% confidence">${esc(part)}<span class="history-unsure-score">${percent}%</span></button>`;
    }).join("");
  }

  function fixedWords(detail, context) {
    const esc = context.esc;
    const heard = String(detail.heard || "").split(/\s+/).filter(Boolean);
    const corrected = String(detail.corrected || "").split(/\s+/).filter(Boolean);
    const plain = (word) => word.replace(/^\W+|\W+$/g, "").toLocaleLowerCase();
    // After removing hesitations, positions no longer identify the same words.
    if (heard.length !== corrected.length) return esc(detail.corrected || "");
    const changes = [];
    for (let index = 0; index < Math.max(heard.length, corrected.length); index += 1) {
      if (plain(heard[index] || "") !== plain(corrected[index] || "")) {
        changes.push([heard[index] || "", corrected[index] || ""]);
      }
    }
    if (changes.length) {
      return `${changes.length} word${changes.length === 1 ? "" : "s"} fixed: ` + changes.map(([wrong, right]) =>
        `<span class="history-fix-mark">${esc(wrong)} <span aria-hidden="true">→</span> ${esc(right)}</span>`).join(", ");
    }
    return esc(heard.join(" ") === corrected.join(" ") ? "No word changed." : "Capitals and full stops. No word changed.");
  }

  function correctionSuggestions(detail, context) {
    if (correction || pendingCorrection) return "";
    const heard = String(detail.heard || "").split(/\s+/).map((word) => word.replace(/^\W+|\W+$/g, "").toLocaleLowerCase());
    const fixed = String(detail.corrected || "").split(/\s+/);
    if (heard.length !== fixed.length) return "";
    return (detail.words || []).filter((word) => word.unsure).map((word) => {
      const index = heard.indexOf(word.word.toLocaleLowerCase());
      const right = index >= 0 ? fixed[index]?.replace(/^\W+|\W+$/g, "") : "";
      if (!right || right.toLocaleLowerCase() === word.word.toLocaleLowerCase()) return "";
      return `<button type="button" class="btn sm history-suggestion" data-act="heard-suggestion" data-wrong="${context.esc(word.word)}" data-right="${context.esc(right)}">Always write “${context.esc(right)}” for “${context.esc(word.word)}”</button>`;
    }).join("");
  }

  function correctionForm(context) {
    if (!correction || !heardView || correction.id !== heardView.id) return "";
    const esc = context.esc;
    if (pendingCorrection) {
      return `<div class="history-correction-confirm" role="alert"><strong>Always write “${esc(pendingCorrection.right)}” for “${esc(pendingCorrection.wrong)}”?</strong><div class="history-correction-actions"><button type="button" class="btn primary sm" data-act="history-correction-yes">Yes, always</button><button type="button" class="btn sm" data-act="history-correction-no">Not now</button></div></div>`;
    }
    return `<div class="history-correction" aria-label="Fix a word"><label>Flow heard<input class="input" data-history-fix="wrong" aria-label="Word Flow heard" value="${esc(correction.wrong)}"></label><label>Write<input class="input" data-history-fix="right" aria-label="Word to write" value="${esc(correction.right)}" placeholder="queue"></label><div class="history-correction-actions"><button type="button" class="btn sm" data-act="history-fix-always">Always write it</button><button type="button" class="btn ghost sm" data-act="history-fix-here">Fix this entry</button><button type="button" class="btn ghost sm" data-act="history-fix-cancel">Cancel</button></div></div>`;
  }

  function renderHeard(context) {
    if (!heardView) return "";
    return `<section class="history-heard" aria-label="What Flow heard">
      <div class="history-layer"><span class="history-layer-name">What Flow heard</span><span>${heardWords(heardView, context)}</span></div>
      <div class="history-layer"><span class="history-layer-name">Flow fixed</span><span>${fixedWords(heardView, context)}</span></div>
      <div class="history-layer"><span class="history-layer-name">${heardView.outcome === "refined" || heardView.kind === "refined" ? "Rewritten text" : "Landed"}</span><span>${context.esc(heardView.landed)}</span></div>
      <div class="history-actions">
        ${context.playButton?.(heardView) || ""}
        ${heardView.heard && heardView.heard !== heardView.landed ?
          `<button type="button" class="btn sm" data-act="history-copy" data-source="heard" data-id="${context.esc(heardView.id)}">Copy original words</button>` : ""}
      </div>
      <div class="history-suggestions">${correctionSuggestions(heardView, context)}</div>
      ${correctionForm(context)}
    </section>`;
  }

  function historyRow(row, data, context) {
    const esc = context.esc;
    const key = row.id || row.text;
    const words = row.words || String(row.text || "").trim().split(/\s+/).filter(Boolean).length;
    const long = words > 40 || String(row.text || "").length > 260;
    const isExpanded = expanded.has(key);
    const tone = row.outcome === "set_aside" ? "needs-you" : ["not_pasted", "cancelled"].includes(row.outcome) ? "wrong" : row.outcome === "asked" ? "ask" : row.outcome === "refined" ? "refine" : "";
    const glyph = row.outcome === "asked" ? "ask" : row.outcome === "refined" ? "refine" : row.outcome === "set_aside" ? "warning" : ["not_pasted", "cancelled"].includes(row.outcome) ? "error" : "mic";
    return `<article class="history-item${["set_aside", "not_pasted"].includes(row.outcome) ? " is-recoverable" : ""}${row.outcome === "set_aside" ? " is-set-aside" : ""}${["not_pasted", "cancelled"].includes(row.outcome) ? " is-wrong" : ""}${heardView && heardView.id === row.id ? " is-focus" : ""}" data-row="${esc(key)}">
      <span class="history-time">${esc(row.time || "")}</span><div class="history-row-body">
        <div class="history-words${long && !isExpanded ? " is-clamped" : ""}" data-text="${esc(row.id)}">${highlight(row.text, data.query, esc)}</div>
        ${row.answer ? `<div class="history-answer">${highlight(row.answer, data.query, esc)}</div>` : ""}
        ${long ? `<button type="button" class="history-show-all" data-act="row-expand" data-row-key="${esc(key)}">${isExpanded ? "Show less" : `Show all ${words} words`}</button>` : ""}
        ${heardView && heardView.id === row.id ? renderHeard(context) : ""}
        <div class="history-meta"><span class="tag ${tone}">${context.icon(glyph, context.C.muted, 12)} ${esc(outcome(row))}</span><span>${esc(where(row))}</span>${actionButtons(row, context)}</div>
      </div></article>`;
  }

  function header(data, context, loading = false) {
    const total = Number(data.total_count || 0);
    const enabled = data.choice !== "" && data.choice !== "off";
    const subtitle = !enabled ? "Choose whether to save your transcripts." : `${total.toLocaleString()} ${total === 1 ? "entry" : "entries"} · Last ${context.esc(data.days || 30)} days`;
    return `<div class="page-head history-head"><div class="grow"><h1>History</h1><p class="sub">${subtitle}</p></div>${enabled ? `<div class="history-head-actions"><button type="button" class="btn" data-act="${data.paused ? "history-resume" : "history-pause"}" ${loading ? "disabled" : ""}>${context.icon(data.paused ? "play" : "pause", context.C.text, 14)} ${data.paused ? "Resume history" : "Pause history"}</button></div>` : ""}</div>`;
  }

  function toolbar(data, context, loading = false) {
    const esc = context.esc;
    return `<div class="history-toolbar"><label class="history-search">${context.icon("search", context.C.soft, 16)}<input id="history-q" type="text" role="searchbox" value="${esc(view.query)}" placeholder="Search what you said" aria-label="Search history" ${loading ? "disabled" : ""}></label>
      <div class="seg history-filters" role="group" aria-label="Filter History">${FILTERS.map(([kind, label]) => `<button type="button" aria-pressed="${view.kind === kind}" data-act="history-kind" data-value="${kind}" ${loading ? "disabled" : ""}>${label}<span class="count">${Number(data.counts?.[kind] || 0).toLocaleString()}</span></button>`).join("")}</div></div>`;
  }

  function render(data, context) {
    latestContext = context;
    currentData = data;
    const searching = searchPending || (typeof document !== "undefined" && document.activeElement?.id === "history-q");
    if (!searching) {
      view.kind = data.kind || view.kind;
      if (typeof data.query === "string") view.query = data.query;
    }
    if (data.choice === "") {
      return `${header({...data, total_count: 0}, context)}<section class="card history-choice"><h2>Keep what you said on ${context.HERE}?</h2><p class="note">Flow stores transcripts on this device for ${context.esc(data.days || 30)} days. Playback keeps audio on this device for 7 days for replay and local auto-training. Change it in Settings.</p><div class="history-choices"><button type="button" class="btn" data-act="history-keep">Keep history</button><button type="button" class="btn" data-act="history-decline">Don’t keep</button></div></section>`;
    }
    if (data.choice === "off") {
      return `${header(data, context)}<section class="card history-choice"><h2>History is off</h2><p class="note">Flow keeps times and word counts, never the words. Today: ${Number(data.today?.words || 0).toLocaleString()} words.</p><button type="button" class="btn" data-act="history-keep" ${data.profile ? "" : "disabled"}>Keep for ${context.esc(data.days || 30)} days</button></section>`;
    }
    const groups = data.groups || [];
    const list = groups.map((group) => `<section class="history-day"><div class="history-daybar">${context.esc(group.day)} · ${group.count.toLocaleString()}${data.query ? ` ${group.count === 1 ? "match" : "matches"}` : ""}</div>${group.entries.map((row) => historyRow(row, data, context)).join("")}</section>`).join("");
    const empty = data.query ? `<div class="history-empty"><strong>Nothing you said matches “${context.esc(data.query)}”</strong><p>Searched the last ${context.esc(data.days)} days.</p><button type="button" class="btn sm" data-act="history-clear-search">Clear search</button></div>` :
      `<div class="history-empty"><strong>${data.total_count ? "Nothing of this kind is kept yet." : "Nothing kept yet."}</strong>${data.paused ? "" : view.kind === "all" ? "<p>Dictate something, and it shows up here the moment it lands.</p>" : '<button type="button" class="btn sm" data-act="history-kind" data-value="all">Show all history</button>'}</div>`;
    return `${header(data, context)}${data.paused ? `<section class="history-paused" role="status">${context.icon("pause", context.C.amber, 16)}<span>Paused: nothing you say is kept until you resume, or until Flow restarts.</span><button type="button" class="btn sm" data-act="history-resume">Resume</button></section>` : ""}${data.error ? `<section class="history-error" role="alert">${context.esc(data.error)}</section>` : ""}<div class="history-page">${toolbar(data, context)}<div class="history-list">${list || empty}</div>${data.more ? `<div class="history-list-foot">Showing ${data.entries.length.toLocaleString()} of ${data.match_count.toLocaleString()} · search to find the rest</div>` : ""}</div>`;
  }

  function loading(context) {
    const data = currentData || {days: 30, counts: {}, paused: false};
    const rows = Array.from({length: 8}, () => `<div class="history-item history-skeleton-row"><span class="skel history-sk-time"></span><div class="history-skeleton-body"><span class="skel history-sk-words"></span><span class="skel history-sk-meta"></span></div></div>`).join("");
    return `${header(data, context, true)}<div class="history-page history-loading">${toolbar(data, context, true)}<div class="history-list" aria-label="Loading History">${rows}</div></div>`;
  }

  function refresh(context, message) {
    return context.run(async () => load(context), message);
  }

  function findEntry(id) {
    return (currentData?.entries || []).find((row) => row.id === id);
  }

  async function openHeard(element, context, fix = false) {
    try {
      heardView = {...(findEntry(element.dataset.id) || {}),
        ...(await context.api("history/heard", {id: element.dataset.id}))};
      correction = fix ? {id: heardView.id, wrong: "", right: ""} : null;
      pendingCorrection = null;
      context.redraw();
      const page = document.getElementById("page");
      if (page) page.scrollTop = 0;
      if (fix) document.querySelector("[data-history-fix='wrong']")?.focus();
    } catch (error) { context.toast(error.message, true); }
  }

  async function applyCorrection(context, always) {
    if (!correction) return;
    const wrong = correction.wrong.trim(), right = correction.right.trim();
    if (!wrong || !right) {
      context.toast("Say what Flow wrote, and what you said", true);
      return;
    }
    const id = correction.id;
    if (always && !pendingCorrection) {
      pendingCorrection = {id, wrong, right};
      context.redraw();
      return;
    }
    pendingCorrection = null;
    await context.run(async () => {
      await context.api("history/fix", {id, wrong, right, always, confirmed: true, ...view});
      correction = null;
      heardView = null;
      return load(context);
    }, always ? `${wrong} becomes ${right} from now on` : "Fixed in this entry");
  }

  const actions = {
    "history-kind": (element, context) => {
      clearTimeout(searchTimer);
      searchTimer = 0;
      searchPending = false;
      view.kind = element.dataset.value;
      heardView = correction = pendingCorrection = null;
      refresh(context);
    },
    "history-clear-search": (_element, context) => {
      clearTimeout(searchTimer);
      searchTimer = 0;
      searchPending = false;
      view.query = "";
      refresh(context);
    },
    "history-pause": (_element, context) => context.run(async () => {
      await context.api("history/pause", {paused: true, ...view});
      return load(context);
    }, "Paused — nothing is kept until you resume"),
    "history-resume": (_element, context) => context.run(async () => {
      await context.api("history/pause", {paused: false, ...view});
      return load(context);
    }, "Keeping again"),
    "history-keep": (_element, context) => context.run(() => context.api("history/choice", {choice: "keep"}), "History is on"),
    "history-decline": (_element, context) => context.run(() => context.api("history/choice", {choice: "off"}), "Nothing you say will be kept"),
    "history-transform": (element, context) => {
      const row = findEntry(element.dataset.id);
      if (row) context.openTransforms({historyText: row.text});
    },
    "history-copy": async (element, context) => {
      const original = element.dataset.source === "heard";
      const row = original ? heardView : findEntry(element.dataset.id);
      if (!row || row.id !== element.dataset.id) return;
      try {
        await navigator.clipboard.writeText(original ? row.heard : row.text);
        context.toast(original ? "Original words copied" : "Copied");
      } catch (_) { context.toast("Could not copy — select the text and copy it", true); }
    },
    "history-recover": (element, context) => context.run(async () => {
      await context.api("history/recover", {id: element.dataset.id, ...view});
      return load(context);
    }, "Pasted"),
    "history-heard": (element, context) => openHeard(element, context),
    "history-fix": (element, context) => openHeard(element, context, true),
    "heard-close": (_element, context) => {
      heardView = correction = pendingCorrection = null;
      context.redraw();
    },
    "heard-correction": (element, context) => {
      if (!heardView) return;
      correction = {id: heardView.id, wrong: element.dataset.wrong, right: ""};
      pendingCorrection = null;
      context.redraw();
      document.querySelector("[data-history-fix='right']")?.focus();
    },
    "heard-suggestion": (element, context) => {
      if (!heardView) return;
      correction = {id: heardView.id, wrong: element.dataset.wrong, right: element.dataset.right};
      pendingCorrection = {...correction};
      context.redraw();
    },
    "history-fix-always": (_element, context) => applyCorrection(context, true),
    "history-fix-here": (_element, context) => applyCorrection(context, false),
    "history-correction-yes": (_element, context) => applyCorrection(context, true),
    "history-correction-no": (_element, context) => {
      pendingCorrection = null;
      context.redraw();
    },
    "history-fix-cancel": (_element, context) => {
      correction = pendingCorrection = null;
      context.redraw();
    },
    "history-delete": (element, context) => context.run(async () => {
      await context.api("history/delete", {id: element.dataset.id, ...view});
      heardView = correction = pendingCorrection = null;
      return load(context);
    }, "Deleted"),
    "row-expand": (element, context) => {
      const key = element.dataset.rowKey;
      if (expanded.has(key)) expanded.delete(key); else expanded.add(key);
      context.redraw();
    },
  };

  function unmount() {
    clearTimeout(searchTimer);
    searchTimer = 0;
    searchPending = false;
    loadSeq++;
    heardView = correction = pendingCorrection = null;
  }

  document.addEventListener("input", (event) => {
    const element = event.target;
    if (element.id === "history-q") {
      view.query = element.value;
      clearTimeout(searchTimer);
      searchPending = true;
      searchTimer = setTimeout(() => {
        searchTimer = 0;
        searchPending = false;
        if (latestContext && (!latestContext.current || latestContext.current() === "history")) {
          refresh(latestContext);
        }
      }, 250);
    }
    if (element.dataset?.historyFix && correction) correction[element.dataset.historyFix] = element.value;
  });
  document.addEventListener("keydown", (event) => {
    if (latestContext?.current && latestContext.current() !== "history") return;
    if (event.key === "Escape" && (pendingCorrection || heardView)) {
      pendingCorrection = correction = heardView = null;
      latestContext?.redraw();
    }
    if (event.key === "Enter" && event.target.dataset?.historyFix) {
      event.preventDefault();
      applyCorrection(latestContext, true);
    }
  });
  if (typeof window !== "undefined") {
    window.addEventListener?.("hashchange", () => {
      if (latestContext?.current && latestContext.current() !== "history") unmount();
    });
  }

  window.FlowPages.register("history", {
    load,
    render,
    loading,
    unmount,
    busy: () => searchPending || (typeof document !== "undefined" && document.activeElement?.id === "history-q"),
    actions,
  });
  window.FlowHistory = Object.freeze({
    loading: () => loading(latestContext),
    capture: (data) => {
      currentData = data;
      const page = document.getElementById("page");
      if (page && latestContext) page.innerHTML = render(data, latestContext);
    },
  });
})();
