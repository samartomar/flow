"use strict";
// The expanded workspace lives inside Home's existing page and navigation.
window.FlowEditor = (() => {
  let close;
  function unmount() { if (close) close(); close = null; }
  function mount(page, {api, esc, rich, toast, icon, openTransforms}) {
    unmount();
    let state, timer, saveTimer, left = false, dirty = false, queue = Promise.resolve();
    const root = document.createElement("div");
    root.className = "flow-editor";
    const ctl = (cmd,label,glyph) => `<button data-cmd="${cmd}" title="${label}" aria-label="${label}">${icon(glyph,"currentColor",16)}</button>`;
    root.innerHTML = `<aside><header><button data-cmd="sidebar">Back</button><h2></h2><button data-cmd="new" aria-label="New" title="New">${icon("plus","currentColor",16)}</button></header>
      <input type="search" aria-label="Search library" placeholder="Search">${ctl("search","Search notes","search")}<div class="items"></div>
      <div class="note-actions"><button data-cmd="transforms" title="Transforms" aria-label="Transforms">${icon("spark","currentColor")}<span>Transforms</span></button>
      <button data-cmd="format" title="Formatting" aria-label="Formatting">Aa<span>Formatting</span></button></div></aside>
      <article><header><button data-cmd="sidebar" title="Toggle sidebar" aria-label="Toggle sidebar">${icon("sidebar","currentColor",16)}</button>
      <b></b>
      <label class="chat-workspace" hidden>${icon("folder","currentColor",16)}
        <select aria-label="Workspace"></select><span class="chat-provider"></span></label>
      <div class="tools"></div><button data-cmd="compact">Compact</button></header>
      <div class="recording" hidden></div><div class="messages"></div>
      <button data-cmd="latest" hidden>↓ Jump to latest</button>
      <div class="voice-activity" hidden>
        <span class="voice-meter" aria-hidden="true">${"<i></i>".repeat(8)}</span>
        <strong role="status"></strong><span class="voice-hint"></span>
      </div>
      <div class="compose"><textarea aria-label="Draft" rows="1"></textarea><div class="send"></div></div>
      <form class="note-question" hidden>
        <div><input aria-label="Ask about this note" placeholder="Ask about this note…" required><button>Ask</button></div>
        <p aria-live="polite"></p><button type="button" data-cmd="append-answer">Add to note</button>
      </form>
      <div class="note-format" hidden></div>
      <div class="note-transform" hidden>
        <div class="suggestions"></div>
        <form><input aria-label="Rewrite instructions" maxlength="500" placeholder="Describe a change…"><button>Apply</button></form>
      </div>
      <div class="preview" hidden></div><div class="note-bottom"><footer role="status"></footer><div class="note-buttons"></div></div></article>
      <dialog aria-label="Delete note"><form method="dialog">
        <p></p><button value="cancel" autofocus>Cancel</button>
        <button value="delete">Delete</button>
      </form></dialog>
      <dialog class="review-work" aria-label="Review workspace change"><form method="dialog">
        <h2></h2><p></p><pre></pre>
        <button value="cancel" autofocus>No</button><button value="approve"></button>
      </form></dialog>
      <dialog class="switch-workspace" aria-label="Switch workspace"><form method="dialog">
        <h2>Start a new conversation?</h2><p></p>
        <button value="cancel" autofocus>Cancel</button>
        <button value="switch">Switch and start new chat</button>
      </form></dialog>`;
    page.replaceChildren(root);
    root.classList.toggle("fold", root.clientWidth <= 680);
    const find = selector => root.querySelector(selector);
    const field = find("textarea"), filter = find("input"), messages = find(".messages");
    const button = (cmd, name, blocked = false) => `<button data-cmd="${esc(cmd)}" ${blocked ? "disabled" : ""}>${esc(name)}</button>`;
    const select = (cmd, name, items) => `<select title="${esc(name)}" aria-label="${esc(name)}" data-choice="${esc(cmd)}"><option value="" ${cmd === "refine" ? "" : cmd === "restore" ? "disabled selected" : "disabled"}>${esc(name)}</option>` +
      items.map(i => `<option value="${esc(i.key)}" ${i.current ? "selected" : ""}>${esc(i.label)}</option>`).join("") + "</select>";
    function html(el, value) {
      if (el._markup !== value) { el.innerHTML = value; el._markup = value; return true; }
    }
    const formatter = window.FlowNoteFormat.attach(field,find(".note-format"));
    let suggestions = [], priorities = [], offset = 0, previousAction;
    let lastContext;
    const positions = new Map();
    const drawer = find(".note-transform");
    const question = find(".note-question");
    question.onsubmit = e => {
      e.preventDefault();
      const text = question.querySelector("input").value.trim();
      if (text && !state.busy) run("ask-note", text);
    };
    const sizeBridge = window.webkit?.messageHandlers?.notesSize;
    const sizeButton = find('[data-cmd="compact"]');
    let compact = false;
    function resizeNotes(small) {
      if (!sizeBridge || compact === small) return;
      sizeBridge.postMessage(small);
      compact = small;
      sizeButton.textContent = small ? "Expand" : "Compact";
    }
    sizeButton.onmousedown = e => {
      if (sizeBridge && state?.mode === "notes") e.preventDefault();
    };
    const prompt = drawer.querySelector("input");
    const workspace = find(".chat-workspace select");
    function showWorkspace(ask, recording) {
      workspace.parentElement.hidden = !ask;
      if (!ask) return;
      find(".chat-provider").textContent = ({codex:"Codex",claude:"Claude Code",agy:"Antigravity","kiro-cli":"Kiro CLI"})[state.agent] || "";
      find(".chat-provider").title = state.workspace ? "Workspace session · Plan Mode" : "";
      const path = state.workspace || "";
      workspace.title = path || "No workspace";
      workspace.disabled = recording || !!state.busy || !!state.stream;
      const paths = state.workspaces || [];
      const leaf = folder => folder.split(/[\\/]/).filter(Boolean).pop() || folder;
      html(workspace, '<option value="">No workspace</option>' + paths.map(folder=>{
        const name = paths.filter(other=>leaf(other)===leaf(folder)).length>1 ? folder : leaf(folder);
        return `<option value="${esc(folder)}" title="${esc(folder)}">${esc(name)}</option>`;
      }).join("") + '<option value=":browse">Choose folder…</option>');
      workspace.value = path;
    }
    workspace.onchange = async () => {
      const id = state.id, base = state.workspace || "";
      const chosen = workspace.value;
      workspace.value = base;
      try {
        const path = chosen===":browse" ? (await request("pick-workspace")).path : chosen;
        if ((chosen===":browse" && !path) || path===base || left) return;
        const valid = () => !left && state.mode==="ask" && state.id===id && (state.workspace || "")===base;
        if(!valid()) return toast("The conversation changed. Choose again.",true);
        const dialog = find(".switch-workspace");
        dialog.querySelector("p").textContent = (path ? "Switch to "+path+"?" : "Remove the workspace?") +
          " Your unsent draft will move to the new chat. Previous messages stay out of it." +
          (state.messages.length ? " Only saved conversations can be reopened." : "");
        dialog.returnValue = "";
        dialog.onclose = () => {
          if(dialog.returnValue!=="switch" || left) return;
          if(valid()) run("workspace",path,{id,base});
          else toast("The conversation changed. Choose again.",true);
        };
        dialog.showModal();
      } catch(err) { toast(err.message,true); }
    };
    // Answer rewrites belong to this view only. Never edit the transcript or composer.
    const rewrites = new Map();
    const latest = find('[data-cmd="latest"]');
    let following = true;
    function jumpToLatest() {
      following = true;
      latest.hidden = true;
      messages.scrollTop = messages.scrollHeight;
    }
    let loadingOlder = false;
    async function olderMessages() {
      if (loadingOlder || !state?.start || state.mode !== "ask") return;
      const {id, start:before, capture} = state;
      loadingOlder = true;
      try {
        const page = await api("flow-window/editor", {action:"older", mode:"ask", id, before, capture});
        if (left || page.closed || state.id !== id || state.mode !== "ask" ||
            state.start !== before || (following && messages.scrollHeight > messages.clientHeight)) return;
        state.start = page.start;
        state.messages = page.messages.concat(state.messages);
        renderMessages(page.messages.length);
      } catch (err) {
        if (!left && state.id === id) toast(err.message,true);
      } finally { loadingOlder = false; }
    }
    messages.onscroll = () => {
      if (messages.hidden) return;
      const overflow = messages.scrollHeight - messages.clientHeight;
      following = overflow <= 0 || (messages.scrollTop > 0 && overflow - messages.scrollTop < 24);
      latest.hidden = following;
      if (!following && messages.scrollTop < 100) olderMessages();
    };
    const resizeMessages = new ResizeObserver(() => {
      if (following && !messages.hidden) {
        jumpToLatest();
        if (messages.scrollHeight <= messages.clientHeight) olderMessages();
      }
    });
    resizeMessages.observe(messages);
    function renderMessages(prepended = 0) {
      const top = messages.scrollTop;
      const anchor = messages.firstElementChild?.offsetTop;
      const content = state.messages.map((m,n)=>{
        const i = m.index ?? n;
        if(m.kind==="asked") return `<div class="question">${esc(m.text)}</div>`;
        const edit = rewrites.get(i);
        const copy = edit?.source===m.text ? `<div class="answer-edit"><strong>Transformed copy</strong>
          <div class="answer">${rich(edit.text)}</div>
          <button data-cmd="copy-edit">Copy rewrite</button><button data-cmd="dismiss-edit">Dismiss</button></div>` : "";
        return `<div class="reply" data-index="${i}"><div class="answer">${rich(m.text)}</div>
          ${state.capture ? "" : '<button data-cmd="rewrite-answer">Transform answer</button>'}${copy}</div>`;
      }).join("");
      const recover = state.failed && !state.busy && !state.capture && !state.text && !dirty
        ? '<div class="ask-recover">No answer received. '+button("edit-question","Edit question")+'</div>' : "";
      if (html(messages, content + recover + (state.stream ? `<div class="answer">${rich(state.stream)}</div>` :
          !state.messages.length ? "<h2>What would you like to ask?</h2>" : ""))) {
        if (following) jumpToLatest();
        else if (prepended && anchor != null && messages.children[prepended])
          messages.scrollTop = top + messages.children[prepended].offsetTop - anchor;
        else messages.scrollTop = top;
      }
    }
    function transformAnswer(index) {
      const message = () => state.messages.find((m,n) => (m.index ?? n) === index);
      const source = message().text, doc = root.dataset.document;
      const sameDocument = () => !left && root.dataset.document===doc && message()?.text===source;
      let expected = rewrites.get(index);
      const current = () => sameDocument() && !state.capture && rewrites.get(index)===expected;
      openTransforms({answerTarget:{text:source,label:"Answer",current,sameDocument,apply(text){
        if(!current()) throw new Error("The answer changed.");
        if(text===source) rewrites.delete(index);
        else rewrites.set(index,{source,text});
        expected = rewrites.get(index);
        renderMessages();
        find(`.reply[data-index="${index}"] .answer-edit`)?.scrollIntoView({block:"nearest"});
      }}});
    }
    function notesUI(recording, versions) {
      if (recording || !state.id) {
        drawer.hidden = find(".note-format").hidden = true;
        html(find(".note-buttons"),"");
        return;
      }
      const history = versions.length ? `<label title="Restore version">${icon("history","currentColor")}${select("restore","Restore version",versions)}</label>` : "";
      question.querySelector("p").textContent = state.noteAnswer || (state.busy ? "Working…" : "");
      find('[data-cmd="append-answer"]').hidden = !state.noteAnswer || state.busy;
      question.querySelector("button").disabled = state.busy;
      html(find(".note-buttons"),button("question","Ask",!state.canAsk) + history + ctl("delete-note","Delete note","trash") + button("copy","Copy"));
    }
    async function togglePanel(name) {
      const panel = find(".note-"+name), opening = panel.hidden;
      drawer.hidden = find(".note-format").hidden = true;
      question.hidden = true;
      panel.hidden = !opening;
      updateSend();
      field.focus({preventScroll:true});
      if (!opening || panel!==drawer) return;
      try {
        const catalog = await api("transforms");
        if (left || drawer.hidden) return;
        suggestions = catalog.items.concat(Object.entries(catalog.note_actions || {})
          .map(([key,item])=>({...item,key:"tx:"+key})));
        priorities = (catalog.note_priorities || []).map(([pattern,keys])=>[new RegExp(pattern,"im"),keys]);
        offset = 0;
        showSuggestions();
      } catch(err) { if (!left) toast(err.message,true); }
    }
    function showSuggestions() {
      if (drawer.hidden || !suggestions.length) return;
      const {selectionStart:start,selectionEnd:end} = field;
      const from = start===end ? 0 : start;
      const limit = start===end ? 4096 : Math.min(end,start+4096);
      const text = field.value.slice(from,limit).trim();
      const priority = priorities.find(([pattern])=>pattern.test(text))?.[1] || [];
      // Refresh advances a page within the current context. A new selection
      // always starts with the relevant choices, never a stale second page.
      const context = priority.join(",") + (start===end ? "" : "/"+start+"-"+end);
      if(lastContext !== context) offset = 0;
      lastContext = context;
      const preferred = priority.map(key=>suggestions.find(item=>item.key==="tx:"+key)).filter(Boolean);
      const ordered = preferred.concat(suggestions.filter(item=>!preferred.includes(item)))
        .filter(item=>item.key!==previousAction);
      const shown = ordered.slice(offset).concat(ordered.slice(0,offset)).slice(0,3);
      html(find(".suggestions"),shown.map(i=>`<button data-key="${esc(i.key)}">${esc(i.name)}</button>`).join("") +
        (ordered.length>3 ? ctl("suggest","New suggestions","retry") : "") +
        '<button data-act="tx-launch" title="All transforms">More…</button>');
    }
    field.addEventListener("selectionchange", showSuggestions);
    field.addEventListener("select", showSuggestions);
    function apply(options) {
      const {selectionStart:start,selectionEnd:end,value} = field, doc = root.dataset.document;
      if (!(start===end?value:value.slice(start,end)).trim()) {
        field.focus();
        return toast("Write something first.");
      }
      // The lazy transform module may finish loading after a tab switch.
      openTransforms({...options,noteTarget:()=>field.isConnected && doc===root.dataset.document &&
        !field.disabled && !field.readOnly && !state.capture && field.value===value &&
        field.selectionStart===start && field.selectionEnd===end});
    }
    drawer.onclick = e => { if(e.target.dataset.key) apply({key:e.target.dataset.key}); };
    drawer.querySelector("form").onsubmit = e => {
      e.preventDefault();
      if(prompt.value.trim()) apply({instruction:prompt.value.trim()});
    };
    let lastListSig = null;
    function list() {
      const q = filter.value.toLowerCase().trim();
      const sig = q + "\0" + (state.id || "") + "\0" + (state.capture || "") + "\0" +
        state.rows.map(r => `${r.id}\t${r.at}\t${r.title}\t${r.text}`).join("\n");
      if (sig === lastListSig) return;
      lastListSig = sig;
      const items = state.rows.filter(r => (r.title + " " + r.text).toLowerCase().includes(q));
      html(find(".items"), items.map(r => {
        const lines = r.text.trim().split("\n");
        if (lines[0].replace(/^#+ /,"") === r.title) lines.shift();
        const when = r.at ? new Date(r.at * 1000).toLocaleDateString(undefined,{month:"short",day:"numeric"}) : "";
        const body = lines.join(" ");
        const index = q ? body.toLowerCase().indexOf(q) : -1;
        const start = Math.max(0,index-22);
        const excerpt = index<0 ? esc(body) : (start?"…":"")+esc(body.slice(start,index))+
          "<mark>"+esc(body.slice(index,index+q.length))+"</mark>"+esc(body.slice(index+q.length,index+q.length+48));
        return `<button data-cmd="select" data-id="${esc(r.id)}" aria-current="${r.id===state.id && state.capture!=="notes"}" ${state.capture?"disabled":""}>
          <strong>${esc(r.title)}</strong><span>${excerpt}</span><small>${esc(when)}</small></button>`;
      }).join("") || "<p>No matches</p>");
    }
    function fit() {
      if (state?.mode !== "ask") { field.style.height = ""; return; }
      field.style.height = "auto";
      field.style.height = Math.min(field.scrollHeight + 2, Math.max(132, root.clientHeight * .5)) + "px";
    }
    function updateSend() {
      const send = find('[data-cmd="ask"]');
      if (send) send.disabled = !state.canAsk || !field.value.trim();
      const transform = find('.send [data-cmd="transforms"]');
      if (transform) transform.setAttribute("aria-expanded",String(!drawer.hidden));
    }
    function wordCount(text) {
      const words = text.replace(/^[ \t]*(?:#{1,6}|[-*+](?: \[[ xX]\])?|\d+\.)[ \t]+/gm,"");
      return (words.match(/\S+/g)||[]).length;
    }
    let reviewedPlan = "";
    function confirmPlan(){
      const {id,plan,workspace}=state, dialog=find(".review-work");
      if(!plan || dialog.open || state.busy) return;
      reviewedPlan=plan;
      dialog.querySelector("h2").textContent="Should I make the code change?";
      dialog.querySelector("p").textContent=workspace;
      dialog.querySelector("pre").textContent=state.messages.at(-1)?.text || "";
      dialog.querySelector('[value="approve"]').textContent="Yes";
      dialog.returnValue="";
      dialog.onclose=()=>{
        if(dialog.returnValue==="approve" && !left) run("implement",plan,{id});
      };
      dialog.showModal();
    }
    function paint(next) {
      if (left) return;
      if (next.closed) { location.hash = "#/" + (state?.mode || location.hash.split("/")[1]); return; }
      if (!state || state.mode !== next.mode) resizeNotes(!!next.compactNotes);
      const started = next.capture && next.capture !== state?.capture;
      const changed = !state || state.mode !== next.mode || state.id !== next.id;
      if (changed && state?.mode==="notes" && state.id && !state.capture)
        positions.set(state.id,[field.selectionStart,field.selectionEnd,field.scrollTop]);
      // Poll only the latest page. Keep pages already read in this view.
      if (!changed && next.mode === "ask" && next.start > state.start) {
        next.messages = state.messages.filter(m => m.index < next.start).concat(next.messages);
        next.start = state.start;
      }
      // Skip Markdown rendering when a poll only updates microphone status.
      const sameTranscript = !changed && next.mode === "ask" && !next.failed && !state.failed &&
        next.stream === state.stream && next.capture === state.capture &&
        next.messages.length === state.messages.length &&
        next.messages.every((m,i) => m.index === state.messages[i].index &&
          m.kind === state.messages[i].kind && m.text === state.messages[i].text);
      state = next;
      const ask = state.mode === "ask", recording = !!state.capture;
      if (changed || recording) {
        question.hidden = true;
        question.reset();
      }
      if (changed) filter.value = "";
      if (location.hash !== "#/" + state.mode + "/editor") {
        location.hash = "#/" + state.mode + "/editor";
        return;
      }
      root.classList.toggle("chat", ask);
      if (changed) {
        rewrites.clear();
        messages.replaceChildren();
        messages._markup = null;
        prompt.value = "";
        if (root.clientWidth<=680) root.classList.add("fold");
      }
      if (!ask) notesUI(recording,state.versions.filter(v=>!v.current).map(v=>({key:v.id,label:v.time+" · "+v.snippet})));
      else if(changed || recording || state.busy) drawer.hidden = find(".note-format").hidden = true;
      find("h2").textContent = ask ? "Conversations" : "All notes";
      const create = find('aside [data-cmd="new"]');
      create.disabled = recording;
      create.title = ask ? "New conversation" : "New note";
      create.setAttribute("aria-label",create.title);
      find("article b").textContent = ask && state.title !== "New conversation" ? state.title : "";
      filter.placeholder = ask ? "Search conversations" : "Search notes";
      list();
      const activity = find(".voice-activity");
      activity.hidden = !state.handsFree;
      if (state.handsFree) {
        const label = activity.querySelector("strong");
        const status = state.voiceStatus || "Starting microphone…";
        if (label.textContent !== status) label.textContent = status;
        activity.dataset.working = String(state.busy || state.speaking);
        activity.querySelectorAll("i").forEach((bar, i) => bar.classList.toggle("on", i < state.micLevel));
        activity.querySelector(".voice-hint").textContent = state.busy || state.speaking ||
          status.includes(state.sendPhrase) ? "" : "Say “" + state.sendPhrase + "” to send";
      }
      const notice = find(".recording");
      notice.hidden = !recording;
      if (recording) html(notice, state.finishing ? "Finishing…" : "● Listening" + button("stop","Stop"));

      root.dataset.document = state.mode + "/" + (state.id || "");
      root.dataset.recording = String(recording);
      showWorkspace(ask,recording);
      const keepOpen = !changed && find(".chat-options")?.open;
      const focusChoice = keepOpen && document.activeElement?.dataset.choice;
      const toolsChanged = html(find(".tools"), recording ? "" : ask ?
        `<details class="chat-options"><summary aria-label="Conversation options" title="Conversation options">${icon("more","currentColor",20)}</summary><div>` +
        `<label>Answer style${select("answer-style","Answer style",state.answer_styles || [])}</label>` +
        `<label>Perspective${select("perspective","Perspective",state.perspectives || [])}</label>` +
        (state.messages.at(-1)?.kind==="answered" ? button("copy","Copy answer") + button("to-note","To note") : "") +
        (state.messages.length ? button("export-session","Export session (.md)",state.busy) : "") +
        (state.canCopySession ? button("copy-session","Copy session ID") : "") +
        (state.plan ? button("change","Make code change…") : "") +
        (state.id && (state.messages.length || state.text) ? button("delete-chat","Delete conversation",state.busy) : "") +
        "</div></details>" :
        state.id ? '<button data-cmd="insert" title="Paste this note into the app you were using when you opened it">Paste into app</button>' + select("refine","Rewrite",state.styles) : "");
      if (keepOpen && toolsChanged && ask && !recording) {
        find(".chat-options").open=true;
        if (focusChoice) find(`.chat-options [data-choice="${focusChoice}"]`)?.focus({preventScroll:true});
      }
      if (changed) { following = true; latest.hidden = true; }
      messages.hidden = !ask;
      field.placeholder = ask ? "Ask a question…" : "Start writing…";
      field.disabled = !ask && !state.id && !recording;
      const updated = !dirty && field.value !== state.text;
      if (updated) {
        const top = field.scrollTop;
        field.value = state.text;
        if (!changed && !ask && Number.isInteger(state.caret)) {
          field.setSelectionRange(state.caret, state.caret);
          field.scrollTop = top;
        } else field.scrollTop = recording ? field.scrollHeight : 0;
      }
      if (changed && !ask && !recording) {
        const [start,end,top] = positions.get(state.id) || [field.value.length,field.value.length,0];
        field.setSelectionRange(start,end);
        field.scrollTop=top;
        offset=0;
      }
      if (changed || updated) {
        previousAction = null;
        showSuggestions();
      }
      if (changed || recording || updated) fit();
      if (ask && updated) field.scrollTop = field.scrollHeight;
      formatter.refresh();
      if (started || (changed && !field.disabled)) field.focus({preventScroll:true});
      const handsFree = state.handsFreeAvailable && !state.busy ?
        button("start-hands-free","Hands-free",!state.canAsk) : "";
      html(find(".send"), !ask || recording ? "" : state.handsFree ?
        button("stop-hands-free","End hands-free") +
        (state.recovery ? button(state.recovery,state.recovery) : "") +
        (state.speaking ? button("stop-voice","Stop voice") : "") +
        (state.busy ? button("stop-answer","Stop answer") : button("ask","Send",!state.canAsk)) :
        state.busy ? button("stop-answer","Stop") :
        `<button data-cmd="transforms" title="Transform draft or selection">${icon("spark","currentColor",15)} Transform</button>` +
        (state.desktopEye ? `<button data-cmd="desktop-eye">${icon("eye","currentColor",15)} ${esc(state.desktopEye)}</button>` : "") +
        handsFree + button("mic","Mic",!state.canAsk) + button("ask","Send",!state.canAsk));
      updateSend();
      if (state.planReady && state.plan !== reviewedPlan && !state.busy) confirmPlan();
      const preview = find(".preview");
      preview.hidden = state.preview == null;
      if (!preview.hidden) html(preview, `<p>${esc(state.preview || "Rewriting…")}</p>` +
        button("discard","Discard") + button("accept","Use version",!state.preview));
      find("footer").hidden = !!state.handsFree && !dirty && !state.notice && !state.checkStatus;
      find("footer").textContent = dirty ? "Saving…" : state.handsFree ? state.notice || state.checkStatus || "" : state.voiceStatus || state.notice ||
        (recording ? "Words appear as you speak and may change as you continue" : ask ? "Return adds a new line · Click Send to ask" :
        state.id ? "Saved · " + wordCount(field.value) + " words" : "");
      // Measure after the composer, actions and footer have taken their space.
      // Otherwise the first scroll event can look like the user scrolled up.
      if (ask && !sameTranscript) renderMessages();
      if (ask && state.start && messages.clientHeight && messages.scrollHeight <= messages.clientHeight)
        olderMessages();
    }
    const request = (action, value, base) => api("flow-window/editor", {
      action, value, base, id:state?.id, mode:state?.mode, capture:state?.capture,
      listening: !left && !document.hidden && !!state?.handsFree,
      version: state?.version,
      selection: state?.mode === "notes" && !dirty && !field.readOnly && !field.disabled
        ? [field.selectionStart, field.selectionEnd] : null,
      focused: !left && document.hasFocus() && document.activeElement === field
    });
    async function save() {
      if (!dirty || !state) return;
      const value = field.value;
      const result = await request("edit", value, state.text);
      dirty = field.value !== value;
      paint(result);
    }
    function run(action, value, origin) {
      clearTimeout(timer);
      queue = queue.then(async () => {
        if (action !== "read") await save();
        if (left || action === "save") return;
        if (action === "export-session") {
          if (state.mode !== "ask" || state.id !== value) throw Error("The conversation changed. Try again.");
          const file = await request(action);
          if (!file.name) throw Error("Reopen the conversation to export it.");
          toast("Saved " + file.name + " in Downloads");
          return;
        }
        if (action === "delete-note" || action === "delete-chat") {
          const chat = action === "delete-chat";
          if (state.mode !== (chat ? "ask" : "notes") || state.id !== value || state.capture || dirty)
            throw Error("The document changed. Review it before deleting.");
          root.inert = true;
          try {
            if (chat) await api("ask/delete", {conv:value, confirmed:true});
            else await api("notes/delete", {id:value, confirmed:true});
            toast(chat ? "Conversation deleted" : "Note deleted");
            const next = await request("read");
            if (!left) paint(next);
          } finally {
            root.inert = false;
          }
          return;
        }
        if(action==="implement" && (state.id!==origin.id || state.mode!=="ask"))
          throw Error("The conversation changed. Review the answer again.");
        if(action==="workspace" && (state.id!==origin.id || state.mode!=="ask" || state.capture))
          throw Error("The conversation changed. Choose again.");
        const switching = ["new","select","restore","compact","workspace"].includes(action);
        if (switching && dirty) throw Error("Finish typing before switching.");
        if (switching) field.readOnly = true;
        let result;
        try { result = await request(action, value, origin?.base); }
        finally { if(switching) field.readOnly = false; }
        if (action !== "read" || !dirty) paint(result);
        if (["restore","select","workspace"].includes(action)) field.focus({preventScroll:true});
        if (action === "copy") toast("Copied");
        if (action === "insert") toast("Pasted");
        if (action === "copy-session") toast("Session ID copied");
      }).catch(err => { if (!left) toast(err.message,true); }).finally(() => {
        clearTimeout(timer);
        if (!left) timer = setTimeout(()=>run("read"), state?.handsFree || state?.capture || state?.busy || state?.preview==="" ? 220 : 1100);
      });
    }
    // Refresh on focus edges as well as the normal editor poll. A read
    // never submits a question or changes the selected conversation.
    const focusChanged = () => { if (!left && state) run("read"); };
    field.onfocus = field.onblur = focusChanged;
    window.addEventListener("focus", focusChanged);
    window.addEventListener("blur", focusChanged);
    filter.oninput = list;
    field.oninput = event => {
      previousAction = event.detail?.noteAction ? event.detail.key : null;
      if (event.detail?.noteAction) {
        if (event.detail.instruction === prompt.value.trim()) prompt.value = "";
        offset = 0;
      }
      dirty = true; showSuggestions(); formatter.refresh(); fit(); updateSend(); clearTimeout(saveTimer);
      find("footer").textContent = "Saving…";
      saveTimer = setTimeout(()=>run("save"), state.capture ? 60 : 300);
    };
    root.onclick = e => {
      const b = e.target.closest("[data-cmd]");
      const menu = find(".chat-options[open]");
      if (menu && (!menu.contains(e.target) || b)) menu.open=false;
      if (!b || !state) return;
      const cmd = b.dataset.cmd;
      if (cmd==="compact" && sizeBridge && state.mode==="notes") {
        resizeNotes(!compact);
        return;
      }
      if (cmd==="question") {
        question.hidden = !question.hidden;
        if (!question.hidden) {
          drawer.hidden = find(".note-format").hidden = true;
          question.querySelector("input").focus();
        } else field.focus();
        return;
      }
      if (cmd==="latest") { jumpToLatest(); return; }
      if(cmd==="change"){
        confirmPlan();
        return;
      }
      if(cmd==="edit-question"){
        const question=state.messages.at(-1);
        if(question?.kind==="asked" && !field.value && !state.busy && !state.capture){
          field.value=question.text;
          field.dispatchEvent(new Event("input",{bubbles:true}));
          field.focus();
        }
        return;
      }
      const reply = b.closest(".reply");
      if(reply) {
        const index = Number(reply.dataset.index);
        if(cmd==="rewrite-answer") transformAnswer(index);
        if(cmd==="dismiss-edit") { rewrites.delete(index); renderMessages(); }
        if(cmd==="copy-edit") navigator.clipboard.writeText(rewrites.get(index).text)
          .then(()=>toast("Copied")).catch(()=>toast("Select the rewrite to copy it.",true));
        return;
      }
      if(cmd==="copy" && state.mode==="notes"){
        const copied = formatter.copyNote();
        if (copied) {
          copied.then(()=>toast("Copied")).catch(()=>toast("Clipboard unavailable. Select the text and copy it.",true));
          return;
        }
      }
      if(cmd==="suggest"){
        const len = suggestions.filter(i=>i.key!==previousAction).length;
        if (len > 0) offset = (offset + 3) % len;
        showSuggestions();
        field.focus({preventScroll:true});
        return;
      }
      if(cmd==="search"){ root.classList.remove("fold"); filter.focus(); return; }
      if(cmd==="transforms" || cmd==="format") {
        if(!state.capture && (state.id || state.mode==="ask")) togglePanel(cmd==="format"?"format":"transform");
        return;
      }
      if (b.dataset.cmd === "delete-note" || b.dataset.cmd === "delete-chat") {
        const dialog = find("dialog"), id = state.id, action = b.dataset.cmd;
        dialog.setAttribute("aria-label", b.getAttribute("aria-label") || b.textContent);
        find("dialog p").textContent = action === "delete-chat" ?
          `Delete “${state.title}”, all its messages and any unsent draft?` : `Delete “${state.title}” and all its versions?`;
        dialog.returnValue = "";
        dialog.onclose = () => {
          if (!left && dialog.returnValue === "delete") run(action, id);
        };
        dialog.showModal();
        return;
      }
      if (b.dataset.cmd==="sidebar") { root.classList.toggle("fold"); fit(); return; }
      if (["select", "new"].includes(b.dataset.cmd) && root.clientWidth <= 680) root.classList.add("fold");
      run(b.dataset.cmd,b.dataset.cmd === "export-session" ? state.id : b.dataset.id);
    };
    root.onchange = e => {
      if (e.target.dataset.choice && e.target.value) {
        run(e.target.dataset.choice,e.target.value);
        if (!["answer-style","perspective"].includes(e.target.dataset.choice)) e.target.selectedIndex = 0;
      }
    };
    root.onkeydown = e => {
      const menu = find(".chat-options[open]");
      if(e.key==="Escape" && menu){
        menu.open=false;
        menu.querySelector("summary").focus();
        e.preventDefault();
        e.stopPropagation();
        return;
      }
      if(state?.mode==="ask" && e.key==="Escape" && !drawer.hidden) {
        drawer.hidden=true;
        updateSend();
        field.focus();
        return;
      }
      if(state?.mode!=="notes" || state.capture || find("dialog").open) return;
      if(e.key==="Escape") {
        if(root.clientWidth<=680) root.classList.add("fold");
        drawer.hidden = find(".note-format").hidden = true;
        field.focus();
      }
      if(!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey) return;
      if(e.code==="KeyT" || e.code==="KeyN") { e.preventDefault(); if(!e.repeat) run("new"); }
      if(e.code==="KeyF") { e.preventDefault(); root.classList.remove("fold"); filter.focus(); }
    };
    let narrow = false, wideFold = false;
    const observer = new ResizeObserver(() => {
      const next = root.clientWidth <= 680;
      if (next && !narrow) {
        wideFold = root.classList.contains("fold");
        root.classList.add("fold");
      } else if (!next && narrow && state?.mode === "notes") {
        root.classList.toggle("fold", wideFold);
      }
      root.classList.toggle("narrow", next);
      narrow = next;
      fit();
    });
    observer.observe(root);
    close = () => {
      resizeNotes(false);
      left = true; clearTimeout(timer); clearTimeout(saveTimer); observer.disconnect(); resizeMessages.disconnect(); formatter.destroy();
      window.removeEventListener("focus", focusChanged);
      window.removeEventListener("blur", focusChanged);
      if (dirty) queue = queue.then(save).catch(err=>toast(err.message,true));
      if (state) {
        const stopAction = state.handsFree ? "stop-hands-free" : state.desktopEye ? "desktop-stop" : "read";
        queue = queue.then(() => request(stopAction)).catch(() => {});
      }
    };
    run("read");
  }
  return {mount,unmount};
})();
