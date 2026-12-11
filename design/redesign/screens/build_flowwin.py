"""The Flow window (decision 2026-12-11): one small floating window beside the work, tabs
for Scratchpad notes and Ask conversations. Light by default (C1/C2). Real size over a
desktop with the app it floats beside. Writes screens/flowwin/*.html."""
from pathlib import Path

import build_home as H

HERE = Path(__file__).resolve().parent
OUT = HERE / "flowwin"
OUT.mkdir(exist_ok=True)
I, keys = H.I, H.keys

CSS = """
html, body { height: 100%; } body { overflow: hidden; }
.desk { position: relative; width: 100vw; height: 100vh; overflow: hidden; background: radial-gradient(120% 90% at 30% 10%, #E9E3DA, #CFC7BC); }
.appwin { position: absolute; left: 40px; top: 40px; width: 860px; bottom: 90px; border-radius: 12px; background: #1E1F22;
          box-shadow: 0 0 0 1px rgb(0 0 0 / .1), 0 20px 50px rgb(40 30 20 / .2); overflow: hidden; }
.appbar { height: 38px; display: flex; align-items: center; gap: 8px; padding: 0 14px; border-bottom: 1px solid #2B2D31; font: 500 12px/16px var(--font-ui); color: #8A8E96; }
.appbar i { width: 11px; height: 11px; border-radius: 50%; background: #3A3C41; }
.term { padding: 16px 20px; font: 13px/21px var(--font-code); color: #A8ADB5; white-space: pre-wrap; }
.term .p { color: #6FD3A0; } .term .c { display: inline-block; width: 8px; height: 16px; background: #A8ADB5; vertical-align: -3px; }
.app-dim .appwin { filter: none; }
.pillspot { position: absolute; left: 50%; bottom: 26px; transform: translateX(-50%); }

/* the Flow window */
.fw { position: absolute; right: 40px; top: 40px; width: 460px; bottom: 90px; border-radius: 12px; background: var(--sheet);
      box-shadow: 0 0 0 1px rgb(0 0 0 / .1), 0 24px 60px rgb(40 30 20 / .25), 0 2px 8px rgb(40 30 20 / .08);
      display: flex; flex-direction: column; overflow: hidden; }
.fw.unfocused { box-shadow: 0 0 0 1px rgb(0 0 0 / .08), 0 12px 30px rgb(40 30 20 / .14); }
.fw.unfocused .tabs, .fw.unfocused .fwhead { opacity: .72; }
.tabs { display: flex; align-items: center; gap: 2px; padding: 8px 8px 0 12px; background: var(--canvas); border-bottom: 1px solid var(--line); height: 44px; flex: none; }
.tabs .lights { display: flex; gap: 7px; margin-right: 8px; } .tabs .lights i { width: 11px; height: 11px; border-radius: 50%; background: #E5554B; }
.tabs .lights i:nth-child(2) { background: #F0B53C; } .tabs .lights i:nth-child(3) { background: #5DBE4C; }
.fw.unfocused .tabs .lights i { background: #D6D1CA; }
.tab { display: flex; align-items: center; gap: 6px; height: 34px; padding: 0 10px; border-radius: 8px 8px 0 0; font: 500 13px/18px var(--font-ui);
       color: var(--ink-2); max-width: 150px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; position: relative; top: 1px; }
.tab .icon { flex: none; } .tab.note .icon { color: var(--refine-mark); } .tab.conv .icon { color: var(--ask-mark); }
.tab span { overflow: hidden; text-overflow: ellipsis; }
.tab.on { background: var(--sheet); color: var(--ink); box-shadow: 0 0 0 1px var(--line); clip-path: inset(-1px -1px 0 -1px); }
.tabs .newtab { margin-left: 2px; }
.fwhead { display: flex; align-items: center; gap: 8px; padding: 12px 16px 10px; border-bottom: 1px solid var(--line); flex: none; }
.fwhead .what { flex: 1; min-width: 0; }
.fwhead .what b { display: block; font: 600 15px/22px var(--font-ui); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.fwhead .what span { font: var(--text-caption); color: var(--ink-3); }
.fwbody { flex: 1; overflow: hidden; padding: 16px; display: grid; gap: 14px; align-content: start; min-height: 0; }
.q { justify-self: end; max-width: 85%; background: var(--sheet-sunken); box-shadow: 0 0 0 1px var(--line); border-radius: 12px 12px 4px 12px; padding: 8px 12px; }
.q .meta { font: var(--text-caption); color: var(--ink-3); margin-bottom: 2px; display: flex; gap: 6px; align-items: center; }
.a { display: grid; gap: 8px; }
.a .meta { font: var(--text-caption); color: var(--ink-3); display: flex; gap: 6px; align-items: center; }
.a .meta .icon { color: var(--ask-mark); }
.a p { margin: 0; max-width: 34em; }
.a pre { margin: 0; padding: 10px 12px; border-radius: 8px; background: var(--sheet-sunken); box-shadow: 0 0 0 1px var(--line); font: 12.5px/19px var(--font-code); color: var(--ink-2); white-space: pre-wrap; }
.a ul { margin: 0; padding-left: 18px; } .a li { margin: 2px 0; }
.acts { display: flex; flex-wrap: wrap; gap: 4px; }
.cursor { display: inline-block; width: 7px; height: 15px; background: var(--ask-mark); vertical-align: -2px; border-radius: 1px; }
.composer { flex: none; border-top: 1px solid var(--line); padding: 10px 12px 12px; display: grid; gap: 8px; background: var(--sheet); }
.sugg { display: flex; gap: 6px; flex-wrap: wrap; }
.sugg .chip { height: 28px; padding: 0 12px; border-radius: 14px; border: 0; background: var(--sheet-sunken); box-shadow: 0 0 0 1px var(--line);
  font: 500 12.5px/18px var(--font-ui); color: var(--ink-2); cursor: pointer; }
.box { display: flex; align-items: flex-end; gap: 8px; border-radius: 12px; box-shadow: 0 0 0 1px var(--control-edge); padding: 8px 8px 8px 12px; min-height: 44px; }
.box .ph { flex: 1; color: var(--ink-3); padding-bottom: 4px; }
.box .typed { flex: 1; padding-bottom: 4px; }
.micbtn { width: 30px; height: 30px; border-radius: 15px; display: grid; place-items: center; background: var(--base-pill-shell); color: #E6E8ED; flex: none; }
.micbtn.live { box-shadow: 0 0 0 2px var(--hearing-mark); }
.slashlist { border-radius: 10px; box-shadow: var(--elev-3); background: var(--raised); padding: 6px; display: grid; gap: 1px; }
.slashlist .mi { display: flex; gap: 10px; align-items: center; height: 34px; padding: 0 10px; border-radius: 6px; }
.slashlist .mi.on { background: var(--selected); }
.slashlist .mi .d { color: var(--ink-3); font: var(--text-caption); margin-left: auto; }
.note-text { font: 15px/24px var(--font-ui); max-width: 34em; }
.note-text p { margin: 0 0 10px; }
.note-text ul { margin: 0 0 10px; padding-left: 20px; }
.versions { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; font: var(--text-caption); color: var(--ink-3); }
.versions .v { display: inline-flex; gap: 4px; align-items: center; height: 22px; padding: 0 8px; border-radius: 6px; background: var(--sheet-sunken); color: var(--ink-2); }
.versions .v.on { background: var(--ink); color: var(--sheet); }
.drawer { flex: none; border-top: 1px solid var(--line); background: var(--sheet-sunken); padding: 12px 14px; display: grid; gap: 10px; }
.drawer .dh { display: flex; align-items: center; gap: 8px; font: 600 13px/18px var(--font-ui); }
.drawer .dh .icon { color: var(--ask-mark); }
.drawer .ans { background: var(--sheet); border-radius: 10px; box-shadow: 0 0 0 1px var(--line); padding: 10px 12px; }
.vlist { display: grid; }
.vrow { display: grid; grid-template-columns: 48px 1fr auto; gap: 10px; padding: 10px 4px; border-top: 1px solid var(--line); align-items: start; }
.vrow:first-child { border-top: 0; }
.vrow .t { color: var(--ink-3); font: var(--text-caption); padding-top: 2px; }
.vrow .who { display: flex; gap: 6px; align-items: center; font-weight: 500; }
.vrow .who .icon { color: var(--ink-3); }
.vrow .snip { color: var(--ink-2); font: var(--text-caption); margin-top: 2px; }
.vrow.on { background: var(--selected); border-radius: 8px; }
.plan { border-radius: 10px; box-shadow: 0 0 0 1px var(--line); overflow: hidden; }
.plan .step { display: flex; gap: 10px; align-items: flex-start; padding: 9px 12px; border-top: 1px solid var(--line); }
.plan .step:first-child { border-top: 0; }
.plan .step .icon { color: var(--ink-3); margin-top: 2px; }
.plan .step.done .icon { color: var(--hearing-mark); }
.plan .step.now .icon { color: var(--waiting-mark); }
.plan .step code { font-size: 12px; color: var(--ink-2); }
.preview { border-radius: 10px; background: #1E1F22; padding: 10px 12px; font: 12.5px/19px var(--font-code); color: #C9CDD3; white-space: pre-wrap; }
.emptyw { display: grid; gap: 14px; justify-items: start; padding: 24px 20px; }
.recent { width: 100%; display: grid; }
.recent .r { display: flex; gap: 10px; align-items: center; padding: 9px 0; border-top: 1px solid var(--line); }
.recent .r .icon { flex: none; } .recent .r .n { flex: 1; } .recent .r .w { color: var(--ink-3); font: var(--text-caption); }
.minbar { position: absolute; right: 40px; top: 40px; width: 460px; height: 44px; border-radius: 12px; background: var(--canvas);
          box-shadow: 0 0 0 1px rgb(0 0 0 / .1), 0 12px 30px rgb(40 30 20 / .2); display: flex; align-items: center; overflow: hidden; }
.minbar .tabs { border: 0; height: 44px; padding-top: 5px; flex: 1; }
.osbar { height: 32px; display: flex; align-items: center; justify-content: flex-end; gap: 0; background: var(--canvas); border-bottom: 1px solid var(--line); flex: none; }
.osbar .wbtn { width: 46px; height: 32px; display: grid; place-items: center; color: var(--ink-2); }
.osbar .ttl { margin-right: auto; padding-left: 12px; font: var(--text-caption); color: var(--ink-2); display: flex; gap: 6px; align-items: center; }
.slashlist .label { padding: 4px 10px 2px; font: var(--text-caption); color: var(--ink-3); }
.slashlist .mi .icon { color: var(--ink); }
.composer .icon-btn.send { background: var(--sheet); box-shadow: 0 0 0 1px var(--control-edge); }
.box.disabled { background: var(--sheet-sunken); }
.a .meta { min-height: 28px; }
.cursor { background: var(--ink); }
.caret-ink { display: inline-block; width: 1.5px; height: 18px; background: var(--focus); vertical-align: -3px; margin-left: 1px; }
.fw.unfocused .tabs, .fw.unfocused .fwhead { opacity: 1; }
.fw.unfocused .icon, .fw.unfocused .tab .icon { filter: grayscale(1); opacity: .75; }
.fw.unfocused .btn-primary { background: var(--sheet); color: var(--ink); box-shadow: 0 0 0 1px var(--control-edge); }
.fw.unfocused .tab.on { box-shadow: 0 0 0 1px var(--line); }
.tab { max-width: 200px; }
.vpop { position: absolute; left: 12px; top: 136px; width: 330px; background: var(--raised); border-radius: 12px; box-shadow: var(--elev-3); padding: 6px; }
.vpop .vrow { grid-template-columns: 44px 1fr auto; padding: 8px 8px; border-top: 0; border-radius: 8px; }
.vpop .vrow.on { background: var(--selected); }
.vpop .cur { display: inline-flex; gap: 4px; align-items: center; font: var(--text-caption); color: var(--ink-2); }
.vpop .vfoot { display: flex; justify-content: flex-end; padding: 8px 4px 2px; border-top: 1px solid var(--line); margin-top: 4px; }
.vpop .vrow + .vrow { margin-top: 1px; }
.fw { position: absolute; }
.gocard { border-radius: 12px; box-shadow: 0 0 0 1px var(--line); padding: 14px; display: grid; gap: 8px; }
.gocard b { font-weight: 600; } .gocard p { margin: 0; color: var(--ink-2); }
.files { display: flex; gap: 6px; flex-wrap: wrap; } .files span { font: 12px/18px var(--font-code); padding: 1px 6px; border-radius: 5px; background: var(--sheet-sunken); color: var(--ink-2); }
.a pre { white-space: pre; overflow-x: auto; }
.minbar .tabs { padding-right: 8px; }
.ftool { display: flex; align-items: center; gap: 6px; padding: 6px 8px; border-bottom: 1px solid var(--line); flex: none; }
.fw.win .tab { max-width: 120px; }
.minbar .tab { max-width: 130px; }
.fw.win { border-radius: 8px; }
.wcap { display: flex; margin: -8px -8px 0 6px; align-self: flex-start; }
.wcap .wbtn { width: 44px; height: 36px; display: grid; place-items: center; color: var(--ink-2); font-size: 12px; }
"""

