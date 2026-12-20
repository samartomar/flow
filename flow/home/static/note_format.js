"use strict";
// The textarea owns the Markdown, selection and undo stack. A non-editable
// projection draws the supported note styles and interactive tasks.
window.FlowNoteFormat = (() => {
  const blocks = [
    ["heading", "Heading", "H1", "# ", "1"],
    ["bullet", "Bulleted list", "• List", "- ", "8"],
    ["number", "Numbered list", "1. List", "1. ", "7"],
    ["task", "Checklist", "☑", "- [ ] ", "9"],
  ];
  const styles = [
    ["strong", "Bold", "B", "**", "**", "KeyB"],
    ["em", "Italic", "I", "*", "*", "KeyI"],
    ["u", "Underline", "U", "<u>", "</u>", "KeyU"],
    ["code", "Inline code", "<>", "`", "`", "Backquote"],
    ["a", "Insert link", "Link", "[", "]", "KeyK"],
  ];
  const prefix = /^([ \t]*)(#{1,6} |[-*+] (?:\[[ xX]\] )?|\d+\. )?([\s\S]*)$/;
  const kind = mark => !mark ? "" : mark.startsWith("#") ? "heading" :
    mark.includes("[") ? "task" : /^\d/.test(mark) ? "number" : "bullet";

  // Match the same inline subset accepted by the compact editor. Never pass
  // note contents to an HTML parser or fetch remote resources from the note.
  function* runs(line) {
    const matches = /\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|`([^`\n]+)`|\*\*([^*\n]+)\*\*|<u>([^<\n]+)<\/u>|(?<!\*)\*([^*\n]+)\*(?!\*)/g;
    for (const m of line.matchAll(matches)) {
      const tag = m[1] ? "a" : m[3] ? "code" : m[4] ? "strong" : m[5] ? "u" : "em";
      const text = m[1] || m[3] || m[4] || m[5] || m[6];
      const first = m.index + styles.find(style=>style[0]===tag)[3].length;
      yield {tag, text, href:m[2], start:m.index, end:m.index+m[0].length, first, last:first+text.length};
    }
  }

  function attach(field, toolbar) {
    const root = field.closest(".flow-editor");
    const active = () => !field.disabled && !field.readOnly &&
      !root.classList.contains("chat") && root.dataset.recording !== "true";
    const mirror = document.createElement("div");
    mirror.className = "note-mirror";
    field.after(mirror);
    const listeners = new AbortController();
    const options = {signal:listeners.signal};

    function replace(start, end, text) {
      field.focus({preventScroll:true});
      field.setSelectionRange(start, end);
      // A native edit participates in undo. Fall back for hosts without insertText/delete.
      const ok = text === ""
        ? document.execCommand?.("delete", false)
        : document.execCommand?.("insertText", false, text);
      if (!ok) {
        field.setRangeText(text, start, end, "end");
        field.dispatchEvent(new Event("input", {bubbles:true}));
      }
      field.setSelectionRange(start+text.length,start+text.length);
    }

    function format([type,,,mark]) {
      if (!active()) return;
      const {value, selectionStart:a, selectionEnd:b} = field;
      const start = value.slice(0,a).lastIndexOf("\n")+1;
      const stop = value.indexOf("\n",Math.max(a,b-1));
      const end = stop < 0 ? value.length : stop;
      const rows = value.slice(start,end).split("\n").map(line=>line.match(prefix));
      const remove = rows.every(row=>kind(row[2]) === type);
      const next = rows.map(([,indent,,body],i) =>
        indent+(remove ? "" : type==="number" ? (i+1)+". " : mark)+body).join("\n");
      replace(start,end,next);
      if(a!==b) field.setSelectionRange(start,start+next.length);
      else {
        const pos = Math.max(start,a+next.length-(end-start));
        field.setSelectionRange(pos,pos);
      }
    }

    const notice = document.createElement("small");
    notice.setAttribute("role","status");
    let pending, draft;
    function selection() {
      const {value,selectionStart:a,selectionEnd:b} = field;
      const offset = value.slice(0,a).lastIndexOf("\n")+1;
      const stop = value.indexOf("\n",a);
      const line = value.slice(offset,stop<0 ? value.length : stop);
      const run = Array.from(runs(line)).find(r=>a>=offset+r.first && b<=offset+r.last ||
        a===offset+r.start && b===offset+r.end);
      return {value,a,b,offset,line,run,doc:root.dataset.document};
    }
    function current(snapshot) {
      return snapshot && active() && snapshot.doc===root.dataset.document && snapshot.value===field.value;
    }

    function wrap(style, range, text, href="") {
      const [tag,,,before,after] = style;
      const {a,b,offset,run} = range;
      const entire = run && (a===offset+run.start || a===offset+run.first && b===offset+run.last);
      const start = entire ? offset+run.start : a;
      const end = entire ? offset+run.end : b;
      const next = before+text+after+(tag==="a" ? "("+href+")" : "");
      replace(start,end,next);
      const pos = start+before.length;
      field.setSelectionRange(a===b ? pos+text.length : pos,pos+text.length);
    }

    const form = document.createElement("form");
    form.className = "note-link";
    form.hidden = true;
    const label = document.createElement("input"), url = document.createElement("input");
    for (const [input, name] of [[label,"Link text"],[url,"Link address"]]) {
      input.setAttribute("aria-label",name);
      input.placeholder=name;
      input.required=true;
      input.oninput=()=>input.setCustomValidity("");
      form.append(input);
    }
    url.type="url";
    const confirm = document.createElement("button"), cancel = document.createElement("button");
    confirm.textContent="Apply";
    confirm.type="submit";
    cancel.textContent="Cancel";
    cancel.type="button";
    form.append(confirm,cancel);
    function closeLink() {
      form.hidden=true;
      draft=null;
      form.reset();
      field.focus({preventScroll:true});
    }
    cancel.onclick=closeLink;
    form.onkeydown=e=>{if(e.key==="Escape"){e.preventDefault();e.stopPropagation();closeLink();}};
    form.onsubmit=e=>{
      e.preventDefault();
      if(!current(draft))return closeLink();
      if(!label.value.trim() || label.value.includes("]")) {
        label.setCustomValidity("Enter link text without a closing bracket.");
        return label.reportValidity();
      }
      if(!/^https?:\/\/[^\s)]+$/.test(url.value)) {
        url.setCustomValidity("Enter an http or https address. Encode closing parentheses as %29.");
        return url.reportValidity();
      }
      wrap(styles.find(row=>row[0]==="a"),draft,label.value,url.value);
      closeLink();
    };

    function inline(style) {
      if(!active())return;
      const range=selection();
      const {a,b,offset,line,run,value}=range;
      const tag=style[0];
      field.focus({preventScroll:true});
      notice.textContent="";
      form.hidden=true;
      draft=null;
      if (b>offset+line.length) {
        toolbar.hidden=false;
        notice.textContent="Select text on one line.";
        return;
      }
      if(run && run.tag===tag) {
        if(a===b && a===offset+run.last) {
          field.setSelectionRange(offset+run.end,offset+run.end);
        } else {
          const start=offset+run.start;
          replace(start,offset+run.end,run.text);
          field.setSelectionRange(start,start+run.text.length);
        }
        return;
      }
      if (run && a!==offset+run.start && (a!==offset+run.first || b!==offset+run.last)) {
        toolbar.hidden=false;
        notice.textContent="Select the full formatted phrase to change its style.";
        return;
      }
      const text=run ? run.text : value.slice(a,b);
      if(tag==="a") {
        toolbar.hidden=false;
        form.hidden=false;
        draft=range;
        label.value=text;
        url.value=/^https?:\/\//.test(text) ? text : "";
        label.setCustomValidity("");
        url.setCustomValidity("");
        (text ? url : label).focus();
      } else if(a===b) {
        pending = pending?.style===style ? null : {...range,style};
        reflectCaret();
      } else {
        wrap(style,range,text);
      }
    }
    field.addEventListener("beforeinput",e=>{
      if(!pending || e.isComposing || e.inputType!=="insertText" || !e.data)return;
      const range=pending;
      pending=null;
      if(!current(range) || field.selectionStart!==range.a || field.selectionEnd!==range.b)return;
      e.preventDefault();
      wrap(range.style,range,e.data);
    },options);

    toolbar.classList.add("note-format");
    toolbar.setAttribute("role","group");
    toolbar.setAttribute("aria-label","Note formatting");
    const mac=/Mac/.test(navigator.platform);
    const buttons = [...styles,...blocks].map(spec=>{
      const [type,label,glyph] = spec;
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.style=type;
      button.textContent = glyph;
      const shortcut = styles.includes(spec) ? (mac?"⌘":"Ctrl+")+spec[5].replace("Key","").replace("Backquote","`") :
        (mac?"⌘⇧":"Ctrl+Shift+")+spec[4];
      button.title = label+" ("+shortcut+")";
      button.setAttribute("aria-label",label);
      button.onmousedown = e=>e.preventDefault();
      button.onclick = ()=>styles.includes(spec) ? inline(spec) : format(spec);
      toolbar.append(button);
      return button;
    });
    toolbar.append(form,notice);
    // Keep source offsets and native undo intact. Reveal delimiters when a
    // user actually enters or selects them so edits never target invisible text.
    const delimiters = [];
    function showSyntax() {
      const a=field.selectionStart,b=field.selectionEnd;
      for(const {node,start,end} of delimiters) {
        node.classList.toggle("editing",document.activeElement===field && a<end && b>start);
      }
    }
    function reflectCaret(){
      showSyntax();
      if (pending && (!current(pending) || field.selectionStart!==pending.a || field.selectionEnd!==pending.b)) pending=null;
      if(toolbar.hidden || !active())return;
      const {line,run}=selection();
      const block=kind(line.match(prefix)[2]);
      const tag=pending?.style[0] || run?.tag;
      buttons.forEach(button=>button.setAttribute("aria-pressed",String([tag,block].includes(button.dataset.style))));
    }
    field.addEventListener("selectionchange", reflectCaret, options);
    field.addEventListener("keyup", reflectCaret, options);
    field.addEventListener("mouseup", reflectCaret, options);
    document.addEventListener("selectionchange", () => {
      if (document.activeElement === field) reflectCaret();
    }, options);
    field.addEventListener("focus", reflectCaret, options);
    field.addEventListener("blur", showSyntax, options);
    const visibility = new MutationObserver(()=>{
      if(toolbar.hidden){form.hidden=true;draft=null;}
      reflectCaret();
    });
    visibility.observe(toolbar,{attributes:true,attributeFilter:["hidden"]});

    field.addEventListener("keydown", e=>{
      if (!active() || e.isComposing || e.defaultPrevented || e.altKey) return;
      if (e.ctrlKey || e.metaKey) {
        const spec = e.shiftKey ? blocks.find(row=>"Digit"+row[4]===e.code) : styles.find(row=>row[5]===e.code);
        if (spec) { e.preventDefault(); if (!e.repeat) e.shiftKey ? format(spec) : inline(spec); }
        return;
      }
      if (e.key!=="Enter" || e.shiftKey || field.selectionStart!==field.selectionEnd) return;
      const cursor = field.selectionStart, before = field.value.slice(0,cursor);
      const start = before.lastIndexOf("\n")+1;
      const [,indent,mark,body] = before.slice(start).match(prefix);
      const type = kind(mark);
      if (!type || type==="heading") return;
      e.preventDefault();
      if (!body.trim() && (!field.value[cursor] || field.value[cursor]==="\n")) {
        replace(start,cursor,"");
        return;
      }
      const next = type==="number" ? (parseInt(mark,10)+1)+". " : mark.replace(/\[[xX]\]/,"[ ]");
      replace(cursor,cursor,"\n"+indent+next);
    },options);

    const scroll = ()=>{mirror.scrollTop=field.scrollTop;mirror.scrollLeft=field.scrollLeft;};
    field.addEventListener("scroll", scroll, options);
    let cachedCss = null, lastTop = "", lastLeft = "", lastWidth = "", lastHeight = "";
    function syncTypography(){
      const css = getComputedStyle(field);
      cachedCss = {
        padding:css.padding,font:css.font,lineHeight:css.lineHeight,letterSpacing:css.letterSpacing,
        tabSize:css.tabSize,whiteSpace:css.whiteSpace,overflowWrap:css.overflowWrap,
      };
      Object.assign(mirror.style, cachedCss);
    }
    function layout(recomputeStyle = false){
      if(mirror.hidden)return;
      if(recomputeStyle || !cachedCss) syncTypography();
      const top = (field.offsetTop+field.clientTop)+"px";
      const left = (field.offsetLeft+field.clientLeft)+"px";
      const width = field.clientWidth+"px";
      const height = field.clientHeight+"px";
      if(top!==lastTop) mirror.style.top = lastTop = top;
      if(left!==lastLeft) mirror.style.left = lastLeft = left;
      if(width!==lastWidth) mirror.style.width = lastWidth = width;
      if(height!==lastHeight) mirror.style.height = lastHeight = height;
      scroll();
    }
    const observer = new ResizeObserver(()=>layout(true));
    observer.observe(field);

    function decorate(parent, line, copying=false, offset=0, lineDelims=null) {
      let start=0;
      for(const run of runs(line)) {
        parent.append(line.slice(start,run.start));
        const content=document.createElement(run.tag);
        if(run.href && copying)content.setAttribute("href",run.href);
        content.textContent=run.text;
        if(copying) {
          parent.append(content);
        } else {
          const open=document.createElement("span"), close=document.createElement("span");
          open.textContent=line.slice(run.start,run.first);
          close.textContent=line.slice(run.last,run.end);
          // Keep link destinations visible and inspectable in the editor.
          if(!run.href) {
            for(const [node,s,e] of [[open,run.start,run.first],[close,run.last,run.end]]) {
              node.className="note-delimiter";
              if (lineDelims) lineDelims.push({node,relStart:offset+s,relEnd:offset+e});
              else delimiters.push({node,start:offset+s,end:offset+e});
            }
          }
          parent.append(open,content,close);
        }
        start=run.end;
      }
      parent.append(line.slice(start));
    }

    // Build HTML from text nodes only. Fenced code is always literal, even
    // when it contains asterisks, links or HTML-shaped examples.
    function formatted(text) {
      const copy = document.createElement("div");
      copy.style.whiteSpace="pre-wrap";
      let inCode=false;
      const lines=text.split("\n");
      for(const [index,line] of lines.entries()) {
        const fence=line.trim().startsWith("```");
        if (inCode || fence) copy.append(line);
        else decorate(copy,line,true);
        if(fence) inCode=!inCode;
        if(index+1<lines.length) copy.append("\n");
      }
      return copy;
    }

    function copyNote() {
      if(!active() || !navigator.clipboard?.write || !window.ClipboardItem) return null;
      const copy=formatted(field.value);
      if(!copy.childElementCount)return null;
      // Retain link targets in the plain-text fallback.
      const plain=copy.cloneNode(true);
      for (const link of plain.querySelectorAll("a")) {
        if(link.textContent!==link.getAttribute("href")) link.after(" ("+link.getAttribute("href")+")");
      }
      try {
        return navigator.clipboard.write([new ClipboardItem({
          "text/plain":new Blob([plain.textContent],{type:"text/plain"}),
          "text/html":new Blob([copy.outerHTML],{type:"text/html"}),
        })]);
      } catch { return null; }
    }

    field.addEventListener("copy",event=>{
      if(!active() || !event.clipboardData)return;
      const {value,a,b,run,offset}=selection();
      if(a===b)return;
      const selected = run && a===offset+run.first && b===offset+run.last ?
        value.slice(offset+run.start,offset+run.end) : value.slice(a,b);
      const copy = formatted(selected);
      if (!copy.childElementCount)return;
      event.clipboardData.setData("text/plain",copy.textContent);
      event.clipboardData.setData("text/html",copy.outerHTML);
      event.preventDefault();
    },options);

    function task(entry,indentLen,label,checked) {
      const mark=document.createElement("span");
      mark.className="task-marker";
      mark.textContent=entry.line.slice(indentLen,indentLen+5);
      const box=document.createElement("input");
      box.type="checkbox";
      box.checked=checked;
      box.setAttribute("aria-label",formatted(label).textContent.trim().slice(0,100)||"Task");
      box.onchange=()=>{
        if(!active() || field.value!==entry.value)return refresh();
        const a=field.selectionStart,b=field.selectionEnd,top=field.scrollTop;
        replace(entry.offset+indentLen+3,entry.offset+indentLen+4,box.checked?"x":" ");
        field.setSelectionRange(a,b);
        field.scrollTop=top;
      };
      mark.append(box);
      return mark;
    }

    let rendered, lineCache = [], tailNode = null;
    function buildSlot(line, offset, inCode, hasNl, value) {
      const fence=line.trim().startsWith("```");
      const match=!inCode && line.match(/^([ \t]*)[-*+] \[([ xX])\] (.*)$/);
      const checked=match && match[2]!==" ";
      const lineDelims=[];
      const slot=document.createElement("span");
      slot.className="note-mirror-row";
      const entry={line, inCodeBefore:inCode, inCodeAfter:fence?!inCode:inCode, hasNl, offset, value, slot, lineDelims};
      if(match)slot.append(match[1],task(entry,match[1].length,match[3],checked)," ");
      const body=document.createElement(checked?"s":"span");
      body.className="note-line";
      body.setAttribute("aria-hidden","true");
      if(fence || inCode)body.textContent=line;
      else {
        if(/^#{1,6} /.test(line))body.classList.add("note-heading");
        decorate(body,match?match[3]:line,false,match?line.length-match[3].length:0,lineDelims);
      }
      slot.append(body);
      if(hasNl)slot.append("\n");
      return entry;
    }

    function refresh() {
      const enabled = active();
      if(draft && !current(draft)){form.hidden=true;draft=null;}
      reflectCaret();
      buttons.forEach(button=>button.disabled=!enabled);
      const value = enabled ? field.value : "";
      if (value===rendered) {if(!mirror.hidden)scroll();return;}
      rendered=value;
      const shouldHide = !/^[ \t]*(?:[-*+] \[[ xX]\] |#{1,6} )|[*`]|<u>|\]\(https?:/m.test(value);
      const wasHidden = mirror.hidden;
      mirror.hidden = shouldHide;
      field.classList.toggle("note-painted",!mirror.hidden);
      if(mirror.hidden){
        delimiters.length=0;
        lineCache=[];
        mirror.replaceChildren();
        tailNode=null;
        return;
      }
      const lines=value.split("\n");
      const states=[];
      let inCode=false, offset=0;
      for(let i=0;i<lines.length;i++){
        const line=lines[i], hasNl=i<lines.length-1;
        states.push({line,inCodeBefore:inCode,hasNl,offset});
        if(line.trim().startsWith("```")) inCode=!inCode;
        offset+=line.length+1;
      }
      let head=0;
      while(head<lineCache.length && head<states.length &&
        lineCache[head].line===states[head].line &&
        lineCache[head].inCodeBefore===states[head].inCodeBefore &&
        lineCache[head].hasNl===states[head].hasNl){
        lineCache[head].offset=states[head].offset;
        lineCache[head].value=value;
        head++;
      }
      let tail=0;
      while(tail<lineCache.length-head && tail<states.length-head){
        const prev=lineCache[lineCache.length-1-tail];
        const next=states[states.length-1-tail];
        if(prev.line!==next.line || prev.inCodeBefore!==next.inCodeBefore || prev.hasNl!==next.hasNl) break;
        prev.offset=next.offset;
        prev.value=value;
        tail++;
      }
      if(!tailNode){
        tailNode=document.createTextNode("\u200b");
        mirror.append(tailNode);
      }
      const oldEnd=lineCache.length-tail;
      const newEnd=states.length-tail;
      const anchor=tail>0?lineCache[oldEnd].slot:tailNode;
      for(let i=head;i<oldEnd;i++) lineCache[i].slot.remove();
      const inserted=[];
      for(let i=head;i<newEnd;i++){
        const entry=buildSlot(states[i].line,states[i].offset,states[i].inCodeBefore,states[i].hasNl,value);
        mirror.insertBefore(entry.slot,anchor);
        inserted.push(entry);
      }
      lineCache=[...lineCache.slice(0,head),...inserted,...lineCache.slice(oldEnd)];
      delimiters.length=0;
      for(const entry of lineCache){
        for(const d of entry.lineDelims){
          delimiters.push({node:d.node,start:entry.offset+d.relStart,end:entry.offset+d.relEnd});
        }
      }
      showSyntax();
      layout(wasHidden);
    }
    refresh();
    return {refresh,copyNote,destroy(){
      listeners.abort();
      observer.disconnect();
      visibility.disconnect();
      field.classList.remove("note-painted");
      mirror.remove();
      form.remove();
      notice.remove();
      buttons.forEach(button=>button.remove());
    }};
  }
  return {attach};
})();
