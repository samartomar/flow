"use strict";
(() => {
  const esc = window.FlowSettings.esc;
  let currentSection = "";
  let progressTimer = 0;

  const progressText = (model) => {
    const download = model.download || {};
    const state = model.state === "paused" ? "Paused" : "Downloading";
    const amount = `${download.done_text || "0 MB"} of ${download.total_text || "0 MB"}`;
    const available = model.dictation_available ? "You can dictate meanwhile." :
      "Dictation is unavailable until a speech model is ready.";
    return `${state}, ${amount}. ${available}`;
  };
  const scheduleProgress = (model, context, extraBusy = false) => {
    clearTimeout(progressTimer);
    progressTimer = 0;
    if (!extraBusy && !["downloading", "waiting", "loading"].includes(model.state)) return;
    progressTimer = setTimeout(() => {
      if (currentSection === "speech" && context.current?.() === "settings") {
        context.run(() => context.api("settings"));
      }
    }, 1000);
  };
  const recognition = (model) => {
    const active = model.active_build;
    const options = model.options || [];
    const target = options.find(row => row.key === model.requested)?.label || "speech model";
    const busy = ["downloading", "paused", "waiting", "loading"].includes(model.state);
    const download = model.download;
    const action = model.state === "paused" ? "resume" : "pause";
    const details = active?.language ?
      `<details><summary>Model details</summary>${esc(active.family || "Parakeet TDT")} ${esc(active.language)} · ${esc(active.precision)} · ${esc(active.size_text)} · ${esc(model.backend)}</details>` : "";
    const status = download && busy ?
      `<progress class="settings-speech-progress" aria-label="Speech model download" value="${Number(download.done) || 0}" max="${Number(download.total) || 0}"></progress>` +
      esc(`${target} · ${progressText(model)}`) :
      model.state === "failed" ? esc(`Could not switch to ${target}. ${model.reason || ""}`) :
      model.state === "waiting" ? "Waiting for dictation to finish…" :
      model.state === "loading" ? esc(`Loading ${target}…`) : "";
    const control = (name, text) => `<button type="button" class="btn btn-secondary sm" data-act="speech-download" data-action="${name}" data-build="${esc(model.requested || "")}">${text}</button>`;
    const controls = busy && (model.requested || download) ? `<span class="settings-speech-controls">` +
      (download ? control(action, action === "pause" ? "Pause" : "Resume") : "") +
      control("cancel", "Cancel") + "</span>" : "";
    return `<div class="settings-value-row settings-speech-build"><span class="settings-name">Model</span>` +
      `<div class="settings-value"><strong>${esc(model.label || "Parakeet")}</strong>${details}` +
      `<span class="settings-detail" role="status">${status}</span></div>${controls}</div>` +
      options.map(row => {
        const retry = model.state === "failed" && row.key === model.requested;
        const hint = row.hint ? esc(row.hint) : (row.english_only ? "Recommended" : "25 languages including English");
        const verb = retry ? "Retry" : row.installed ? "Use" : "Download";
        const button = row.key === model.active ? "<span>Active</span>" :
          `<button type="button" class="btn btn-secondary sm" data-act="speech-choose" aria-label="${verb} ${esc(row.label)}" data-build="${esc(row.key)}"${busy ? " disabled" : ""}>${verb}</button>`;
        return `<div class="settings-value-row"><span class="settings-name">${esc(row.label)}</span>` +
          `<span class="settings-value">${hint}<span class="settings-detail">${row.installed ? "Installed" : esc(row.size_text)}</span></span>${button}</div>`;
      }).join("");
  };

  const speech = {
    title: "Speech",
    leave() { clearTimeout(progressTimer); currentSection = ""; },
    render(data, context) {
      currentSection = "speech";
      const model = data.speech_model || {};
      const st = data.smart_turn || {};
      scheduleProgress(model, context, !!st.downloading);
      const stMeta = st.downloading
        ? `Downloading… ${Math.round(((Number(st.done) || 0) / Math.max(1, Number(st.total) || 1)) * 100)}%`
        : st.installed ? "Installed · acoustic end-of-turn active"
        : st.error ? esc(st.error)
        : `${esc(st.size_text || "8.3 MB")} · acoustic end-of-turn`;
      const stBtn = st.downloading
        ? `<button type="button" class="btn btn-secondary sm" disabled>Downloading…</button>`
        : st.installed
          ? `<button type="button" class="btn btn-secondary sm" data-act="smart-turn-action" data-action="remove">Remove</button>`
          : `<button type="button" class="btn btn-secondary sm" data-act="smart-turn-action" data-action="download">Download</button>`;
      return `<div class="settings-rows settings-speech-rows">` +
        `<div class="settings-value-row"><span class="settings-name">Recognition</span>` +
        `<span class="settings-value">On ${context.HERE}. Your voice never leaves it.</span></div>` +
        recognition(model) +
        `<div class="settings-value-row"><span class="settings-name">End-of-turn (Smart Turn v3.2)</span>` +
        `<span class="settings-value">Local prosodic turn detection<span class="settings-detail" role="status">${stMeta}</span></span>${stBtn}</div>` +
        window.FlowSettings.switchRow({
          name: "Developer vocabulary",
          value: "Fix technical terms in context (your Dictionary always takes precedence)",
          on: data.dev_vocab !== false,
          action: "dev-vocab-toggle",
        }) +
        `<div class="settings-value-row"><span class="settings-name">Accuracy</span>` +
        `<span class="settings-value">Check how well Flow hears you</span>` +
        `<button type="button" class="btn btn-secondary sm" data-act="speech-open-dictate">Voice &amp; languages</button></div></div>`;
    },
    actions: {
      "speech-open-dictate": (_element, context) => {
        context.state.dictate = {tab: "voice", adding: false};
        window.FlowSettings.close(context);
        context.location.hash = "#/dictate";
      },
      "dev-vocab-toggle": (element, context) => {
        context.run(() => context.api("settings/dev_vocab", {
          on: element.getAttribute("aria-checked") !== "true",
        }));
      },
      "smart-turn-action": (element, context) => {
        const action = element.dataset.action || "download";
        context.run(async () => {
          await context.api("settings/smart_turn", {action});
          return context.api("settings");
        }, action === "remove" ? "Removed Smart Turn v3.2" : "Downloading Smart Turn v3.2…");
      },
      "speech-choose": (element, context) =>
        context.run(() => context.api("settings/build", {build: element.dataset.build})),
      "speech-download": (element, context) => {
        context.run(() => context.api("settings/build", {
          action: element.dataset.action,
          build: element.dataset.build,
        }));
      },
    },
  };

  const titles = {
    auto: "Automatic", claude: "Claude Code", codex: "Codex", kimi: "Kimi Code",
    "kiro-cli": "Kiro CLI", agy: "Antigravity", opencode: "OpenCode", copilot: "Copilot", gemini: "Gemini",
  };
  const leaf = (path) => String(path || "").split(/[\\/]/).filter(Boolean).pop() || "No project";
  const compactPath = (path) => {
    const parts = String(path || "").split(/[\\/]/).filter(Boolean);
    return parts.length > 3 ? `…/${parts.slice(-3).join("/")}` : path;
  };
  const providers = ["codex","claude","agy","kiro-cli"];
  const login = {codex:"ChatGPT",claude:"Claude",agy:"Google","kiro-cli":"AWS Builder ID"};
  const statuses = {checking:"Checking…", connected:"Connected", "signed-out":"Sign in needed",
    "signing-in":"Finish in your browser…", missing:"Not installed", unknown:"Couldn’t verify"};
  const customDrafts = new Map();
  const inSettings = (context) => !context?.current || context.current() === "settings";
  let catalog = {}, poll, generation=0;
  function discover(context, body={}, signIn=false) {
    clearTimeout(poll);
    if (!inSettings(context)) return;
    const id=++generation;
    context.api(signIn?"agents/login":"agents/catalog",body).then(result=>{
      if(id!==generation || !inSettings(context) || currentSection !== "agent") return;
      const changed=JSON.stringify(result)!==JSON.stringify(catalog);
      catalog=result;
      if(changed) {
        const field=document.activeElement;
        const provider=field?.dataset?.customProvider;
        const caret=provider ? [field.selectionStart, field.selectionEnd] : null;
        context.redraw();
        if(provider){
          const input=document.querySelector(`[data-custom-provider="${provider}"]`);
          input?.focus({preventScroll:true});
          input?.setSelectionRange(...caret);
        }
      }
      if(Object.values(result).some(row=>["signing-in","checking"].includes(row.status)))
        poll=setTimeout(()=>discover(context),900);
    }).catch(()=>{
      if(id!==generation || !inSettings(context) || currentSection !== "agent") return;
      for(const name of providers){
        if(!catalog[name] || ["checking","signing-in"].includes(catalog[name].status))
          catalog[name]={status:"unknown"};
      }
      context.redraw();
      context.toast?.("Couldn’t check agents. Try Refresh.",true);
    });
  }
  const options=(values,current,names={})=>values.map(v=>
    `<option value="${esc(v)}" ${v===current?"selected":""}>${esc(names[v]||v)}</option>`).join("");
  const saveAgent=(context,body)=>context.run(async()=>{
    await context.api("agents/preferences",body);
    if("model" in body) customDrafts.delete(body.provider);
    return context.api("settings");
  },"Saved");
  function cards(data,context){
    const prefs=data.preferences||{selected:"auto"}, selected=prefs.selected;
    if(!Object.keys(catalog).length && !poll && inSettings(context)) poll=setTimeout(()=>discover(context),0);
    const card=name=>{
      const row=catalog[name]||{status:"checking"}, active=name===selected;
      const model=prefs.models?.[name]||"", effort=prefs.efforts?.[name]||"low";
      const choices=[...new Set(["",...Object.keys(row.models||{}),model])];
      const levels=row.models?.[model]||Object.values(row.models||{})[0]||[];
      const ready=row.status==="connected", pending=["checking","signing-in"].includes(row.status);
      const cmd=name==="claude"?"claude auth login":name+" login";
      const editing=customDrafts.has(name);
      const info=[
        row.aliases && "Claude aliases depend on your plan.",
        name==="agy" && "Text only. Antigravity may save conversations.",
        ready && !Object.keys(row.models||{}).length && "Model list unavailable. Choose Custom… to enter a model ID.",
      ].filter(Boolean).join(" ");
      return `<section class="agent-card ${active?"chosen":""}" data-provider="${name}" aria-label="${titles[name]}">
        <div class="agent-row">
          <div class="agent-identity">
            <button type="button" class="agent-choice" data-name="${name}" data-act="agent-pin"
              aria-pressed="${active}" aria-label="Use ${titles[name]}" title="${active?"Default agent":"Set as default"}" ${active||!ready?"disabled":""}>
              <span class="agent-radio">${active?context.icon("check","currentColor",12):""}</span>
              ${ready?'<span class="agent-dot" title="Connected" aria-hidden="true"></span>':""}
              <strong>${titles[name]}</strong>
            </button>
            ${info?`<button class="icon-btn agent-info" data-act="agent-info" aria-expanded="false" title="${info}" aria-label="About ${titles[name]}">${context.icon("info",context.C.soft,15)}</button>`:""}
          </div>
          <span class="agent-status ${ready?"ready":""}" role="status">${esc(statuses[row.status] || statuses.unknown)}</span>
          ${ready||active?`<div class="agent-controls">
            <select data-settings-change="agent-model" data-name="${name}" aria-label="${titles[name]} model" title="Model">
              ${options(choices,editing?null:model,{...row.labels,"":"CLI default"})}
              <option data-custom ${editing?"selected":""}>Custom…</option>
            </select>
            ${levels.length?`<select data-name="${name}" data-settings-change="agent-effort" aria-label="${titles[name]} reasoning" title="Reasoning · Inherit uses the CLI setting">${options([...new Set(["default",...levels,effort])],effort,{default:"Inherit"})}</select>`:""}
          </div>`:""}
          <button class="icon-btn sm agent-refresh" data-act="agent-refresh" data-name="${name}" aria-label="Refresh ${titles[name]}" title="Refresh models and sign-in" ${pending?"disabled":""}>${context.icon("refresh",context.C.soft,16)}</button>
        </div>
        ${info?`<small class="agent-hint" hidden>${info}</small>`:""}
        ${ready||active?`<div class="agent-editor" ${editing?"":"hidden"}>
          <input data-custom-provider="${name}" aria-label="Custom ${titles[name]} model" maxlength="120" placeholder="Custom model ID" value="${esc(customDrafts.get(name)??model)}">
          <button class="btn sm" data-name="${name}" data-act="agent-custom">Save</button>
          <button class="btn ghost sm" data-name="${name}" data-act="agent-cancel">Cancel</button>
        </div>`:""}
        ${row.status==="missing"?`<small>Install ${name} and refresh.</small>`:
          ready||pending?"":`<div class="agent-heading"><button class="btn btn-secondary sm" data-name="${name}" data-act="agent-login">Sign in with ${login[name]}</button><small>Or run <code>${cmd}</code> and refresh.</small></div>`}
      </section>`;
    };
    return `<div class="settings-group"><h4>Ask &amp; Rewrite</h4><div class="agent-heading"><strong class="settings-agent-current">${selected==="auto"?"Default · Automatic":"New conversations"}</strong>
      <button class="btn sm btn-secondary" data-name="auto" data-act="agent-pin" ${selected==="auto"?"hidden":""}>Use Automatic</button></div>
      <p class="note">Existing chats keep their agent. Automatic can retry with another installed agent. Antigravity is opt-in.</p>
      <div class="agent-grid">${providers.map(card).join("")}</div>
      </div>`;
  }
  let projectPicker = false;
  let projectQuery = "";
  let nocaTimer = 0, nocaData = null, nocaReq = 0;
  let nocaModelFilter = "", nocaModelChip = "all", nocaCustomOpen = false;
  let nocaTesting = false, nocaTestResult = null;

  function renderNocaModelOptions(n) {
    const m = n.model;
    const discovered = Array.isArray(n.models) ? n.models : [];
    const currentChoice = (n.endpoint || n.selected_model) ? `${n.endpoint || ""}|${n.selected_model || ""}` : "";
    const filterQ = String(nocaModelFilter || "").trim().toLowerCase();
    const visibleModels = discovered.filter((item) => {
      if (nocaModelChip === "free" && !item.free) return false;
      if (nocaModelChip === "vision" && !item.vision) return false;
      if (!filterQ) return true;
      const hay = `${item.source || ""} ${item.label || ""} ${item.id || ""} ${item.free ? "free" : ""} ${item.vision ? "vision" : ""}`.toLowerCase();
      return hay.includes(filterQ);
    });
    const autoLabel = m ? `Auto (${esc(m.label || m.id)})` : "Auto (first available model)";
    if (!visibleModels.length && (filterQ || nocaModelChip !== "all")) {
      return `<option value="|">${autoLabel}</option><option value="" disabled>No models match this filter</option>`;
    }
    return `<option value="|">${autoLabel}</option>` +
      visibleModels.map((item) => {
        const val = `${item.base_url || ""}|${item.id || ""}`;
        const portMatch = String(item.base_url || "").match(/:(\d+)/);
        const where = item.remote ? "" : (portMatch ? `:${portMatch[1]}` : item.base_url || "");
        const tags = [];
        if (item.remote && item.free) tags.push("Free");
        if (item.remote && item.vision) tags.push("Vision");
        const tagText = tags.length ? ` [${tags.join(" · ")}]` : "";
        const label = `${item.source || "local"} · ${item.label || item.id}${tagText}${where ? " (" + where + ")" : ""}`;
        return `<option value="${esc(val)}"${val === currentChoice ? " selected" : ""}>${esc(label)}</option>`;
      }).join("");
  }

  async function nocaAction(context, action, extra = {}, toastText = "") {
    clearTimeout(nocaTimer);
    if (!inSettings(context)) return;
    const req = ++nocaReq;
    const result = await context.run(() => context.api("settings/noca", {action, ...extra}), toastText || null, false);
    if (!result || req !== nocaReq || !nocaData || !inSettings(context) || currentSection !== "agent") return;
    nocaData.noca = result;
    context.redraw();
  }

  function nocaCard(data, context) {
    nocaData = data;
    const n = data.noca;
    clearTimeout(nocaTimer);
    if (!n || !n.supported) return "";
    if ((n.installing || n.busy) && inSettings(context)) {
      nocaTimer = setTimeout(() => nocaAction(context, "status"), 1000);
    }
    const s = n.services || {};
    const keyInfo = n.api_key || {};
    const needsKey = keyInfo.remote && !keyInfo.has_key;
    const status = !n.enabled ? "Off · Show the third pill for computer tasks" :
      n.installing ? (n.install_status || "Installing…") :
      !n.installed ? `Setup needed · Install NOCA ${esc(n.version || "v0.0.2")}` :
      n.busy ? esc(n.task?.step_label || "Running task…") :
      needsKey ? `Needs API key for ${esc(keyInfo.host || "remote provider")}` :
      n.model ? `Ready · ${esc(n.model.label || n.model.id)}` : "Start a local LLM or pick a BYOK provider";
    const toggleRow = (name, value, key, on) => window.FlowSettings.switchRow({
      name, value, on: !!on, action: "noca-toggle", disabled: !!n.installing,
    }).replace('data-act="noca-toggle"', `data-act="noca-toggle" data-key="${key}"`);

    let html = `<div class="settings-group"><h4>Desktop control (NOCA)</h4><div class="settings-rows noca-setup">` +
      toggleRow("Third pill (NOCA)", status, "enable", n.enabled);
    if (!n.enabled) return html + "</div></div>";

    // Actionable setup or missing permission callout rises straight below master switch.
    if (!n.installed) {
      const detail = n.install_error ? `<span class="settings-detail noca-err">${esc(n.install_error)}</span>` :
        (n.installing && n.install_status ? `<span class="settings-detail" role="status">${esc(n.install_status)}</span>` :
          `<span class="settings-detail">Downloads verified local controllers &amp; isolated agent bundle.</span>`);
      html += `<div class="noca-callout"><div><strong>Install NOCA ${esc(n.version || "v0.0.2")}</strong>${detail}</div>` +
        `<button type="button" class="btn btn-primary sm" data-act="noca-cmd" data-cmd="install"${n.installing ? " disabled" : ""}>Install ${esc(n.version || "v0.0.2")}</button></div>`;
    } else if (!s.computer_ready) {
      html += `<div class="noca-callout warn"><div><strong>Needs macOS permissions</strong>` +
        `<span class="settings-detail">Drag <code>computer_controller</code> into Accessibility &amp; Screen Recording, then click Stop → Start.</span></div>` +
        `<div class="noca-actions">` +
        `<button type="button" class="btn btn-secondary sm" data-act="noca-privacy" data-target="reveal">Reveal binary</button>` +
        `<button type="button" class="btn btn-secondary sm" data-act="noca-privacy" data-target="accessibility">Accessibility</button>` +
        `<button type="button" class="btn btn-secondary sm" data-act="noca-privacy" data-target="screen">Screen Recording</button>` +
        `</div></div>`;
    }

    // Full-width AI Model panel with segmented provider bar, Keychain key box, filter chips, and full-width selector.
    const m = n.model;
    const presets = Array.isArray(n.providers) && n.providers.length ? n.providers : [
      {id: "local", label: "Local (Auto)", endpoint: ""},
      {id: "codex", label: "ChatGPT (Codex)", endpoint: "codex://local"},
      {id: "gemini", label: "Gemini", endpoint: "https://generativelanguage.googleapis.com/v1beta/openai"},
      {id: "anthropic", label: "Anthropic", endpoint: "https://api.anthropic.com/v1"},
      {id: "openrouter", label: "OpenRouter", endpoint: "https://openrouter.ai/api/v1"},
      {id: "openai", label: "OpenAI", endpoint: "https://api.openai.com/v1"},
      {id: "groq", label: "Groq", endpoint: "https://api.groq.com/openai/v1"},
    ];
    const currentEndpoint = String(n.endpoint || "");
    const matchesPreset = presets.some((p) => String(p.endpoint || "") === currentEndpoint);
    const isCustomActive = !matchesPreset || nocaCustomOpen;
    const activeMeta = m
      ? `${esc(m.label || m.id)}${m.free ? " · Free" : ""}${m.vision ? " · Vision" : ""}`
      : "No model server found";
    const segmented = `<div class="noca-segmented" role="tablist" aria-label="AI provider">` +
      presets.map((p) => {
        const active = !nocaCustomOpen && String(p.endpoint || "") === currentEndpoint;
        return `<button type="button" class="noca-seg-btn${active ? " on" : ""}" role="tab" aria-selected="${active}" data-act="noca-preset" data-endpoint="${esc(p.endpoint || "")}">${esc(p.label)}</button>`;
      }).join("") +
      `<button type="button" class="noca-seg-btn${isCustomActive ? " on" : ""}" role="tab" aria-selected="${isCustomActive}" data-act="noca-custom-tab">Custom</button>` +
      `</div>`;
    const keyBox = keyInfo.remote ? (
      `<div class="noca-key-box">` +
      `<div class="noca-key-head"><span>${keyInfo.has_key
        ? `Keychain · ${esc(keyInfo.host || "remote")} (${esc(keyInfo.key_hint || "saved")})`
        : `Add API key for ${esc(keyInfo.host || "remote")} (stored in OS Keychain only)`}</span>` +
      (keyInfo.has_key ? `<button type="button" class="btn ghost sm" data-act="noca-clear-key">Remove key</button>` : "") +
      `</div>` +
      `<div class="noca-endpoint-row">` +
      `<input id="noca-api-key" type="password" placeholder="Paste API key (never written to disk)" aria-label="BYOK API key" autocomplete="off">` +
      `<button type="button" class="btn btn-secondary sm" data-act="noca-save-key">Save key</button>` +
      `</div></div>`
    ) : "";
    const chip = (id, label) => `<button type="button" class="noca-chip${nocaModelChip === id ? " on" : ""}" aria-pressed="${nocaModelChip === id}" data-act="noca-chip" data-chip="${id}">${label}</button>`;
    const modelOptions = renderNocaModelOptions(n);
    const customDisclosure = `<details class="noca-disclosure"${isCustomActive ? " open" : ""}>` +
      `<summary>Custom endpoint or port</summary>` +
      `<div class="noca-endpoint-row">` +
      `<input id="noca-endpoint" type="text" placeholder="Custom URL, preset, or port (e.g. openrouter, 11434, 8095)" aria-label="Custom OpenAI-compatible endpoint" value="${esc(currentEndpoint)}">` +
      `<button type="button" class="btn btn-secondary sm" data-act="noca-save-endpoint">Save</button>` +
      `</div></details>`;

    const testRes = n.model_test || nocaTestResult;
    const testBadge = nocaTesting
      ? `<span class="noca-badge">Testing vision…</span>`
      : testRes
        ? (testRes.ok && testRes.vision_ok
          ? `<span class="noca-badge ok">Vision OK · ${Number(testRes.latency_ms) || 0} ms</span>`
          : `<span class="noca-badge noca-err-badge">${esc(testRes.error || "Vision check failed")}</span>`)
        : "";
    html += `<div class="noca-panel">` +
      `<div class="noca-panel-head">` +
      `<div class="noca-panel-title"><strong>AI Model</strong><span class="noca-active-meta">${activeMeta}</span>${testBadge}</div>` +
      `<span class="noca-actions">` +
      `<button type="button" class="btn btn-secondary sm" data-act="noca-test-model"${nocaTesting ? " disabled" : ""}>${nocaTesting ? "Testing…" : "Test model"}</button>` +
      `<button type="button" class="btn btn-secondary sm" data-act="noca-cmd" data-cmd="refresh">Find models</button>` +
      `</span>` +
      `</div>` +
      segmented +
      keyBox +
      `<div class="noca-filter-row">` +
      `<input id="noca-model-filter" type="search" data-noca-model-filter placeholder="Filter models (e.g. free, vision, qwen, claude)" aria-label="Filter models" value="${esc(nocaModelFilter)}">` +
      `<div class="noca-chips" role="group" aria-label="Model filters">${chip("all", "All")}${chip("free", "Free")}${chip("vision", "Vision")}</div>` +
      `</div>` +
      `<select id="noca-model-select" class="noca-model-select" data-settings-change="noca-model" aria-label="Local AI model">${modelOptions}</select>` +
      customDisclosure +
      `</div>`;

    // Clean daily-driver Voice & Safety switches.
    html += `<div class="noca-subhead">Voice &amp; Safety</div>`;
    html += window.FlowSettings.switchRow({
      name: "Privacy Shield",
      value: "Block password managers & banking tabs and redact secrets before Ask, History, or NOCA sees them.",
      on: data.privacy_shield?.enabled !== false,
      action: "privacy-shield-toggle",
    });
    const approvalMode = n.approval_mode || (n.auto_approve ? "auto" : "always");
    const amBtn = (id, label) => `<button type="button" class="noca-seg-btn${approvalMode === id ? " on" : ""}" role="radio" aria-checked="${approvalMode === id}" data-act="noca-approval-mode" data-mode="${id}">${label}</button>`;
    const approvalBar = `<div class="noca-approval-row">` +
      `<div><span class="settings-name">Action approval</span><span class="settings-detail">Sensitive asks before send, pay, delete, or submit.</span></div>` +
      `<div class="noca-segmented noca-approval-seg" role="radiogroup" aria-label="Action approval mode">` +
      `${amBtn("sensitive", "Sensitive only")}${amBtn("always", "Every step")}${amBtn("auto", "Auto")}` +
      `</div></div>`;
    const locked = n.locked_window;
    const lockRow = `<div class="settings-value-row">` +
      `<span class="settings-name">Window lock</span>` +
      `<span class="settings-value">${locked
        ? `Locked to ${esc(locked.app_name || "active window")}`
        : `All windows · Say “use this window” to restrict`}</span>` +
      (locked
        ? `<button type="button" class="btn btn-secondary sm" data-act="noca-cmd" data-cmd="unlock_window">Unlock</button>`
        : `<button type="button" class="btn btn-secondary sm" data-act="noca-cmd" data-cmd="lock_window">Lock active</button>`) +
      `</div>`;
    html += approvalBar;
    html += lockRow;
    html += toggleRow("Continuous voice", "Auto-send after a pause, answer prompts by voice, and stay ready for your next task.", "continuous", n.continuous);
    html += toggleRow("Voice feedback", "Speak questions, approval prompts, and finished results aloud.", "talkback", n.talkback);

    // Compact Runtime + Services status bar when installed, plus progressive Diagnostics disclosure.
    if (n.installed) {
      const badge = (label, ok) => `<span class="noca-badge ${ok ? "ok" : ""}">${esc(label)} ${ok ? "✓" : "·"}</span>`;
      const anyUp = s.terminal_ready || s.browser_ready || s.computer_up;
      html += `<div class="noca-status-bar">` +
        `<span class="noca-badges"><span class="noca-badge ok">${esc(n.version || "v0.0.2")}</span>${badge("Terminal", s.terminal_ready)}${badge("Browser", s.browser_ready)}${badge("Screen", s.computer_ready)}</span>` +
        `<span class="noca-actions">${anyUp
          ? '<button type="button" class="btn btn-secondary sm" data-act="noca-cmd" data-cmd="stop_services">Stop</button>'
          : '<button type="button" class="btn btn-secondary sm" data-act="noca-cmd" data-cmd="start_services">Start</button>'}` +
        (n.busy ? '<button type="button" class="btn btn-secondary sm" data-act="noca-cmd" data-cmd="stop_task">Stop task</button>' : "") +
        `</span></div>`;
    }
    html += `<details class="noca-disclosure noca-diag"${n.debug_log ? " open" : ""}>` +
      `<summary>Diagnostics</summary>` +
      `<div class="noca-diag-body">${toggleRow("Session debug log", "Record voice turns, model routing, actions, and takeover events to ~/.flow/noca/flow-noca.jsonl.", "debug_log", n.debug_log)}</div>` +
      `</details>`;
    return html + "</div></div>";
  }

  const agent = {
    title: "Agents & Models",
    leave() { currentSection = ""; clearTimeout(poll); clearTimeout(nocaTimer); poll=0; nocaTimer=0; generation++; nocaReq++; catalog={}; customDrafts.clear(); projectPicker = false; projectQuery = ""; nocaModelFilter = ""; nocaModelChip = "all"; nocaCustomOpen = false; nocaTesting = false; nocaTestResult = null; },
    render(data, context) {
      currentSection = "agent";
      clearTimeout(progressTimer);
      const readAloud = data.ask?.speaks ? window.FlowSettings.switchRow({
        name: "Read answers aloud", value: "Speak Ask’s answers as they arrive",
        on: !!data.ask?.read_answers, action: "read-answers",
      }) : `<div class="settings-value-row"><span class="settings-name">Read answers aloud</span>` +
        `<span class="settings-value">Spoken answers are not available on this computer</span>` +
        `<button type="button" class="settings-switch" role="switch" aria-checked="false" disabled>` +
        `<span class="settings-switch-track"></span><span>Off</span></button></div>`;
      const projects = (data.projects?.recent || []).filter((path) => typeof path === "string");
      if (data.projects?.current && !projects.includes(data.projects.current)) projects.unshift(data.projects.current);
      const trustedPaths = (data.projects?.trusted || []).filter((p) => typeof p === "string");
      const isWorkspaceTrusted = (path) => {
        if (!path) return false;
        const norm = path.replace(/[\\/]+$/, "").toLowerCase();
        return trustedPaths.some((item) => item.replace(/[\\/]+$/, "").toLowerCase() === norm);
      };
      const projectRow = (path) => {
        const selected = (data.projects?.current || "") === path;
        const name = path ? leaf(path) : "No project";
        const isTrusted = isWorkspaceTrusted(path);
        const searchKey = esc(`${name} ${path}`.toLowerCase());
        const row = `<button type="button" class="settings-project-row ${selected ? "on" : ""}" data-act="project-select" ` +
          `data-path="${esc(path)}" data-project-name="${searchKey}" aria-pressed="${selected}">` +
          `${context.icon(path ? "folder" : "ask", selected ? context.C.text : context.C.soft, 16)}` +
          `<span><strong>${esc(name)}</strong>${path ?
            `<span class="settings-detail settings-project-path-full" title="${esc(path)}">${esc(path)}</span>` +
            `<span class="settings-detail settings-project-path-compact">${esc(compactPath(path))}</span>` :
            '<span class="settings-detail">Ask without a project folder</span>'}</span>` +
          `${selected ? context.icon("check", context.C.text, 16) : ""}</button>`;
        if (!path) return row;
        return row + `<div class="settings-project-trust" data-project-name="${searchKey}">` +
          `<button type="button" class="btn ghost sm" data-act="project-trust" data-path="${esc(path)}" ` +
          `data-trusted="${isTrusted ? "true" : "false"}" aria-pressed="${isTrusted}">` +
          `${isTrusted ? "Trusted · hooks &amp; tools allowed" : "Trust hooks &amp; tools"}</button></div>`;
      };
      const search = projectPicker || projectQuery ?
        `<label class="settings-project-search">${context.icon("search", context.C.soft, 16)}` +
        `<input id="settings-project-search" type="search" data-project-search aria-label="Search projects" ` +
        `placeholder="Search projects" autocomplete="off" value="${esc(projectQuery)}"></label>` : "";
      const activeProject = data.projects?.current || "";
      const activeProjectName = activeProject ? leaf(activeProject) : "No project";
      const activeProjectTrusted = isWorkspaceTrusted(activeProject);
      const projectDisclosure = `<details class="settings-project-disclosure"${projectPicker || projectQuery ? " open" : ""}>` +
        `<summary class="settings-project-summary">` +
        `<span class="settings-name">Project for Ask</span>` +
        `<span class="settings-value">${esc(activeProjectName)}${activeProjectTrusted ? ' <span class="noca-badge ok">Trusted</span>' : ""}</span>` +
        `<span class="settings-project-chevron" aria-hidden="true">Change ▾</span>` +
        `</summary>` +
        `<div class="settings-project-body">${search}` +
        `<div class="settings-rows settings-project-list">${projects.map(projectRow).join("")}${projectRow("")}</div>` +
        `<p class="note" data-project-empty hidden>No projects match.</p>` +
        `<button type="button" class="btn btn-secondary sm settings-project-add" data-act="project-add">` +
        `${context.icon("plus", context.C.text, 14)} Add a folder…</button></div></details>`;
      return cards(data.agent, context) +
        `<div class="settings-group"><div class="settings-rows">${readAloud}${projectDisclosure}</div></div>` +
        nocaCard(data, context);
    },
    actions: {
      "agent-pin": (el,c)=>saveAgent(c,{cli:el.dataset.name}),
      "agent-info": (el)=>{
        const hint=el.closest(".agent-card").querySelector(".agent-hint");
        hint.hidden=!hint.hidden;
        el.setAttribute("aria-expanded",String(!hint.hidden));
      },
      "agent-cancel": (el,c)=>{
        customDrafts.delete(el.dataset.name);
        c.redraw();
        document.querySelector(`[data-provider="${el.dataset.name}"] [data-settings-change="agent-model"]`)?.focus();
      },
      "agent-custom": (el,c)=>{
        const input=el.parentElement.querySelector("input");
        const model=input.value.trim();
        if(!model) return input.focus();
        return saveAgent(c,{provider:el.dataset.name,model});
      },
      "agent-refresh": (el,c)=>discover(c,{refresh:el.dataset.name}),
      "agent-login": (el,c)=>discover(c,{provider:el.dataset.name},true),
      "noca-toggle": (el, c) => nocaAction(c, el.dataset.key, {on: el.getAttribute("aria-checked") !== "true"}, "Saved"),
      "noca-cmd": (el, c) => nocaAction(c, el.dataset.cmd),
      "noca-privacy": (el, c) => nocaAction(c, "open_privacy", {target: el.dataset.target}),
      "noca-save-endpoint": (_el, c) => {
        const input = document.querySelector("#noca-endpoint");
        nocaCustomOpen = false;
        return nocaAction(c, "endpoint", {endpoint: (input?.value || "").trim()}, "Saved");
      },
      "noca-preset": (el, c) => {
        nocaCustomOpen = false;
        return nocaAction(c, "endpoint", {endpoint: el.dataset.endpoint || ""}, "Saved");
      },
      "noca-custom-tab": (_el, c) => {
        nocaCustomOpen = true;
        c.redraw();
        Promise.resolve().then(() => document.querySelector("#noca-endpoint")?.focus());
      },
      "noca-chip": (el, c) => {
        nocaModelChip = el.dataset.chip || "all";
        c.redraw();
      },
      "noca-save-key": (_el, c) => {
        const input = document.querySelector("#noca-api-key");
        const apiKey = (input?.value || "").trim();
        if (!apiKey) return input?.focus();
        if (input) input.value = "";
        return nocaAction(c, "set_api_key", {api_key: apiKey}, "Key saved");
      },
      "noca-clear-key": (_el, c) => nocaAction(c, "clear_api_key", {}, "Key removed"),
      "noca-approval-mode": (el, c) => nocaAction(c, "approval_mode", {mode: el.dataset.mode || "sensitive"}, "Saved"),
      "noca-test-model": async (_el, c) => {
        if (nocaTesting) return;
        nocaTesting = true;
        nocaTestResult = null;
        c.redraw();
        try {
          const result = await c.run(() => c.api("settings/noca", {action: "test_model"}), null, false);
          if (result && nocaData) {
            nocaData.noca = result;
            nocaTestResult = result.model_test || null;
          }
        } finally {
          nocaTesting = false;
          if (inSettings(c) && currentSection === "agent") c.redraw();
        }
      },
      "privacy-shield-toggle": (el, c) => {
        c.run(() => c.api("settings/privacy_shield", {
          on: el.getAttribute("aria-checked") !== "true",
        }), "Saved");
      },
      "read-answers": (element, context) => {
        context.run(() => context.api("settings/read_answers", {
          on: element.getAttribute("aria-checked") !== "true",
        }));
      },
      "project-select": (element, context) => {
        const path = element.dataset.path || "";
        if (element.getAttribute("aria-pressed") === "true") {
          projectPicker = true;
          context.redraw();
          Promise.resolve().then(() => document.querySelector("#settings-project-search")?.focus());
          return;
        }
        context.run(async () => {
          const result = await context.api("settings/workspace", {path});
          projectPicker = false;
          projectQuery = "";
          return result;
        });
      },
      "project-add": (_element, context) => {
        context.run(() => context.api("settings/workspace/add", {}));
      },
      "project-trust": (element, context) => {
        const path = element.dataset.path || "";
        if (!path) return;
        const isTrusted = element.dataset.trusted === "true";
        context.run(() => context.api("settings/workspace", {trust: path, trusted: !isTrusted}));
      },
    },
    changes: {
      "agent-model": (el,c)=>{
        const provider=el.dataset.name;
        if(!el.selectedOptions[0].hasAttribute("data-custom")){
          return saveAgent(c,{provider,model:el.value});
        }
        const editor=el.closest(".agent-card").querySelector(".agent-editor");
        const input=editor.querySelector("input");
        customDrafts.set(provider,input.value);
        editor.hidden=false;
        input.select();
      },
      "agent-effort": (el,c)=>saveAgent(c,{provider:el.dataset.name,effort:el.value}),
      "noca-model": (el, c) => {
        const raw = String(el.value || "|");
        const sep = raw.indexOf("|");
        const endpoint = sep >= 0 ? raw.slice(0, sep) : "";
        const model = sep >= 0 ? raw.slice(sep + 1) : "";
        return nocaAction(c, "select_model", {endpoint, model}, "Saved");
      },
    },
  };

  document.addEventListener("input", (event) => {
    if (event.target.matches?.("[data-noca-model-filter]")) {
      nocaModelFilter = event.target.value || "";
      const select = document.querySelector("#noca-model-select");
      if (select && nocaData?.noca) {
        select.innerHTML = renderNocaModelOptions(nocaData.noca);
      }
      return;
    }
    const provider=event.target.dataset?.customProvider;
    if(provider) customDrafts.set(provider,event.target.value);
    if (!event.target.matches?.("[data-project-search]")) return;
    projectQuery = event.target.value;
    projectPicker = true;
    const query = projectQuery.trim().toLowerCase();
    let shown = 0;
    document.querySelectorAll("[data-project-name]").forEach((row) => {
      row.hidden = !!query && !row.dataset.projectName.includes(query);
      if (!row.hidden) shown += 1;
    });
    const empty = document.querySelector("[data-project-empty]");
    if (empty) empty.hidden = shown > 0;
  });

  window.FlowSettings.registerSection("languages", {
    title: "Languages", actions: speech.actions, leave: speech.leave,
    render(data, context) {
      currentSection = "speech";
      const model = data.speech_model || {};
      scheduleProgress(model, [], context);
      return `<div class="settings-rows">${recognition(model)}</div>`;
    },
  });
  window.FlowSettings.registerSection("speech", speech);
  window.FlowSettings.registerSection("agent", agent);
})();
