"use strict";
(() => {
  const sample = "So I just wanted to ask if we could look into why login is slow and fix it without changing the API. Please add a test too.";
  let catalog, ctx, scratch = "";
  const keys = value => value ? window.FlowPages.keycaps(value, ctx) : "Add shortcut";
  const glyphs = {polish:"spark", prompt:"terminal", concise:"tidy", list:"note", professional:"mail", simplify:"ask"};
  const glyph = item => ctx.icon(glyphs[item.key.split(":")[1]] || "spark", "currentColor", 19);

  function render(data, context) {
    catalog = data;
    ctx = context;
    const {esc, icon, HERE} = context;
    const cards = data.items.map(item => `
      <article class="tx-card">
        <div class="tx-row">
          <span class="tx-mark">${glyph(item)}</span>
          <button class="btn ghost sm" data-act="tx-edit" data-record="yes" data-key="${esc(item.key)}" aria-label="Shortcut for ${esc(item.name)}">${keys(item.shortcut)}</button>
          <button class="icon-btn" data-act="tx-edit" data-key="${esc(item.key)}" aria-label="Edit ${esc(item.name)}">${icon("edit")}</button>
        </div>
        <h3>${esc(item.name)}${data.unavailable?.includes(item.key)?' <small class="warn">Shortcut unavailable</small>':""}</h3>
        <p class="note">${esc(item.description || item.instructions.slice(0,120))}</p>
        <button class="btn ghost sm tx-use" data-act="tx-use" data-key="${esc(item.key)}" aria-label="Apply ${esc(item.name)}">Apply ${icon("arrow","currentColor",14)}</button>
      </article>`).join("");
    return `<div class="page-head"><div class="grow"><h1>Transforms</h1>
      <p class="sub">${HERE==="this Mac" ? "Press a shortcut to rewrite selected text or the whole field with your agent." : "Rewrite text once without changing your writing style."}</p></div>
      <button class="btn btn-primary" data-act="tx-new">${icon("plus","currentColor",15)} New transform</button></div>
      <div class="page-body tx-page">
        <section class="tx-source">
          <div class="tx-row"><h3 class="grow">Your text</h3>
            <button class="btn sm" data-act="tx-last">Use last paste</button>
            <button class="btn ghost sm" data-act="tx-sample">Try example</button></div>
          <textarea id="tx-input" aria-label="Text to transform" class="input" rows="2" placeholder="Paste or type the text you want to change…">${esc(scratch)}</textarea>
          <div class="note">Choose a transform to rewrite this text with your agent. You can undo the change.</div>
        </section>
        <div class="tx-row"><h2 class="grow">Quick actions</h2>
          <button class="btn sm" data-act="tx-launch">Open palette ${keys(HERE==="this Mac"?"cmd+shift+k":"ctrl+shift+k")}</button></div>
        <div class="tx-grid">${cards}</div>
        <div class="tx-row"><div class="grow"><h3>Global palette shortcut${data.unavailable?.includes("tx:palette")?' <small class="warn">Shortcut unavailable</small>':""}</h3>
          <p class="note">Select text in another app on Mac, then open the palette and choose a transform.</p></div>
          <button class="btn sm" data-act="tx-bind">${keys(data.palette)}</button></div>
      </div>`;
  }

  const input = () => document.querySelector("#tx-input");
  document.addEventListener("input", e => { if (e.target.id === "tx-input") scratch = e.target.value; });

  function dialog(title, body, footer="") {
    const box = document.createElement("dialog");
    box.className = "tx-dialog";
    box.setAttribute("aria-label", title);
    box.innerHTML = `<header class="tx-row"><h2 class="grow">${ctx.esc(title)}</h2>
      <button class="icon-btn" data-close aria-label="Close">${ctx.icon("close")}</button></header>
      ${body}<footer class="tx-row"><span class="note grow" role="status"></span>${footer}</footer>`;
    document.body.append(box);
    box.addEventListener("close", () => box.remove(), {once:true});
    box.querySelectorAll("[data-close]").forEach(b => b.onclick = () => box.close());
    box.showModal();
    return box;
  }
  const status = (box, message) => {box.querySelector('[role="status"]').textContent = message;};
  const button = (id,label,primary=false) => `<button type="button" class="btn sm ${primary?"btn-primary":""}" data-${id}>${label}</button>`;
  async function preview(box, item, text) {
    if (!text.trim() || text.length > catalog.max_chars) {
      status(box, `Choose 1–${catalog.max_chars} characters. Nothing was sent.`);
      return;
    }
    status(box,"Rewriting with your agent…");
    const trigger = box.querySelector("[data-preview]");
    trigger.disabled = true;
    try {
      const {name,instructions,rules}=item;
      const result = await ctx.api("transforms/preview",{name,instructions,rules,text});
      if (box.open) {status(box,"");return result.text;}
    } catch (error) {status(box,error.message);}
    finally {trigger.disabled=false;}
  }

  function record(field) {
    field.onkeydown = e => {
      if (e.key === "Tab") return;
      e.preventDefault();
      e.stopPropagation();
      if (["Alt","Shift","Meta","Control"].includes(e.key)) return;
      if (e.key==="Escape") {field.blur();return;}
      if (["Backspace","Delete"].includes(e.key)) {field.value="";return;}
      const key = /^(Digit|Key)/.test(e.code) ? e.code.replace(/^(Digit|Key)/,"") : e.key===" "?"space":e.key;
      field.value = [e.ctrlKey&&"ctrl", e.altKey&&"alt", e.shiftKey&&"shift", e.metaKey&&"cmd",key.toLowerCase()].filter(Boolean).join("+");
    };
  }
  function edit(item, focusKey=false) {
    const binding = item.key==="tx:palette";
    const {esc} = ctx;
    const rules = Object.entries(catalog.rules).map(([key,label]) =>
      `<label class="tx-row"><span class="grow">${esc(label)}</span><input type="checkbox" value="${esc(key)}" ${item.rules?.includes(key)?"checked":""}></label>`).join("");
    const shortcut = `<label>Global shortcut<input class="input" data-shortcut readonly placeholder="Press a shortcut" value="${esc(item.shortcut||"")}"></label>
      <div class="note">Press Delete to clear. Check other apps for conflicts before saving.</div>`;
    const content = binding ? `<section>${shortcut}</section>` : `<div class="tx-split">
      <section><label>Before<textarea class="input" rows="5" data-before>${esc(scratch)}</textarea></label>
        <div class="tx-row"><h3 class="grow">After</h3>${button("preview","Preview")}</div>
        <div class="tx-output" data-after>Preview sends this text and your instructions to your agent.</div></section>
      <section><label>Name<input class="input" data-name maxlength="40" value="${esc(item.name)}"></label>
        ${shortcut}<h3>Rewrite rules</h3>${rules}
        <details ${item.key?"":"open"}><summary>Advanced instructions</summary>
          <textarea aria-label="Instructions" data-instructions class="input" maxlength="4000" rows="6">${esc(item.instructions)}</textarea></details></section></div>`;
    const box = dialog(binding?"Global palette shortcut":item.name||"New transform",content,
      (item.original?button("reset","Restore defaults"):item.key&&!binding?button("delete","Delete"):"")+
      button("close","Cancel")+button("save","Save",true));
    const get = s => box.querySelector("["+s+"]");
    const read = () => ({key:item.key,shortcut:get("data-shortcut").value,...(binding?{}:{
      name:get("data-name").value.trim(),instructions:get("data-instructions").value,
      rules:Array.from(box.querySelectorAll("input:checked"),e=>e.value)})});
    record(get("data-shortcut"));
    if (focusKey||binding) get("data-shortcut").focus();
    else if(!item.key) get("data-name").focus();
    if (!binding) get("data-preview").onclick = async () => {
      const result = await preview(box, read(), get("data-before").value);
      if(result)get("data-after").textContent=result;
    };
    if(item.original)get("data-reset").onclick=()=>{
      const shortcut=get("data-shortcut").value;
      box.close();edit({...item,...item.original,shortcut});
    };
    async function save(remove=false){
      get("data-save").disabled=true;
      try {
        await ctx.api("transforms/save",{...read(),delete:remove});
        box.close();
        if(ctx.current()==="transforms")await ctx.show(true);
      } catch(error){status(box,error.message);get("data-save").disabled=false;}
    }
    get("data-save").onclick=()=>save();
    if(get("data-delete"))get("data-delete").onclick=()=>{
      get("data-delete").textContent="Confirm delete";
      get("data-delete").onclick=()=>save(true);
    };
  }

  function localTarget(noteAction = false, instruction) {
    const root = document.querySelector(".flow-editor");
    const selectedText = window.getSelection()?.toString();
    if (!root && !input() && selectedText?.trim()) return {text:selectedText,label:"Selected text"};
    const field = root?.querySelector(".compose textarea") || input();
    if (!field || root?.dataset.recording==="true") return null;
    const original=field.value, doc=root?.dataset.document;
    const route=location.hash;
    const selected=field.selectionEnd>field.selectionStart;
    const start=selected?field.selectionStart:0,end=selected?field.selectionEnd:original.length;
    const text=original.slice(start,end);
    if (!text.trim()) return null;
    let expected=original;
    const sameDocument=()=>field.isConnected && location.hash===route && root?.dataset.document===doc;
    const current=()=>sameDocument() && root?.dataset.recording!=="true" &&
      field.value===expected && !field.readOnly && !field.disabled;
    return {text,field,current,sameDocument,label:selected?"Selection":root?"Draft":"Try a rewrite", async apply(next, key){
      if (!current()) throw new Error("The draft changed. Copy the result instead.");
      expected=original.slice(0,start)+next+original.slice(end);
      field.value=expected;
      // Leave the rewritten selection visible for a follow-up in the note tray.
      field.setSelectionRange(noteAction && selected ? start : start+next.length,start+next.length);
      field.dispatchEvent(new CustomEvent("input",{bubbles:true,detail:{noteAction,key,instruction}}));
    }};
  }

  function review(item, target) {
    const {esc}=ctx;
    const box=dialog(item.name,`<div class="tx-split"><section>
      <div class="tx-row"><h3 class="grow">${esc(target?.label||"Original")}</h3>
      ${target?"":button("last","Use last paste")}</div>
      <textarea class="input" aria-label="Original" data-before rows="8" ${target?"readonly":""} placeholder="Paste or type text to rewrite">${esc(target?.text||"")}</textarea>
      <p class="note">Preview sends this text to your configured agent. Your original stays in place.</p>
      ${button("preview","Preview",true)}</section><section><h3>Proposed edit</h3>
      <textarea class="input" data-result aria-label="Proposed edit" rows="8" disabled></textarea>
      <div class="tx-row">${button("copy","Copy result")}${target?.apply?button("apply",target.external?"Replace selection":"Apply once",true):""}</div>
      </section></div>`,button("original","Copy original")+button("close","Done"));
    const before=box.querySelector("[data-before]"), after=box.querySelector("[data-result]");
    const apply=box.querySelector("[data-apply]"), copy=box.querySelector("[data-copy]");
    copy.disabled=true;
    if(apply)apply.disabled=true;
    async function copyText(value){
      try {await navigator.clipboard.writeText(value);status(box,"Copied");}
      catch {status(box,"Select the text and copy it manually.");}
    }
    box.querySelector("[data-original]").onclick=()=>copyText(before.value);
    copy.onclick=()=>copyText(after.value);
    if(!target) box.querySelector("[data-last]").onclick=async()=>{
      try {const {text}=await ctx.api("transforms/source",{last:true});
        if(text){before.value=text;before.oninput();}else status(box,"No recent paste.");}
      catch(error){status(box,error.message);}
    };
    before.oninput=()=>{after.value="";after.disabled=copy.disabled=true;if(apply)apply.disabled=true;};
    box.querySelector("[data-preview]").onclick=async()=>{
      const original=before.value;
      const result=await preview(box,item,original);
      if(result && original===before.value){
        after.value=result;
        after.disabled=copy.disabled=false;
        if(apply)apply.disabled=false;
      }
    };
    if(!target) before.focus();
    let applied=false;
    if(apply)apply.onclick=async()=>{
      if(!after.value.trim())return status(box,"Enter replacement text first.");
      apply.disabled=true;
      try {
        await target.apply(applied?target.text:after.value);
        applied=!applied;
        if(target.external){
          status(box,"Replaced. Use Undo in the original app or copy the original here.");
          box.querySelector("[data-preview]").disabled=true;
          return;
        }
        after.readOnly=applied;
        box.querySelector("[data-preview]").disabled=applied;
        apply.textContent=applied?"Undo":"Apply once";
        status(box,applied?"Applied once. Your default is unchanged.":"Original restored.");
      } catch(error){status(box,error.message);}
      apply.disabled=false;
    };
  }

  let pending, lastChange, hideTimer;
  function notice(message, action, label) {
    clearTimeout(hideTimer);
    document.querySelector(".tx-notice")?.remove();
    const bar=document.createElement("div");
    bar.className="tx-notice";
    bar.setAttribute("role","status");
    bar.textContent=message;
    if(action){
      const link=document.createElement("button");
      link.textContent=label;
      link.onclick=action;
      bar.append(link);
    }
    document.body.append(bar);
    if(!pending) hideTimer=setTimeout(()=>bar.remove(),10000);
  }

  function changes(change) {
    const {item,target,result,applied}=change;
    const again = `<select class="tx-again" aria-label="Transform again">
      <option disabled selected value="">Transform again…</option>
      ${catalog.items.map(row=>`<option value="${ctx.esc(row.key)}">${ctx.esc(row.name)}</option>`).join("")}
    </select>`;
    const box=dialog(item.name, `<div class="tx-split"><section><h3>Original</h3>
      <p class="tx-output">${ctx.esc(target.text)}</p></section>
      <section><h3>Rewrite</h3><p class="tx-output">${ctx.esc(result)}</p></section></div>`,
      button("copy","Copy")+(applied && !target.external ? again+button("retry","Retry")+button("undo","Undo") : "")+button("close","Done",true));
    box.querySelector("[data-copy]").onclick=async()=>{
      try {await navigator.clipboard.writeText(result);status(box,"Copied");}
      catch {status(box,"Select the rewrite to copy it.");}
    };
    const undo=box.querySelector("[data-undo]");
    if(!undo)return;
    undo.onclick=async()=>{
      try {
        await target.apply(target.text);
        lastChange=null;
        box.close();
        target.field?.focus();
        notice("Original restored");
      } catch(error){status(box,error.message);}
    };
    function runAgain(next, source) {
      if(!target.current())return status(box,"The draft changed. Copy the result instead.");
      box.close();
      rewrite(next,source,result);
    }
    box.querySelector("[data-retry]").onclick=()=>runAgain(item,target);
    box.querySelector(".tx-again").onchange=e=>{
      const next=catalog.items.find(row=>row.key===e.target.value);
      if(next)runAgain(next,{...target,text:result});
    };
  }

  function cancelRewrite(){
    if(!pending)return;
    pending.cancelled=true;
    ctx.api("transforms/cancel",{id:pending.id}).catch(()=>{});
    pending=null;
    notice("Rewrite cancelled");
  }
  document.addEventListener("keydown",event=>{
    if(event.key==="Escape" && pending){
      event.preventDefault();
      cancelRewrite();
    }
  });
  async function rewrite(item,target,currentText=target?.text){
    if(pending)return;
    if(!target?.apply)return review(item,target);
    if(!target.text.trim() || target.text.length>catalog.max_chars || target.text.trim().split(/\s+/).length>3000)
      return notice("Choose up to 3,000 words.");
    const job=pending={id:crypto.randomUUID()};
    target.field?.focus({preventScroll:true});
    notice(item.name+"…",cancelRewrite,"Cancel");
    try {
      const {name,instructions,rules}=item;
      const {text:result}=await ctx.api("transforms/preview",{name,instructions,rules,text:target.text,id:job.id});
      if(job.cancelled)return;
      pending=null;
      // Retry sends the original, while the editor still contains the last rewrite.
      if(result===currentText)return notice("Your text looks good!");
      const change={item,target,result,applied:false};
      try {
        await target.apply(result,item.key);
        change.applied=true;
        if(result===target.text){
          lastChange=null;
          return notice("Original restored");
        }
        lastChange=change;
      } catch {
        return notice("Draft changed. Original left alone.",()=>changes(change),"View result");
      }
      notice("Done.",()=>changes(change),"See changes");
    } catch(error){
      if(!job.cancelled){pending=null;notice(error.message || "Rewrite failed. Original unchanged.");}
    }
  }

  function palette(target) {
    const box=dialog("Transform text",`<section><input type="search" class="input" placeholder="Find a transform…" aria-label="Find a transform" aria-controls="tx-palette-list" aria-expanded="true" aria-autocomplete="list">
      <div class="tx-options" id="tx-palette-list" role="listbox" aria-label="Transforms"></div></section>`,button("close","Cancel"));
    box.classList.add("tx-palette");
    const field=box.querySelector("input"), options=box.querySelector(".tx-options");
    let index=0, matches=[];
    function draw(){
      matches=catalog.items.filter(row=>row.name.toLowerCase().includes(field.value.trim().toLowerCase()));
      options.innerHTML=matches.map((row,i)=>`<button class="tx-row ${i===index?"tx-active":""}" id="tx-opt-${i}" role="option" aria-selected="${i===index}" data-index="${i}">
        ${glyph(row)}<span class="grow">${ctx.esc(row.name)}</span>${row.shortcut?keys(row.shortcut):""}</button>`).join("")||"No matches";
      if(matches[index]) field.setAttribute("aria-activedescendant", `tx-opt-${index}`);
      else field.removeAttribute("aria-activedescendant");
      options.querySelector(".tx-active")?.scrollIntoView({block:"nearest"});
    }
    function choose(i){if(matches[i]){box.close();rewrite(matches[i],target);}}
    options.onclick=e=>{const row=e.target.closest("button");if(row)choose(+row.dataset.index);};
    field.oninput=()=>{index=0;draw();};
    field.onkeydown=e=>{
      if(e.key==="Enter"){e.preventDefault();choose(index);}
      if(["ArrowUp","ArrowDown"].includes(e.key)&&matches.length){
        e.preventDefault();index=(index+matches.length+(e.key==="ArrowUp"?-1:1))%matches.length;draw();
      }
    };
    draw();field.focus();
    status(box,target?.label==="Answer" ? "Your agent will rewrite a copy below the original answer." :
      target?.apply ? "Rewrite "+target.label.toLowerCase()+" in place with your agent." : "Paste text or choose your last paste next.");
    if(target?.field && lastChange?.target.sameDocument?.() && lastChange.target.field===target.field){
      box.querySelector("footer").insertAdjacentHTML("beforeend",button("changes","See changes"));
      box.querySelector("[data-changes]").onclick=()=>{box.close();changes(lastChange);};
    }
  }

  async function open(context, options={}) {
    if(document.querySelector(".tx-dialog[open]"))return;
    ctx=context;
    if (options.noteTarget && !options.noteTarget()) return ctx.toast("The selection changed. Try again.",true);
    let target=options.answerTarget || localTarget(!!options.noteTarget, options.instruction), key=options.key;
    catalog=await ctx.api("transforms");
    if(options.answerTarget && !target.current()) return;
    if(options.historyText)target={text:options.historyText,label:"History copy"};
    if(options.id){
      const source=await ctx.api("transforms/source",{id:options.id});
      key=source.key;
      target=source.text?{text:source.text,label:"Selected text",external:true,
        apply:text=>context.api("transforms/replace",{id:source.id,text})}:null;
    }
    if(options.style){
      const page=await ctx.api("refine");
      const style=page.styles.find(row=>row.key===options.style);
      if(style)review({name:style.label,instructions:style.instructions,rules:[]},target);
      return;
    }
    if (document.querySelector(".tx-dialog[open]")) return;
    const suggestion=options.noteTarget && catalog.note_actions?.[key?.slice(3)];
    const item=suggestion ? {...suggestion,key} : catalog.items.find(row=>row.key===key);
    if(options.instruction) return rewrite({name:"Rewrite",instructions:options.instruction,rules:[]},target);
    if(item)rewrite(item,target);else palette(target);
  }
  window.FlowTransforms={open};
  const find=el=>catalog.items.find(item=>item.key===el.dataset.key);
  window.FlowPages.register("transforms",{load:"transforms",render,actions:{
    "tx-new":()=>edit({key:"",name:"",instructions:"",rules:[]}),
    "tx-edit":el=>edit(find(el),!!el.dataset.record),
    "tx-bind":()=>edit({key:"tx:palette",shortcut:catalog.palette}),
    "tx-use":el=>rewrite(find(el),localTarget()),
    "tx-last":()=>ctx.run(async()=>{
      const {text}=await ctx.api("transforms/source",{last:true});
      if(!text)return ctx.toast("No recent paste.");
      if(input())input().value=scratch=text;
    }),
    "tx-sample":()=>{input().value=scratch=sample;},
  }});
})();