TERM = ('<div class="appwin"><div class="appbar"><i></i><i></i><i></i><span>Terminal · billing</span></div>'
        '<div class="term"><span class="p">~/work/billing</span> $ claude\n\n'
        '> The retry runs twice when the queue drains early. Where should it live?\n\n'
        '  Looking at scheduler.py and worker.py…\n\n'
        '<span class="p">~/work/billing</span> $ <span class="c"></span></div></div>')


def pill_rest():
    import build_pill as B
    return f'<div class="pillspot">{B.pill()}</div>'


def tabs(active=0, items=None):
    items = items or [("conv", "ask", "Retry: worker or scheduler?"), ("note", "note", "Audit logging prompt"), ("conv", "ask", "Cache key and platform")]
    t = "".join(f'<div class="tab {c} {"on" if i == active else ""}">{I(ic)}<span>{n}</span></div>' for i, (c, ic, n) in enumerate(items))
    return (f'<div class="tabs"><div class="lights"><i></i><i></i><i></i></div>{t}'
            f'<button class="icon-btn sm newtab" title="New note  ⌥⇧S" aria-label="New">{I("plus")}</button>'
            f'<button class="icon-btn sm" style="margin-left:auto" title="Minimise to tabs" aria-label="Minimise">{I("chevron-up")}</button></div>')


