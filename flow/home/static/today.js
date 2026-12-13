"use strict";

(() => {
  let storedDismissedTip = "";
  try { storedDismissedTip = localStorage.getItem("flow-tip-dismissed") || ""; } catch (_) { /* private */ }

  const rowKey = (row) => row.id || row.text;
  const wordCount = (row) => row.words || String(row.text || "").trim().split(/\s+/).filter(Boolean).length;
  const OUTCOME_WORD = {
    dictated: "Dictated", refined: "Refined", asked: "Asked", set_aside: "Set aside",
    not_pasted: "Not pasted", cancelled: "Cancelled", kept_as_said: "Kept as said",
  };

  function outcomeLabel(row) {
    return row.outcome === "refined" ? `Refined as ${row.style || "a style"}` :
      OUTCOME_WORD[row.outcome] || "Dictated";
  }

  function rowActions(row, stopped, esc) {
    const recoverWord = ["set_aside", "not_pasted"].includes(row.outcome) ? "Paste it" :
      row.outcome === "kept_as_said" ? "Paste again" : "Recover";
    return `<span class="today-actions">
      ${row.recover && row.outcome !== "kept_as_said" ? `<button type="button" class="btn sm recover-action" data-act="history-recover" data-id="${esc(row.id)}" ${stopped ? "disabled" : ""}>${recoverWord}</button>` : ""}
      <button type="button" class="btn ghost sm" data-act="history-copy" data-id="${esc(row.id)}">Copy</button>
      <button type="button" class="btn ghost sm" data-act="history-recover" data-id="${esc(row.id)}" ${stopped ? "disabled" : ""}>Paste again</button>
      <details class="row-more"><summary class="btn ghost sm">More</summary><div class="row-menu">
        <button type="button" data-act="history-fix" data-id="${esc(row.id)}">Fix a word</button>
        <button type="button" data-act="history-heard" data-id="${esc(row.id)}">What Flow heard</button>
        <button type="button" data-act="history-delete" data-id="${esc(row.id)}">Delete</button>
      </div></details>
    </span>`;
  }

  function todayRow(row, running = true, context) {
    const {esc, icon, C, state, renderHeard} = context;
    const key = rowKey(row), expanded = state.expandedRows.has(key), count = wordCount(row);
    const long = count > 40 || String(row.text || "").length > 260;
    const where = row.app ? `Pasted in ${row.app}` : row.outcome === "set_aside" ? "Too quiet to be sure it was you" :
      row.outcome === "not_pasted" ? "Nothing was pasted" : row.outcome === "asked" ? (row.cli || "Agent") : "";
    return `<article class="today-row ${["set_aside", "not_pasted"].includes(row.outcome) ? "aside" : ""}" tabindex="0" data-row="${esc(key)}">
      <div class="today-meta"><span class="outcome ${["set_aside", "not_pasted", "cancelled"].includes(row.outcome) ? "bad" : ""}">${icon(row.outcome === "asked" ? "chat" : row.outcome === "refined" ? "pencil" : "mic", row.outcome === "asked" ? C.ask : row.outcome === "refined" ? C.refine : C.muted, 14)}${esc(outcomeLabel(row))}</span><span class="note grow">${esc(where)}</span><span class="note">${esc(row.time || "")}</span>${rowActions(row, !running, esc)}</div>
      <p class="today-text ${long && !expanded ? "clamped" : ""}" data-text="${esc(row.id)}">${esc(row.text)}</p>
      ${long ? `<button type="button" class="quiet-link" data-act="row-expand" data-row-key="${esc(key)}">${expanded ? "Show less" : `Show all ${wordCount(row)} words`}</button>` : ""}
      ${state.heardView && state.heardView.id === row.id ? renderHeard(state.heardView) : ""}
    </article>`;
  }

  function render(data, context) {
    const {esc, icon, C, HERE, state} = context;
    const s = data.stats || {}, a = data.accuracy || {}, receipt = data.receipt || {};
    const done = data.setup.filter((item) => item.done).length + (data.history.choice ? 1 : 0);
    const steps = [...data.setup, {id: "history", title: "History", done: Boolean(data.history.choice),
      detail: data.history.choice === "keep" ? "On, on this device only" : data.history.choice === "off" ? "Off" : "Choose whether to keep your words", page: "history"}];
    const rows = (data.recent || []).map((row) => todayRow(row, data.running, context)).join("");
    const example = todayRow({id: "", text: "Rename the config flag and keep the old name working.", outcome: "dictated", app: "VS Code", time: "Example"}, true, context);
    const dismissedTip = state.dismissedTip || storedDismissedTip;
    const tips = (data.tips || []).filter((tip) => tip.id !== dismissedTip).slice(0, 1);
    return `<div class="page-head"><div class="grow"><h1>Today</h1><p class="sub">${data.day_one ? "Welcome to Flow. Your first words will appear here." : "What you said today, and where it landed."}</p></div><a class="btn ghost sm" href="#/history">All history</a></div>
      ${!data.agent_available ? `<section class="card tight no-agent"><div class="row">${icon("chat", C.muted, 18)}<strong class="grow">Dictation is ready. Refine and Ask are off.</strong><a class="btn sm" href="#/models">Choose an agent</a></div></section>` : ""}
      ${data.day_one ? `<section class="card setup-today"><div class="row"><h2 class="grow">Finish setting up</h2><span class="note">${done} of ${steps.length}</span></div>
        <div class="progress green"><div data-w="${Math.round(done / steps.length * 100)}"></div></div>
        ${steps.map((item) => `<div class="check ${item.done ? "done" : ""}">${icon(item.done ? "circlecheck" : "circle", item.done ? C.green : C.dim, 18)}<div class="text"><b>${esc(item.title)}</b><span class="note">${esc(item.detail)}</span></div>${item.done ? "" : `<a class="btn sm" href="#/${esc(item.page)}">Open</a>`}</div>`).join("")}
        ${data.model.state === "loading" ? `<div class="row"><span class="note grow">Downloading the speech model</span><span class="note">${Math.round((data.model.progress || 0) * 100)}%</span></div><div class="progress"><div data-w="${Math.round((data.model.progress || 0) * 100)}"></div></div>` : ""}
      </section>` : ""}
      <div class="today-layout"><section class="today-list"><div class="row section-head"><h2 class="grow">Your words</h2><span class="note">${Number(s.today_words || 0).toLocaleString()} words today</span></div>
        ${rows || (data.day_one ? `<div class="example-row"><span class="badge">Example</span>${example}</div>` : '<p class="note empty-list">Nothing yet. Hold your dictation keys and say something.</p>')}
      </section><aside class="today-rail"><section class="card summary-card">
        <h2>How well Flow hears you</h2><div class="accuracy-number">${a.percent == null ? "—" : `${a.percent}%`}</div>
        <p class="note">of your words come out right the first time${a.previous_percent != null ? `, ${a.trend === "steady" ? "unchanged" : a.trend === "down" ? "down" : "up"} from ${a.previous_percent}% last time` : ""}.</p>
        <button type="button" class="btn sm" data-act="check-start">Measure again</button>
        <hr class="rule"><h2>What left ${HERE} today</h2><p class="note">${esc(receipt.sentence || "")}</p>
        <button type="button" class="quiet-link" data-act="receipt-open">Show what left</button>
        ${state.receiptItems ? `<div class="receipt-detail">${state.receiptItems.map((item) => `<p><span class="note">${esc(item.agent)} · ${esc(item.kind)}</span>${esc(item.text)}</p>`).join("") || '<p class="note">Nothing left this machine today.</p>'}<button type="button" class="quiet-link" data-act="receipt-close">Hide the texts</button></div>` : ""}
        ${tips.map((tip) => `<hr class="rule"><div class="tip-line"><strong>${esc(tip.title)}</strong><button type="button" class="icon-btn" aria-label="Dismiss tip" data-act="tip-dismiss" data-id="${esc(tip.id)}">${icon("x", C.soft, 13)}</button><p class="note">${esc(tip.text)}</p></div>`).join("")}
      </section></aside></div>`;
  }

  const actions = {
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

  window.FlowPages.register("home", {
    load: "home",
    render,
    row: todayRow,
    loading: () => `<div class="page-head"><div class="grow"><h1>Today</h1></div></div><div class="today-layout"><div class="history-skeleton" aria-label="Loading Today">${'<div class="skeleton-row"></div>'.repeat(5)}</div><div class="skeleton-row"></div></div>`,
    actions,
  });
})();
