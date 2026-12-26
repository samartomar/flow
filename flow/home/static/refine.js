"use strict";

(() => {
  let latestData = null;
  let latestContext = null;
  const personal = {
    sample: "Ask Maya if Saturday still works for our picnic and tell her I’ll bring fruit.",
    prompt: "Write a friendly note asking Maya to confirm Saturday’s picnic. Mention that I’ll bring fruit.",
    email: "Hi Maya,\nDoes Saturday still work for our picnic? I’ll bring fruit.",
    message: "Hey Maya! Still up for a picnic on Saturday? I’ll bring fruit.",
    bullets: "- Confirm with Maya if Saturday still works for our picnic\n- Let her know I’ll bring fruit",
    tidy: "Ask Maya if Saturday still works for our picnic. Tell her I’ll bring fruit.",
  };

  // Keep illustrative examples separate from the selected app and saved styles.
  function examples(data, state) {
    if (state.example !== "personal") return data;
    return {...data, sample:personal.sample, preview_pending:[], preview_errors:{},
      styles:data.styles.map(style=>({...style, result:"",
        example:style.builtin && !style.edited ? personal[style.key] || "" : ""}))};
  }

  function sampleSwitch(state) {
    const selected = state.example || "work";
    return `<div class="sample-switch" role="group" aria-label="Example dictation">
      ${["work", "personal"].map(key => `<button type="button" id="sample-${key}" data-act="style-example"
        data-example="${key}" aria-pressed="${key===selected}">${key==="work"?"Work":"Personal"}</button>`).join("")}
    </div>`;
  }

  const TUNE_LABELS = {
    keep: "Keep my wording where it already works",
    shorter: "Shorter",
    separate: "Put each request or point on its own line",
  };
  const TUNE_CLAUSES = {
    keep: "Keep my wording where it already works.",
    shorter: "Make it shorter without dropping any facts or requests.",
    separate: "Put each request or point on its own line.",
  };

  function tunedInstructions(text, switches) {
    if (!switches) return text;
    const lines = text.split("\n").filter((line) => !Object.values(TUNE_CLAUSES).includes(line.trim()) && line.trim());
    for (const [key, clause] of Object.entries(TUNE_CLAUSES)) if (switches[key]) lines.push(clause);
    return lines.join("\n");
  }

  const view = (context) => context.state.refine || {};
  const field = (id) => typeof document === "undefined" ? null : document.getElementById(id);
  const value = (id) => field(id)?.value;
  const focus = (id) => field(id)?.focus();

  function syncDraft(context) {
    const state = view(context);
    if (!state.open) return;
    const instructions = value("style-text");
    if (instructions !== undefined) state.draft = instructions;
    const name = value("style-name");
    if (name !== undefined) state.name = name;
    const emailName = value("email-signoff-name");
    if (emailName !== undefined) state.emailName = emailName;
  }

  function styleLabelFor(data, key) {
    if (key === "site") return "Match site";
    return data.kinds.find(k => k.key === key)?.label || "Prompt";
  }

  function options(data, selected, esc, includeSite = false) {
    const items = includeSite ? [...data.kinds, {key: "site", label: "Match site"}] : data.kinds;
    return items.map((kind) => `<option value="${esc(kind.key)}" ${kind.key === selected ? "selected" : ""}>${esc(kind.label)}</option>`).join("");
  }

  // Group only the apps reported by this Mac. These labels never assign a style.
  function destinationPicker(apps, selected, esc) {
    if (!apps.size) return "";
    const groups = [
      ["Personal messages", /^(?:Messages|WhatsApp(?: Business)?|Telegram(?: Desktop)?|Signal|Discord|Instagram|Messenger)$/i],
      ["Work messages", /^(?:Slack|(?:Microsoft )?Teams(?: classic)?|LinkedIn|Zoom(?: Workplace)?|Webex|Mattermost|Google Chat)$/i],
      ["Email", /^(?:Mail|Apple Mail|Gmail|Superhuman|(?:Microsoft )?Outlook|Thunderbird|Spark(?: Desktop)?|Airmail|Mimestream)$/i],
      ["Other", /.*/],
    ];
    const buckets = groups.map(()=>[]);
    for (const [exe,name] of apps) {
      const index = groups.findIndex(([,pattern])=>pattern.test(name));
      buckets[index].push([exe,name]);
    }
    const choices = buckets.map((rows,index)=>{
      if (!rows.length) return "";
      const options = rows.sort((a,b)=>a[1].localeCompare(b[1])).map(([exe,name]) =>
        `<option value="${esc(exe)}" ${selected===exe?"selected":""}>${esc(name)}</option>`).join("");
      return `<optgroup label="${groups[index][0]}">${options}</optgroup>`;
    }).join("");
    return `<select id="style-destination" aria-label="Choose an installed app">
      <option value="">Choose an app…</option>${choices}</select>`;
  }

  function chooseDestination(context, scope) {
    syncDraft(context);
    const state = view(context);
    context.state.refine = {...state, scope, appName:value("app-exe") ?? state.appName,
      appKind:value("app-kind") ?? state.appKind, keyDraft:value("refine-key-"+state.key) ?? state.keyDraft};
    context.redraw();
  }

  function appRows(data, state, esc) {
    const labels = new Map(Object.entries(data.mac_apps || {}).map(([name, exe]) => [exe.toLowerCase(), name]));
    const groups = new Map();
    for (const app of data.apps) {
      if (app.kind === "auto") continue;
      const label = labels.get(app.exe) || app.exe.replace(/\.exe$/i, "").replace(/^./, c => c.toUpperCase());
      if (!groups.has(app.kind)) groups.set(app.kind, []);
      groups.get(app.kind).push({...app, label});
    }
    return [...groups].map(([kind, apps]) => {
      if (state.app === kind) return apps.map(({exe, label, is_browser}) =>
        `<div class="row"><span class="name">${esc(label)}</span>
          <select id="app-kind-${esc(exe)}" aria-label="Style for ${esc(label)}">${options(data, kind, esc, !!is_browser)}</select>
          <button type="button" class="btn btn-secondary sm" data-act="app-save" data-exe="${esc(exe)}">Save</button>
          <button type="button" class="btn btn-quiet sm" data-act="app-remove" data-exe="${esc(exe)}">Remove</button></div>`
      ).join("");
      const style = styleLabelFor(data, kind);
      return `<div class="row"><span class="name">${esc(apps.map(a => a.label).join(", "))}</span>
        <span class="value">${esc(style)}</span>
        <button type="button" class="btn btn-secondary sm" data-act="app-change" data-kind="${esc(kind)}">Change</button></div>`;
    }).join("");
  }

  function saveApp(context, exe, kind) {
    return context.run(async () => {
      await context.api("settings/apps", {exe, kind});
      context.state.refine = {...view(context), app: null, scope: kind ? exe : ""};
      return refresh(context);
    }, kind ? "App style saved" : "App style removed");
  }

  function editor(data, context) {
    const state = view(context);
    const {esc} = context;
    const style = data.styles.find((row) => row.key === state.open);
    if (!style) return "";
    const tune = state.tune || style.tune || {};
    const instructions = state.draft ?? style.instructions;
    const switches = Object.entries(TUNE_LABELS).map(([key, label]) => `<label class="switch-row"><button type="button" class="switch ${tune[key] ? "on" : ""}" role="switch" aria-checked="${tune[key] ? "true" : "false"}" aria-label="${esc(label)}" data-act="tune-toggle" data-switch="${key}"><span></span></button><span>${esc(label)}</span></label>`).join("");
    const trial = state.example === "personal" && state.personalTrial?.key === style.key ? state.personalTrial : null;
    const pending = trial?.pending || data.preview_pending?.includes(style.key);
    const result = pending ? "Rewriting…" : trial?.text || data.preview_errors?.[style.key] || style.result || style.example || "Try this style to preview it here.";
    const emailSignoff = style.key === "email"
      ? `<div class="field"><label for="email-signoff-name">Sign-off name</label><input id="email-signoff-name" class="input" value="${esc(state.emailName ?? data.name ?? "")}" placeholder="Leave blank for no automatic sign-off" aria-label="Email sign-off name" maxlength="60"></div>`
      : "";
    return `<section class="style-workbench">
      <div class="card style-comparison"><h3>Before</h3><p>${esc(data.sample)}</p>
        <h3>After</h3><p aria-live="polite">${esc(result)}</p>
        <button type="button" class="btn btn-secondary sm" data-act="style-try" data-key="${esc(style.key)}" ${pending?"disabled":""}>Preview example</button>
        <span class="note">Preview sends this example and your instructions to your fast model (or configured agent). Your style stays unchanged until you save.</span>
      </div><div class="style-controls"><section class="card refine-tune"><h3>Tune ${esc(style.label)}</h3><div class="tune-switches">${switches}</div></section><section class="card refine-instructions"><h3>${esc(style.label)} instructions</h3>${emailSignoff}<div class="field"><label for="style-text">Instructions</label>${style.builtin ? "" : `<input id="style-name" class="input" value="${esc(state.name ?? style.label)}" aria-label="Style name" maxlength="40">`}<textarea id="style-text" class="input" rows="8" maxlength="4000" aria-label="Instructions for ${esc(style.label)}">${esc(instructions)}</textarea></div><div class="editor-actions"><button type="button" class="btn btn-quiet sm" data-act="style-reset" data-key="${esc(style.key)}">Back to the original</button><span><button type="button" class="btn btn-quiet sm" data-act="style-close">Cancel</button><button type="button" class="btn btn-primary sm" data-act="style-save" data-key="${esc(style.key)}">Save</button></span></div></section></div></section>`;
  }

  const levels = [
    ["none", "None", "Keep hesitations and repeated words."],
    ["light", "Light", "Remove fillers and smooth punctuation."],
    ["medium", "Medium", "Also shorten common wordy phrases in English."],
    ["smart", "Smart", "Polish numbers, lists, and punctuation with your fast local or BYOK model (falls back locally offline)."],
  ];
  const cleanupMenu = (active) => `<div class="writing-modes" role="group" aria-label="Writing preferences">
    <button type="button" data-act="writing-mode" id="writing-refine" aria-pressed="${!active}">Styles</button>
    <button type="button" data-act="writing-mode" id="writing-cleanup" aria-pressed="${active}">Auto cleanup</button>
  </div>`;

  function cleanupPage(data, state, {esc, icon}) {
    const examples = state.cleanupResults || data.cleanup_examples;
    return `<div class="page-head"><div><h1>Writing styles</h1>
      <div class="sub">Choose how Flow cleans up dictation across all apps.</div></div></div>
      <div class="page-body refine-page">${cleanupMenu(true)}
        <section class="cleanup-try">
          <div><label for="cleanup-sample">Try a sentence</label>
            <button type="button" class="btn ghost sm" data-act="cleanup-reset">Reset example</button></div>
          <textarea id="cleanup-sample" class="input" rows="2" maxlength="1000" spellcheck="false">${esc(state.cleanupSample ?? data.cleanup_examples.none)}</textarea>
          <div class="note" id="cleanup-status" role="status">Preview runs locally. Select a card to save that level.</div>
        </section>
        <div class="cleanup-grid" role="group" aria-label="Dictation cleanup level">
          ${levels.map(([key,name,help])=>`<button type="button" data-act="cleanup-select" id="cleanup-${key}"
            data-level="${key}" aria-pressed="${data.cleanup_level===key}">
            <span class="cleanup-title">${name}${icon("check","currentColor",18)}</span>
            <span class="cleanup-help">${help}</span>
            <span class="cleanup-result">${esc(examples[key] || "No words left")}</span></button>`).join("")}
        </div>
        <p class="note">Your dictionary and speech filters still apply. If History is on, open a recording’s More actions menu and choose What Flow heard to check the original words.</p>
      </div>`;
  }

  let previewTimer;
  function previewCleanup(input, context) {
    const text = input.value;
    const state = view(context);
    state.cleanupSample = text;
    clearTimeout(previewTimer);
    const status = field("cleanup-status");
    const update = examples => {
      for (const [key] of levels) {
        field("cleanup-"+key).querySelector(".cleanup-result").textContent = examples[key] || "No words left";
      }
    };
    if (!text.trim()) {
      state.cleanupResults = null;
      update(latestData.cleanup_examples);
      status.textContent = "Showing the default example.";
      return;
    }
    status.textContent = "Updating preview…";
    previewTimer = setTimeout(async () => {
      if (!input.isConnected) return;
      try {
        const result = await context.api("dictate/cleanup/preview", {text});
        if (!input.isConnected || input.value!==text) return;
        state.cleanupResults = result.cleanup_examples;
        update(state.cleanupResults);
        status.textContent = "Preview only. Select a card to save that level.";
      } catch (error) {
        if (input.isConnected && input.value===text) {
          update({none:"—",light:"—",medium:"—",smart:"—"});
          status.textContent = "Preview unavailable. "+error.message;
        }
      }
    },220);
  }

  function render(data, context) {
    latestData = data;
    latestContext = context;
    const {esc, icon, C} = context;
    const state = view(context);
    if (state.cleanupOpen && data.cleanup_examples) return cleanupPage(data,state,context);
    data = examples(data,state);
    const appsByName = new Map(Object.entries(data.mac_apps || {}).map(([name, exe]) => [exe.toLowerCase(), name]));
    const labelFor = exe => appsByName.get(exe.toLowerCase()) || exe.replace(/\.exe$/i, "");
    const configured = data.apps.filter(a => a.kind !== "auto");
    const assignedApp = configured.find(a => a.exe === state.scope);
    const scope = assignedApp || (appsByName.has(state.scope) ? {exe:state.scope} : null);
    const scopes = [{exe:"", name:"Default"}, ...configured.map(a => ({exe:a.exe, name:labelFor(a.exe)}))];
    const chooser = `<div class="style-scopes" role="group" aria-label="Choose where this style applies">
      ${scopes.map(({exe,name}) => `<button class="btn sm ${exe === (scope?.exe || "") ? "btn-primary" : ""}" data-act="style-scope" data-exe="${esc(exe)}" aria-pressed="${exe === (scope?.exe || "")}">${esc(name)}</button>`).join("")}
      ${destinationPicker(appsByName,scope?.exe,esc)}
      <button class="btn ghost sm" data-act="app-add-focus">${appsByName.size ? "+ Enter app name" : "+ Add an app"}</button></div>`;
    const localCards = (data.local_styles || []).map(({key,label}) => {
      const selected = (scope?.kind || data.selected) === key;
      const isSmartClean = key === "clean" && (data.cleanup_level || "light") === "smart";
      const badge = isSmartClean ? "Smart" : "On device";
      const help = key === "clean"
        ? (isSmartClean ? "Auto cleanup: Smart (fast model, falls back locally)." : "Use your Auto cleanup level.")
        : "Keep fillers and repeated words.";
      return `<article class="stylecard ${selected ? "on" : ""}" data-style="${esc(key)}">
        <button type="button" class="stylecard-main" data-act="style-select" data-exe="${esc(scope?.exe || "")}" data-key="${esc(key)}" aria-pressed="${selected}">
        <span class="top"><b>${esc(label)}</b><span class="tag">${selected ? "✓ " : ""}${badge}</span></span>
        <span class="out">${help}</span></button></article>`;
    }).join("");
    const cards = data.styles.map((style) => {
      const selected = (scope?.kind || data.selected) === style.key;
      const pending = (data.preview_pending || []).includes(style.key);
      const error = (data.preview_errors || {})[style.key];
      const result = pending ? "Trying this style…" : error || style.result || style.example || "Edit this style to try it.";
      const mark = {email: "mail", message: "ask", bullets: "tidy", tidy: "tidy", prompt: "terminal"}[style.key] || "spark";
      const recorder = state.key === style.key ? `<div class="key-editor"><input id="refine-key-${esc(style.key)}" class="input" data-refine-key-recorder value="${esc(state.keyDraft ?? style.shortcut ?? "")}" placeholder="Press a shortcut" aria-label="Shortcut for ${esc(style.label)}"><button type="button" class="btn sm" data-act="key-save" data-key="${esc(style.key)}">Save key</button><button type="button" class="btn btn-quiet sm" data-act="key-cancel">Cancel</button><span class="note">Clear the shortcut to remove it.</span></div>` : "";
      const assigned = configured.filter(a=>a.kind===style.key).map(a=>labelFor(a.exe));
      return `<article class="stylecard ${selected ? "on" : ""}" data-style="${esc(style.key)}"><button type="button" class="stylecard-edit" data-act="style-open" data-key="${esc(style.key)}" aria-label="Edit ${esc(style.label)}">${icon("edit", C.soft, 16)}</button><button type="button" class="stylecard-main" data-act="style-select" data-exe="${esc(scope?.exe || "")}" data-key="${esc(style.key)}" aria-pressed="${selected ? "true" : "false"}"><span class="top">${icon(mark, "currentColor", 18)}<b>${esc(style.label)}</b>${selected ? `<span class="tag">${icon("check", C.soft, 14)} ${assignedApp ? "Selected" : "Default"}</span>` : ""}</span><span class="out ${!style.result ? "empty" : ""}">${esc(result)}</span></button><div class="style-actions"><button type="button" class="where" data-act="key-open" data-key="${esc(style.key)}" aria-label="Change shortcut for ${esc(style.label)}">${icon("keyboard", C.soft, 15)} ${style.shortcut ? window.FlowPages.keycaps(style.shortcut, context) : "Add shortcut"}</button><button type="button" class="btn ghost sm style-once" data-act="tx-launch" data-key="${esc(style.key)}">Use once</button></div>${recorder}
        ${assigned.length ? `<div class="style-apps note">${esc(assigned.join(" · "))}</div>` : ""}</article>`;
    }).join("");
    const apps = appRows(data, state, esc);
    const styleComposer = state.composer ? `<section class="card refine-composer"><h2>A style of your own</h2><div class="field"><label for="style-new-name">Name</label><input id="style-new-name" class="input" value="${esc(state.newName || "")}" placeholder="Standup update" aria-label="Name of the new style" maxlength="40"><label for="style-new-text">Instructions</label><textarea id="style-new-text" class="input" rows="6" placeholder="Rewrite the dictated text as…" aria-label="Instructions for the new style" maxlength="4000">${esc(state.newText || "")}</textarea></div>${state.error ? `<p class="note warn" role="alert">${esc(state.error)}</p>` : ""}<div class="row"><button type="button" class="btn btn-primary sm" data-act="style-new">Add style</button><button type="button" class="btn btn-quiet sm" data-act="style-new-close">Cancel</button></div></section>` : "";
    const appComposer = state.appComposer ? `<div class="row app-composer">
      <input id="app-exe" class="input grow" placeholder="${data.mac_apps ? "App name, e.g. Mail" : "App.exe"}" aria-label="App name" maxlength="80" value="${esc(state.appName || "")}" list="app-names">
      <datalist id="app-names">${Object.keys(data.mac_apps || {}).sort().map(name => `<option value="${esc(name)}"></option>`).join("")}</datalist>
      <select id="app-kind" aria-label="Style">${options(data, state.appKind || data.selected, esc)}</select>
      <button type="button" class="btn btn-secondary sm" data-act="app-add">Add</button>
      <button type="button" class="btn btn-quiet sm" data-act="app-cancel">Cancel</button></div>
      ${state.appError ? `<p class="note warn" role="alert">${esc(state.appError)}</p>` : ""}` : "";
    const destination = scope
      ? assignedApp
        ? `Writing style in ${esc(labelFor(scope.exe))}`
        : `${esc(labelFor(scope.exe))} uses the default. Choose a card to set its style.`
      : "Default for other apps";
    const browser = scope && /^(google chrome|firefox|safari|brave browser|microsoft edge|arc|vivaldi|opera|chrome|msedge|brave|zen|dia|comet|duckduckgo|orion|chromium)$/i.test(labelFor(scope.exe));
    const siteCard = browser
      ? `<article class="stylecard ${scope.kind === "site" ? "on" : ""}" data-style="site">
          <button type="button" class="stylecard-main" data-act="style-select" data-exe="${esc(scope.exe)}" data-key="site" aria-pressed="${scope.kind === "site"}">
          <span class="top">${icon("spark", "currentColor", 18)}<b>Match site</b><span class="tag">${scope.kind === "site" ? "✓ " : ""}Per tab</span></span>
          <span class="out">Gmail &amp; Outlook → Email · Slack &amp; WhatsApp → Chat message · ChatGPT &amp; Claude → Prompt</span></button></article>`
      : "";
    const browserHint = browser
      ? (scope.kind === "site"
          ? " Adapts to the active website (other sites use your default)."
          : " This applies to all sites in this browser — or choose Match site.")
      : "";
    const scopeHint = `<div class="scope-hint note"><span aria-live="polite">${destination}${browserHint}</span>
      ${assignedApp ? `<button type="button" class="btn ghost sm" data-act="app-remove" data-exe="${esc(scope.exe)}">Use default</button>` : ""}
      </div>`;
    const summary = styleLabelFor(data, data.selected);
    const everywhere = state.defaultOpen
      ? `<select id="refine-default" aria-label="Default style">${options(data, data.selected, esc)}</select>
         <button type="button" class="btn btn-secondary sm" data-act="default-save">Save</button>`
      : `<span class="value">${esc(summary)}</span><button type="button" class="btn btn-secondary sm" data-act="default-change">Change</button>`;
    return `<div class="page-head"><div><h1>Writing styles</h1><div class="sub">${data.local_styles?.length ? "Dictate uses Clean by default. Clean (unless Smart) and Verbatim stay on this Mac. Other styles use your fast model or configured agent." : "Compare examples, then choose a card to set the writing style."}</div></div><div class="right"><button type="button" class="btn btn-primary" data-act="style-new-focus">${icon("plus", C.primary, 16)} New style</button></div></div><div class="page-body refine-page">${data.cleanup_examples ? cleanupMenu(false) : ""}${styleComposer}${chooser}${scopeHint}${appComposer}<div class="said"><div class="k">${icon("mic", C.soft, 16)}Example dictation${sampleSwitch(state)}</div><span aria-live="polite">“${esc(data.sample)}”</span></div><div class="stylegrid">${localCards}${siteCard}${cards}</div>${editor(data, context)}<section><div class="section-head"><h2>Style for each app</h2></div><div class="rows">${apps}<div class="row fallback-row"><span class="name">Everywhere else</span>${everywhere}</div></div></section></div>`;
  }

  const refresh = (context) => context.fetchPage("refine");
  const actions = {
    "writing-mode": (element, context) => {
      const cleanupOpen = element.id==="writing-cleanup";
      const state = view(context);
      if (!!state.cleanupOpen===cleanupOpen) return;
      syncDraft(context);
      if (cleanupOpen) {
        state.appName = value("app-exe") ?? state.appName;
        state.appKind = value("app-kind") ?? state.appKind;
      }
      context.state.refine = {...state, cleanupOpen, cleanupSample:null, cleanupResults:null};
      context.redraw();
      focus(element.id);
    },
    "cleanup-reset": () => {
      const input = field("cleanup-sample");
      input.value = latestData.cleanup_examples.none;
      previewCleanup(input,latestContext);
      input.focus();
      input.select();
    },
    "cleanup-select": async (element,context) => {
      if (element.getAttribute("aria-pressed")==="true") return;
      const controls = [...element.parentElement.querySelectorAll("button")];
      controls.forEach(button=>button.disabled=true);
      try {
        const saved = await context.api("dictate/cleanup",{level:element.dataset.level});
        if (!element.isConnected) return;
        latestData.cleanup_level = saved.cleanup_level;
        controls.forEach(button=>button.setAttribute("aria-pressed",String(button.dataset.level===saved.cleanup_level)));
        context.toast("Cleanup level saved");
      } catch(error) {
        context.toast(error.message,true);
      } finally {
        controls.forEach(button=>button.disabled=false);
        if (element.isConnected) element.focus({preventScroll:true});
      }
    },
    "style-example": (element, context) => {
      syncDraft(context);
      const state = view(context);
      const example = element.dataset.example;
      context.state.refine = {...state, example, appName:value("app-exe") ?? state.appName,
        appKind:value("app-kind") ?? state.appKind, keyDraft:value("refine-key-"+state.key) ?? state.keyDraft};
      context.redraw();
      focus("sample-"+example);
    },
    "style-scope": (element, context) => {
      chooseDestination(context, element.dataset.exe);
    },
    "style-select": (element, context) => element.dataset.exe
      ? saveApp(context, element.dataset.exe, element.dataset.key)
      : context.run(async () => {
      await context.api("settings/writing", {default: element.dataset.key});
      return refresh(context);
    }, "Default style changed"),
    "style-open": (element, context) => {
      const style = latestData.styles.find((row) => row.key === element.dataset.key);
      context.state.refine = {...view(context), open: style.key, personalTrial:null, draft: style.instructions,
        name: style.label, emailName: latestData.name || "", tune: {...style.tune}, error: ""};
      context.redraw();
      focus("style-text");
      if (typeof document !== "undefined") document.querySelector?.(".style-workbench")?.scrollIntoView?.({block:"start"});
    },
    "style-close": (_element, context) => {
      const key = view(context).open;
      context.state.refine = {...view(context), open: null, draft: null};
      context.redraw();
      document.querySelector(`[data-act="style-open"][data-key="${CSS.escape(key)}"]`)?.focus();
    },
    "tune-toggle": (element, context) => {
      syncDraft(context);
      const state = view(context);
      state.tune[element.dataset.switch] = !state.tune[element.dataset.switch];
      context.redraw();
    },
    "style-save": (element, context) => {
      syncDraft(context);
      const state = view(context);
      const body = {key: element.dataset.key,
        instructions: tunedInstructions(state.draft || "", state.tune)};
      if (!latestData.styles.find((row) => row.key === element.dataset.key)?.builtin) body.name = state.name;
      return context.run(async () => {
        if (element.dataset.key === "email" && typeof state.emailName === "string") {
          const nextName = state.emailName.trim();
          if (nextName !== (latestData.name || "")) {
            await context.api("settings/writing", {name: nextName});
          }
        }
        await context.api("settings/style", body);
        context.state.refine = {...view(context), open: null, draft: null, emailName: null};
        return refresh(context);
      }, "Saved");
    },
    "style-reset": (element, context) => context.run(async () => {
      await context.api("settings/style", {key: element.dataset.key, reset: true});
      const state = view(context);
      context.state.refine = {...state, draft: null, tune: null, personalTrial:null};
      return refresh(context);
    }, "Back to the original"),
    "style-try": (element, context) => {
      syncDraft(context);
      const state = view(context);
      const key = element.dataset.key;
      if (state.example === "personal") {
        // The Refine endpoint always rewrites the work example. Use the one-off
        // preview here so the agent receives exactly the sample shown on screen.
        const trial = state.personalTrial = {key, pending:true};
        const instructions = tunedInstructions(state.draft || "",state.tune);
        const name = latestData.styles.find(style => style.key===key).label;
        context.redraw();
        return context.api("transforms/preview", {text:personal.sample, name, instructions,
          rules:[], id:crypto.randomUUID()}).then(result=>{ trial.text = result.text; })
          .catch(error=>{ trial.text = error.message; })
          .finally(()=>{
            trial.pending = false;
            if (view(context).personalTrial===trial && view(context).example==="personal" && field("style-text"))
              context.redraw();
          });
      }
      const poll = () => setTimeout(() => context.run(async () => {
        let page;
        try {
          page = await refresh(context);
        } catch (error) {
          context.toast(error.message, true);
          return {...latestData,
            preview_pending: (latestData.preview_pending || []).filter((row) => row !== key),
            preview_errors: {...latestData.preview_errors, [key]: error.message}};
        }
        if (page.preview_pending?.includes(key)) poll();
        return page;
      }), 500);
      return context.run(async () => {
        const page = await context.api("refine/run", {style: key, preview: true,
          instructions: tunedInstructions(state.draft || "", state.tune)});
        if (page.preview_pending?.includes(key) && typeof setTimeout === "function") poll();
        return page;
      });
    },
    "style-new-focus": (_element, context) => {
      if (view(context).composer) return focus("style-new-name");
      context.state.refine = {...view(context), composer: true, error: "", newName: "", newText: ""};
      context.redraw();
      focus("style-new-name");
    },
    "style-new-close": (_element, context) => {
      context.state.refine = {...view(context), composer: false, error: ""};
      context.redraw();
    },
    "style-new": (_element, context) => {
      const name = value("style-new-name") || "", instructions = value("style-new-text") || "";
      if (!name.trim() || !instructions.trim()) {
        context.state.refine = {...view(context), composer: true, newName: name, newText: instructions,
          error: !name.trim() ? "Give the style a name." : "Write its instructions."};
        context.redraw();
        focus(!name.trim() ? "style-new-name" : "style-new-text");
        return;
      }
      return context.run(async () => {
        await context.api("settings/style/new", {name, instructions});
        context.state.refine = {...view(context), composer: false, error: ""};
        return refresh(context);
      }, "Style added");
    },
    "key-open": (element, context) => {
      context.state.refine = {...view(context), key: element.dataset.key, keyDraft: null};
      context.redraw();
      focus(`refine-key-${element.dataset.key}`);
    },
    "key-cancel": (_element, context) => {
      const key = view(context).key;
      context.state.refine = {...view(context), key: null, keyDraft: null};
      context.redraw();
      document.querySelector(`[data-act="key-open"][data-key="${CSS.escape(key)}"]`)?.focus();
    },
    "key-save": (element, context) => context.run(async () => {
      await context.api("refine/key", {key: element.dataset.key,
        shortcut: value(`refine-key-${element.dataset.key}`) || ""});
      context.state.refine = {...view(context), key: null, keyDraft: null};
      return refresh(context);
    }, "Style key saved"),
    "app-change": (element, context) => {
      context.state.refine = {...view(context), app: element.dataset.kind};
      context.redraw();
    },
    "app-save": (element, context) => {
      const exe = element.dataset.exe;
      const kind = value(`app-kind-${exe}`);
      if (kind) return saveApp(context, exe, kind);
    },
    "app-remove": (element, context) => saveApp(context, element.dataset.exe, ""),
    "app-add-focus": (_element, context) => {
      context.state.refine = {...view(context), appComposer: true, appError: ""};
      context.redraw();
      focus("app-exe");
    },
    "app-cancel": (_element, context) => {
      context.state.refine = {...view(context), appComposer: false, appName: "", appKind: ""};
      context.redraw();
    },
    "app-add": (_element, context) => {
      const exe = (value("app-exe") || "").trim(), kind = value("app-kind") || "prompt";
      const mac = !!latestData.mac_apps;
      if (!exe || /[\\/]/.test(exe) || (mac ? /^(\.app|.*\.exe)$/i.test(exe) : !/\.exe$/i.test(exe))) {
        context.state.refine = {...view(context), appComposer: true, appName: exe, appKind: kind,
          appError: mac ? "Enter a Mac app name, like Mail or Google Chrome." : "Name the app as its file is called, like code.exe."};
        context.redraw();
        focus("app-exe");
        return;
      }
      return context.run(async () => {
        await context.api("settings/apps", mac ? {exe, kind, app_name: true} : {exe, kind});
        // Resolve display names the way the Mac settings service does, so
        // choosing the next card updates this app even when its binary differs.
        const label = exe.toLowerCase().replace(/\.app$/, "");
        const match = Object.entries(latestData.mac_apps || {}).find(([name]) => name.toLowerCase() === label);
        context.state.refine = {...view(context), scope: match ? match[1] : label,
          appComposer: false, appError: "", appName: "", appKind: ""};
        return refresh(context);
      }, "App added");
    },
    "default-change": (_element, context) => {
      context.state.refine = {...view(context), defaultOpen: true, scope: ""};
      context.redraw();
      focus("refine-default");
    },
    "default-save": (_element, context) => context.run(async () => {
      const changes = {default: value("refine-default")};
      await context.api("settings/writing", changes);
      context.state.refine = {...view(context), defaultOpen: false};
      return refresh(context);
    }, "Writing settings saved"),
  };

  if (typeof document !== "undefined") document.addEventListener("change", (event) => {
    if (event.target.id === "style-destination" && latestContext) {
      chooseDestination(latestContext, event.target.value);
      focus("style-destination");
    }
  });

  if (typeof document !== "undefined") document.addEventListener("input", (event) => {
    const id = event.target?.id;
    if (!latestContext) return;
    if (id === "cleanup-sample") return previewCleanup(event.target,latestContext);
    if (id === "style-text" || id === "style-name" || id === "email-signoff-name") return syncDraft(latestContext);
    if (!["style-new-name", "style-new-text"].includes(id)) return;
    const state = view(latestContext);
    if (!state.composer) return;
    if (id === "style-new-name") state.newName = event.target.value;
    else state.newText = event.target.value;
    const blankName = id === "style-new-name" && state.error === "Give the style a name." && event.target.value.trim();
    const blankInstructions = id === "style-new-text" && state.error === "Write its instructions." && event.target.value.trim();
    if (blankName || blankInstructions) {
      state.error = "";
      document.querySelector?.(".refine-composer [role='alert']")?.remove();
    }
  });

  if (typeof document !== "undefined") document.addEventListener("keydown", (event) => {
    const input = event.target?.closest?.("[data-refine-key-recorder]");
    if (event.key === "Escape" && event.target?.closest?.(".key-editor")) {
      event.preventDefault();
      return actions["key-cancel"](null, latestContext);
    }
    if (!input || event.key === "Tab") return;
    event.preventDefault();
    if (["Control", "Alt", "Shift", "Meta"].includes(event.key)) return;
    if (["Backspace", "Delete"].includes(event.key) && !event.ctrlKey && !event.altKey
        && !event.shiftKey && !event.metaKey) {
      input.value = "";
      view(latestContext).keyDraft = "";
      return;
    }
    const parts = [];
    if (event.ctrlKey) parts.push("ctrl");
    if (event.altKey) parts.push("alt");
    if (event.shiftKey) parts.push("shift");
    if (event.metaKey) parts.push("cmd");
    const key = /^(Digit[0-9]|Key[A-Z])$/.test(event.code)
      ? event.code.replace(/^(Digit|Key)/, "") : event.key;
    parts.push(key === " " ? "space" : key.toLowerCase());
    input.value = parts.join("+");
    view(latestContext).keyDraft = input.value;
  });

  window.FlowPages.register("refine", {load: "refine", render, actions});
})();