def doc(title, inner, app=TERM):
    sprite = H.SPRITE
    return f"""<!doctype html><html lang="en" data-theme="light"><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="../../system/tokens.css"><link rel="stylesheet" href="../../system/components.css">
<style>{CSS}</style></head><body>{sprite}<div class="desk">{app}{inner}{pill_rest()}</div></body></html>"""


ANSWER = ('<p>Put it in the <b>scheduler</b>. The worker can’t tell a slow batch from a lost one, but the scheduler sees both, so it can back off per customer.</p>'
          '<ul><li>Move <code>retry_budget</code> from <code>worker.py</code> into <code>Scheduler</code>.</li>'
          '<li>Have the worker return an acknowledgement token.</li><li>Retry only batches without one.</li></ul>'
          '<pre>if not batch.acked:\n    self.retry(\n        batch,\n        backoff=self.budget.for_(customer),\n    )</pre>')

ACTS = (f'<div class="acts"><button class="btn btn-primary sm">{I("send")} Use as prompt</button>'
        f'<button class="btn btn-secondary sm">{I("note")} To a note</button><button class="btn btn-secondary sm">{I("keep")} Keep</button>'
        f'<button class="btn btn-secondary sm" title="Read aloud, Again as…" aria-label="More">{I("more")}</button></div>')


