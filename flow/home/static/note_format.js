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
      // A native edit participates in undo. Fall back for hosts without insertText.
      if (!document.execCommand?.("insertText", false, text)) {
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
    function layout(){
      if(mirror.hidden)return;
      const css = getComputedStyle(field);
      Object.assign(mirror.style,{
        top:(field.offsetTop+field.clientTop)+"px",left:(field.offsetLeft+field.clientLeft)+"px",
        width:field.clientWidth+"px",height:field.clientHeight+"px",padding:css.padding,
        font:css.font,lineHeight:css.lineHeight,letterSpacing:css.letterSpacing,tabSize:css.tabSize,
        whiteSpace:css.whiteSpace,overflowWrap:css.overflowWrap,
      });
      scroll();
    }
    const observer = new ResizeObserver(layout);
    observer.observe(field);

    function decorate(parent, line, copying=false, offset=0) {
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
            for(const [node,start,end] of [[open,run.start,run.first],[close,run.last,run.end]]) {
              node.className="note-delimiter";
              delimiters.push({node,start:offset+start,end:offset+end});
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

    function task(value,pos,label,checked) {
      const mark=document.createElement("span");
      mark.className="task-marker";
      mark.textContent=value.slice(pos,pos+5);
      const box=document.createElement("input");
      box.type="checkbox";
      box.checked=checked;
      box.setAttribute("aria-label",formatted(label).textContent.trim().slice(0,100)||"Task");
      box.onchange=()=>{
        if(!active() || field.value!==value)return refresh();
        const a=field.selectionStart,b=field.selectionEnd,top=field.scrollTop;
        replace(pos+3,pos+4,box.checked?"x":" ");
        field.setSelectionRange(a,b);
        field.scrollTop=top;
      };
      mark.append(box);
      return mark;
    }

    let rendered;
    function refresh() {
      const enabled = active();
      if(draft && !current(draft)){form.hidden=true;draft=null;}
      reflectCaret();
      buttons.forEach(button=>button.disabled=!enabled);
      const value = enabled ? field.value : "";
      if (value===rendered) {layout();return;}
      rendered=value;
      delimiters.length=0;
      mirror.replaceChildren();
      mirror.hidden = !/^[ \t]*(?:[-*+] \[[ xX]\] |#{1,6} )|[*`]|<u>|\]\(https?:/m.test(value);
      field.classList.toggle("note-painted",!mirror.hidden);
      if(mirror.hidden)return;
      let offset=0, inCode=false;
      for(const line of value.split("\n")){
        if(offset)mirror.append("\n");
        const fence=line.trim().startsWith("```");
        const match=!inCode && line.match(/^([ \t]*)[-*+] \[([ xX])\] (.*)$/);
        const checked=match && match[2]!==" ";
        if(match)mirror.append(match[1],task(value,offset+match[1].length,match[3],checked)," ");
        const body=document.createElement(checked?"s":"span");
        body.className="note-line";
        body.setAttribute("aria-hidden","true");
        if(fence || inCode)body.textContent=line;
        else {
          if(/^#{1,6} /.test(line))body.classList.add("note-heading");
          decorate(body,match?match[3]:line,false,offset+(match?line.length-match[3].length:0));
        }
        if(fence)inCode=!inCode;
        mirror.append(body);
        offset+=line.length+1;
      }
      mirror.append("\u200b");
      showSyntax();
      layout();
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
