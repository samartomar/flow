"""Write system/index.html: every token and component, in every state. Run after tokens.py
and icons.py. Plain HTML + tokens.css + components.css; the icon sprite is inlined."""
from pathlib import Path

import icons
import tokens

OUT = Path(__file__).resolve().parent
I = lambda n, cls="icon": f'<svg class="{cls}" aria-hidden="true"><use href="#i-{n}"/></svg>'

# the pill mic, gen.py's own drawing (gen.py:62-67), unchanged
def mic(color, slash=False):
    s = '<path d="M1.6 1.8 12.4 16.2"></path>' if slash else ""
    return (f'<svg width="14" height="18" viewBox="0 0 14 18" fill="none" stroke="{color}" stroke-width="1.4" stroke-linecap="round">'
            f'<rect x="4.3" y="1.2" width="5.4" height="9.6" rx="2.7"></rect>'
            f'<path d="M1.8 8.4a5.2 5.2 0 0 0 10.4 0"></path><path d="M7 13.6V16.4"></path>{s}</svg>')

P = tokens.PILL
HEAR = [5, 9, 14, 8, 12, 6, 11, 14, 7, 10, 4, 8, 13, 6, 3]

def bars(color=None, heights=None, lit=None, dim=None):
    out = []
    for i in range(15):
        h = heights[i] if heights else 3
        c = P["DIM"]
        if lit is not None:
            c = color if i < lit else tokens.PILL_EXTRA["METER_UNLIT"]
        elif color:
            c = color
        if dim:
            c = dim
        out.append(f'<i style="height:{h}px;background:{c}"></i>')
    return "".join(out)

def pill(mode=P["DICTATE"], state="", heights=None, color=None, lit=None, slash=False, dim=None, extra=""):
    glyph = mic(P["ERROR"] if slash else mode, slash)
    return f'<div class="pill {state}">{glyph}<div class="meter">{bars(color, heights, lit, dim)}</div>{extra}</div>'

def section(id_, title, intro, body):
    return (f'<section id="{id_}"><h2 class="t-title">{title}</h2>'
            + (f'<p class="ink-2 measure">{intro}</p>' if intro else "") + body + "</section>")

def states(*cells):
    return '<div class="states">' + "".join(f'<figure>{c}<figcaption>{l}</figcaption></figure>' for l, c in cells) + "</div>"

# ------------------------------------------------------------------ foundations
def ramps():
    rows = []
    for name, R in tokens.RAMPS.items():
        sw = "".join(f'<div class="sw" style="background:{v}"><span>{s}</span></div>'
                     for s, v in sorted(R.items()) if s in tokens.STEPS)
        rows.append(f'<div class="ramp"><div class="rname">{name}</div>{sw}</div>')
    return "".join(rows)

def roles():
    names = ["canvas", "sheet", "sheet-sunken", "line", "control-edge", "ink", "ink-2", "ink-3", "primary", "focus"]
    meanings = ["hearing", "waiting", "wrong", "needs-you", "refine", "ask"]
    a = "".join(f'<div class="role"><i style="background:var(--{n})"></i><code>--{n}</code></div>' for n in names)
    b = "".join(
        f'<div class="role-m"><span class="tag {m}">{I({"hearing":"mic","waiting":"working","wrong":"error","needs-you":"warning","refine":"refine","ask":"ask"}[m])} {m.replace("-"," ").capitalize()}</span>'
        f'<span style="color:var(--{m}-text)">Text on sheet</span><i style="background:var(--{m}-mark)"></i></div>' for m in meanings)
    return f'<div class="roles">{a}</div><div class="roles-m">{b}</div>'

def type_scale():
    return "".join(f'<div class="typerow"><code>{n} · {s}/{lh} · {w}</code><span style="font:var(--text-{n})">'
                   f'{"1,284" if n=="figure" else "Your words, landed where you were"}</span></div>' for n, s, lh, w in tokens.TYPE)

def spacing():
    return "".join(f'<div class="sp"><i style="width:{v}px"></i><code>space-{n} · {v}</code></div>' for n, v in tokens.SPACE if v)