def composer(text=None, slash=False, mic_live=False, sugg=True, placeholder="Ask a follow-up"):
    s = ('<div class="sugg"><button class="chip">What breaks if the worker crashes?</button><button class="chip">Write the test first</button></div>' if sugg else "")
    sl = ('<div class="slashlist"><div class="label">Answer as</div><div class="mi on">' + I("check") + 'Architect<span class="d">How it fits together</span></div>'
          '<div class="mi"><span style="width:16px"></span>Sceptic<span class="d">What could go wrong</span></div>'
          '<div class="mi"><span style="width:16px"></span>Plain<span class="d">Short and direct</span></div></div>') if slash else ""
    body = f'<span class="typed">{text}</span>' if text else f'<span class="ph">{placeholder}</span>'
    return (f'<div class="composer">{sl}{s}<div class="box">{body}'
            f'<button class="icon-btn sm {"live" if mic_live else ""}" title="Hold to talk" aria-label="Talk">{I("mic")}</button>'
            f'<button class="icon-btn sm send" title="Ask  ↩" aria-label="Ask">{I("send")}</button></div></div>')


def conv_head(sub="About billing · answers as Architect", title="Retry: worker or scheduler?", lens=True):
    l = f'<button class="btn btn-quiet sm">Architect {I("chevron-down")}</button>' if lens else ""
    return f'<div class="fwhead"><div class="what"><b>{title}</b><span>{sub}</span></div>{l}</div>'


