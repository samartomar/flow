"use strict";
// The expanded Mac workspace lives inside Home's existing page and navigation.
window.FlowEditor = (() => {
  let close;
  function unmount() { if (close) close(); close = null; }
  function mount(page, {api, esc, toast}) {
    unmount();
    let state, timer, saveTimer, left = false, dirty = false, queue = Promise.resolve();
    const root = document.createElement("div");
    root.className = "flow-editor";
    root.innerHTML = `<aside><header><button data-cmd="sidebar">Back</button><h2></h2><button data-cmd="new" aria-label="New" title="New">＋</button></header>
      <input type="search" aria-label="Search library" placeholder="Search"><div class="items"></div></aside>
      <article><header><button data-cmd="sidebar" title="Toggle sidebar" aria-label="Toggle sidebar">◫</button>
      <b></b><div class="tools"></div><button data-cmd="compact">Compact</button></header>
      <div class="recording" hidden></div><div class="messages"></div>
      <div class="compose"><textarea aria-label="Draft" rows="5"></textarea><div class="send"></div></div>
      <div class="preview" hidden></div><footer role="status"></footer></article>`;
    page.replaceChildren(root);
    root.classList.toggle("fold", root.clientWidth <= 680);
    const find = selector => root.querySelector(selector);
    const field = find("textarea"), filter = find("input"), messages = find(".messages");
    const button = (cmd, name, blocked = false) => `<button data-cmd="${cmd}" ${blocked ? "disabled" : ""}>${name}</button>`;
    const select = (cmd, name, items) => `<select aria-label="${name}" data-choice="${cmd}"><option value="">${name}</option>` +
      items.map(i => `<option value="${esc(i.key)}" ${i.current ? "selected" : ""}>${esc(i.label)}</option>`).join("") + "</select>";
    function html(el, value) {
      if (el._markup !== value) { el.innerHTML = value; el._markup = value; return true; }
    }
    function list() {
      const q = filter.value.toLowerCase().trim();
      const items = state.rows.filter(r => (r.title + " " + r.text).toLowerCase().includes(q));
      html(find(".items"), items.map(r => {
        const lines = r.text.trim().split("\n");
        if (lines[0].replace(/^#+ /,"") === r.title) lines.shift();
        const when = r.at ? new Date(r.at * 1000).toLocaleDateString(undefined,{month:"short",day:"numeric"}) : "";
        return `<button data-cmd="select" data-id="${esc(r.id)}" aria-current="${r.id===state.id && state.capture!=="notes"}" ${state.capture?"disabled":""}>
          <strong>${esc(r.title)}</strong><span>${esc(lines.join(" "))}</span><small>${esc(when)}</small></button>`;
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
    }
    function paint(next) {
      if (left) return;
      if (next.closed) { location.hash = "#/" + (state?.mode || location.hash.split("/")[1]); return; }
      const started = next.capture && next.capture !== state?.capture;
      const changed = !state || state.mode !== next.mode || state.id !== next.id;
      state = next;
      const ask = state.mode === "ask", recording = !!state.capture;
      if (changed) filter.value = "";
      if (location.hash !== "#/" + state.mode + "/editor") {
        location.hash = "#/" + state.mode + "/editor";
        return;
      }
      root.classList.toggle("chat", ask);
      find("h2").textContent = ask ? "Conversations" : "All notes";
      find('[data-cmd="new"]').disabled = recording;
      find("article b").textContent = state.capture==="notes" ? "New note" : state.title;
      filter.placeholder = ask ? "Search conversations" : "Search notes";
      list();
      const notice = find(".recording");
      notice.hidden = !recording;
      if (recording) html(notice, state.finishing ? "Finishing…" : "● Listening" + button("stop","Stop"));
      const versions = state.versions.filter(v=>!v.current).map(v=>({key:v.id,label:v.time+" · "+v.snippet}));
      html(find(".tools"), recording ? "" : ask ?
        select("lens","Answer style",state.lenses) + (state.messages.length ? button("copy","Copy") + button("to-note","To note") : "") :
        state.id ? (versions.length ? select("restore","Restore version",versions) : "") +
        button("copy","Copy") + button("insert","Insert") + select("refine","Refine",state.styles) : button("new","New note"));
      messages.hidden = !ask;
      if (ask && html(messages, state.messages.map(m=>`<div class="${m.kind==="asked"?"question":"answer"}">${esc(m.text)}</div>`).join("") +
          (state.stream ? `<div class="answer">${esc(state.stream)}</div>` : !state.messages.length ? "<h2>What would you like to ask?</h2>" : ""))) {
        messages.scrollTop = messages.scrollHeight;
      }
      field.placeholder = ask ? "Ask a question…" : "Start writing…";
      field.disabled = !ask && !state.id && !recording;
      if (!dirty && field.value !== state.text) {
        field.value = state.text;
        field.scrollTop = recording ? field.scrollHeight : 0;
      }
      if (changed || recording) fit();
      if (started) field.focus({preventScroll:true});
      html(find(".send"), !ask || recording ? "" : state.busy ? button("stop-answer","Stop") :
        button("mic","Mic",!state.canAsk) + button("ask","Send",!state.canAsk));
      updateSend();
      const preview = find(".preview");
      preview.hidden = state.preview == null;
      if (!preview.hidden) html(preview, `<p>${esc(state.preview || "Refining…")}</p>` +
        button("discard","Discard") + button("accept","Use edit",!state.preview));
      find("footer").textContent = dirty ? "Saving…" : state.notice ||
        (recording ? "Words appear as you speak and may change as you continue" : ask ? "Return adds a new line · Click Send to ask" :
        state.id ? "Saved · " + (field.value.match(/\S+/g)||[]).length + " words" : "");
    }
    const request = (action, value, base) => api("flow-window/editor", {
      action, value, base, id:state?.id, mode:state?.mode, capture:state?.capture
    });
    async function save() {
      if (!dirty || !state) return;
      const value = field.value;
      const result = await request("edit", value, state.text);
      dirty = field.value !== value;
      paint(result);
    }
    function run(action, value) {
      clearTimeout(timer);
      queue = queue.then(async () => {
        if (action !== "read") await save();
        if (left || action === "save") return;
        const result = await request(action, value);
        if (action !== "read" || !dirty) paint(result);
        if (action === "copy") toast("Copied");
      }).catch(err => { if (!left) toast(err.message,true); }).finally(() => {
        clearTimeout(timer);
        if (!left) timer = setTimeout(()=>run("read"), state?.capture || state?.busy || state?.preview==="" ? 220 : 1100);
      });
    }
    filter.oninput = list;
    field.oninput = () => {
      dirty = true; fit(); updateSend(); clearTimeout(saveTimer);
      find("footer").textContent = "Saving…";
      saveTimer = setTimeout(()=>run("save"), state.capture ? 60 : 300);
    };
    root.onclick = e => {
      const b = e.target.closest("[data-cmd]");
      if (!b || !state) return;
      if (b.dataset.cmd==="sidebar") { root.classList.toggle("fold"); fit(); return; }
      if (["select", "new"].includes(b.dataset.cmd) && root.clientWidth <= 680) root.classList.add("fold");
      run(b.dataset.cmd,b.dataset.id);
    };
    root.onchange = e => {
      if (e.target.dataset.choice && e.target.value) {
        run(e.target.dataset.choice,e.target.value);
        if (e.target.dataset.choice !== "lens") e.target.selectedIndex = 0;
      }
    };
    const observer = new ResizeObserver(fit);
    observer.observe(root);
    close = () => {
      left = true; clearTimeout(timer); clearTimeout(saveTimer); observer.disconnect();
      if (dirty) queue.then(save).catch(err=>toast(err.message,true));
    };
    run("read");
  }
  return {mount,unmount};
})();