def radii_elev():
    r = "".join(f'<div class="rbox" style="border-radius:var(--radius-{n})"><code>{n} · {v}</code></div>' for n, v in tokens.RADIUS)
    e = "".join(f'<div class="ebox" style="box-shadow:var(--elev-{i})"><code>elev-{i}</code></div>' for i in range(4))
    return f'<div class="grid4">{r}</div><div class="grid4" style="margin-top:24px">{e}</div>'

def motion():
    return ('<div class="rows">' + "".join(
        f'<div class="row"><span class="name">{n}</span><span class="value">{use}<span class="sub">{ms} ms · {ease}</span></span>'
        f'<div class="mdemo"><i style="animation-duration:{max(ms,80)*4}ms;animation-timing-function:{ease}"></i></div></div>'
        for n, ms, ease, use in tokens.MOTION) + '</div><p class="t-caption">With reduced motion on, quick, settle, exit and count become instant.</p>')

def icon_grid():
    return '<div class="icons">' + "".join(f'<div class="ic">{I(n, "icon icon-20")}<code>{n}</code></div>' for n in icons.ICONS) + "</div>"

# ------------------------------------------------------------------ components
def buttons():
    kinds = [("primary", "Use these keys"), ("secondary", "Change"), ("quiet", "Not now"), ("destructive", "Stop keeping")]
    st = [("Rest", ""), ("Hover", "is-hover"), ("Pressed", "is-pressed"), ("Focus", "is-focus"), ("Disabled", "is-disabled"), ("Loading", "is-loading")]
    rows = []
    for k, label in kinds:
        cells = "".join(
            f'<td><button class="btn btn-{k} {c}"'
            f'{" disabled" if c == "is-disabled" else ""}{" aria-busy=true" if c == "is-loading" else ""}>{label}</button></td>'
            for _, c in st)
        rows.append(f'<tr><th>{k.capitalize()}</th>{cells}</tr>')
    head = "".join(f"<th>{l}</th>" for l, _ in st)
    ib = "".join(
        f'<td><button class="icon-btn {c}" aria-label="Copy"'
        f'{" disabled" if c == "is-disabled" else ""}>{I("copy")}</button></td>'
        for _, c in st[:5]) + "<td></td>"
    return (f'<div class="matrix-wrap"><table class="matrix"><tr><th></th>{head}</tr>{"".join(rows)}<tr><th>Icon button</th>{ib}</tr></table></div>'
            '<p class="t-caption">One primary per view. Destructive actions are never plain text; a confirm in the page follows.</p>')

def inputs():
    f = lambda cls, val="", ph="A name, a tool, a repo", help_="", err=False: (
        f'<div class="field"><label>When Flow writes</label><input class="input {cls}" value="{val}" placeholder="{ph}"'
        f'{" disabled" if "is-disabled" in cls else ""}>'
        + (f'<span class="help error">{I("error")} {help_}</span>' if err else (f'<span class="help">{help_}</span>' if help_ else "")) + "</div>")
    return states(
        ("Empty", f("", help_="Say the word now and it fills this box.")),
        ("Hover", f("is-hover")),
        ("Focus", f("is-focus", "Cloud code")),
        ("Error", f("is-error", "Cloud code", help_="That pair already exists.", err=True)),
        ("Disabled", f("is-disabled", "Cloud code")),
    )

def selects():
    s = lambda cls: (f'<select class="select {cls}" aria-label="Microphone"'
                     f'{" disabled" if "is-disabled" in cls else ""}>'
                     '<option>MacBook Pro Microphone</option><option>AirPods Pro</option></select>')
    return states(("Rest", s("")), ("Hover", s("is-hover")), ("Focus", s("is-focus")), ("Disabled", s("is-disabled")))

def switches():
    sw = lambda cls, on: f'<span class="switch-row"><span class="switch {cls} {"on" if on else ""}"></span><span class="state">{"On" if on else "Off"}</span></span>'
    return states(("Off", sw("", False)), ("On", sw("", True)), ("Hover", sw("is-hover", False)),
                  ("Focus", sw("is-focus", True)), ("Disabled", sw("is-disabled", False)))