def conversation(stream=False, unfocused=False):
    a = ANSWER if not stream else ('<p>Put it in the <b>scheduler</b>. The worker can’t tell a slow batch from a lost one, but the scheduler sees both, so it can <span class="cursor"></span></p>')
    meta = (f'Claude Code · answering · 6 s <button class="btn btn-secondary sm" style="margin-left:auto">{I("stop")} Stop</button>' if stream
            else f'Claude Code · 14:20')
    body = (f'<div class="fwbody"><div class="q"><div class="meta">You said · 14:20</div>Should the retry live in the worker or in the scheduler?</div>'
            f'<div class="a"><div class="meta">{meta}</div>{a}' + ("" if stream else ACTS) + '</div></div>')
    return f'<div class="fw {"unfocused" if unfocused else ""}">{tabs(0)}{conv_head()}{body}{composer(sugg=not stream)}</div>'


NOTE = ('<div class="note-text" contenteditable="true"><p><b>Add audit logging to every write path</b></p>'
        '<p>Writes go through store.py and the two importers. The ingest loop must not slow down.</p>'
        '<ul><li>Which writes count, and who reads the log?</li><li>Is async logging acceptable?</li>'
        '<li>If logging fails, the write still succeeds and the failure is counted.</li></ul><span class="caret-ink"></span></div>')

PREVIEW = ('Add audit logging to every write path\n\nWrites go through store.py and the two importers. The ingest loop must not slow down.\n\n'
           '- Which writes count, and who reads the log?\n- Is async logging acceptable?\n- If logging fails, the write still succeeds and the failure is counted.')

VERSIONS = [("14:06", "ask", "Ask added a line", "“If logging fails, the write still succeeds…”"),
            ("14:04", "refine", "Refine, as a prompt", "Turned three sentences into a list"),
            ("14:03", "edit", "You typed", "“importer” to “two importers”"),
            ("14:02", "mic", "You said", "“add audit logging to every write path but not in the hot loop…”")]


