"use strict";

(() => {
  let latestContext = null;
  let entries = [];

  function view(context) {
    if (!context.state.dictate) context.state.dictate = {tab: "corrections", adding: false};
    return context.state.dictate;
  }

  function header(context, state) {
    const add = state.tab === "snippets" || state.tab === "terms"
      ? `<button class="btn btn-primary" data-act="entry-add">${context.icon("plus", context.C.primary, 16)} Add ${state.tab === "terms" ? "word" : "snippet"}</button>`
      : state.tab === "corrections"
      ? `<button type="button" class="btn btn-primary" data-act="correction-open">${context.icon("plus", context.C.primary, 16)} Add correction</button>` : "";
    return `<div class="page-head dictate-head"><h1>Dictionary</h1><div class="right">${add}</div></div>`;
  }

  function tabs(state) {
    return `<div class="tabsline dictate-tabs" role="tablist" aria-label="Dictionary">${[
      ["corrections", "Corrections"], ["terms", "Vocabulary"], ["snippets", "Snippets"], ["say", "Voice commands"], ["voice", "Voice & languages"],
    ].map(([id, label]) => `<button type="button" role="tab" aria-selected="${state.tab === id}" class="tab ${state.tab === id ? "on" : ""}" data-act="dictate-tab" data-value="${id}">${label}</button>`).join("")}</div>`;
  }

  function corrections(data, context) {
    const c = data.corrections;
    const offers = c.learned.filter((pair) => pair.status === "offer");
    const {esc, icon, C} = context;
    const rows = c.pairs.map(pair => `<tr>
      <td>${esc(pair.wrong)}</td><td>${icon("send", C.soft, 16)}</td>
      <td><strong>${esc(pair.right)}</strong></td>
      <td title="${esc(pair.source)}">${pair.used ? esc(pair.used) + (pair.used === 1 ? " time" : " times") : "Not yet"}</td>
    </tr>`).join("");
    const example = `<section class="spell-example">
      <div><h2>Names, spelled your way</h2><p>Correct a word once. Flow remembers it.</p></div>
      <button type="button" data-act="correction-open" data-example="true" aria-label="Try a spelling correction example">
        <span>open eye</span>${icon("send", "currentColor", 18)}<strong>OpenAI</strong>
      </button></section>`;
    const learned = offers.length ? `<div class="offer offer-explain">${context.icon("info", context.C.soft, 16)}<div class="what"><b>Suggested corrections for ${context.esc(c.project || "your project")}</b><div class="t-caption">Choose which spellings Flow should remember.</div></div></div>${offers.map((pair) => `<div class="offer"><span class="from">${context.esc(pair.wrong)}</span>${context.icon("send", context.C.soft, 16)}<span class="offer-right">${context.esc(pair.right)}</span><button type="button" class="btn btn-secondary sm" data-act="learned" data-action="never" data-wrong="${context.esc(pair.wrong)}" data-right="${context.esc(pair.right)}">Skip</button><button type="button" class="btn btn-secondary sm" data-act="learned" data-action="fix" data-wrong="${context.esc(pair.wrong)}" data-right="${context.esc(pair.right)}">Keep</button></div>`).join("")}` : "";
    return `${rows ? "" : example}
      ${learned ? `<section class="dictate-pairs">${learned}</section>` : ""}
      ${rows ? `<table class="spelling-table">
        <caption>${c.pairs.length} of ${c.cap} corrections</caption>
        <thead><tr><th>Heard</th><th></th><th>Write instead</th><th>Used</th></tr></thead>
        <tbody>${rows}</tbody></table>` : ""}`;
  }

  function library(data, context, words) {
    const {esc, icon} = context;
    entries = words ? (data.terms || []).map(phrase => ({phrase})) : data.snippets || [];
    if (data.corrections.enabled === false) return "<p>Dictionary is off for this launch.</p>";
    if (!words && data.snippets === null) return "<p>Flow couldn’t read your saved snippets.</p>";
    const help = words ? "Give Whisper names or terms you often dictate. For other speech models, use Corrections."
      : "Say the phrase on its own in Dictate. Flow inserts the saved text, including line breaks.";
    if (!entries.length) return `<section class="spell-example">
      <div><h2>${words ? "Teach Whisper a word" : "Say a little, paste a lot"}</h2><p>${help}</p></div>
      <button data-act="entry-example"><span>Try</span><strong>${words ? "Parakeet" : "my sign off"}</strong></button></section>`;
    return `<p class="note">${help}</p>
      <input class="input" type="search" id="entry-search" placeholder="Search ${words?"vocabulary":"snippets"}" aria-label="Search ${words?"vocabulary":"snippets"}">
      <div class="dictate-pairs">${entries.map(({phrase,text}, i)=>`
        <div class="offer dictionary-entry" data-row="${i}">
          <div class="what"><b>${esc(phrase)}</b>${words?"":`<div class="entry-preview">${esc(text)}</div>`}</div>
          ${words?"":`<button class="btn btn-secondary sm" data-act="entry-edit" data-index="${i}" aria-label="Edit ${esc(phrase)}">Edit</button>`}
          <button class="icon-btn" data-act="entry-remove" data-index="${i}" aria-label="Delete ${esc(phrase)}">${icon("trash")}</button>
        </div>`).join("")}</div>
      <p id="no-entries" role="status" hidden>No matches</p>`;
  }

  function entryForm(element, context) {
    const words = view(context).tab === "terms", previous = entries[element.dataset.index];
    const title = words ? "Add word" : previous ? "Edit snippet" : "Add snippet";
    const box = document.createElement("dialog");
    box.className = "entry-form";
    box.setAttribute("aria-label", title);
    box.innerHTML = `<form><h2>${title}</h2>
      <label>${words ? "Word" : "Spoken phrase"}<input class="input" required autofocus name="phrase"
        placeholder="${words ? "Parakeet" : "my sign off"}" maxlength="${words ? 40 : 80}"></label>
      ${words ? "" : '<label>Insert this text<textarea class="input" name="body" rows="6" maxlength="4000" required placeholder="Best wishes,"></textarea></label>'}
      <p role="alert" hidden></p><footer><button type="button" class="btn btn-secondary">Cancel</button>
      <button type="submit" class="btn btn-primary">${words ? title : "Save snippet"}</button></footer></form>`;
    document.body.append(box);
    const form = box.querySelector("form"), error = box.querySelector("[role=alert]");
    const example = element.dataset.act === "entry-example";
    form.elements.phrase.value = previous?.phrase || (example ? words ? "Parakeet" : "my sign off" : "");
    if (!words) form.elements.body.value = previous?.text || (example ? "Best wishes,\nAlex" : "");
    box.onclose = () => { box.remove(); element.focus(); };
    box.querySelector('[type="button"]').onclick = () => box.close();
    form.onsubmit = async e => {
      e.preventDefault();
      const save = box.querySelector('[type="submit"]');
      if (save.disabled) return;
      save.disabled = true;
      const phrase = form.elements.phrase.value.trim();
      try {
        if (words) await context.api("voice/word", {term:phrase});
        else await context.api("dictate/snippet", {action:previous?"edit":"add", previous,
          phrase, text:form.elements.body.value});
        box.close();
        if (context.current() === "dictate") await context.run(() => context.api("dictate"), words ? "Word added" : "Snippet saved");
      } catch (err) {
        save.disabled = false;
        error.hidden = false;
        error.textContent = err.message;
      }
    };
    box.showModal();
    form.elements.phrase.select();
  }

  function commands(data, context) {
    return `<div class="card dictate-commands"><h2>Say this while dictating</h2><div class="cmds">${data.commands.map((row) => `<div class="cmd"><b>“${context.esc(row.say)}”</b><span>${context.esc(row.does)}</span></div>`).join("")}</div></div>`;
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
    const tuneLabel = tune.state === "listening" && tune.enough ? "Finish tuning" : tuning ? "Tuning…" : last ? "Tune again" : "Set up";
    const checkAction = v.check.state === "ready" ? "check-record" : v.check.state === "recording" ? "check-stop" : "check-start";
    const checkLabel = v.check.state === "ready" ? "Record sentence" : v.check.state === "recording" ? "Stop recording" : v.check.state === "decoding" ? "Checking your speech…" : a.percent == null ? "Check accuracy" : "Measure again";
    const measuring = v.check.state === "decoding";
    const cancelCheck = ["ready", "recording", "decoding"].includes(v.check.state)
      ? '<button type="button" class="btn btn-secondary sm" data-act="check-cancel">Cancel</button>' : "";
    const checkDetail = v.check.state === "ready" ? [v.check.note, v.check.sentence].filter(Boolean).join(" · ") : v.check.state === "recording" ? `Recording sentence ${v.check.index + 1} of ${v.check.total}` : v.check.note || v.check.error || trend;
    const names = v.languages.choices.filter((row) => v.languages.selected.includes(row.code)).map((row) => row.name);
    return `<div class="rows dictate-voice"><div class="row"><span class="name">Accuracy</span><span class="value">${a.percent == null ? "Not measured yet" : `${a.percent}% of your words right the first time`}<span class="sub" title="${context.esc(history)}">${context.esc(checkDetail)}</span></span><span class="check-actions">${cancelCheck}<button type="button" class="btn btn-secondary sm" data-act="${checkAction}" ${measuring ? "disabled" : ""}>${checkLabel}</button></span></div><div class="row"><span class="name">Microphone setup</span><span class="value">${tuned}<span class="sub">${last ? `${tune.seconds || 45} s of your voice${tunedDate ? `, on ${context.esc(tunedDate)}` : ""}` : "Read a short passage so Flow can hear this room"}</span></span><button type="button" class="btn btn-secondary sm" data-act="${tuneAction}" ${tuning && tuneAction === "tune-start" ? "disabled" : ""}>${tuneLabel}</button></div><div class="row"><span class="name">Languages</span><span class="value">${context.esc(names.join(", "))}<span class="sub">${context.esc(v.languages.unsupported)}</span></span><button type="button" class="btn btn-secondary sm" data-act="languages-change">Change</button></div></div>`;
  }

  function modal(context) {
    return `<div class="dictate-scrim"><section class="dialog dictate-dialog" role="dialog" aria-modal="true" aria-labelledby="dictate-add-title"><header><h2 id="dictate-add-title">Add a correction</h2><button type="button" class="icon-btn" aria-label="Close" data-act="correction-close">${context.icon("close", context.C.soft, 16)}</button></header><div class="body"><div class="field"><label for="dictate-fix-wrong">When Flow writes</label><input id="dictate-fix-wrong" placeholder="open eye" class="input" maxlength="40" autofocus></div><div class="field"><label for="dictate-fix-right">Write instead</label><input id="dictate-fix-right" placeholder="OpenAI" class="input" maxlength="40"></div><span class="help dictate-voice-help">${context.icon("mic", context.C.soft, 16)} Enter the spelling you saw and the one you want next time.</span></div><footer><button type="button" class="btn btn-secondary" data-act="correction-close">Cancel</button><button type="button" class="btn btn-primary" data-act="correction-add" disabled>Save correction</button></footer></section></div>`;
  }

  function render(data, context) {
    latestContext = context;
    context.shortcuts = data.shortcuts;
    const state = view(context);
    const body = state.tab === "terms" || state.tab === "snippets" ? library(data, context, state.tab === "terms") :
      state.tab === "say" ? commands(data, context) :
      state.tab === "voice" ? voice(data, context) : corrections(data, context);
    return `${header(context, state)}<div class="dictate-body">${tabs(state)}${body}</div>${state.adding ? modal(context) : ""}`;
  }

  const actions = {
    "entry-add": entryForm,
    "entry-edit": entryForm,
    "entry-example": entryForm,
    "entry-remove": (element, context) => {
      const previous = entries[element.dataset.index];
      const words = view(context).tab === "terms";
      context.askConfirm(`Delete ${words?"word":"snippet"} “${previous.phrase}”?`, () => context.run(async () => {
        if (!words) return context.api("dictate/snippet", {action:"delete",previous});
        await context.api("voice/word/remove", {term:previous.phrase});
        return context.api("dictate");
      }, words ? "Word deleted" : "Snippet deleted"));
    },
    "dictate-tab": (element, context) => {
      view(context).tab = element.dataset.value;
      view(context).adding = false;
      context.redraw();
    },
    "correction-open": (_element, context) => {
      view(context).fromExample = !!_element.dataset?.example;
      view(context).adding = true;
      context.redraw();
      const from = document.getElementById("dictate-fix-wrong");
      if (_element.dataset?.example) {
        from.value = "open eye";
        document.getElementById("dictate-fix-right").value = "OpenAI";
        syncSave();
        from.select();
      } else from.focus();
    },
    "correction-close": (_element, context) => {
      view(context).adding = false;
      context.redraw();
      const opener = view(context).fromExample ? ".spell-example button" : ".dictate-head [data-act='correction-open']";
      document.querySelector(opener)?.focus();
    },
    "correction-add": (_element, context) => {
      const wrong = document.getElementById("dictate-fix-wrong").value.trim();
      const right = document.getElementById("dictate-fix-right").value.trim();
      if (!wrong || !right || wrong === right) return;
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

  function syncSave() {
    const from = document.getElementById("dictate-fix-wrong")?.value.trim();
    const to = document.getElementById("dictate-fix-right")?.value.trim();
    const save = document.querySelector('[data-act="correction-add"]');
    if (save) save.disabled = !from || !to || from === to;
  }

  if (typeof document !== "undefined") document.addEventListener("input", event => {
    if (event.target?.id?.startsWith("dictate-fix-")) syncSave();
    if (event.target?.id === "entry-search") {
      const q = event.target.value.trim().toLocaleLowerCase();
      let found = false;
      document.querySelectorAll(".dictionary-entry").forEach(row => {
        const entry = entries[row.dataset.row];
        row.hidden = ![entry.phrase,entry.text].join(" ").toLocaleLowerCase().includes(q);
        if (!row.hidden) found = true;
      });
      document.getElementById("no-entries").hidden = found;
    }
  });
  if (typeof document !== "undefined") document.addEventListener("keydown", (event) => {
    const dialog = event.target?.closest?.(".dictate-dialog");
    if (!dialog || !latestContext || event.isComposing) return;
    if (event.key === "Tab") {
      const controls = dialog.querySelectorAll("button:enabled, input:enabled");
      const first = controls[0], last = controls[controls.length - 1];
      if (event.target === (event.shiftKey ? first : last)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      }
    } else if (event.key === "Enter" && event.target.matches("input")) {
      event.preventDefault();
      const save = dialog.querySelector('[data-act="correction-add"]');
      if (!save.disabled) save.click();
      else if (event.target.id === "dictate-fix-wrong") document.getElementById("dictate-fix-right").focus();
    } else if (event.key === "Escape") {
      event.preventDefault();
      actions["correction-close"]({}, latestContext);
    }
  });

  window.FlowPages.register("dictate", {load: "dictate", render, actions});
})();