def segmented():
    seg = lambda on, cls="": ('<div class="seg ' + cls + '">' + "".join(
        f'<button class="{"on" if l==on else ""}" aria-pressed="{str(l==on).lower()}"'
        f'{" disabled" if "is-disabled" in cls else ""}>{l} <span class="count">{n}</span></button>'
        for l, n in (("All", 128), ("Dictated", 96), ("Refined", 21), ("Asked", 11))) + "</div>")
    hov = '<div class="seg"><button class="on">Hold</button><button class="is-hover">Tap to toggle</button></div>'
    foc = '<div class="seg"><button class="on is-focus">Hold</button><button>Tap to toggle</button></div>'
    return states(("Rest", seg("All")), ("Hover", hov), ("Focus", foc), ("Disabled", seg("All", "is-disabled")))

def keys():
    mac = '<span class="keys"><span class="kbd">⌃ control</span><span class="kbd">⌘ command</span></span>'
    lit = '<span class="keys"><span class="kbd lit">⌃ control</span><span class="kbd lit">⌘ command</span></span>'
    win = '<span class="keys"><span class="kbd">Ctrl</span><span class="kbd">Win</span></span>'
    return states(("Mac", mac), ("Pressed now", lit), ("Windows", win))

def recorder():
    r = lambda cls, say, right="": f'<div class="recorder {cls}">{I("keyboard")}<span class="say">{say}</span>{right}</div>'
    return ('<div class="stackv">'
            + r("", "Talk keys <strong>⌃ control ⌘ command</strong>", '<button class="btn btn-secondary sm">Change</button>')
            + r("listening", 'Hold the keys you want to talk with <span class="caret"></span>', '<button class="btn btn-quiet sm">Cancel</button>')
            + r("listening", 'Holding <span class="keys"><span class="kbd lit">⌃ control</span><span class="kbd lit">⌥ option</span></span>', '<button class="btn btn-quiet sm">Cancel</button>')
            + r("refused", f'<strong>VoiceOver uses ⌃ ⌥.</strong> Flow would give these up while VoiceOver runs.', '<button class="btn btn-secondary sm">Try others</button><button class="btn btn-primary sm">Use anyway</button>')
            + r("refused", '<strong>Needs a modifier key.</strong> A letter alone would type.', '<button class="btn btn-secondary sm">Try again</button>')
            + r("refused", '<strong>Paste last already uses ⌥ ⇧ Z.</strong>', '<button class="btn btn-secondary sm">Try again</button>')
            + r("ok", f'{I("check")} Talk keys are <strong>⌃ control ⌥ option</strong>', '<button class="btn btn-quiet sm">Undo</button>')
            + "</div>")

def value_rows():
    return ('<div class="rows">'
        '<div class="row hoverable"><span class="name">Talk</span><span class="value">Hold <span class="keys"><span class="kbd">⌃</span><span class="kbd">⌘</span></span> and speak<span class="sub">Tap them for hands-free</span></span><button class="btn btn-secondary sm">Change</button></div>'
        '<div class="row is-hover"><span class="name">Microphone</span><span class="value">MacBook Pro Microphone <span class="meter live">' + "".join(f'<i style="height:{h}px"></i>' for h in [4,8,12,7,10,5,3,3,3,3,3,3,3,3,3]) + '</span><span class="sub">Prefers AirPods Pro when connected</span></span><button class="btn btn-secondary sm is-focus">Change</button></div>'
        '<div class="row"><span class="name">Languages</span><span class="value">English, Español<span class="sub">Hindi and Hinglish speech isn’t supported. English in an Indian accent is.</span></span><button class="btn btn-secondary sm">Change</button></div>'
        '<div class="row"><span class="name">Show the pill</span><span class="value">At all times</span><span class="switch-row"><span class="switch on"></span><span class="state">On</span></span></div>'
        '<div class="row"><span class="name">History</span><span class="value">Kept 30 days, in a file on this Mac</span><button class="btn btn-secondary sm is-disabled" disabled>Change</button></div>'
        '</div>')