def note(drawer=False, preview=False, versions=False):
    cur = VERSIONS[0]
    head = (f'<div class="fwhead"><div class="what"><b>Audit logging prompt</b><span>Sends to Terminal</span></div>'
            f'<button class="btn btn-primary sm">{I("send")} Send</button></div>'
            f'<div class="ftool"><button class="btn btn-quiet sm {"is-pressed" if versions else ""}">{I("history")} {cur[2]}, {cur[0]} {I("chevron-down")}</button>'
            f'<button class="btn btn-quiet sm" style="margin-left:auto">{I("refine")} Refine {I("chevron-down")}</button></div>')
    vpop = ('<div class="vpop">' + "".join(
        f'<div class="vrow {"on" if k == 0 else ""}"><span class="t">{t}</span><div><div class="who">{I(ic)} {w}</div><div class="snip">{sn}</div></div>'
        + (f'<span class="cur">{I("check")} Current</span>' if k == 0 else "") + '</div>' for k, (t, ic, w, sn) in enumerate(VERSIONS))
        + '<div class="vfoot"><button class="btn btn-secondary sm">Restore 14:02</button></div></div>') if versions else ""
    if preview:
        main = (f'<div class="t-caption">Preview: lands in Terminal exactly like this</div><div class="preview">{PREVIEW}</div>'
                f'<div><button class="btn btn-quiet sm" style="margin-left:-10px">{I("edit")} Back to editing</button></div>')
    else:
        main = NOTE
    body = f'<div class="fwbody">{main}</div>'
    if drawer:
        dr = ('<div class="drawer"><div class="dh">' + I("ask") + 'Ask about this note · Sceptic<button class="icon-btn sm" style="margin-left:auto" aria-label="Close drawer">' + I("close") + '</button></div>'
              '<div class="ans">It never says who reads the log. If it’s an auditor, logs must be kept a year and can’t be edited. Add a line saying who reads it and for how long.'
              f'<div class="acts" style="margin-top:8px"><button class="btn btn-secondary sm">{I("plus")} Add to note</button><button class="btn btn-secondary sm">{I("copy")} Copy</button></div></div>'
              + composer(sugg=False, placeholder="Ask about this note").replace('class="composer"', 'class="composer" style="padding:0;border:0;background:none"') + '</div>')
    else:
        dr = composer(sugg=False, placeholder="Ask about this note")
    return f'<div class="fw">{tabs(1)}{head}{body}{dr}{vpop}</div>'


def job():
    body = (f'<div class="fwbody"><div class="q"><div class="meta">You said · 15:10</div>Go do it: move the retry into the scheduler and add the test.</div>'
            f'<div class="a"><div class="meta">Claude Code · 15:12</div>'
            '<div class="gocard"><b>Ready to change 3 files</b>'
            '<div class="files"><span>scheduler.py</span><span>worker.py</span><span>tests/test_retry.py</span></div>'
            '<p>Moves the retry budget into the scheduler, returns an acknowledgement from the worker, and adds a test that drains the queue in one tick.</p>'
            f'<div class="acts"><button class="btn btn-secondary sm">See the changes</button><button class="btn btn-primary sm">Go ahead</button></div></div>'
            '</div></div>')
    return f'<div class="fw">{tabs(0, [("conv", "ask", "Move the retry"), ("note", "note", "Audit logging prompt")])}{conv_head("In billing", "Move the retry into the scheduler", lens=False)}{body}{composer(sugg=False)}</div>'


def slash():
    q = '<div class="q"><div class="meta">You said · 14:20</div>Should the retry live in the worker or in the scheduler?</div>'
    return f'<div class="fw">{tabs(0)}{conv_head()}<div class="fwbody">{q}<div class="a"><div class="meta">Claude Code · 14:20</div>{ANSWER}</div></div>{composer(text="/", slash=True, sugg=False)}</div>'


def expand():
    body = '<div class="fwbody"><div class="note-text"><p>can you look at why the nightly export skips the last batch when the queue drains early and maybe add a test that drains it in one tick<span class="caret-ink"></span></p></div></div>'
    head = (f'<div class="fwhead"><div class="what"><b>Draft for Terminal</b><span>From the draft held 2 min ago</span></div>'
            f'<button class="btn btn-secondary sm">{I("refine")} Refine {I("chevron-down")}</button>'
            f'<button class="btn btn-primary sm">{I("send")} Send</button></div>')
    return f'<div class="fw">{tabs(1, [("conv", "ask", "Retry: worker or scheduler?"), ("note", "note", "Draft for Terminal")])}{head}{body}{composer(sugg=False, placeholder="Ask about this draft")}</div>'


