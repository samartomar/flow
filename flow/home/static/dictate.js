"use strict";

(() => {
  let latestContext = null;

  function view(context) {
    if (!context.state.dictate) context.state.dictate = {tab: "corrections", adding: false};
    return context.state.dictate;
  }

  function keycaps(shortcut, context) {
    const mac = context.HERE.toLowerCase().includes("mac");
    const names = mac ? {ctrl: "⌃", win: "⌘", alt: "⌥", shift: "⇧"}
      : {ctrl: "Ctrl", win: "Win", alt: "Alt", shift: "Shift"};
    return String(shortcut || "").split("+").filter(Boolean)
      .map((key) => `<span class="kbd">${context.esc(names[key] || key)}</span>`).join("");
  }

  function header(context) {
    return `<div class="page-head dictate-head"><div class="grow"><h1>Dictate</h1><p class="sub">What Flow writes when you talk, and how well it hears you</p></div><div class="right"><span class="t-caption">Hold <span class="keys">${keycaps(context.shortcuts?.dictate, context)}</span> to dictate</span></div></div>`;
  }

  function tabs(state) {
    return `<div class="tabsline dictate-tabs" role="tablist" aria-label="Dictate">${[
      ["corrections", "Corrections"], ["say", "Things you can say"], ["voice", "Your voice"],
    ].map(([id, label]) => `<button type="button" role="tab" aria-selected="${state.tab === id}" class="tab ${state.tab === id ? "on" : ""}" data-act="dictate-tab" data-value="${id}">${label}</button>`).join("")}</div>`;
  }

  function corrections(data, context) {
    const c = data.corrections;
    const offers = c.learned.filter((pair) => pair.status === "offer");
    const rows = c.pairs.map((pair) => `<div class="pair"><span class="from">${context.esc(pair.wrong)}</span><span class="arrow">${context.icon("send", context.C.soft, 16)}</span><span>${context.esc(pair.right)}</span><span class="src">${context.esc(pair.source)}</span><span class="n">${pair.used ? `${pair.used} times` : "Not yet"}</span></div>`).join("");
    const learned = offers.length ? `<div class="offer offer-explain">${context.icon("info", context.C.soft, 16)}<div class="what"><b>Seen misheard in ${context.esc(c.project || "your project")}</b><div class="t-caption">Names from your project that Flow wrote wrong and you fixed. Each is offered once.</div></div></div>${offers.map((pair) => `<div class="offer"><span class="from">${context.esc(pair.wrong)}</span>${context.icon("send", context.C.soft, 16)}<span class="offer-right">${context.esc(pair.right)}</span><button type="button" class="btn btn-secondary sm" data-act="learned" data-action="never" data-wrong="${context.esc(pair.wrong)}" data-right="${context.esc(pair.right)}">Not this one</button><button type="button" class="btn btn-secondary sm" data-act="learned" data-action="fix" data-wrong="${context.esc(pair.wrong)}" data-right="${context.esc(pair.right)}">Keep</button></div>`).join("")}` : "";
    return `<div class="toolbar dictate-toolbar"><span class="ink-2">${c.pairs.length} of ${c.cap} pairs</span><button type="button" class="btn btn-primary sm" data-act="correction-open">${context.icon("plus", context.C.primary, 16)} Add a correction</button></div><div class="today dictate-pairs"><div class="pair pair-head"><span>When Flow writes</span><span></span><span>Write instead</span><span>From</span><span>Used</span></div>${rows || '<p class="empty">No corrections yet. Add one by example.</p>'}${learned}</div>`;
  }

  function commands(data, context) {
    return `<div class="card dictate-commands"><div class="cmds">${data.commands.map((row) => `<div class="cmd"><b>“${context.esc(row.say)}”</b><span>${context.esc(row.does)}</span></div>`).join("")}</div></div>`;
  }

  function date(at) {
    return new Intl.DateTimeFormat("en-GB", {day: "numeric", month: "short"}).format(new Date(at * 1000));
  }

  function voice(data, context) {
    const v = data.voice, a = v.accuracy || {}, tune = v.tune || {}, last = tune.last;
    const previousAt = v.history?.length > 1 ? v.history[v.history.length - 2].at : null;
    const trend = a.previous_percent == null ? "No earlier measurement to compare" :
      `${a.trend === "down" ? "Down" : a.trend === "steady" ? "Unchanged" : "Up"} from ${a.previous_percent}%${previousAt ? ` on ${date(previousAt)}` : ""}`;
    const history = (v.history || []).map((row) => `${Math.round(100 - row.errors_per_hundred)}% on ${date(row.at)}`).join("; ");
    const tuned = last ? `${context.esc(last.device || "Your microphone")}, this room` : "Not tuned to this room yet";
    const tunedDate = last?.at ? last.at.replace(/^0/, "").replace(/ \d{4}$/, "") : "";
    const tuning = !["idle", "done", "failed"].includes(tune.state);
    const tuneAction = tune.state === "listening" && tune.enough ? "tune-finish" : "tune-start";
    const tuneLabel = tune.state === "listening" && tune.enough ? "Finish tuning" : tuning ? "Tuning…" : "Tune again";
    const checkAction = v.check.state === "ready" ? "check-record" : v.check.state === "recording" ? "check-stop" : "check-start";
    const checkLabel = v.check.state === "ready" ? "Record sentence" : v.check.state === "recording" ? "Stop recording" : v.check.state === "decoding" ? "Decoding…" : "Measure again";
    const measuring = v.check.state === "decoding";
    const cancelCheck = ["ready", "recording", "decoding"].includes(v.check.state)
      ? '<button type="button" class="btn btn-secondary sm" data-act="check-cancel">Cancel</button>' : "";
    const checkDetail = v.check.state === "ready" ? [v.check.note, v.check.sentence].filter(Boolean).join(" · ") : v.check.state === "recording" ? `Recording sentence ${v.check.index + 1} of ${v.check.total}` : v.check.note || v.check.error || trend;
    const names = v.languages.choices.filter((row) => v.languages.selected.includes(row.code)).map((row) => row.name);
    return `<div class="rows dictate-voice"><div class="row"><span class="name">Accuracy</span><span class="value">${a.percent == null ? "Not measured yet" : `${a.percent}% of your words right the first time`}<span class="sub" title="${context.esc(history)}">${context.esc(checkDetail)}</span></span><span class="check-actions">${cancelCheck}<button type="button" class="btn btn-secondary sm" data-act="${checkAction}" ${measuring ? "disabled" : ""}>${checkLabel}</button></span></div><div class="row"><span class="name">Tuned to</span><span class="value">${tuned}<span class="sub">${last ? `${tune.seconds || 45} s of your voice${tunedDate ? `, on ${context.esc(tunedDate)}` : ""}` : "Read a short passage so Flow can hear this room"}</span></span><button type="button" class="btn btn-secondary sm" data-act="${tuneAction}" ${tuning && tuneAction === "tune-start" ? "disabled" : ""}>${tuneLabel}</button></div><div class="row"><span class="name">Languages</span><span class="value">${context.esc(names.join(", "))}<span class="sub">${context.esc(v.languages.unsupported)}</span></span><button type="button" class="btn btn-secondary sm" data-act="languages-change">Change</button></div></div>`;
  }

  function modal(context) {
    return `<div class="dictate-scrim"><section class="dialog dictate-dialog" role="dialog" aria-modal="true" aria-labelledby="dictate-add-title"><header><h2 id="dictate-add-title">Add a correction</h2><button type="button" class="icon-btn" aria-label="Close" data-act="correction-close">${context.icon("close", context.C.soft, 16)}</button></header><div class="body"><div class="field"><label for="dictate-fix-wrong">When Flow writes</label><input id="dictate-fix-wrong" class="input" maxlength="40" autofocus></div><div class="field"><label for="dictate-fix-right">Write instead</label><input id="dictate-fix-right" class="input" maxlength="40"></div><span class="help dictate-voice-help">${context.icon("mic", context.C.soft, 16)} Not sure what Flow writes? Hold the keys and say the word.</span></div><footer><button type="button" class="btn btn-secondary" data-act="correction-close">Cancel</button><button type="button" class="btn btn-primary" data-act="correction-add">Add</button></footer></section></div>`;
  }

  function render(data, context) {
    latestContext = context;
    context.shortcuts = data.shortcuts;
    const state = view(context);
    const body = state.tab === "say" ? commands(data, context) :
      state.tab === "voice" ? voice(data, context) : corrections(data, context);
    return `${header(context)}<div class="dictate-body">${tabs(state)}${body}</div>${state.adding ? modal(context) : ""}`;
  }

  const actions = {
    "dictate-tab": (element, context) => {
      view(context).tab = element.dataset.value;
      view(context).adding = false;
      context.redraw();
    },
    "correction-open": (_element, context) => {
      view(context).adding = true;
      context.redraw();
      document.getElementById("dictate-fix-wrong")?.focus();
    },
    "correction-close": (_element, context) => {
      view(context).adding = false;
      context.redraw();
      document.querySelector("[data-act='correction-open']")?.focus();
    },
    "correction-add": (_element, context) => {
      const wrong = document.getElementById("dictate-fix-wrong").value.trim();
      const right = document.getElementById("dictate-fix-right").value.trim();
      if (!wrong || !right) return;
      return context.run(async () => {
        const page = await context.api("dictate/correction", {wrong, right});
        view(context).adding = false;
        context.toast(`Flow writes ${right} when it hears “${wrong}”.`, false, {
          title: "Correction added",
          label: "Undo",
          action: () => context.run(async () => {
            await context.api("voice/correction/remove", {wrong, expected_right: right});
            return context.fetchPage(context.current());
          }, "Correction removed"),
        });
        return page;
      }, "", true, {
        title: "Couldn’t add the correction",
        label: "Review correction",
        action: () => document.getElementById("dictate-fix-wrong")?.focus(),
      });
    },
    learned: (element, context) => {
      const body = {wrong: element.dataset.wrong, right: element.dataset.right,
        action: element.dataset.action, page: "dictate"};
      context.run(() => context.api("voice/learned", body));
    },
    "check-start": (_element, context) => {
      return context.run(() => context.api("voice/check", {action: "start", page: "dictate"}));
    },
    "check-record": (_element, context) => {
      return context.run(() => context.api("voice/check", {action: "record", page: "dictate"}));
    },
    "check-cancel": (_element, context) => {
      return context.run(() => context.api("voice/check", {action: "cancel", page: "dictate"}));
    },
    "check-stop": (_element, context) => {
      return context.run(() => context.api("voice/check", {action: "stop", page: "dictate"}));
    },
    "tune-start": (_element, context) => {
      return context.run(() => context.api("voice/tune", {action: "start", page: "dictate"}));
    },
    "tune-finish": (_element, context) => {
      return context.run(() => context.api("voice/tune", {action: "finish", page: "dictate"}));
    },
    "languages-change": (_element, context) => {
      context.location.hash = "#/settings/languages";
    },
  };

  if (typeof document !== "undefined") document.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target?.id === "dictate-fix-right" && latestContext) {
      event.preventDefault();
      actions["correction-add"]({}, latestContext);
    }
    if (event.key === "Escape" && latestContext && view(latestContext).adding) {
      event.preventDefault();
      actions["correction-close"]({}, latestContext);
    }
  });

  window.FlowPages.register("dictate", {load: "dictate", render, actions});
})();