def list_rows():
    item = lambda cls, t, words, tags, acts=True: (
        f'<div class="item {cls}"><span class="time">{t}</span><div><div class="words">{words}</div><div class="meta">{tags}</div></div>'
        + (f'<div class="actions"><button class="icon-btn sm" aria-label="Copy">{I("copy")}</button><button class="icon-btn sm" aria-label="Paste again">{I("paste")}</button><button class="icon-btn sm" aria-label="Fix">{I("edit")}</button><button class="icon-btn sm" aria-label="More">{I("more")}</button></div>' if acts else "<div></div>")
        + "</div>")
    return ('<div class="rows">'
        + item("", "14:32", "Check why the export job skips the last batch when the queue drains early.", f'<span class="tag refine">{I("refine")} Refined as Prompt</span> → Terminal')
        + item("is-hover", "14:29", "Let Tomasz know the review moves to Thursday afternoon.", f'<span class="tag">{I("mic")} Dictated</span> → Slack')
        + item("", "14:18", "“and the retry should still”", f'<span class="tag needs-you">{I("warning")} Set aside: quieter than speech</span> Nothing was pasted · <button class="btn btn-quiet sm">Paste it</button>', acts=False)
        + item("is-focus", "13:41", "Ask the build team whether the cache key includes the platform.", f'<span class="tag wrong">{I("error")} Not pasted</span> Terminal had Secure Keyboard Entry on · <button class="btn btn-quiet sm">Paste last</button>')
        + item("", "13:12", f'<span class="ink-3">Cancelled</span>', f'<span class="tag">{I("close")} Dismissed</span> · <button class="btn btn-quiet sm">{I("undo")} Recover</button>', acts=False)
        + '</div>')

def menus():
    return states(("Menu", '<div class="menu">'
        '<div class="label">Refine writes as</div>'
        f'<div class="mi"><span class="check">{I("check")}</span>Prompt<span class="hint">⌥⇧1</span></div>'
        '<div class="mi is-hover"><span class="check"></span>Email<span class="hint">⌥⇧2</span></div>'
        '<div class="mi is-focus"><span class="check"></span>Chat message<span class="hint">—</span></div>'
        '<div class="mi is-disabled"><span class="check"></span>Tidy up<span class="hint">No agent</span></div>'
        '<div class="sep"></div>'
        f'<div class="mi">{I("draft")}Hold a draft for Terminal<span class="hint">Off</span></div>'
        f'<div class="mi">{I("open")}Styles in Flow Home</div></div>'),
        ("Tooltip", '<span class="tooltip">Refine · hold <span class="kbd">⌥</span><span class="kbd">⇧</span><span class="kbd">X</span></span>'))

def dialog():
    return ('<div class="scrim"><div class="dialog" role="dialog"><header><h2>Stop keeping history?</h2>'
            f'<button class="icon-btn" aria-label="Close">{I("close")}</button></header>'
            '<div class="body"><p class="measure" style="margin:0">This deletes 1,284 dictations and 11 conversations kept on this Mac. It can’t be undone.</p></div>'
            '<footer><button class="btn btn-secondary">Keep history</button><button class="btn btn-destructive solid">Stop and delete</button></footer></div></div>')

def toasts():
    t = lambda k, ic, title, msg, acts="": (f'<div class="toast {k}">{I(ic, "icon lead")}<div><b>{title}</b><div class="msg">{msg}</div>'
            + (f'<div class="act">{acts}</div>' if acts else "") + f'</div><button class="icon-btn sm" aria-label="Close">{I("close")}</button></div>')
    return ('<div class="toasts">'
        + t("success", "success", "Correction added", "Flow writes Parakeet when it hears “parakeet”.", '<button class="btn btn-quiet sm">Undo</button>')
        + t("error", "error", "Couldn’t open the folder", "~/work/notes was moved or deleted.", '<button class="btn btn-secondary sm">Choose another</button>')
        + t("progress", "working", "Downloading the speech model", '<div class="bar" style="margin-top:8px"><i style="width:62%"></i></div><span class="t-caption">400 of 640 MB · you can dictate meanwhile</span>')
        + t("info", "info", "History is paused", "Nothing new is kept until you resume.", '<button class="btn btn-quiet sm">Resume</button>')
        + '</div>')

def banners():
    return ('<div class="stackv">'
        f'<div class="banner needs-you">{I("warning","icon lead")}<div><b>Your keys can’t reach Flow.</b> Input Monitoring is off, so holding the talk keys does nothing.</div><button class="btn btn-primary sm">Open Input Monitoring</button></div>'
        f'<div class="banner wrong">{I("error","icon lead")}<div><b>Flow stopped.</b> The core exited at 14:02. Your history is safe.</div><button class="btn btn-primary sm">Restart Flow</button></div>'
        f'<div class="banner info">{I("info","icon lead")}<div>Corrections are pairs: when Flow writes this, it writes that instead.</div><button class="icon-btn sm" aria-label="Close">{I("close")}</button></div>'
        '</div>')