def empty():
    body = ('<div class="emptyw"><div class="t-title" style="font-size:17px">Nothing open</div>'
            f'<p class="ink-2" style="margin:0">Hold the Ask keys ⌃⌥⌘ to ask a question, or start a note.</p>'
            f'<button class="btn btn-primary">{I("plus")} New note</button>'
            '<div class="recent"><div class="t-caption" style="padding-bottom:6px">Recent</div>'
            f'<div class="r">{I("note")}<span class="n">Audit logging prompt</span><span class="w">09:40</span></div>'
            f'<div class="r">{I("ask")}<span class="n">Cache key and platform</span><span class="w">Yesterday</span></div>'
            f'<div class="r">{I("note")}<span class="n">Release note, 0.9</span><span class="w">2 Dec</span></div></div></div>')
    t = (f'<div class="tabs"><div class="lights"><i></i><i></i><i></i></div>'
         f'<button class="icon-btn sm newtab" aria-label="New">{I("plus")}</button>'
         f'<button class="icon-btn sm" style="margin-left:auto" title="Minimise to tabs" aria-label="Minimise">{I("chevron-up")}</button></div>')
    return f'<div class="fw">{t}{body}{composer(sugg=False, placeholder="Ask anything")}</div>'


def no_agent():
    body = (f'<div class="fwbody"><div class="q"><div class="meta">You said · 14:20</div>Should the retry live in the worker or in the scheduler?</div>'
            f'<div class="banner needs-you" style="grid-template-columns:20px 1fr;align-items:start">{I("warning","icon lead")}<div><b>No agent to answer.</b> Claude Code isn’t on this Mac any more.'
            f'<div class="acts" style="margin-top:8px"><button class="btn btn-primary sm">Choose an agent</button></div></div></div></div>')
    comp = composer(sugg=False, placeholder="Ask again once an agent is chosen").replace('class="box"', 'class="box disabled"')
    return f'<div class="fw">{tabs(0)}{conv_head("About billing", lens=False)}{body}{comp}</div>'


def minimised():
    t = tabs(0).replace('title="Minimise to tabs" aria-label="Minimise">' + I("chevron-up"), 'title="Show the window" aria-label="Show">' + I("chevron-down"))
    return f'<div class="minbar">{t}</div>'


def windows():
    w = conversation().replace('<div class="lights"><i></i><i></i><i></i></div>', '')
    caption = '<span class="wcap"><span class="wbtn">—</span><span class="wbtn">▢</span><span class="wbtn close">✕</span></span>'
    w = w.replace(f'<button class="icon-btn sm" style="margin-left:auto" title="Minimise to tabs" aria-label="Minimise">{I("chevron-up")}</button></div>',
                  f'<button class="icon-btn sm" style="margin-left:auto" title="Minimise to tabs" aria-label="Minimise">{I("chevron-up")}</button>{caption}</div>', 1)
    return w.replace('<div class="fw ">', '<div class="fw win">', 1)


STATES = {
    "1-conversation": lambda: doc("Flow window · conversation", conversation()),
    "2-streaming": lambda: doc("Flow window · answering", conversation(stream=True)),
    "3-unfocused": lambda: doc("Flow window · beside the work, not focused", conversation(unfocused=True)),
    "4-lens-list": lambda: doc("Flow window · / for a lens", slash()),
    "5-note": lambda: doc("Flow window · note", note()),
    "6-note-ask-drawer": lambda: doc("Flow window · Ask about this note", note(drawer=True)),
    "7-send-preview": lambda: doc("Flow window · Send preview", note(preview=True)),
    "8-versions": lambda: doc("Flow window · versions", note(versions=True)),
    "9-expand-draft": lambda: doc("Flow window · expanded draft", expand()),
    "10-job": lambda: doc("Flow window · a job", job()),
    "11-empty": lambda: doc("Flow window · nothing open", empty()),
    "12-no-agent": lambda: doc("Flow window · no agent", no_agent()),
    "13-minimised": lambda: doc("Flow window · minimised to tabs", minimised()),
    "14-windows": lambda: doc("Flow window · on Windows", windows()),
}

if __name__ == "__main__":
    for name, fn in STATES.items():
        (OUT / f"{name}.html").write_text(fn(), encoding="utf-8")
    print(len(STATES), "states")
