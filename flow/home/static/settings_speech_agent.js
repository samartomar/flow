"use strict";
(() => {
  const esc = window.FlowSettings.esc;
  let currentSection = "";
  let progressTimer = 0;

  const progressText = (model) => {
    const download = model.download || {};
    const state = model.state === "paused" ? "Paused" : "Downloading";
    const amount = `${String(download.done_text || "0 MB").split(" ")[0]} of ${download.total_text || "0 MB"}`;
    const available = model.dictation_available ? "You can dictate meanwhile." :
      "Dictation is unavailable until a speech model is ready.";
    return `${state}, ${amount}. ${available}`;
  };
  const scheduleProgress = (model, packs, context) => {
    clearTimeout(progressTimer);
    progressTimer = 0;
    if (model.state !== "downloading" && !packs.some(pack => pack.state === "downloading")) return;
    progressTimer = setTimeout(() => {
      if (currentSection === "speech" && context.current?.() === "settings") {
        context.run(() => context.api("settings"));
      }
    }, 1000);
  };
  const modelValue = (model) => {
    const label = model.engine === "parakeet" ? "Parakeet" : model.active || "Speech model";
    if (model.download && ["downloading", "paused"].includes(model.state)) {
      const download = model.download;
      return `<strong>${esc(label)}</strong>` +
        `<progress class="settings-speech-progress" aria-label="Speech model download" ` +
        `value="${Number(download.done) || 0}" max="${Number(download.total) || 0}"></progress>` +
        `<span class="settings-detail" role="status">${esc(progressText(model))}</span>`;
    }
    const detail = model.state === "ready" ? "Ready · 25 European languages" :
      model.state === "failed" ? `Download failed${model.download?.error ? `: ${model.download.error}` : ""}` :
      model.state === "loading" ? "Loading" : "Not loaded";
    return `<strong>${esc(label)}</strong><span class="settings-detail">${esc(detail)}</span>`;
  };
  const modelControl = (model) => {
    const selector = model.show_selector && model.choices?.length >= 2 ?
      `<select id="settings-build-choice" class="settings-speech-select" aria-label="Speech build" data-settings-change="speech-build">` +
      model.choices.map((build) => `<option value="${esc(build)}" ${(model.requested || model.active) === build ? "selected" : ""}>${esc(build)}</option>`).join("") +
      "</select>" : "";
    const action = model.state === "downloading" ? "pause" : model.state === "paused" ? "resume" : "";
    const button = action ?
      `<button type="button" class="btn btn-secondary sm" data-act="speech-download" data-action="${action}" data-build="${esc(model.download.build)}">${action === "pause" ? "Pause" : "Resume"}</button>` : "";
    return selector || button ? `<span class="settings-speech-controls">${selector}${button}</span>` : "";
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
      value: "Show Live in Ask. Spoken drafts stay on this Mac until you use Ask Flow to send the text to your agent."});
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
        `<div class="settings-value-row settings-speech-build"><span class="settings-name">Model</span>` +
        `<span class="settings-value">${modelValue(model)}</span>${modelControl(model)}</div>` +
        `<div class="settings-value-row"><span class="settings-name">Accuracy</span>` +
        `<span class="settings-value">Check how well Flow hears you</span>` +
        `<button type="button" class="btn btn-secondary sm" data-act="speech-open-dictate">Voice &amp; languages</button></div></div>` +
        liveOptions(data.ask_live);
    },
    actions: {
      "speech-open-dictate": (_element, context) => {
        context.state.dictate = {tab: "voice", adding: false};
        window.FlowSettings.close(context);
        context.location.hash = "#/dictate";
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
      "speech-download": (element, context) => {
        context.run(() => context.api("settings/build", {
          action: element.dataset.action,
          build: element.dataset.build,
        }));
      },
    },
    changes: {
      "speech-build": (element, context) => {
        context.run(() => context.api("settings/build", {build: element.value}));
      },
    },
  };

  const agentNames = {
    auto: "Automatic", claude: "Claude Code", codex: "Codex", kimi: "Kimi Code",
    "kiro-cli": "Kiro CLI", opencode: "OpenCode", copilot: "Copilot", gemini: "Gemini",
  };
  const leaf = (path) => String(path || "").split(/[\\/]/).filter(Boolean).pop() || "No project";
  const compactPath = (path) => {
    const parts = String(path || "").split(/[\\/]/).filter(Boolean);
    return parts.length > 3 ? `…/${parts.slice(-3).join("/")}` : path;
  };
  let agentChoosing = false;
  let projectPicker = false;
  let projectQuery = "";

  const agent = {
    title: "Agent and projects",
    leave() { agentChoosing = false; projectPicker = false; projectQuery = ""; },
    render(data, context) {
      currentSection = "agent";
      clearTimeout(progressTimer);
      const currentAgent = data.agent?.current || "auto";
      const agentValue = agentChoosing ?
        `<select id="settings-agent-choice" aria-label="Agent" data-settings-change="agent">` +
        (data.agent?.choices || []).map((name) => `<option value="${esc(name)}" ${currentAgent === name ? "selected" : ""}>${esc(agentNames[name] || name)}</option>`).join("") +
        "</select>" :
        `<span class="settings-agent-current"><strong>${esc(data.agent?.label || agentNames[currentAgent] || currentAgent)}</strong>` +
        `${currentAgent === "auto" ? "" : context.icon("check", context.C.text, 14)}</span>` +
        `<span class="settings-detail">${currentAgent === "auto" ? "Choose the agent Ask uses" : `Found on ${context.HERE}`}</span>`;
      const readAloud = data.ask?.speaks ? window.FlowSettings.switchRow({
        name: "Read answers aloud", value: "Speak Ask’s answers as they arrive",
        on: !!data.ask?.read_answers, action: "read-answers",
      }) : `<div class="settings-value-row"><span class="settings-name">Read answers aloud</span>` +
        `<span class="settings-value">Spoken answers are not available on this computer</span>` +
        `<button type="button" class="settings-switch" role="switch" aria-checked="false" disabled>` +
        `<span class="settings-switch-track"></span><span>Off</span></button></div>`;
      const projects = (data.projects?.recent || []).filter((path) => typeof path === "string");
      if (data.projects?.current && !projects.includes(data.projects.current)) projects.unshift(data.projects.current);
      const projectRow = (path) => {
        const selected = (data.projects?.current || "") === path;
        const name = path ? leaf(path) : "No project";
        return `<button type="button" class="settings-project-row ${selected ? "on" : ""}" data-act="project-select" ` +
          `data-path="${esc(path)}" data-project-name="${esc(`${name} ${path}`.toLowerCase())}" aria-pressed="${selected}">` +
          `${context.icon(path ? "folder" : "ask", selected ? context.C.text : context.C.soft, 16)}` +
          `<span><strong>${esc(name)}</strong>${path ?
            `<span class="settings-detail settings-project-path-full" title="${esc(path)}">${esc(path)}</span>` +
            `<span class="settings-detail settings-project-path-compact">${esc(compactPath(path))}</span>` :
            '<span class="settings-detail">Ask without a project folder</span>'}</span>` +
          `${selected ? context.icon("check", context.C.text, 16) : ""}</button>`;
      };
      const search = projectPicker || projectQuery ?
        `<label class="settings-project-search">${context.icon("search", context.C.soft, 16)}` +
        `<input id="settings-project-search" type="search" data-project-search aria-label="Search projects" ` +
        `placeholder="Search projects" autocomplete="off" value="${esc(projectQuery)}"></label>` : "";
      return `<div class="settings-group"><h4>Your agent</h4><div class="settings-rows">` +
        `<div class="settings-value-row"><span class="settings-name">Agent</span><span class="settings-value">${agentValue}</span>` +
        `${agentChoosing ? "" : '<button type="button" class="btn btn-secondary sm" data-act="agent-choose">Change</button>'}</div>` +
        `${readAloud}</div></div><div class="settings-group"><h4>Project for Ask</h4>${search}` +
        `<div class="settings-rows settings-project-list">${projects.map(projectRow).join("")}${projectRow("")}</div>` +
        `<p class="note" data-project-empty hidden>No projects match.</p>` +
        `<button type="button" class="btn btn-secondary sm settings-project-add" data-act="project-add">` +
        `${context.icon("plus", context.C.text, 14)} Add a folder…</button></div>`;
    },
    actions: {
      "agent-choose": (_element, context) => {
        agentChoosing = true;
        context.redraw();
        Promise.resolve().then(() => document.querySelector("#settings-agent-choice")?.focus());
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
    },
    changes: {
      agent: (element, context) => {
        context.run(async () => {
          await context.api("agent", {cli: element.value});
          agentChoosing = false;
          return context.api("settings");
        });
      },
    },
  };

  document.addEventListener("input", (event) => {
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

  window.FlowSettings.registerSection("speech", speech);
  window.FlowSettings.registerSection("agent", agent);
})();