def empties():
    return ('<div class="grid2">'
        f'<div class="empty"><span class="tag">{I("history")} History</span><div class="t-title">Nothing said yet today</div>'
        '<p class="ink-2 measure" style="margin:0">Hold <span class="keys"><span class="kbd">⌃</span><span class="kbd">⌘</span></span> in any app and talk. What you say shows here.</p>'
        '<div class="example"><span class="t-caption">Like this</span><span>09:14 · Remind the team the demo starts at ten. → Slack</span></div></div>'
        '<div class="empty"><div class="skel" style="height:20px;width:60%"></div><div class="skel" style="height:14px;width:90%"></div>'
        '<div class="skel" style="height:14px;width:80%"></div><div class="skel" style="height:14px;width:40%"></div>'
        '<span class="t-caption">Loading · skeleton</span></div></div>')

def progress():
    return states(("Determinate", '<div class="bar" style="width:240px"><i style="width:45%"></i></div>'),
                  ("Indeterminate", '<div class="bar indeterminate" style="width:240px"><i></i></div>'),
                  ("Meter at rest", '<span class="meter">' + "<i></i>" * 15 + "</span>"),
                  ("Meter hearing", '<span class="meter live">' + "".join(f'<i style="height:{h}px"></i>' for h in HEAR) + "</span>"))

