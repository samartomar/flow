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
  const scheduleProgress = (model, packs, context) => {
    clearTimeout(progressTimer);
    progressTimer = 0;
    if (!["downloading", "waiting", "loading"].includes(model.state) && !packs.some(pack => pack.state === "downloading")) return;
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
      `<details><summary>Model details</summary>Parakeet TDT ${esc(active.language)} · ${esc(active.precision)} · ${esc(active.size_text)} · ${esc(model.backend)}</details>` : "";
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
        const hint = row.english_only ? "Recommended" : "25 languages including English";
        const verb = retry ? "Retry" : row.installed ? "Use" : "Download";
        const button = row.key === model.active ? "<span>Active</span>" :
          `<button type="button" class="btn btn-secondary sm" data-act="speech-choose" aria-label="${verb} ${esc(row.label)}" data-build="${esc(row.key)}"${busy ? " disabled" : ""}>${verb}</button>`;
        return `<div class="settings-value-row"><span class="settings-name">${esc(row.label)}</span>` +
          `<span class="settings-value">${hint}<span class="settings-detail">${row.installed ? "Installed" : esc(row.size_text)}</span></span>${button}</div>`;
      }).join("");
  };

  const livePack = (pack) => {
    const downloading = pack.state === "downloading";
    const installed = pack.state === "installed";
    const failed = pack.state === "error";
    const action = downloading ? "cancel" : installed ? "remove" : "download";
    const label = downloading ? "Cancel" : installed ? "Remove" : failed ? "Retry" : "Download";
    const percent = Math.max(0, Math.min(100, Math.round(Number(pack.progress) || 0)));
    const status = downloading ? ` · ${percent}%` : installed ? " · Installed" : "";
    const progress = downloading ? `<progress class="settings-speech-progress" aria-label="${esc(pack.title)} download" value="${percent}" max="100"></progress>` : "";
    const error = failed ? `<span class="settings-detail" role="alert">${esc(pack.error || "Download failed")}</span>` : "";
    return `<div class="settings-value-row"><span class="settings-name">${esc(pack.title)}` +
      `<span class="settings-detail" role="status">${esc(pack.size)}${status}</span></span>` +
      `<span class="settings-value">${esc(pack.description)}${progress}${error}</span>` +
      `<button type="button" class="btn btn-secondary sm" data-act="ask-live-model" data-pack="${esc(pack.id)}" ` +
      `data-action="${action}" data-title="${esc(pack.title)}" aria-label="${label} ${esc(pack.title)}">${label}</button></div>`;
  };
  const liveOptions = (live) => {
    if (!live) return "";
    const toggle = window.FlowSettings.switchRow({name: "Ask Live", on: live.enabled, action: "ask-live-toggle",
      value: "Show Live in Ask. Spoken drafts stay on this Mac until you send them with the dictation Enter command or the Send button."});
    const models = live.packs?.length ? `<div class="settings-group settings-live-packs">` +
      `<h4>Optional Live models</h4><div class="settings-rows">${live.packs.map(livePack).join("")}</div>` +
      `<p class="settings-detail">Live works with built-in Mac voices. The first model needs about 520 MB of extra space for shared software.</p></div>` : "";
    return `<div class="settings-rows">${toggle}</div>${models}`;
  };

  const speech = {
    title: "Speech",
    leave() { clearTimeout(progressTimer); currentSection = ""; },
    render(data, context) {
      currentSection = "speech";
      const model = data.speech_model || {};
      scheduleProgress(model, data.ask_live?.packs || [], context);
      return `<div class="settings-rows settings-speech-rows">` +
        `<div class="settings-value-row"><span class="settings-name">Recognition</span>` +
        `<span class="settings-value">On ${context.HERE}. Your voice never leaves it.</span></div>` +
        recognition(model) +
        window.FlowSettings.switchRow({
          name: "Developer vocabulary",
          value: "Fix technical terms in context (your Dictionary always takes precedence)",
          on: data.dev_vocab !== false,
          action: "dev-vocab-toggle",
        }) +
        `<div class="settings-value-row"><span class="settings-name">Accuracy</span>` +
        `<span class="settings-value">Check how well Flow hears you</span>` +
        `<button type="button" class="btn btn-secondary sm" data-act="speech-open-dictate">Voice &amp; languages</button></div></div>` +
        (data.hands_free_enter ? `<div class="settings-value-row">
          <span class="settings-name">Hands-free Ask</span>
          <span class="settings-value">Say “${esc(data.hands_free_enter)}” as a separate sentence. This follows your dictation send word.</span></div>
          <div class="settings-value-row">
          <label class="settings-name" for="hands-free-excerpts">Project excerpts</label>
          <span class="settings-value">Let your agent read the selected workspace in place and include relevant files and skills in hands-free questions. Only enable for trusted projects.</span>
          <input type="checkbox" id="hands-free-excerpts" data-settings-change="hands-free-excerpts"
            ${data.hands_free_excerpts !== false ? "checked" : ""}></div>` : "") +
        liveOptions(data.ask_live);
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
      "ask-live-toggle": (element, context) => {
        const enabled = element.getAttribute("aria-checked") !== "true";
        context.run(() => context.api("settings/ask-live", {enabled}));
      },
      "ask-live-model": (element, context) => {
        const {pack, action, title} = element.dataset;
        const apply = () => context.run(() => context.api("settings/ask-live", {pack, action}));
        if (action === "remove") {
          window.FlowSettings.confirm({
            title: `Remove ${title}?`,
            body: "This stops Live and removes the model from this Mac. You can download it again later.",
            confirmLabel: "Remove", onConfirm: apply,
          });
        } else {
          apply();
        }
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
    changes: {
      "hands-free-excerpts": (element, context) => {
        context.run(() => context.api("settings/ask-live", {hands_free_excerpts: element.checked}));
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
    return `<div class="settings-group"><div class="agent-heading"><strong class="settings-agent-current">${selected==="auto"?"Default · Automatic":"New conversations"}</strong>
      <button class="btn sm btn-secondary" data-name="auto" data-act="agent-pin" ${selected==="auto"?"hidden":""}>Use Automatic</button></div>
      <p class="note">Existing chats keep their agent. Automatic can retry with another installed agent. Antigravity is opt-in.</p>
      <div class="agent-grid">${providers.map(card).join("")}</div>
      </div>`;
  }
  let projectPicker = false;
  let projectQuery = "";

  let desktopTimer, desktopData, desktopRequest = 0, expanded = false;
  async function desktopAction(context, action, options = {}) {
    clearTimeout(desktopTimer);
    if (!inSettings(context)) return;
    const request = ++desktopRequest;
    const result = await context.run(() => context.api("settings/deskdive", {action, ...options}), null, false);
    if (!result || request !== desktopRequest || !desktopData || !inSettings(context) || currentSection !== "agent") return;
    desktopData.desktop = result;
    context.redraw();
  }

  function desktopCard(data, context) {
    desktopData = data;
    const d = data.desktop;
    clearTimeout(desktopTimer);
    if ((d.busy || d.probing || d.running) && inSettings(context))
      desktopTimer = setTimeout(() => desktopAction(context, "status"), d.running ? 3000 : 700);
    const disabled = d.busy || d.running;
    const button = (label, action, primary = false, attrs = "") =>
      `<button type="button" class="btn ${primary ? "btn-primary" : "btn-secondary"} sm" ` +
      `data-act="desktop-command" data-command="${action}" ${attrs}${disabled ? " disabled" : ""}>${esc(label)}</button>`;
    const toggle = (name, value, key) => window.FlowSettings.switchRow({
      name, value, on: d[key], action: "desktop-" + key, disabled: d.busy || (key !== "enabled" && disabled),
    });
    const status = !d.enabled ? "Off · Your setup is saved" : !d.version ?
      (d.found ? "Installed · Connect to continue" : "Not installed · A separate app for desktop control") :
      `${d.version}${d.patched ? " · Enhanced" : ""} · ${d.ready ? "Ready" : d.probing ? "Checking" : "Setup needed"}`;
    let html = '<div class="settings-group"><div class="settings-rows desktop-setup">' +
      toggle("DeskDive", status, "enabled");
    if (!d.enabled) return html + "</div></div>";
    const row = (name, content) =>
      `<div class="desktop-line"><strong>${esc(name)}</strong><div>${content}</div></div>`;
    const update = !d.patched && d.latest && d.version && d.version !== d.release;
    const install = !d.patched && (!d.found || update) ? button("Install DeskDive " + d.release, "install", true) : "";
    const alternatives = (d.supported || []).filter(v => v !== d.version && (!install || v !== d.release));
    const versions = d.managed && !d.patched && (!d.found || d.version) && alternatives.length ?
      '<details><summary>Other supported versions</summary>' +
      alternatives.map(v => button("Install DeskDive " + v, "install", false, `data-version="${esc(v)}"`)).join("") +
      '</details>' : "";
    if (d.patched && d.latest && d.version !== d.latest) {
      html += row("Update", "<span>Upstream " + esc(d.latest) +
        " is available. Your custom DeskDive build will stay installed until a compatible enhanced update is ready.</span>");
    }
    if (!d.version || expanded || update) {
      html += row("Installation", (d.managed ? install : "") +
        (d.found ? button(d.version ? "Check connection" : "Connect DeskDive", "connect") : "") + versions +
        button("Locate…", "locate") + button("Check for updates", "updates") + (d.version ? button("Disconnect", "disconnect") : "") +
        (d.latest && d.latest !== d.release && d.latest !== d.version ?
          '<a href="https://github.com/lymvista/deskdive/releases/latest" target="_blank" rel="noopener noreferrer">View release</a>' : ""));
    }
    if (d.version) {
      const model = d.endpoint?.[1];
      const provider = d.provider;
      html += row("Local AI", (d.native ? `<span>${esc(model ? provider + " · " + model : d.destination)}</span>` :
        "<span>Connect a vision model to show the Desktop pill.</span>") +
        button(expanded ? "Hide options" : d.ready ? "Configure" : "More options", "expand"));
      if (expanded || !d.ready) {
        html += row("Find models", button("Find Splash models", "splash", true) +
          button("Find Ollama models", "discover", false, 'data-port="11434"') +
          '<input aria-label="Local API port" type="number" min="1024" max="65535" placeholder="Port" id="desktop-port">' +
          button("Find by port", "discover"));
        if (d.missing) {
          const setup = d.splash ? button("Download and start Swift-Qwen4", "start-splash") +
            "<span>Large download from Hugging Face. Runs locally on port 8000 and restarts with Flow when selected and enabled.</span>" :
            d.brew ? button("Install Splash with Homebrew", "install-splash") +
            "<span>Apple silicon · macOS 26.4 or later</span>" :
            "<span>Install Homebrew to set up Splash, or connect an existing server.</span>";
          html += row("Splash", setup);
        }
        if (d.models.length) {
          html += row("Model", '<select id="desktop-model" aria-label="Vision model">' +
            d.models.map(m => `<option${m === model ? " selected" : ""}>${esc(m)}</option>`).join("") +
            '</select>' + button("Test and use model", "test", true));
        }
        html += '<div class="desktop-hint">Use a trusted local server. Testing sends a sample image. A proxy may forward images.</div>';
      }
    }
    const message = d.installing ? "Downloading and verifying DeskDive…" : d.running ? "Stop the current session to change setup." :
      d.busy && !d.notice ? "Checking DeskDive…" : d.notice;
    if (message) html += `<div class="desktop-hint" role="status">${esc(message)}</div>`;
    if (d.version && (expanded || !d.ready)) {
      html += toggle("Voice input", "Use Flow Parakeet while DeskDive is open", "voice") +
        toggle("Talkback", "Read DeskDive replies aloud", "talkback") +
        (d.native ? toggle("Ask uses local AI", "Turn off to use Codex for Ask display sharing. The Desktop pill stays local.", "local") : "") +
        toggle("Ask preview", "Preview the display before sharing in Ask only", "preview");
    }
    if (d.version && expanded) {
      html += row("Whisper server", `<input id="desktop-speech" aria-label="Local transcription port" type="number" min="0" max="65535" value="${Number(d.speech_port) || 0}">` +
        button("Set voice port", "speech") + "<span>Use a local transcription server instead of Parakeet. 0 turns it off.</span>");
    }
    return html + "</div></div>";
  }

  const desktopToggle = key => (el,c) => desktopAction(c, key, {on: el.getAttribute("aria-checked") !== "true"});

  const agent = {
    title: "Agents & Models",
    leave() { currentSection = ""; clearTimeout(desktopTimer); desktopRequest++; desktopData = null; expanded = false; clearTimeout(poll); poll=0; generation++; catalog={}; customDrafts.clear(); projectPicker = false; projectQuery = ""; },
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
      const desktop = context.MAC && data.desktop ? desktopCard(data, context) : "";
      return desktop + cards(data.agent,context) + '<div class="settings-group"><div class="settings-rows">' +
        `${readAloud}</div></div><div class="settings-group"><h4>Project for Ask</h4>${search}` +
        `<div class="settings-rows settings-project-list">${projects.map(projectRow).join("")}${projectRow("")}</div>` +
        `<p class="note" data-project-empty hidden>No projects match.</p>` +
        `<button type="button" class="btn btn-secondary sm settings-project-add" data-act="project-add">` +
        `${context.icon("plus", context.C.text, 14)} Add a folder…</button></div>`;
    },
    actions: {
      "desktop-enabled": desktopToggle("enabled"),
      "desktop-voice": desktopToggle("voice"),
      "desktop-talkback": desktopToggle("talkback"),
      "desktop-local": desktopToggle("ask_local"),
      "desktop-preview": desktopToggle("preview"),
      "desktop-command": (el,c) => {
        const action = el.dataset.command;
        if (action === "expand") { expanded = !expanded; c.redraw(); return; }
        if (action === "install" && el.dataset.version) return desktopAction(c, action, {version: el.dataset.version});
        if (action === "speech") {
          const raw = document.getElementById("desktop-speech")?.value?.trim() || "";
          if (!raw) return c.toast?.("Enter a port number (0 to turn off).", true);
          const port = Number(raw);
          if (!Number.isInteger(port) || port < 0 || port > 65535) return c.toast?.("Enter a port between 0 and 65535.", true);
          return desktopAction(c, action, {port});
        }
        if (action === "discover") {
          const raw = (el.dataset.port || document.getElementById("desktop-port")?.value || "").trim();
          if (!raw) return c.toast?.("Enter a port number.", true);
          const port = Number(raw);
          if (!Number.isInteger(port) || port < 1024 || port > 65535) return c.toast?.("Enter a port between 1024 and 65535.", true);
          return desktopAction(c, action, {port});
        }
        if (action === "test") {
          const port = desktopData?.desktop?.port;
          const model = document.getElementById("desktop-model")?.value;
          if (!port || !model) return;
          return desktopAction(c, action, {port, model});
        }
        return desktopAction(c, action);
      },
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
    },
  };

  document.addEventListener("input", (event) => {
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