# ------------------------------------------------------------------ the pill
def the_pill():
    g = P
    st = [
        ("Rest · gen.py, unchanged", pill()),
        ("Hearing · Dictate", pill(state="hearing", heights=HEAR, color=g["HEARING"])),
        ("Hearing · Refine", pill(g["REFINE"], "hearing", HEAR, g["HEARING"])),
        ("Hearing · Ask", pill(g["ASK"], "hearing", HEAR, g["ASK"])),
        ("Waiting · fills left to right", pill(g["REFINE"], "waiting", color=g["WAITING"], lit=5)),
        ("Wrong · slashed glyph", pill(g["DICTATE"], "wrong", slash=True, dim=tokens.PILL_EXTRA["DIMBAR_ERROR"])),
        ("Needs you · amber", pill(g["DICTATE"], "needs-you", dim=tokens.PILL_EXTRA["DIMBAR_RECOVER"])),
        ("Rest · draft mark (this app holds drafts)", pill(extra=f'<span class="mark" title="This app holds drafts">{I("draft")}</span>')),
    ]
    import sys as _sys
    _sys.path.insert(0, str(OUT.parent / "screens"))
    import build_pill as _bp
    split = '<div style="padding-top:44px">' + _bp.split("refine", 'Refine <span class="ink">⌥⇧X</span>') + '</div>'
    page_css = _bp.DESK_CSS.split("/* the pill on hover: one capsule per mode */")[1] if "/* the pill on hover" in _bp.DESK_CSS else ""
    cells = "".join(f'<figure>{c}<figcaption>{l}</figcaption></figure>' for l, c in st)
    strip = lambda txt: f'<div class="strip">{txt}</div>'
    stacks = [
        ("Strip · target read back (P7)", strip(f'<span class="dim">{I("send")}</span> Terminal'), pill(state="hearing", heights=HEAR, color=g["HEARING"])),
        ("Strip · silence during the hold", strip('Hearing nothing from AirPods Pro'), pill(state="hearing", color=g["HEARING"])),
        ("Strip · honest wait", strip('claude is rewriting <span class="dim">· 4 s · your words are kept</span>'), pill(g["REFINE"], "waiting", color=g["WAITING"], lit=7)),
        ("Card · Refine landed (P3)", '<div class="pcard"><b>Rewritten as Email <span style="color:' + g["MUTED"] + ';font-weight:400">· 3 changes</span></b>'
            f'<div class="acts"><button class="pbtn">{I("diff")} See changes</button><button class="pbtn">{I("undo")} My words back</button><button class="pbtn">Again as ▾</button></div></div>', pill(g["REFINE"])),
        ("Card · permission off", '<div class="pcard"><b>' + f'<span style="color:{g["RECOVER"]}">{I("warning")}</span>' + 'Your keys can’t reach Flow</b><p>Input Monitoring is off. Clicking the pill still works.</p>'
            '<div class="acts"><button class="pbtn">Not now</button><button class="pbtn primary is-focus">Open Input Monitoring</button></div></div>', pill(state="needs-you", dim=tokens.PILL_EXTRA["DIMBAR_RECOVER"])),
        ("Card · broken hold", '<div class="pcard"><b>Another key came in</b><p>Your 14 words are held, not pasted into the new window.</p>'
            '<div class="acts"><button class="pbtn">Discard</button><button class="pbtn primary">Send to Terminal</button></div></div>', pill()),
        ("Card · learning offer", '<div class="pcard"><b>You fixed “Parakeet” twice</b><p>Write “Parakeet” whenever Flow writes “Prakeet”?</p>'
            '<div class="acts"><button class="pbtn">Never</button><button class="pbtn primary">Always fix</button></div></div>', pill()),
        ("Card · not pasted", '<div class="pcard"><b>' + f'<span style="color:{g["ERROR"]}">{I("error")}</span>' + 'Not pasted</b><p>Terminal has Secure Keyboard Entry on. Your words are on the clipboard.</p>'
            '<div class="acts"><button class="pbtn is-hover">Copy again</button><button class="pbtn primary">Paste last</button></div></div>', pill(state="wrong", slash=False, dim=tokens.PILL_EXTRA["DIMBAR_ERROR"])),
    ]
    stack_html = "".join(f'<figure><div class="pill-stack">{top}{p}</div><figcaption>{l}</figcaption></figure>' for l, top, p in stacks)
    pmenu = ('<div class="pmenu"><div class="label">Ask answers as</div>'
             f'<div class="mi"><span style="width:16px">{I("check")}</span>Architect<span class="hint">⌥⇧4</span></div>'
             '<div class="mi is-hover"><span style="width:16px"></span>Sceptic</div><div class="mi"><span style="width:16px"></span>Plain</div>'
             f'<div class="sep"></div><div class="mi">{I("folder")}About ~/work/billing<span class="hint">{I("chevron-right")}</span></div>'
             f'<div class="mi">{I("terminal")}claude · session idle</div></div>')
    return (f'<div class="pill-stage">{cells}</div>'
            f'<style>{page_css} .trio-pop .ptip {{ border-radius:999px; padding:7px 14px; font:500 var(--size-caption)/16px var(--font-ui); background:var(--base-pill-tooltip); color:var(--base-pill-text); display:flex; gap:8px; }} .ink {{ color:var(--base-pill-stage-caption); }}</style>'
            f'<div class="pill-stage" style="margin-top:16px"><figure>{split}<figcaption>Pointing at it · one capsule per mode (Gate 4)</figcaption></figure>'
            f'<figure>{pmenu}<figcaption>Ask ▲ menu</figcaption></figure></div>'
            f'<div class="pill-stage" style="margin-top:16px">{stack_html}</div>'
            f'<div class="pill-stage light-app" style="margin-top:16px"><figure>{pill()}<figcaption style="color:var(--ink-3)">Rest over a light app · still dark (C2)</figcaption></figure>'
            f'<figure>{pill(state="hearing", heights=HEAR, color=P["HEARING"])}<figcaption style="color:var(--ink-3)">Hearing over a light app</figcaption></figure></div>'
            '<p class="t-caption">Drawn at real size: 120 × 34. Words live on the strip and cards; the ring keeps its five meanings.</p>')

def health():
    items = [("voice", "Ready"), ("mic", "Listening"), ("working", "Working"), ("warning", "Needs you"), ("stopped", "Stopped")]
    mac = "".join(f'<figure><div class="menubar">{I(n)}</div><figcaption>{l}</figcaption></figure>' for n, l in items)
    return (f'<div class="states">{mac}</div>'
            '<p class="t-caption">Template images: the system tints them for light and dark menu bars. Shape carries the state; the menu’s first row says it in words.</p>')

# ------------------------------------------------------------------ page
PAGE_CSS = """
.page { display: grid; grid-template-columns: 220px 1fr; min-height: 100vh; }
nav.toc { position: sticky; top: 0; height: 100vh; overflow: auto; padding: 24px 16px; border-right: 1px solid var(--line); background: var(--canvas); }
nav.toc a { display: block; padding: 6px 10px; border-radius: 6px; color: var(--ink-2); text-decoration: none; }
nav.toc a:hover { background: var(--hover); color: var(--ink); }
nav.toc .brand { display: flex; gap: 8px; align-items: center; font: var(--text-title); margin: 0 10px 16px; }
main { padding: 32px 48px 96px; max-width: 1200px; display: grid; gap: 56px; }
section { display: grid; gap: 16px; }
section > p { margin: -4px 0 4px; }
section h2 { margin: 0; }
.top { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.states { display: flex; flex-wrap: wrap; gap: 24px; align-items: flex-end; }
figure { margin: 0; display: grid; gap: 8px; justify-items: start; }
figcaption { font: var(--text-caption); color: var(--ink-3); }
.pill-stage figcaption { color: var(--base-pill-stage-caption); }
.matrix { border-collapse: separate; border-spacing: 12px 10px; margin: -10px -12px; }
.matrix th { font: var(--text-caption); color: var(--ink-3); text-align: left; font-weight: 400; }
.ramp { display: grid; grid-template-columns: 96px repeat(11, minmax(0, 1fr)); gap: 4px; align-items: center; }
.rname { font: var(--text-caption); color: var(--ink-2); }
.sw { height: 40px; border-radius: 6px; display: flex; align-items: flex-end; padding: 4px; box-shadow: inset 0 0 0 1px rgb(0 0 0 / .05); }
.sw span { font: 11px/1 var(--font-ui); color: var(--ink); background: var(--sheet); padding: 2px 3px; border-radius: 3px; }
.roles { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; }
.role { display: flex; gap: 8px; align-items: center; } .role i { width: 28px; height: 28px; border-radius: 6px; box-shadow: inset 0 0 0 1px var(--line); }
.roles-m { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 8px; }
.role-m { display: flex; gap: 12px; align-items: center; padding: 12px; background: var(--sheet); border-radius: 10px; box-shadow: var(--elev-0); }
.role-m i { width: 16px; height: 16px; border-radius: 4px; margin-left: auto; }
.typerow { display: grid; grid-template-columns: 220px 1fr; align-items: baseline; gap: 16px; padding: 8px 0; border-bottom: 1px solid var(--line); }
.typerow code { color: var(--ink-3); font-size: 12px; }
.sp { display: flex; gap: 12px; align-items: center; } .sp i { height: 12px; background: var(--waiting-mark); border-radius: 2px; }
.sp code { color: var(--ink-3); font-size: 12px; }
.grid4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.rbox, .ebox { height: 80px; background: var(--sheet); display: grid; place-items: center; box-shadow: var(--elev-0); }
.ebox { border-radius: 12px; } .rbox code, .ebox code { color: var(--ink-3); font-size: 12px; }
.mdemo { width: 120px; height: 8px; border-radius: 4px; background: var(--sheet-sunken); overflow: hidden; }
.mdemo i { display: block; width: 24px; height: 8px; border-radius: 4px; background: var(--waiting-mark); animation: mv infinite alternate; }
@keyframes mv { to { transform: translateX(96px); } }
.icons { display: grid; grid-template-columns: repeat(auto-fill, minmax(112px, 1fr)); gap: 8px; }
.ic { display: grid; justify-items: center; gap: 8px; padding: 14px 8px; background: var(--sheet); border-radius: 10px; box-shadow: var(--elev-0); color: var(--ink); }
.ic code { font-size: 11px; color: var(--ink-3); }
.stackv { display: grid; gap: 12px; }
.toasts { display: grid; grid-template-columns: repeat(2, max-content); gap: 16px; }
.menubar { width: 44px; height: 24px; display: grid; place-items: center; border-radius: 6px; background: var(--sheet); box-shadow: var(--elev-0); color: var(--ink); }
@media (max-width: 900px) {
  .page { grid-template-columns: 1fr; grid-template-rows: auto 1fr; }
  nav.toc { position: static; height: auto; border-right: 0; border-bottom: 1px solid var(--line); display: flex; flex-wrap: wrap; align-content: flex-start; gap: 2px 4px; padding: 16px; }
  nav.toc .brand { width: 100%; margin: 0 0 8px; }
  main { padding: 24px 16px 64px; gap: 40px; }
  .ramp { grid-template-columns: 64px repeat(11, minmax(0, 1fr)); gap: 2px; }
  .sw span { display: none; }
  .roles { grid-template-columns: 1fr 1fr; } .roles-m { grid-template-columns: 1fr; }
  .grid4 { grid-template-columns: 1fr 1fr; }
  .typerow { grid-template-columns: 1fr; gap: 4px; }
  .matrix-wrap { overflow-x: auto; }
  .top { flex-wrap: wrap; }
  .row { flex-wrap: wrap; } .row .name { width: 100%; }
  .item { grid-template-columns: 44px 1fr; } .item .actions { grid-column: 2; opacity: 1; }
  .toast, .pcard { width: 100%; max-width: 100%; }
}
@media (max-width: 1100px) { .roles { grid-template-columns: repeat(3, 1fr); } .toasts, .grid2 { grid-template-columns: 1fr; } }
"""

def render():
    sprite = icons.render_sprite()
    secs = [
        ("colour", "Colour", "Ramps are derived in OKLCH from one hue per meaning; each meaning’s hue is the pill’s own. Measured ratios are in contrast.md and in tokens.css.",
         ramps() + '<h3 class="t-lead" style="margin:16px 0 0">Roles</h3>' + roles()),
        ("type", "Type", "IBM Plex Sans, six sizes, three weights. Mono only for code and keys.", type_scale()),
        ("space", "Spacing, radius, elevation", "A 4 px rhythm. Borders before shadows; shadow only where something floats.", f'<div class="stackv">{spacing()}</div>' + radii_elev()),
        ("motion", "Motion", "", motion()),
        ("icons", "Icons", f"{len(icons.ICONS)} icons, 16 px box, 1.4 px stroke, round caps — the pill mic’s own language.", icon_grid()),
        ("buttons", "Buttons", "", buttons()),
        ("inputs", "Text field", "", inputs()),
        ("select", "Select", "", selects()),
        ("switch", "Switch", "On and off are said in words beside the switch.", switches()),
        ("segmented", "Segmented control", "", segmented()),
        ("keys", "Keycaps", "", keys()),
        ("recorder", "Shortcut recorder", "Recorded by pressing. Each refusal says why at the moment of choosing.", recorder()),
        ("rows", "Rows: value and Change", "", value_rows()),
        ("list", "List rows with hover actions", "Outcomes are words with an icon, never a coloured dot alone.", list_rows()),
        ("menu", "Menu and tooltip", "", menus()),
        ("dialog", "Dialog", "One layer only: a dialog never opens a dialog.", dialog()),
        ("toast", "Toasts", "Errors with an action stay until acted on or closed; others leave after 3 s.", toasts()),
        ("banner", "Banners", "", banners()),
        ("empty", "Empty and loading", "", empties()),
        ("progress", "Progress and meters", "", progress()),
        ("pill", "The pill", "Dark in every theme. Rest is gen.py exactly.", the_pill()),
        ("health", "Menu-bar and notification-area health", "", health()),
    ]
    toc = "".join(f'<a href="#{i}">{t}</a>' for i, t, _, _ in secs)
    body = "".join(section(i, t, intro, b) for i, t, intro, b in secs)
    html = f"""<!doctype html>
<html lang="en" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Flow · design system</title>
<link rel="stylesheet" href="tokens.css">
<link rel="stylesheet" href="components.css">
<style>{PAGE_CSS}</style>
</head>
<body>
{sprite}
<div class="page">
<nav class="toc"><div class="brand">{I("voice","icon icon-20")} Flow system</div>{toc}</nav>
<main>
<div class="top"><div><h1 class="t-page" style="margin:0">Flow design system</h1><p class="ink-2" style="margin:4px 0 0">Tokens, icons and every component in every state.</p></div>
<div class="seg" role="radiogroup" aria-label="Theme"><button class="on" data-t="light">{I("sun")} Light</button><button data-t="dark">{I("moon")} Dark</button></div></div>
{body}
</main></div>
<script>
document.querySelectorAll('[data-t]').forEach(b => b.onclick = () => {{
  document.documentElement.dataset.theme = b.dataset.t;
  document.querySelectorAll('[data-t]').forEach(x => x.classList.toggle('on', x === b));
}});
if (location.hash === '#dark') document.querySelector('[data-t=dark]').click();
</script>
</body></html>
"""
    return html


def build():
    html = render()
    (OUT / "index.html").write_text(html, encoding="utf-8")
    print("index.html", len(html))


if __name__ == "__main__":
    build()
